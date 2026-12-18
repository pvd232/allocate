"""Give one worker write access to its launch repository through a deploy key."""

import json
import os
import re
import shlex
import subprocess

from . import leases, progress
from .git_access import _github_slug


def _api(path, method="GET", data=None):
    """Use the launch computer's GitHub login. Only a public key crosses SSH."""
    command = ["gh", "api", "--hostname", "github.com", "--method", method, path]
    if data:
        command.extend(["--input", "-"])
    if method == "GET":
        command.extend(["--paginate", "--slurp"])
    result = subprocess.run(
        command,
        input=json.dumps(data) if data else "",
        capture_output=True,
        env=dict(os.environ, GH_PROMPT_DISABLED="1"),
        text=True,
        timeout=35,
        check=False,
    )
    if result.returncode:
        raise RuntimeError(
            f"GitHub deploy key {method} failed for {path}. Check gh auth status and repository administration access."
        )
    return json.loads(result.stdout) if result.stdout.strip() else None


def _public_key(host):
    vm, ssh, flags = host
    command = (
        'set -eu; test "$(hostname -s)" = ' + shlex.quote(vm["name"]) + "; "
        'umask 077; mkdir -p "$HOME/.ssh"; key="$HOME/.ssh/dgcloud-save"; '
        'test ! -L "$key"; test ! -L "$key.pub"; '
        'if ! test -f "$key"; then ssh-keygen -q -t ed25519 -N "" -C dgcloud -f "$key"; fi; '
        'ssh-keygen -y -P "" -f "$key"'
    )
    output = subprocess.check_output(
        [*ssh, "--verbosity=error", "--command=" + command, *flags],
        text=True,
        timeout=40,
        stdin=subprocess.DEVNULL,
    ).strip()
    if not re.fullmatch(r"ssh-ed25519 [A-Za-z0-9+/]{68}(?: dgcloud)?", output):
        raise RuntimeError("Invalid worker public key")
    return output.removesuffix(" dgcloud")


def _find(slug, title, public):
    for page in _api(f"repos/{slug}/keys?per_page=100"):
        for key in page:
            if key["title"] == title and key["key"].split()[:2] == public.split():
                return key
    return None


def provision(host, lease, origin):
    """Record ownership before creation so a launch rollback can reconcile it."""
    slug = _github_slug(origin)
    if not slug:
        return
    vm = host[0]
    if vm["name"] != lease["name"] or vm["id"] != lease["id"]:
        raise ValueError("GitHub deployment target differs from the lease")
    progress.stage("Connecting the worker to GitHub")
    public = _public_key(host)
    title = f"dgcloud {lease['project']} {lease['name']} {lease['id']}"
    record = {"repository": slug, "title": title, "public": public}
    previous = lease.get("github_deploy_key")
    if previous and any(previous.get(k) != v for k, v in record.items()):
        raise RuntimeError("The worker already has a different deploy key")
    found = _find(slug, title, public)
    lease["github_deploy_key"] = record
    leases.save(lease)
    key = found or _api(
        f"repos/{slug}/keys",
        "POST",
        {"title": title, "key": public, "read_only": False},
    )
    if (
        key["key"].split()[:2] != public.split()
        or key["title"] != title
        or key["read_only"]
        or not key.get("enabled", True)
    ):
        raise RuntimeError("GitHub did not confirm a writable deploy key")
    record["id"] = int(key["id"])
    leases.save(lease)


def revoke(lease):
    """Delete only a matching key from this exact worker, including after rollback."""
    record = lease.get("github_deploy_key")
    if not record:
        return
    slug = record["repository"]
    title = f"dgcloud {lease['project']} {lease['name']} {lease['id']}"
    if (
        record["title"] != title
        or _github_slug("git@github.com:" + slug + ".git") != slug
    ):
        raise ValueError("Deploy key identity differs from the lease")
    found = _find(slug, title, record["public"])
    if found:
        ident = int(found["id"])
        if record.get("id", ident) != ident:
            raise ValueError("The deploy key ID changed")
        _api(f"repos/{slug}/keys/{ident}", "DELETE")
    del lease["github_deploy_key"]
    leases.save(lease)


def reap(cloud, current):
    """Reconcile expired workers only after both VM and boot disk disappear."""
    import fcntl
    import sys

    folder = leases.path_for(current["name"], current["owner"]).parent
    for path in folder.glob("*.json"):
        if path.stem == current["name"]:
            continue
        try:
            record = json.loads(path.read_text())
            if not record.get("github_deploy_key"):
                continue
            with path.with_suffix(".lock").open("a") as lock:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                record = json.loads(path.read_text())
                leases.check_lease(
                    record, path.stem, project=cloud.project, owner=current["owner"]
                )
                if not record.get("github_deploy_key"):
                    continue
                zone = record["zone"]
                if (
                    not re.fullmatch("[a-z0-9-]+", zone)
                    or leases.path_for(record["name"], record["owner"]) != path
                ):
                    raise ValueError("Invalid worker lease")
                if leases.resources(cloud, "/zones/" + zone, path.stem) == (None, None):
                    revoke(record)
        except BlockingIOError:
            continue
        except (
            OSError,
            ValueError,
            RuntimeError,
            KeyError,
            subprocess.SubprocessError,
        ) as exc:
            print(
                f"Warning: GitHub key cleanup deferred for {path.stem}. {exc}",
                file=sys.stderr,
            )
