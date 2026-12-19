"""Install project-selected Lean targets and immutable workspace inputs."""

import hashlib
import os
import re
import shlex
import subprocess
import sys
import tempfile
import tomllib
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path


def install_lean(root, config):
    if __package__:
        from . import seed
    else:
        import seed
    if seed.claim(root, strict=os.environ.get("DGCLOUD_REQUIRE_OFFLINE") == "1"):
        print("VIPER · verified cached project build", flush=True)
        return
    builds = []
    pins = set()
    for repo, key in (
        (root.parent / "viper", "viper-lean-targets"),
        (root, "lean-targets"),
    ):
        targets = config.get(key, [])
        if not targets:
            continue
        if not isinstance(targets, list) or any(
            not re.fullmatch(r"[A-Za-z][A-Za-z0-9_.]*", target) for target in targets
        ):
            raise ValueError(f"Invalid Lake targets in {key}")
        directory = repo / "lean"
        pins.add((directory / "lean-toolchain").read_text().strip())
        builds.append((directory, targets))
    if not builds:
        return
    pin = next(iter(pins))
    if len(pins) != 1 or not re.fullmatch(r"leanprover/lean4:v\d+\.\d+\.\d+", pin):
        raise ValueError("Expected matching Lean release pins")
    script = Path(__file__).parent / "scripts/install_lean.sh"
    print("DGCLOUD_STAGE Installing Lean", flush=True)
    subprocess.run(["bash", script, pin], check=True)
    os.environ["PATH"] = f"{Path.home()}/.elan/bin:" + os.environ["PATH"]
    for directory, targets in builds:
        print(
            f"DGCLOUD_STAGE Building Lean targets · {directory.parent.name}", flush=True
        )
        subprocess.run(["lake", "build", *targets], cwd=directory, check=True)


def inputs(bucket, prefix, owner, workspace):
    from google.api_core.exceptions import NotFound
    from google.cloud import storage

    config = tomllib.loads(Path("pyproject.toml").read_text())["tool"]["dgcloud"]
    directory = Path.cwd() / "inputs"
    if directory.is_symlink():
        raise ValueError("Expected a regular inputs directory")
    directory.mkdir(exist_ok=True)
    remote = storage.Client().bucket(bucket)
    base = f"{prefix}/{owner}/{workspace}"

    def plan(item):
        name, digest = item
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", name) or not re.fullmatch(
            r"[0-9a-f]{64}", digest
        ):
            raise ValueError(f"Invalid project input {name}")
        path = directory / name
        if path.is_symlink():
            raise ValueError(f"Expected a regular file at {path}")
        if path.exists():
            with path.open("rb") as stream:
                if hashlib.file_digest(stream, "sha256").hexdigest() != digest:
                    raise ValueError(f"Existing input differs from pin at {path}")
            return path, digest, None
        blob = remote.blob(f"{base}/inputs/{digest}")
        try:
            blob.reload()
        except NotFound:
            blob = remote.blob(f"{base}/blobs/{digest}")
            blob.reload()
        return path, digest, blob

    def download(item):
        path, digest, blob = item
        if blob is None:
            return
        print(f"Fetching {path.name}")
        with tempfile.NamedTemporaryFile(dir=directory) as stream:
            blob.download_to_file(stream, if_generation_match=blob.generation)
            stream.seek(0)
            if hashlib.file_digest(stream.file, "sha256").hexdigest() != digest:
                raise ValueError(f"SHA-256 mismatch for {path.name}")
            os.link(stream.name, path)

    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from environment import require_disk_space

    with ThreadPoolExecutor(max_workers=4) as pool:
        items = list(pool.map(plan, config["inputs"].items()))
    require_disk_space(
        directory, sum(blob.size for _, _, blob in items if blob is not None)
    )
    print(f"DGCLOUD_STAGE Fetching project inputs · 0/{len(items)}", flush=True)
    with ThreadPoolExecutor(max_workers=4) as pool:
        for n, _ in enumerate(pool.map(download, items), 1):
            print(
                f"DGCLOUD_STAGE Fetching project inputs · {n}/{len(items)}", flush=True
            )


def shell_settings(root, config):
    lines = []
    if config.get("lean-targets") or config.get("viper-lean-targets"):
        lines.append(
            'case ":$PATH:" in *":$HOME/.elan/bin:"*) ;; *) export PATH="$HOME/.elan/bin:$PATH" ;; esac'
        )
    if root.name == "bami" and "diagnostics.bin" in config.get("inputs", {}):
        lines.append("export BAMI_PORTABLE_INPUTS=" + shlex.quote(str(root / "inputs")))
        lines.append('export ORIGINAL="$BAMI_PORTABLE_INPUTS/diagnostics.bin"')
    if lines:
        for name in (".profile", ".bashrc"):
            path = Path.home() / name
            current = path.read_text() if path.exists() else ""
            with path.open("a") as stream:
                for line in lines:
                    if line not in current.splitlines():
                        stream.write("\n" + line + "\n")


def provision(revision, bucket):
    root = Path.cwd()
    here = Path(__file__).resolve().parent
    sys.path.insert(0, str(here))
    import environment

    config = (
        environment._manifest(root, revision, "pyproject.toml")
        .get("tool", {})
        .get("dgcloud", {})
    )
    install_lean(root, config)
    if os.environ.get("DGCLOUD_SCP") == "1":
        print("VIPER · skipping automatic data downloads for --scp", flush=True)
        shell_settings(root, config)
        return
    hydrate = config.get("hydrate", False)
    restore = (here.parent / "recovery.tar.gz").is_file()
    if hydrate or restore or config.get("inputs"):
        command = environment.artifact_command(root, revision, bucket)
        if (hydrate or config.get("inputs")) and not command:
            raise ValueError("Provisioning requires a VIPER cloud workspace")
        if hydrate or restore:
            environment.fetch_artifacts(root, command)
        if config.get("inputs"):
            subprocess.run(
                [command[0], "-IBu", __file__, "--inputs", *command[-4:]], check=True
            )
    shell_settings(root, config)


if __name__ == "__main__":
    if sys.argv[1] == "--inputs":
        inputs(*sys.argv[2:])
    else:
        provision(*sys.argv[1:])
