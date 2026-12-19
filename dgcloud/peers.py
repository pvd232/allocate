"""Pair two live workers over verified administrator SSH. Exchange public keys only."""

import ipaddress
import json
import os
import re
import shlex
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

BASE = Path.home() / ".ssh/dgcloud-peers"


def root():
    name = (Path.home() / "tools/dgcloud/launch-project").read_text().strip()
    path = Path.home() / "projects" / name
    if (
        not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", name)
        or path.resolve() != path
        or not path.is_dir()
    ):
        raise ValueError("Expected a project checkout")
    return path


def address(vm):
    ip = ipaddress.IPv4Address(vm["networkInterfaces"][0]["networkIP"])
    if not ip.is_private or not str(vm["id"]).isdecimal():
        raise ValueError("Invalid private worker")
    return str(ip)


def identity(vm):
    return BASE / str(vm["id"])


def transport(local, peer):
    host = "compute." + str(peer["id"])
    known = identity(local) / host
    if not known.is_file():
        return None
    return [
        "ssh",
        "-F",
        "/dev/null",
        "-a",
        "-i",
        str(identity(local) / "key"),
        "-o",
        "IdentitiesOnly=yes",
        "-o",
        "BatchMode=yes",
        "-o",
        "ConnectTimeout=10",
        "-o",
        "StrictHostKeyChecking=yes",
        "-o",
        "HostKeyAlias=" + host,
        "-o",
        "UserKnownHostsFile=" + str(known),
    ], address(peer)


def public(path):
    kind, key, *_ = path.read_text().split()
    if kind != "ssh-ed25519" or not re.fullmatch("[A-Za-z0-9+/=]+", key):
        raise ValueError("Invalid peer key")
    return kind + " " + key


def configure(vm, peer=None):
    import fcntl
    import socket
    import urllib.request

    req = urllib.request.Request(
        "http://metadata.google.internal/computeMetadata/v1/instance/id",
        headers={"Metadata-Flavor": "Google"},
    )
    with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(
        req, timeout=4
    ) as response:
        if (
            response.read().decode().strip() != str(vm["id"])
            or socket.gethostname().split(".")[0] != vm["name"]
        ):
            raise ValueError("Worker changed during pairing")
    checkout = root()
    if not Path("/usr/bin/rrsync").is_file():
        raise ValueError("Missing rrsync")
    origin = subprocess.check_output(
        ["git", "-C", str(checkout), "config", "--get", "remote.origin.url"], text=True
    ).strip()
    if not origin or not re.fullmatch(
        r"/home/[a-zA-Z0-9_.-]+/projects/[a-zA-Z0-9_.-]+", str(checkout)
    ):
        raise ValueError("Invalid checkout")
    folder = identity(vm)
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    key = folder / "key"
    with (folder / "lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if not key.exists():
            subprocess.run(
                ["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(key)],
                check=True,
            )
        import hashlib

        repo = hashlib.sha256((str(checkout) + "\0" + origin).encode()).hexdigest()
        if peer is None:
            return {
                "repo": repo,
                "public": public(folder / "key.pub"),
                "host": public(Path("/etc/ssh/ssh_host_ed25519_key.pub")),
            }
        if peer["repo"] != repo:
            raise ValueError("Peer checkout differs")
        host = "compute." + peer["id"]
        auth = BASE.parent / "authorized_keys"
        if auth.is_symlink():
            raise ValueError("Unexpected SSH configuration")
        tag = " dgcloud-peer-" + peer["id"]
        line = f'from="{peer["ip"]}",restrict,command="/usr/bin/rrsync -munge -no-del -no-lock {checkout}" {peer["public"]}{tag}'
        with os.fdopen(
            os.open(auth, os.O_RDWR | os.O_CREAT | os.O_APPEND | os.O_NOFOLLOW, 0o600),
            "a+",
        ) as out:
            fcntl.flock(out, fcntl.LOCK_EX)
            out.seek(0)
            lines = out.read().splitlines()
            if line not in lines:
                out.write("\n" + line + "\n")
        (folder / host).write_text(host + " " + peer["host"] + "\n")


def pair(cloud, name):
    from . import lifecycle, ssh_config, transfer

    rows = [v for v in lifecycle.inventory(cloud) if v["status"] == "RUNNING"]
    targets = [v for v in rows if v["name"] == name]
    others = [v for v in rows if ssh_config.role(v["name"]) != ssh_config.role(name)]
    if len(targets) != 1 or len(others) != 1:
        return
    machines = [targets[0], others[0]]

    def invoke(vm, peer=None):
        args = json.dumps([{"name": vm["name"], "id": str(vm["id"])}, peer])
        if vm["name"] == lifecycle.local_name():
            return configure(*json.loads(args))
        host, route = transfer.route_for(cloud, vm)
        with tempfile.TemporaryDirectory() as tmp:
            config = Path(tmp) / "config"
            config.write_text(route)
            result = subprocess.run(
                [
                    "ssh",
                    "-a",
                    "-F",
                    str(config),
                    "-o",
                    "BatchMode=yes",
                    "-o",
                    "ConnectTimeout=8",
                    host,
                    "/usr/bin/python3 -I - " + shlex.quote(args),
                ],
                input=Path(__file__).read_text(),
                text=True,
                capture_output=True,
                check=True,
                timeout=25,
            )
            return json.loads(result.stdout)

    with ThreadPoolExecutor(max_workers=2) as pool:
        keys = list(pool.map(invoke, machines))
        if keys[0]["repo"] != keys[1]["repo"]:
            return
        for vm, key in zip(machines, keys):
            key.update(ip=address(vm), id=str(vm["id"]))
            for field in ("public", "host"):
                if not re.fullmatch(r"ssh-ed25519 [A-Za-z0-9+/=]+", key[field]):
                    raise ValueError("Invalid public key")
        list(pool.map(invoke, machines, keys[::-1]))
    print("Paired CPU and GPU for direct transfers", file=sys.stderr)


def try_pair(cloud, name):
    from . import lifecycle

    try:
        pair(cloud, name)
    except lifecycle.ERRORS as error:
        print(
            f"Worker pairing failed. Retry with dgcloud ssh {name.split('-')[1]}. {error}",
            file=sys.stderr,
        )


if __name__ == "__main__":
    print(json.dumps(configure(*json.loads(sys.argv[1]))))
