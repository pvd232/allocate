# Allocate

Start a private CPU or GPU worker on Google Cloud from a Git checkout. Allocate sends the selected commit over SSH, sets up the Python environment and prints a connection command. A time limit bounds each lease.

This is an alpha preview for macOS and Linux. Start with a private development project and a trusted storage bucket. The [release contract](docs/contract.md) describes the remaining acceptance tests.

## Quick start

**[Start here · Your first worker](docs/first-worker.md)** walks through installation, sign-in, a launch preview and cleanup. Expand a troubleshooting section only when you need it.

Already have Allocate and a prepared Google Cloud project? Run this inside your Git checkout.

```sh
allocate doctor
allocate cpu --standard --duration 30m --plan
```

Check the project, branch and commit. The preview reads the selected revision and skips the Git bundle. When you see **Ranked zones**, remove `--plan` to build the bundle and start billable compute.

CPU and GPU previews and `allocate spot` show the [regional location](https://cloud.google.com/compute/docs/regions-zones) next to each placement. Miles measure straight-line distance between approximate city centers. Zones in one region share a location.

The heading names the reference city. On a laptop this is the representative city for the system time zone, which can be far from your actual location. Use `TZ=America/Chicago allocate cpu --plan` to choose a different time zone for a preview. On an Allocate worker the reference is its own region. If either endpoint is unknown, the CLI omits the mileage. JSON includes `distance_origin` and the available `city` and `distance_miles` fields on ranked rows.

```sh
allocate cpu --standard --duration 30m
ssh cpu
```

Run `exit` to disconnect, then `allocate release cpu` on the launching computer to retire the worker. To preserve changes, [configure recovery before launch](#pick-up-where-you-left-off).

For a GPU, choose a time limit or supply one in your project configuration. The current GPU shape uses one L4.

```sh
allocate gpu --spot --duration 4h
ssh gpu
```

The SSH shortcut lives on the computer that ran Allocate. To connect from another computer, run `allocate ssh cpu` or `allocate ssh gpu` there. For multiple matching workers, supply the full `VM_NAME` shown by `allocate status`. The launch receipt labels this identifier **VM name**.

### Git access over SSH

Agent forwarding defaults to off. To use your local SSH agent on trusted CPU and GPU workers, add the following to `~/.config/allocate/config.toml`. Only the launching user's configuration can enable forwarding.

```toml
[ssh]
forward_agent = true
```

New launches pick up the setting automatically. For a running worker, refresh its alias with `allocate ssh cpu` or `allocate ssh gpu` and reconnect. While the session is open, the worker can request signatures from your agent. Private keys stay on your computer. Use `ssh -a cpu` or `ssh -a gpu` to disable forwarding for one connection.

## How Allocate chooses a zone

Use `allocate spot cpu` or `allocate spot gpu` to compare Spot and Standard prices. Preview the launch order with `allocate cpu --spot --plan` or `allocate gpu --standard --duration 8h --plan`. CPUs default to US regions and GPUs to East Asia. Set `gcp.regions` to change the search area. A single-region launch or preview skips the price lookup. Use `allocate spot gpu --region asia-east1` to check both rates for one region.

Allocate checks quotas, machine availability and networking. Spot requires at least an hour of forecast availability. Previews and launches rank eligible zones by hourly compute price. Capacity advice breaks ties. Zones with missing prices follow priced zones. If the catalog is unavailable, Allocate keeps the eligible zones in advisor order within each latency group.

GPU prices include the G2 cores, memory and one L4. Flex-start estimates use the Standard rate. Plan prices exclude disks and networking. `allocate cost` includes boot disk charges and uses observed runtime. The preview groups consecutive zones with identical offers. Use `--json` for individual zones and their available `compute_usd_per_hour` and `rate_model` fields.

### CPU latency

Only CPU placement moves regions above 100 ms to a fallback group after all other regions. Unknown latency carries no penalty. Each group follows the same price ranking.

Allocate times five short echoes when verifying an SSH shortcut through IAP. Previews use local readings and never launch probes. The latest median per region expires after 24 hours and applies only to the same machine and time zone reference point. Delete `~/.cache/allocate/ssh-rtt-v1` to reset after a network change.

A tilde on an SSH time marks a prediction. Allocate fits a straight line to at least four distinct distances in the same geographic group, within the observed range. The fit must predict held-out regions better than a constant median. A prediction moves a region to fallback only if it exceeds 100 ms by more than the largest held-out error. A direct reading always wins. JSON distinguishes `ssh_rtt_ms` from `estimated_ssh_rtt_ms`.

## Check your workers

```sh
allocate status
allocate cost gpu --duration 2h
allocate time --json
allocate help cost
```

Run `allocate help` for the command list. Every command has examples. For nested commands, try `allocate help image inspect`. See [command output](docs/distribution.md#command-output) for scripting and exit codes.

Preview a six-hour lease with `allocate update VM_NAME --duration 6h --plan`. The `--duration` value sets the total running-time budget across all boots. Choose a duration from the current remaining time through Google's 120-day maximum, with a 30-second minimum. The command updates a stopped VM in place. For a running VM, use `--restart` to stop, update, and restart it. Spot restarts depend on available capacity.

## Choosing a repository

From any directory, use a short name such as `allocate cpu model --plan` or `allocate gpu model --duration 2h --plan`. Allocate first checks the signed-in GitHub CLI account for an exact repository name. It then checks accessible private, organization and collaborator repositories. If several match, supply the full Git URL. The preview shows the selected owner, branch and commit.

With no GitHub match or no signed-in GitHub CLI, Allocate looks for a local checkout in the current directory, `~/projects` and `~/Developer`, including one level of project folders. Use `.`, `./model`, an absolute path or a full URL to select the source directly. Omitting the project uses the current checkout.

## What gets copied

- Allocate bundles one committed branch. Local edits and untracked files stay on the launching machine. Use `--branch BRANCH` to choose another committed branch. A shallow clone needs `git fetch --unshallow`.
- A local repository can have no remote. For a private repository, use a signed-in GitHub CLI with Git access or a local checkout. The bundle includes the branch history. The worker receives the Git author identity and a credential-free origin when available. Credentials stay off the worker. Set up a separate, appropriately scoped credential if you need remote writes there.
- `allocate doctor git --push` checks GitHub push permission for the configured account via the GitHub CLI. It sends no commits. GitHub authentication is optional for a local bundle.
- A committed `pyproject.toml` and `uv.lock` enable locked installation. An exact CPU cache match tries offline installation first. A compatible image synchronizes changed dependencies directly.
- With a supported project name and a committed `.python-version` alongside those files, `allocate cpu` builds and verifies a missing cache. Temporary VMs, disks and image storage incur charges. Preview with `allocate cpu --plan`. Use `--image ubuntu` to skip the cache, or set `image = "ubuntu"` under `[environment]`. Restores reuse existing caches and fall back to Ubuntu.
- When only the Ubuntu 24.04 base changes, automatic selection can reuse a verified image for seven days from its original creation. The Python version, dependency files and build scripts must match. Run `allocate image build .` to refresh immediately against the latest Ubuntu base. Add `--with-tunnel` for a tunnel image.
- During a build, one temporary VM prepares the disk and another tests the image offline. Allocate deletes each temporary VM and its disks. The verified image stays available for future launches. Use `--verbose` on the launch command for installation logs.
- `allocate cpu --bare` skips repository inference. To work from elsewhere, specify a checkout path, such as `allocate cpu ~/projects/model --plan`.

## Onboarding and permissions

Use `allocate init --gcp-project PROJECT_ID` to select a project explicitly. If the selection differs from gcloud and both configuration files are absent, init can save the selection in your user configuration. It leaves existing files alone. For unattended use, supply an authenticated identity and run `allocate init --non-interactive --json`. Use `allocate doctor gcp`, `git`, `network`, `image` or `viper` for individual checks. A warning identifies something the current identity could not verify.

An administrator can preview shared setup with `allocate init --admin --plan` and apply it with `allocate init --admin`. Review the selected project first. Billing must already be linked. Allow time for API activation and rerun setup after propagation. Organization policies, initial access to the project and permissions to launch or attach service accounts remain administrator responsibilities.

Administrator setup assigns two project roles to the configured worker service account. Every VM sharing that account receives these reads.

| Project role | Access |
| --- | --- |
| `allocateWorkerInventory` | `compute.instances.list` exposes VM details and metadata across the project. Allocate filters results by launch owner. |
| `allocateWorkerPlanning` | `compute.projects.get`, `compute.regions.get`, `compute.regions.list`, `compute.machineTypes.get`, `compute.routers.list`, `compute.subnetworks.get` and `compute.advice.capacity` support CPU and GPU previews and Spot comparisons. |

For existing projects, rerun `allocate init --admin` once to add missing roles and bindings. Setup rejects a same-name role with different permissions. Run `allocate doctor gcp` on the worker to check inventory and planning access. Launching a VM from a worker requires separate provisioning privileges.

The normal launch path uses the default network and its regional subnets, private addresses and SSH through IAP. Administrator setup prepares the worker service account, tagged TCP 22 ingress from IAP and a port-restricted tunnel grant for the worker. The existing ephemeral NAT mechanism uses a separate cleanup identity and a Google Cloud Workflow. Allocate reuses managed infrastructure. A gateway can serve multiple workers until the last dependent private VM is gone. With `nat = "existing"`, Allocate requires a covering gateway and leaves its lifecycle to its owner.

## Optional configuration

Use `~/.config/allocate/config.toml` for personal defaults. The following sample selects a region and the default network policy.

```toml
[gcp]
regions = ["us-east4"]

[network]
nat = "ephemeral"
```

In a repository, an optional `allocate.toml` can choose worker settings.

```toml
[cpu]
machine = "e2-standard-8"
duration = "8h"
spot = true

[gpu]
accelerator = "L4"
duration = "4h"
spot = true

[environment]
image = "auto"
```

Explicit arguments take precedence over repository settings, then user settings, the active gcloud context and built-in defaults. The worker keeps its attached identity. Keep personal account names in user configuration or your existing CLI profiles.

## Desktop Commander

Use `--tunnel` to give a private [OpenAI Secure MCP Tunnel](https://developers.openai.com/api/docs/guides/secure-mcp-tunnels) shell and file access as the worker login user. Choose a separate tunnel ID and secret for each concurrent worker.

1. Register the tunnel in OpenAI and create a restricted runtime key with Tunnels Read and Use.
2. Enable Secret Manager in the project that holds the secret. Store the tunnel ID on line one and the runtime key on line two of a single secret version.
3. Grant the worker service account `roles/secretmanager.secretAccessor` on that secret. Use a dedicated identity for trusted workloads. Every VM sharing the identity can read the secret.

```sh
allocate cpu --tunnel cpu-tunnel --plan
allocate cpu --tunnel cpu-tunnel
allocate gpu --duration 4h --tunnel gpu-tunnel
```

Set optional defaults in `~/.config/allocate/config.toml`. The project defaults to the VM project. `allocate cpu --tunnel` uses the configured secret. `--tunnel SECRET` overrides its name.

```toml
[tunnel]
project = "secret-project"
secret = "cpu-tunnel"
version = "latest"
```

The worker fetches the secret at service startup and keeps the credentials in memory-backed storage. The receipt reports readiness after a local tool check and a successful poll. Select the tunnel in your private MCP app and verify the VM name with `hostname`.

CPU launches with `--tunnel` use a separate cache with Node.js, Desktop Commander and the tunnel client. Prebuild it with `allocate image build . --with-tunnel`. GPU and base-image launches install those tools on the worker when you request a tunnel.

## Pick up where you left off

Use `allocate init --viper --plan` to preview private storage setup. Run `allocate init --viper` to create missing storage and configuration. Existing `viper.toml` settings remain authoritative. Review and commit the file before launching. Run `allocate doctor viper` on the worker to check its effective permissions.

From the same checkout on your laptop, release today's worker and resume on a fresh one tomorrow. Release saves first. Preview a snapshot with `allocate save cpu --plan`. To take an extra snapshot while you work, run `allocate save cpu` from the laptop or `allocate save` on the worker.

```sh
allocate release cpu
allocate cpu --restore --spot --duration 8h
ssh cpu
```

`--restore` picks the newest save for your cloud account, project, repository, branch and launch commit. It also works on a GPU. To bring the changes back to a clean local checkout, run `allocate restore`. Preview the result or select a particular save with its ID.

```sh
allocate restore --list
allocate restore --plan
allocate restore
```

With a committed VIPER GCS bucket, the worker runs `allocate save` **30 minutes and 5 minutes before lease expiry**, even while your laptop is offline. An earlier failure leaves the second attempt scheduled. Check `allocate restore --list` for completed uploads.

Recovery keeps unpublished commits on the launch branch, staged and unstaged edits, eligible untracked source files and VIPER pointers. New source files restore as untracked. A skipped file leaves the rest of the save intact. Check `allocate save --plan` on the worker for counts. A partial save prevents automatic deletion by `allocate release`. Lease expiry still deletes the VM.

If a release stops, the worker can still incur charges. Resolve the reported problem and retry. Use `--no-save` only after preserving your work elsewhere. Read the [recovery checklist](docs/recovery.md) for limits, storage permissions and troubleshooting.

## Verification

Run the following from a clean checkout with Python 3.11 or newer, Git, Bash, uv, Ruff and Pyrefly.

```sh
python3 -B -m unittest discover -s tests
python3 -B tools/check_cli_nomenclature.py --check
ruff check allocator tests tools
pyrefly check allocator tools
uv build
python3 -B tools/check_install.py dist/*.whl
```

The tests use disposable Git checkouts and simulated cloud responses. The [installation check](docs/distribution.md) installs the wheel offline and exercises the worker payload outside the checkout.

The [release checker](docs/release-checker.md) compares attempted deletions with a Lean specification during development. It runs separately from the installed CLI.

## License

[MIT](LICENSE)
