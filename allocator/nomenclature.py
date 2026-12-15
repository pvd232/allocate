"""Canonical names for Allocate's public command-line interface.

The GCP API and persisted lease/JSON keys deliberately retain their existing
spelling. These terms govern user-visible identifiers, metavariables, and help.
"""

VM_NAME = "VM_NAME"
VM_NAME_LABEL = "VM name"
GCP_INSTANCE_ID = "GCP_INSTANCE_ID"
GCP_INSTANCE_ID_LABEL = "GCP instance ID"
SAVE_ID = "SAVE_ID"
PROJECT_ID = "PROJECT_ID"
IMAGE_NAME = "IMAGE_NAME"
TARGET = "TARGET"

# Every value-taking option has one metavar, regardless of its subcommand.
# Boolean switches are intentionally absent; they do not accept a value.
OPTION_METAVARS = {
    "--branch": "BRANCH",
    "--duration": "DURATION",
    "--flex-wait": "WAIT_DURATION",
    "--gcp-project": PROJECT_ID,
    "--gpu": "GPU_MODEL",
    "--image": "IMAGE",
    "--instance-id": GCP_INSTANCE_ID,  # internal remote-save transport
    "--machine": "MACHINE",
    "--nat": "NAT_MODE",
    "--project": "PROJECT",
    "--region": "REGION",
    "--restore": SAVE_ID,
}

# The same positional identifier must appear under every supported command.
POSITIONAL_METAVARS = {
    "image_arg": "IMAGE",
    "project_arg": "PROJECT",
    "region": "REGION",
    "resource": "RESOURCE",
    "section": "SECTION",
    "selector": SAVE_ID,
    "target": TARGET,
    "targets": TARGET,
}

TARGET_HELP = f"cpu, gpu, or {VM_NAME} (the full VM name from allocate status)"
VM_NAME_HELP = "Full VM name shown by allocate status"


def argument_metavar(prog, names):
    """Resolve one help metavariable, accounting for contextual positionals."""
    if len(names) != 1:
        return None
    name = names[0]
    if name.startswith("--"):
        return OPTION_METAVARS.get(name)
    if name == "name":
        if prog.endswith("image delete"):
            return IMAGE_NAME
        if prog.endswith(" ssh"):
            return VM_NAME
    if name == "project" and prog.endswith("image inspect"):
        return "PROJECT_OR_IMAGE_NAME"
    if name == "project" and prog.endswith(("image build", "image update")):
        return "PROJECT"
    return POSITIONAL_METAVARS.get(name)


# Concrete, non-secret sample values used only to parse documented examples.
PLACEHOLDERS = {
    VM_NAME: "allocate-gpu-1700000000-12",
    GCP_INSTANCE_ID: "1234567890",
    SAVE_ID: "70c85efa29ad",
    PROJECT_ID: "example-project",
    IMAGE_NAME: "allocate-example-cpu-0123456789abcdef",
    "PROJECT": ".",
    "PROJECT_OR_IMAGE_NAME": ".",
    "BRANCH": "main",
    "REGION": "us-west4",
    "TARGET": "cpu",
}
