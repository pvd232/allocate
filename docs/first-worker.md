# Your first Allocate worker

Use a terminal on your Mac or Linux computer. **Steps 1–3 create no VM.** Stop there if you only want to preview.

## 1. Install the preview

Check `git --version` and `uv --version` before installing. You’ll also need the Google Cloud CLI and SSH to launch a worker.

<details>
<summary>Missing a command or already have an executable named allocate?</summary>

- On macOS with Homebrew, install just the missing tools. Use [`brew install uv`](https://formulae.brew.sh/formula/uv), [`brew install git`](https://formulae.brew.sh/formula/git) or [`brew install --cask gcloud-cli`](https://formulae.brew.sh/cask/gcloud-cli).
- On Linux, install [uv](https://docs.astral.sh/uv/getting-started/installation/) and the [Google Cloud CLI](https://docs.cloud.google.com/sdk/docs/install-sdk) for your distribution. On Ubuntu, `sudo apt install git openssh-client` supplies Git and SSH.
- Allocate requires Python 3.11 or newer. If needed, add `--python 3.14` to the install command.
- If the install succeeded but your shell can't find Allocate, run `uv tool update-shell` and open a new terminal. If another program answers, run `type -a allocate` and check which executable comes first before proceeding.

</details>

Install the preview from [`main`](https://github.com/pvd232/allocate/tree/main). Run the same command to update an existing installation, even when the version number stays the same.

```sh
uv tool install --reinstall git+https://github.com/pvd232/allocate.git@main
allocate --version
```

**See `allocate 0.1.0a1`?** Continue. The install output shows the Git commit. Several commits can share a preview version.

## 2. Open your project and sign in

Open a trusted Git project. Allocate sends the committed branch and can run its build scripts.

<details>
<summary>I want to try a sample project without a GitHub account</summary>

Start outside any Git checkout. If `allocate-sample` already exists, choose a fresh directory name. The sample identity stays in this repository.

```sh
mkdir allocate-sample && cd allocate-sample &&
git init -b main &&
git config user.name "Allocate Example" &&
git config user.email "example@example.invalid" &&
printf '%s\n' 'print("Hello from the worker")' > hello.py &&
git add hello.py &&
git commit -m "Add a test program"
```

Keep this terminal in the project directory. You can remove the sample after step 5.

</details>

```sh
git status
allocate init
```

| When you see | What to do |
| --- | --- |
| `Sign in with gcloud?` | Type `y`. Choose the Google account with project access in the browser. Return to the terminal. |
| A list of projects | Enter the **project ID**. Allocate selects a single available project automatically. |
| A project and account | Check both. If both are correct and no check shows `×`, continue to step 3. |
| `×` next to a check | Open the matching section below. Keep any `--gcp-project` flag in the suggested fix. Retry `allocate init`. |

<details>
<summary>I need a checkout or GitHub access</summary>

A local Git repository with one commit is enough. For a private GitHub repo, install [GitHub CLI](https://cli.github.com/), then replace `OWNER/REPO` and `REPO` below.

```sh
gh auth login --web --git-protocol https
gh repo clone OWNER/REPO
cd REPO
```

Approve sign-in in your browser. On an existing shallow checkout, use `git fetch --unshallow`. Return to step 2. Allocate leaves Git credentials on your computer.

</details>

<details>
<summary>The account or project is missing or wrong</summary>

On a machine without a browser, decline the sign-in prompt. Run `gcloud auth login --no-launch-browser` and follow the link on a trusted device. Then retry `allocate init`.

Check `gcloud config list`. To change the active defaults, run [`gcloud auth login`](https://docs.cloud.google.com/sdk/gcloud/reference/auth/login) and `gcloud config set project PROJECT_ID` with your project ID. Check for overrides in `allocate.toml` and `~/.config/allocate/config.toml`.

If you need a project, follow [Create a project](https://docs.cloud.google.com/resource-manager/docs/creating-managing-projects). For billing, open [Billing → My Projects](https://console.cloud.google.com/billing/projects). On the project row, choose **Actions → Change billing** and select the approved account. If the option is unavailable, contact your administrator.

</details>

<details>
<summary>Setup required, missing permissions or an existing Cloud NAT gateway</summary>

**On a managed project**, send the failing check and project ID to your administrator. If they provide a gateway, put the following in the repository's `allocate.toml`, using its actual region. Update existing sections in place.

```toml
[gcp]
regions = ["us-east4"]

[network]
nat = "existing"
```

Allocate leaves this gateway in place. If the check says no gateway covers the subnet, confirm the region with your administrator. If you meant to use automatic cleanup, remove the `nat` override.

**If you administer this project**, confirm billing and the default network are available. Replace `PROJECT_ID` in both commands with the ID shown by `allocate init`. A failed first run can leave the selection unsaved.

```sh
allocate init --admin --gcp-project PROJECT_ID --plan
```

Review the project and missing resources. Administrator setup enables required APIs and prepares the worker identity, IAP access and applicable NAT cleanup infrastructure. All VMs using the worker identity gain [project-wide read access](../README.md#onboarding-and-permissions) to VM details and metadata, Compute project settings, quotas, regions, machine types, routers, subnets and capacity advice. These changes persist after release.

```sh
allocate init --admin --gcp-project PROJECT_ID
```

If an API is still activating, wait and retry. Run `allocate init` again and verify the project before continuing. [Project permissions](../README.md#onboarding-and-permissions) and the [IAP guide](https://docs.cloud.google.com/iap/docs/using-tcp-forwarding) cover access requirements.

</details>

## 3. Preview the worker

```sh
allocate doctor
allocate cpu --standard --duration 30m --plan
```

**Continue when you see `Ranked zones` and the right project, branch and commit.** Commit any edits you want to send and repeat the preview. If the branch is missing, return to your checkout.

Review any `!` warning. Stop on `×` or `No eligible zones` and follow the reported fix. For a temporary quota error (429), wait a minute and repeat the check.

**Just testing the connection?** Leave the remote files unchanged. If you want to keep edits, set up recovery now.

<details>
<summary>I want to save edits with VIPER</summary>

If the branch already contains a committed GCS destination in `viper.toml`, run `allocate doctor viper`. Otherwise, for a new configuration, preview the private storage destination.

```sh
allocate init --viper --plan
```

If the destination is correct, create it. A new private US bucket can incur storage charges.

```sh
allocate init --viper
```

Review the generated file, then commit it and check access.

```sh
git add viper.toml
git commit -m "Configure VIPER recovery" -- viper.toml
allocate doctor viper
```

If the check reports an unverified worker, send the worker identity and [bucket permissions](recovery.md#access-and-isolation) to your administrator. Bucket creation alone does not grant access. Run `allocate doctor viper` in the checkout on the worker before relying on recovery. Repeat step 3 so the plan shows the new commit.

</details>

## 4. Start and connect

**The next command starts billable compute.** This example uses a standard CPU with a 30-minute limit.

```sh
allocate cpu --standard --duration 30m
```

When you see **CPU worker**, keep the **VM name** (the full `allocate-cpu-…` value) and deadline. Use the SSH shortcut to connect.

```sh
ssh cpu
```

If the shortcut fails, run `allocate ssh cpu` locally and retry. **Even if SSH fails, follow step 5.**

On the VM, find your checkout with `ls ~/projects`. Open it with `cd ~/projects/NAME`, replacing `NAME` with the directory shown. Run `python3 hello.py` for the sample. You should see `Hello from the worker`. For a project with a synced uv environment, use `.venv/bin/python` to run your own script.

## 5. Finish on the launching computer

Run `allocate save --plan` on the worker to check for skipped files. Recovery includes tracked edits, eligible new source files and valid VIPER pointers. Copy ignored files or work without recovery somewhere safe first.

Run `exit` in SSH. In your original terminal, check which CPU you are about to release.

```sh
allocate status
```

Confirm the **VM name** matches step 4. If you have several CPUs, replace `cpu` in the release command with the full VM name from step 4.

```sh
allocate release cpu
allocate status
```

A successful release prints `Released … and its boot disk.` Confirm `allocate status` lists the remaining VMs. If release stops, the VM can still cost money. Fix the reported issue and retry.

To resume on a fresh worker, see [save and restore](recovery.md).
