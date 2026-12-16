# Recover a workspace

Use a committed VIPER GCS destination and keep the original launch branch available. A normal launch always starts from Git. Add `--restore` to resume saved work before Python dependencies are installed.

| Goal | Command |
| --- | --- |
| Check what a running worker can save | `allocate save cpu --plan` |
| Take a snapshot from that worker | `allocate save` |
| Save and retire from the launch computer | `allocate release cpu` |
| Find saves on the current branch | `allocate restore --list` |
| Preview changes in a clean local checkout | `allocate restore --plan` |
| Recover a specific save locally | `allocate restore 70c85efa29ad` |
| Resume on new compute | `allocate cpu --restore --spot --duration 8h` |
| Preview GPU recovery without renting a GPU | `allocate gpu --restore 70c85efa29ad --duration 4h --plan` |

Replace the example ID with one from your list. The default is the latest save for the original launch commit. A different commit in the list means you should first open a clean checkout of that revision on its original branch. For a project without a portable origin, keep its directory name. Local restore checks for conflicting files and leaves dependency installation to you. On a new worker, Allocate uses the recovered manifests for image selection and locked installation. The launch commit still selects the recovery bucket.

## Scheduled saves

CPU and GPU workers with a committed VIPER GCS bucket run `allocate save` at 30 and 5 minutes before expiry. The worker reads its own Google Cloud deadline at each boot, including after `allocate start` or a runtime update. A boot with less than 30 minutes of runtime skips the first checkpoint. If setup finishes late, the worker runs the latest applicable checkpoint immediately while time remains.

Check the launch receipt for **Automatic saves**. On the VM, use `sudo journalctl -u allocate-autosave.service` for attempts, save IDs and errors. The service retries inventory lookup if it fails. Each checkpoint runs once per deadline. A failed save leaves later checkpoints in place and the VM still expires on schedule. The separate Spot preemption watcher remains active.

## What survives

The archive includes the launch and saved revisions, unpublished commits descending from the launch revision, the staged and unstaged changes separately, dependency manifest hashes and valid VIPER version pointers. VIPER publishes the artifacts themselves. A save waits for publication checks. Keep the bucket and the original Git history available after deleting the worker.

### Untracked files

Manual, scheduled, release and Spot saves include eligible untracked files without changing your index. These files restore as untracked, with their executable bit preserved. The [source file rules](../allocator/recovery.py) cover common code, notebooks, text, documentation and configuration formats. An isolated temporary Git repository encodes the additions in the existing working-tree patch.

Git ignore rules apply. Allocate skips hidden paths, links, binary data, unsupported file types and likely credentials. Credential checks are heuristic. Keep sensitive files outside the checkout or explicitly ignored. VIPER pointers and publication records retain their separate handling. If additions prevent replay or exceed the archive size limit, Allocate retries the archive with tracked work and pointers alone.

Use `allocate save --plan` to see the included and skipped counts. A partial save has a recovery ID. It keeps the archived work available and cancels explicit release. Preserve skipped files separately or stage reviewed files that belong in Git, then retry release. Scheduled expiry still applies.

### Other limits

Save stashes and other branches separately and resolve any merge conflicts before releasing. Git-ignored files such as virtual environments, credentials and build outputs are excluded unless already tracked. Valid VIPER version pointers are included even when ignored. Recovery supports ordinary files and a maximum expanded archive of 64 MiB. Copy larger outputs to artifact storage. Before confirming a save, Allocate replays its archive using a temporary Git index. It stops if a file replaces a directory or vice versa, line-ending conversions change a dependency manifest, or Git hides edits. Finish work in linked worktrees and remove those worktrees before releasing. Changes to symlinks and projects with submodules require separate handling.

With no cloud destination, Allocate can release an unchanged checkout. If a save fails, resolve the problem and retry before deleting the VM. On Spot preemption, the watcher attempts to preserve the checkout even if artifact publication fails. The notice period can expire before upload finishes. An interruption can also leave an older save as the newest available one. Check `allocate restore --list` before relying on a specific snapshot.

## Access and isolation

Use a private bucket whose writers you trust with your code. The worker needs `storage.buckets.get`, `storage.objects.list`, `storage.objects.create` and `storage.objects.get`. The reader needs bucket metadata, listing and object reads. Allocate verifies the project, bucket access policy, object generation and SHA-256 digest. A writer can create a new archive, and restoring a project on a worker can run its build scripts. Use separate IAM boundaries when users distrust one another.

Allocate filters workers by project and launch account. Nested workers inherit the original owner from verified instance metadata. Start, stop and release require the matching lease on the launching computer. Release nested workers before their parent. NAT cleanup still considers other users' private VMs. Workers created before owner tracking must be retired with the tool that launched them.

## Verification

| Requirement | Behavior | Success case | Rejection case |
| --- | --- | --- | --- |
| AL-REQ-05A | Scope discovery and verify leases and disks before mutation | [Ownership.test_owner_scope](../tests/test_ownership.py) | Ownership.test_reject_foreign |
| AL-REQ-05B | Reconstruct commits, tracked edits, environment metadata and pointers | [Recovery.test_round_trip](../tests/test_recovery.py) | Recovery.test_reject_conflicts |
| AL-REQ-05C | Select a compatible save and verify its exact generation and bytes | [Discovery.test_latest_compatible](../tests/test_restore.py) | Discovery.test_reject_tampering |
| AL-REQ-05D | Restore before installing dependencies on fresh compute | [RestoreLaunch.test_restores_before_sync](../tests/test_restore_launch.py) | RestoreLaunch.test_rejects_invalid_archive_before_sync |
| AL-REQ-05E | Share snapshot logic across manual saves, release and preemption | [Preemption.test_spot_saves_tracked_work](../tests/test_preemption.py) | LifecycleTests.test_partial_save_is_returned_but_blocks_deletion |
| AL-REQ-05F | Expose recovery through the project CLI, including previews and JSON | [RestoreCLI.test_restore_dispatch](../tests/test_restore_cli.py) | RestoreCLI.test_reject_bare_restore |

Run the [source checks](../README.md#verification) from the repository root. The tests exercise real Git repositories and simulate cloud responses. Live acceptance separately requires checking the original worker and disk disappear and comparing the restored files and commit on a new worker.
