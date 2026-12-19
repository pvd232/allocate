"""Prepare and verify a source-bound project seed without retaining a checkout in the image."""

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tomllib
from pathlib import Path

MARKER = "project-seed.json"
INPUTS = ("pyproject.toml", "uv.lock", ".python-version")
SEED = Path("/opt/allocate-seed")


def git(repo, *args):
    return subprocess.check_output(["git", "-C", repo, *args])


def identity(repo, revision, name, manifests):
    """Key the environment by exact build inputs, not unrelated experiment commits."""
    manifest = manifests.get("pyproject.toml")
    if not manifest:
        return None
    tool = tomllib.loads(manifest.decode()).get("tool", {})
    config = tool.get("dgcloud", {})
    dep = tool.get("uv", {}).get("sources", {}).get("viper-provenance", {})
    adjacent = isinstance(dep, dict) and dep.get("path") == "../viper"
    targets = {k: config.get(k, []) for k in ("lean-targets", "viper-lean-targets")}
    if not adjacent and not any(targets.values()):
        return None
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,62}", name):
        raise ValueError("Invalid image project directory name")
    if not all(k in manifests for k in INPUTS):
        raise ValueError("Project images require committed Python manifests")
    for k, items in targets.items():
        if not isinstance(items, list) or any(
            not isinstance(t, str) or not re.fullmatch(r"[A-Za-z][A-Za-z0-9_.]*", t)
            for t in items
        ):
            raise ValueError(f"Invalid Lake targets in {k}")
    pin = config.get("viper-revision") if adjacent else None
    if adjacent and (
        not isinstance(pin, str) or not re.fullmatch(r"[0-9a-f]{40}", pin)
    ):
        raise ValueError("Project image requires a pinned VIPER revision")
    if targets["viper-lean-targets"] and not adjacent:
        raise ValueError("VIPER Lean targets require the pinned adjacent checkout")
    tree = (
        git(repo, "rev-parse", f"{revision}:lean").decode().strip()
        if targets["lean-targets"]
        else None
    )
    return {
        "schema": 1,
        "project": name,
        "manifests": {k: hashlib.sha256(manifests[k]).hexdigest() for k in INPUTS},
        "lean_tree": tree,
        "viper_revision": pin,
        **targets,
    }


def checked_identity(root, expected):
    """Reconstruct the build identity from the fresh pinned Git checkouts."""
    revision = git(root, "rev-parse", "HEAD").decode().strip()
    manifests = {k: git(root, "show", f"{revision}:{k}") for k in INPUTS}
    if identity(root, revision, root.name, manifests) != expected:
        raise ValueError("Project seed differs from checked-out build inputs")
    if (
        expected["viper_revision"]
        and git(root.parent / "viper", "rev-parse", "HEAD").decode().strip()
        != expected["viper_revision"]
    ):
        raise ValueError("Project seed VIPER checkout differs from its pin")


def builds(root, expected):
    """Resolve the two sets of explicitly selected Lean targets."""
    return [
        (repo / "lean", expected[key], name)
        for repo, key, name in (
            (root.parent / "viper", "viper-lean-targets", "viper-lake"),
            (root, "lean-targets", "project-lake"),
        )
        if expected[key]
    ]


def run(args, *, cwd=None, env=None):
    subprocess.run(args, cwd=cwd, env=env, check=True)


def lake(root, expected, *, verify=False):
    for directory, targets, _ in builds(root, expected):
        print(
            f"DGCLOUD_STAGE {'Checking cached' if verify else 'Building'} Lean targets · {directory.parent.name}",
            flush=True,
        )
        run(
            [
                Path.home() / ".elan/bin/lake",
                *(["--no-build"] if verify else []),
                "build",
                *targets,
            ],
            cwd=directory,
        )


def move_seed(source, destination, *, privileged=False):
    if destination.exists() or destination.is_symlink():
        raise ValueError(f"Seed destination already exists: {destination}")
    destination.parent.mkdir(parents=True, exist_ok=True)
    prefix = ["sudo", "-n"] if privileged else []
    run([*prefix, "mv", "-T", source, destination])
    if privileged:
        run([*prefix, "chown", "-R", f"{os.getuid()}:{os.getgid()}", destination])


def claim(root, *, strict=False, seed=SEED):
    """Use the image's build cache only if the entire committed identity matches."""
    marker = seed / MARKER
    if (
        not seed.is_dir()
        or subprocess.run(["sudo", "-n", "test", "-f", marker], check=False).returncode
    ):
        if strict:
            raise ValueError("Missing exact project image seed")
        return False
    expected = json.loads(subprocess.check_output(["sudo", "-n", "cat", marker]))
    try:
        checked_identity(root, expected)
    except (ValueError, subprocess.CalledProcessError):
        if strict:
            raise
        return False
    targets = builds(root, expected)
    if targets:
        move_seed(seed / "elan", Path.home() / ".elan", privileged=True)
        for directory, _, name in targets:
            move_seed(seed / name, directory / ".lake", privileged=True)
        lake(root, expected, verify=True)
    return True


def clone_inputs(work, expected):
    """Materialize the source bundles only on the temporary builder/verifier disk."""
    launch = json.loads((work / "build-source.json").read_bytes())
    root = Path.home() / "projects" / expected["project"]
    root.parent.mkdir(exist_ok=True)
    run(
        [
            "git",
            "clone",
            "--quiet",
            "--single-branch",
            "--branch",
            launch["branch"],
            "--",
            work / "source.bundle",
            root,
        ]
    )
    if git(root, "rev-parse", "HEAD").decode().strip() != launch["revision"]:
        raise ValueError(
            "Image builder project checkout differs from its selected commit"
        )
    if expected["viper_revision"]:
        run(
            [
                "git",
                "clone",
                "--quiet",
                "--single-branch",
                "--branch",
                "dgcloud-viper",
                "--",
                work / "viper.bundle",
                root.parent / "viper",
            ]
        )
    checked_identity(root, expected)
    return root


def python_check(work, root, mode, target):
    """Use the existing public recipe with the actual adjacent source checkout present."""
    links = []
    for name in (
        "claim_image.sh",
        "build_tools.sh",
        "check_python.sh",
        "tunnel_tools.py",
        "desktop-commander.package-lock.json",
    ):
        source = work / name
        if source.is_file():
            dest = root / name
            dest.symlink_to(source)
            links.append(dest)
    env = {**os.environ, "PATH": f"{work}:{os.environ['PATH']}"}
    try:
        run(
            [
                "bash",
                work / "base_check_image.sh",
                mode,
                *([target] if mode == "seed" else []),
            ],
            cwd=root,
            env=env,
        )
        # Also verify the editable root install offline; a cache hit is not enough
        # if the seed cannot reconstruct the actual locked project environment.
        if mode == "seed":
            env.update(
                UV_PYTHON_INSTALL_DIR=str(target / "python"),
                UV_CACHE_DIR=str(target / "cache"),
                UV_PROJECT_ENVIRONMENT=str(target / "check"),
            )
        run(
            ["uv", "sync", "--locked", *(["--offline"] if mode == "verify" else [])],
            cwd=root,
            env=env,
        )
        if mode == "verify":
            run(
                ["uv", "pip", "check", "--python", root / ".venv/bin/python"],
                cwd=root,
                env=env,
            )
    finally:
        for dest in links:
            dest.unlink()


def image_check(mode, target=SEED):
    work = Path(__file__).resolve().parent
    expected = json.loads((work / MARKER).read_bytes())
    if mode == "seed":
        packages = [p for p in ("git", "zstd") if not shutil.which(p)]
        if not shutil.which("cc") or not shutil.which("make"):
            packages.append("build-essential")
        if packages:
            run(
                [
                    "sudo",
                    "-n",
                    "apt-get",
                    "-qq",
                    "install",
                    "-y",
                    "--no-install-recommends",
                    *packages,
                ]
            )
    root = clone_inputs(work, expected)
    python_check(work, root, mode, target)
    if mode == "seed":
        targets = builds(root, expected)
        if targets:
            pins = {
                (directory / "lean-toolchain").read_text().strip()
                for directory, _, _ in targets
            }
            if len(pins) != 1 or not re.fullmatch(
                r"leanprover/lean4:v\d+\.\d+\.\d+", next(iter(pins))
            ):
                raise ValueError("Expected matching pinned Lean toolchains")
            run(["bash", work / "install_lean.sh", next(iter(pins))])
            lake(root, expected)
            move_seed(Path.home() / ".elan", target / "elan")
            for directory, _, name in targets:
                move_seed(directory / ".lake", target / name)
        (target / MARKER).write_bytes((work / MARKER).read_bytes())
    elif not claim(root, strict=True, seed=target):
        raise ValueError("Missing project seed on the verifier")
    print(
        "Verified project seed" if mode == "verify" else "Project build seed ready",
        flush=True,
    )


if __name__ == "__main__":
    if sys.argv[1:2] == ["seed"]:
        image_check("seed", Path(sys.argv[2]))
    elif sys.argv[1:] in ([], ["verify"]):
        image_check("verify")
    else:
        raise SystemExit("Expected seed PATH or verify")
