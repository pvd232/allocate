"""Summarize the pinned checkout and the environment installed on the worker."""

import json
import re
import shlex
import subprocess
import sys
import tomllib
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path


def _manifest(repo, revision, name):
    result = subprocess.run(
        ["git", "--no-replace-objects", "show", f"{revision}:{name}"],
        cwd=repo,
        capture_output=True,
        check=False,
    )
    if result.returncode:
        return {}
    try:
        return tomllib.loads(result.stdout.decode())
    except ValueError:
        return {}


def valid_bucket_name(name):
    """Accept the single-component GCS bucket names used in VIPER destinations."""
    return isinstance(name, str) and bool(
        re.fullmatch(r"[a-z0-9][a-z0-9_-]{1,61}[a-z0-9]", name)
    )


def viper_settings(data):
    """Validate VIPER's optional cloud destination for setup, receipts and recovery."""
    storage = data.get("storage", {})
    remote = data.get("viper_cloud", {})
    if not isinstance(storage, dict) or not isinstance(remote, dict):
        raise TypeError("Expected storage and viper_cloud tables")
    destination = storage.get("destination", "local")
    if not isinstance(destination, str) or (
        destination != "local"
        and not re.fullmatch(r"viper://[a-z][a-z0-9_-]*/[a-z][a-z0-9_-]*", destination)
    ):
        raise ValueError("Invalid storage.destination")
    if "viper_cloud" not in data and destination == "local":
        return None, "", destination
    name = remote.get("bucket")
    if remote.get("provider") != "gcs" or not valid_bucket_name(name):
        raise ValueError("Expected a GCS provider and bucket in viper_cloud")
    prefix = remote.get("prefix", "viper")
    if (
        not isinstance(prefix, str)
        or any(part in ("", ".", "..") for part in prefix.split("/"))
        or "\\" in prefix
        or not prefix.isprintable()
    ):
        raise ValueError("Invalid viper_cloud.prefix")
    return name, prefix, destination


def viper_bucket(repo, revision):
    """Use the same committed destination for the launch receipt and recovery."""
    try:
        return viper_settings(_manifest(repo, revision, "viper.toml"))[0]
    except (TypeError, ValueError):
        return None


def libraries(project, installed):
    """Match direct requirements to installed distributions without printing URLs."""

    def normalized(name):
        return re.sub(r"[-_.]+", "-", name).lower()

    dependencies = project.get("dependencies") if isinstance(project, dict) else None
    if not isinstance(dependencies, list):
        return []
    versions = {normalized(name): version for name, version in installed if name}
    result = {}
    for req in dependencies:
        if not isinstance(req, str):
            continue
        match = re.match(r"\s*([A-Za-z0-9][A-Za-z0-9_.-]*)", req)
        if match and (version := versions.get(normalized(match[1]))):
            result[normalized(match[1])] = f"{match[1]} {version}"
    return list(result.values())


# Use the project's interpreter to read installed metadata without importing
# project code. The worker's system Python handles TOML even for older projects.
_METADATA = """
import importlib.metadata as metadata
import json
import platform
packages = [d.metadata for d in metadata.distributions()]
print(json.dumps([platform.python_version(), [(p["Name"], p["Version"]) for p in packages]]))
"""


def report(repo, revision, *, python):
    """Print the launch destination and optional versions from the project interpreter."""
    marker = Path(__file__).resolve().parents[1] / "launch-bucket"
    bucket = (
        marker.read_text().strip() if marker.is_file() else viper_bucket(repo, revision)
    )
    if bucket:
        print(f"VIPER bucket · gs://{bucket}")
    if not python:
        return
    interpreter = repo / ".venv/bin/python"
    if not interpreter.is_file():
        print("Environment ready")
        return
    data = subprocess.check_output([interpreter, "-IB", "-c", _METADATA], cwd=repo)
    # A site startup hook can write its own line before the metadata.
    try:
        version, installed = json.loads(data.splitlines()[-1])
    except (IndexError, ValueError):
        print("Environment ready · Package details unavailable")
        return
    unit = "package" if len(installed) == 1 else "packages"
    print(f"Environment ready · {len(installed)} {unit} · Python {version}")
    # Sync consumes restored edits too. Only the VIPER destination stays pinned.
    manifest = repo / "pyproject.toml"
    if manifest.is_symlink() or not manifest.is_file():
        return
    try:
        with manifest.open("rb") as stream:
            project = tomllib.load(stream).get("project")
    except (OSError, ValueError):
        return
    if names := libraries(project, installed):
        print("Libraries · " + " · ".join(names))


def rewrite_bucket(data, original, target):
    """Change only a matching GCS bucket and validate the resulting TOML."""
    if not valid_bucket_name(original) or not valid_bucket_name(target):
        raise ValueError("Invalid recovery bucket")
    text = data.decode()
    if original == target or original not in text:
        return data
    settings = tomllib.loads(text)
    if viper_settings(settings)[0] != original:
        return data
    updated = re.sub(
        r"""(?m)^([ \t]*bucket[ \t]*=[ \t]*["'])"""
        + re.escape(original)
        + r"""(?=["'])""",
        lambda m: m[1] + target,
        text,
    )
    settings["viper_cloud"]["bucket"] = target
    if tomllib.loads(updated) != settings:
        raise ValueError("Cannot safely override the VIPER bucket")
    return updated.encode()


def bind_bucket(repo, target):
    """Keep the selected bucket on the VM and the repository value in Git."""
    path = repo / "viper.toml"
    if path.is_symlink():
        raise ValueError("Expected a regular viper.toml")
    if not path.is_file():
        return
    data = path.read_bytes()
    original = viper_settings(tomllib.loads(data.decode()))[0]
    if not original or original == target:
        return
    updated = rewrite_bucket(data, original, target)
    for mode, before, after in (
        ("clean", target, original),
        ("smudge", original, target),
    ):
        cmd = shlex.join(
            ["python3", "-IB", str(Path(__file__).resolve()), "--filter", before, after]
        )
        subprocess.run(
            ["git", "config", "--local", "filter.dgcloud." + mode, cmd],
            cwd=repo,
            check=True,
        )
    subprocess.run(
        ["git", "config", "--local", "filter.dgcloud.required", "true"],
        cwd=repo,
        check=True,
    )
    with (repo / ".git/info/attributes").open("a") as stream:
        stream.write("\n/viper.toml filter=dgcloud\n")
    path.write_bytes(updated)


def artifact_command(repo, revision, bucket):
    """Resolve the fetch before changing a local checkout."""
    configured, prefix, destination = viper_settings(
        _manifest(repo, revision, "viper.toml")
    )
    if not configured or destination == "local":
        return
    if not valid_bucket_name(bucket):
        raise ValueError("Missing VIPER recovery bucket")
    python = repo / ".venv/bin/python"
    if not python.is_file():
        raise RuntimeError("VIPER recovery requires the project's .venv/bin/python")
    owner, workspace = destination.removeprefix("viper://").split("/")
    return [
        python,
        "-IBu",
        str(Path(__file__).resolve()),
        "--import-copies",
        bucket,
        prefix,
        owner,
        workspace,
    ]


def fetch_artifacts(repo, command):
    """Run VIPER after Git replay and keep local JSON output clean."""
    if not command:
        return
    result = subprocess.run(command, cwd=repo, stdout=sys.stderr, check=False)
    if result.returncode:
        raise RuntimeError("Git restored, but VIPER artifact recovery failed")


def import_copies(bucket, prefix, owner, workspace):
    """Import verified snapshot copies through the project's installed VIPER."""
    from viper.cloud import (
        GcsRepository,
        PublicationTarget,
        SnapshotCopy,
        ViperCloud,
        ViperCloudDestination,
    )
    from viper.serialization import document_digest
    from viper.storage import import_publication_copies

    root = Path.cwd()
    destination = ViperCloudDestination(owner=owner, workspace=workspace)
    target = PublicationTarget(
        repository=GcsRepository(bucket=bucket, prefix=prefix), destination=destination
    )
    cloud = ViperCloud.for_target(root, target)
    pointers = {
        path.stem: path
        for path in (root / ".viper/pointers/versions").glob("*.sha256")
        if re.fullmatch("[0-9a-f]{64}", path.stem) and path.resolve() == path
    }
    config = (
        _manifest(root, "HEAD", "pyproject.toml").get("tool", {}).get("dgcloud", {})
    )
    hydrate = config.get("hydrate") is True
    required = set()
    manifest = root / ".viper/pointers/required.sha256"
    if hydrate and manifest.is_file():
        required = set(manifest.read_text().splitlines())
        if not required or required - pointers.keys():
            raise ValueError("Missing or invalid required VIPER version pins")
    print("DGCLOUD_STAGE Listing VIPER snapshots", flush=True)
    keys = [
        key
        for key in cloud.provider.iter_discovery(destination, "snapshots")
        if re.fullmatch(r"snapshots/[0-9a-f]{64}/copies/[0-9a-f]{64}\.json", key)
    ]

    def restore_one(key):
        # VIPER owns snapshot locks, digest checks and registry transactions.

        raw = cloud.provider.read_discovery(destination, key)
        if raw is None:
            raise RuntimeError("VIPER snapshot record disappeared during recovery")
        copy = SnapshotCopy.model_validate_json(raw)
        digest = document_digest(copy)
        if key != f"snapshots/{document_digest(copy.source)}/copies/{digest}.json":
            raise ValueError("VIPER snapshot record failed digest verification")
        pointer = pointers.get(digest)
        if pointer and not cloud.matches_copy_version(
            copy, pointer.read_text().strip()
        ):
            raise ValueError(f"VIPER snapshot differs from restored pointer {digest}")
        if hydrate:
            import_publication_copies(
                [copy], root=root, targets=(target,), hydrate=True
            )
        else:
            import_publication_copies([copy], root=root, targets=(target,))
        return digest, sum(member.bytes for member in copy.source_files)

    count = verified = 0

    def completed(result):
        nonlocal count, verified
        digest, size = result
        pointers.pop(digest, None)
        count += 1
        verified += size
        unit, divisor = ("GB", 1e9) if verified >= 1e9 else ("MB", 1e6)
        print(
            f"DGCLOUD_STAGE Restoring VIPER · {count}/{len(keys)} snapshots · {verified / divisor:.2f} {unit} verified",
            flush=True,
        )

    print(f"DGCLOUD_STAGE Restoring VIPER · 0/{len(keys)} snapshots", flush=True)
    if keys:
        # Initialize a new registry once before opening parallel writers.
        completed(restore_one(keys[0]))
        with ThreadPoolExecutor(max_workers=4) as pool:
            pending = [pool.submit(restore_one, key) for key in keys[1:]]
            try:
                for task in as_completed(pending):
                    completed(task.result())
            finally:
                for task in pending:
                    task.cancel()
    if hydrate and (not count or required.intersection(pointers)):
        missing = sorted(required.intersection(pointers))
        raise RuntimeError(
            f"Incomplete VIPER workspace, fetched {count}, missing {missing}"
        )
    print(f"VIPER · {count} snapshots restored")
    if pointers and not required:
        print(f"Warning: {len(pointers)} VIPER pointers unavailable in this workspace")


if __name__ == "__main__":
    if sys.argv[1:2] == ["--import-copies"]:
        import_copies(*sys.argv[2:])
        sys.exit(0)
    if sys.argv[1:2] == ["--fetch"]:
        fetch_artifacts(Path.cwd(), artifact_command(Path.cwd(), *sys.argv[2:]))
        sys.exit(0)
    if sys.argv[1:2] == ["--filter"]:
        sys.stdout.buffer.write(rewrite_bucket(sys.stdin.buffer.read(), *sys.argv[2:]))
        sys.exit(0)
    if sys.argv[1:2] == ["--bind"]:
        bind_bucket(Path.cwd(), sys.argv[2])
        sys.exit(0)
    marker = Path(__file__).resolve().parents[1] / "launch-revision"
    revision = marker.read_text().strip() if marker.is_file() else "HEAD"
    report(Path.cwd(), revision, python="--python" in sys.argv)
