"""Run ordinary project saves before the provider deletes this worker."""

import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if not __package__:
    sys.path.insert(0, str(ROOT))

from allocator import leases, lifecycle, metadata
from allocator.cloud import Cloud


def current_lease():
    """Resolve this boot's deadline again after a stop or duration update."""
    ident, _ = metadata.read("instance/id")
    for vm in lifecycle.inventory(Cloud()):
        if str(vm["id"]) == ident and vm["status"] == "RUNNING":
            duration = int(vm["scheduling"]["maxRunDuration"]["seconds"])
            return ident, leases.deadline(vm), duration
    raise RuntimeError("Cannot find this running worker in the Allocate inventory")


def schedule(ident, deadline, duration):
    """Count back from the absolute cutoff so one save cannot shift the next."""
    for minutes in (30, 5):
        lead = minutes * 60
        if minutes == 30 and duration < lead:
            continue
        while (delay := deadline - lead - time.time()) > 0:
            time.sleep(min(delay, 60))
        remaining = deadline - time.time()
        if remaining <= 0:
            return
        if minutes == 30 and remaining <= 300:
            continue
        # A service restart can catch up a late checkpoint, but never replay it.
        marker = ROOT / f"save-{deadline}-{minutes}"
        try:
            marker.touch(exist_ok=False)
        except FileExistsError:
            continue
        print(f"Running allocate save · {minutes} min checkpoint", flush=True)
        try:
            subprocess.run(
                [Path.home() / ".local/bin/allocate", "save", "--instance-id", ident],
                check=True,
                timeout=min(180, remaining),
            )
        except (OSError, subprocess.SubprocessError) as error:
            print(f"Save failed · {minutes} min checkpoint · {error}", file=sys.stderr)


if __name__ == "__main__":
    schedule(*current_lease())
