"""Replay simulated tunnel reservations and CPU image choices in Lean."""

import itertools
import subprocess
import sys
from pathlib import Path
from unittest.mock import Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from allocator import project, worker

ROOT = Path(__file__).resolve().parents[1]


def snapshots(values):
    for size in range(4):
        yield from itertools.product(values, repeat=size)


def reservations():
    def holder(vm):
        ident = f'some "{vm["id"]}"' if "id" in vm else "none"
        return f'("{vm["name"]}", {ident})'

    vm = {"name": "worker", "id": "1", "labels": {"allocate-tunnel": "test"}}
    missing = {k: v for k, v in vm.items() if k != "id"}
    for seen in snapshots([vm, dict(vm, id="2"), dict(vm, name="other"), missing]):
        pages = [
            {"items": {"zone": {"instances": [v]}}, "nextPageToken": str(i)}
            for i, v in enumerate(seen)
        ]
        rows = ", ".join(map(holder, seen))
        for lease in (None, vm, missing):
            cloud = Mock(call=Mock(side_effect=[*pages, {}]))
            try:
                worker.check_tunnel(cloud, "test", lease=lease)
                result = "true"
            except ValueError:
                result = "false"
            expected = f"(some {holder(lease)})" if lease else "none"
            yield f"accepts {expected} [{rows}] = {result}"


def images():
    family = "allocate-demo-cpu"
    flags = list(itertools.product([True, False], repeat=2))
    for seen in snapshots(flags):
        items = []
        outcomes = {None: "none"}
        for i, (verified, tools) in enumerate(seen):
            name = f"{family}-{i:016x}"
            labels = {"managed-by": "allocate", "verified": "yes" if verified else "no"}
            if tools:
                labels["tunnel"] = "yes"
            items.append(
                {
                    "name": name,
                    "selfLink": name,
                    "family": family,
                    "labels": labels,
                    "creationTimestamp": str(9 - i),
                    "status": "READY",
                }
            )
            outcomes[name] = f"some {str((verified, tools)).lower()}"
        rows = str(list(seen)).lower()
        for requested in (True, False):
            cloud = Mock(call=Mock(return_value={"items": items}))
            link = project.selected(cloud, "demo", with_tunnel=requested)
            yield f"pick {str(requested).lower()} {rows} = {outcomes[link]}"


if __name__ == "__main__":
    cases = [*reservations(), *images()]
    source = "import Worker\nopen Worker\n" + "".join(
        f"example : {case} := by decide\n" for case in cases
    )
    subprocess.run(["lake", "build", "Worker"], cwd=ROOT / "lean", check=True)
    subprocess.run(
        ["lake", "env", "lean", "--stdin"],
        cwd=ROOT / "lean",
        input=source,
        text=True,
        check=True,
    )
    print(f"Lean verified {len(cases)} Python decisions.")
