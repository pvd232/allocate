"""Project-relative rsync over a private snapshot of the verified IAP route."""

import re
import shlex
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from . import accounts, lifecycle, progress, ssh_config

EXCLUDE = (
    ".git",
    ".ssh",
    ".gnupg",
    ".aws",
    ".config",
    ".venv",
    ".env*",
    ".netrc",
    ".git-credentials",
    "id_rsa*",
    "id_ed25519*",
    "id_ecdsa*",
    "google_compute_engine*",
    ".npmrc",
    ".pypirc",
    ".kube",
    "dgcloud-save*",
    "*.pem",
    "*.key",
    "*credentials*.json",
)
REMOTE = re.compile(r"^(cpu|gpu|(?:dgcloud|allocate)-(?:cpu|gpu)-[0-9]+-[0-9]+):(.*)$")


def endpoint(source, destination):
    left, right = REMOTE.fullmatch(source), REMOTE.fullmatch(destination)
    if bool(left) == bool(right):
        raise ValueError("Use one worker endpoint, e.g. dgcloud scp ./data gpu:")
    target, path = (left or right).groups()
    local = destination if left else source
    if REMOTE.match(local) or re.match(r"^[^/]+:", local):
        raise ValueError("Use a local path and one worker endpoint")
    if path.startswith("/") or any(
        not re.fullmatch(r"[A-Za-z0-9_.][A-Za-z0-9_.+-]*", part)
        or part == ".."
        or blocked(part)
        for part in Path(path).parts
    ):
        raise ValueError(
            "Use a project-relative worker path without credentials or '..'"
        )
    return target, path or ".", Path(local).expanduser().absolute(), bool(right)


def blocked(name):
    return any(Path(name.lower()).match(pattern) for pattern in EXCLUDE)


def check(local, upload):
    if not shutil.which("rsync"):
        raise RuntimeError("Install rsync on the launching computer")
    if (
        any(blocked(part) for part in (*local.parts, *local.resolve().parts))
        or local.is_symlink()
    ):
        raise ValueError("Refusing a credential, private directory or symlink")
    if upload and local.resolve() in (Path.home(), Path("/")):
        raise ValueError("Select a project file or directory")
    if upload and not (local.is_file() or local.is_dir()):
        raise ValueError(f"Missing file or directory: {local}")


def server(vm, path, upload):
    # Never use a remote shell's current directory or follow a project symlink.
    command = [
        "set -eu",
        "umask 077",
        'test "$(hostname -s)" = ' + shlex.quote(vm["name"]),
        'infra="$HOME/tools/dgcloud"',
        'project=$(cat "$infra/launch-project")',
        'case "$project" in ""|.*|*[!a-zA-Z0-9_.-]*) echo "Expected a project worker" >&2; exit 1;; esac',
        'root="$HOME/projects/$project"',
        'cd "$root"',
        'test "$(pwd -P)" = "$root"',
    ]
    for parent in reversed([Path(path), *Path(path).parents]):
        command.append("test ! -L " + shlex.quote(str(parent)))
    if upload:
        # Keep partial files out of Git and out of the Spot recovery archive.
        command.extend(
            [
                'mkdir -p "$infra/transfers"',
                'exec rsync --temp-dir="$infra/transfers" --partial-dir="$infra/transfers"',
            ]
        )
    else:
        command.append("exec rsync")
    return "; ".join(command)


def copy(cloud, vm, local, path, upload, *, shell=False):
    short = ssh_config.role(vm["name"])
    route = ssh_config.alias(
        vm["name"],
        str(vm["id"]),
        short=short,
        project=cloud.project,
        account=cloud.account,
        zone=vm["zone"],
        forward_agent=shell and cloud.settings.ssh_forward_agent,
    )
    host = accounts.ssh_name(short)
    with tempfile.TemporaryDirectory() as tmp, progress.pause():
        config = Path(tmp) / "config"
        config.write_text(route)
        ssh = ["ssh", "-F", str(config), "-o", "BatchMode=yes"]
        remote = host + ":" + path
        ends = [str(local), remote] if upload else [remote, str(local)]
        print(
            f"{cloud.account} · {cloud.project} · {vm['name']}\n{ends[0]} → {ends[1]}",
            file=sys.stderr,
            flush=True,
        )
        # macOS openrsync parses --rsync-path itself and aborts on shell syntax.
        # Hand the fixed remote preamble directly to OpenSSH instead.
        wrapper = Path(tmp) / "transport"
        wrapper.write_text(
            '#!/bin/sh\nset -eu\ntest "$1" = '
            + shlex.quote(host)
            + ' && test "$2" = rsync || exit 2\nshift 2\nexec '
            + shlex.join([*ssh, "-a", host, server(vm, path, upload)])
            + ' "$@"\n'
        )
        wrapper.chmod(0o700)
        cmd = [
            "rsync",
            "-rt",
            "--progress",
            "-e",
            shlex.quote(str(wrapper)),
        ]
        if not upload:
            cmd += ["--partial-dir=.dgcloud-partial"]
        cmd += ["--exclude=" + item for item in (*EXCLUDE, ".dgcloud-partial")]
        if subprocess.run(
            [*cmd, "--", *ends], stdout=sys.stderr, check=False
        ).returncode:
            raise RuntimeError(
                f"Transfer failed. Retry with dgcloud scp using {vm['name']}:"
            )
        print("Transfer complete", file=sys.stderr)
        if shell and sys.stdin.isatty() and sys.stdout.isatty():
            return subprocess.call([*ssh, host])


def existing(cloud, source, destination, plan):
    target, path, local, upload = endpoint(source, destination)
    check(local, upload)
    short = target if target in lifecycle.WORKLOAD else ssh_config.role(target)
    vm = lifecycle.select(cloud, short, None if target == short else target)
    if not vm or vm["status"] != "RUNNING":
        raise ValueError(f"No running {target} in {cloud.project} for {cloud.account}")
    if plan:
        print(
            f"{cloud.account} · {cloud.project} · {vm['name']}\n{source} → {destination}"
        )
        return
    lifecycle.connection(cloud, vm)
    return copy(cloud, vm, local, path, upload)
