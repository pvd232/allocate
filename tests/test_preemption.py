"""Test manual, release and Spot recovery on actual Git checkouts."""

import base64
import hashlib
import io
import subprocess
from contextlib import redirect_stderr, redirect_stdout
from unittest.mock import patch

from dgcloud import preempt, recovery
from tests.test_worker import WorkerCase, git


class Preemption(WorkerCase):
    def pointer(self):
        path = self.repo / ".viper/pointers/versions" / ("e" * 64 + ".sha256")
        path.parent.mkdir(parents=True)
        path.write_text("f" * 64)
        return path

    def upload_to(self, archive, client):
        run = subprocess.run

        def upload(args, **kwargs):
            if args[0] == "git":
                return run(args, **kwargs)
            if args[0] == "wall":
                self.assertIn("Save ID:", args[1])
                return subprocess.CompletedProcess(args, 0)
            self.assertEqual(args[:3], ["gcloud", "storage", "cp"])
            data = args[-2].read_bytes()
            archive.write_bytes(data)
            client.call.return_value = {
                "md5Hash": base64.b64encode(
                    hashlib.md5(data, usedforsecurity=False).digest()
                ).decode()
            }
            return subprocess.CompletedProcess(args, 0)

        return upload

    def test_spot_saves_tracked_work(self):
        """Keep a usable archive even when shutdown interrupts artifact publishing."""
        client = self._recovery_client()
        archive = self.root / "saved.tar.gz"
        checkout = self.root / "fresh"
        git(self.root, "clone", "-q", self.repo, checkout)
        (self.repo / "file").write_text("new commit\n")
        git(self.repo, "commit", "-qam", "Unpublished")
        (self.repo / "file").write_text("edited\n")
        (self.repo / "new").write_bytes(b"\0new")
        git(self.repo, "add", "new")
        (self.repo / "private").write_text("untracked secret")
        (self.repo / "research.py").write_text("result = 2")
        pointer = self.pointer()
        with (
            patch.object(
                preempt.subprocess, "run", side_effect=self.upload_to(archive, client)
            ),
            patch.object(preempt, "publications", side_effect=RuntimeError("pending")),
            redirect_stdout(io.StringIO()) as output,
            redirect_stderr(io.StringIO()) as errors,
        ):
            preempt.rescue("demo")
        self.assertIn("saved ·", output.getvalue(), errors.getvalue())
        self.assertIn("pending", errors.getvalue())
        recovery.apply(checkout, archive, self.revision)
        self.assertEqual(
            git(checkout, "rev-parse", "HEAD"), git(self.repo, "rev-parse", "HEAD")
        )
        self.assertEqual((checkout / "file").read_text(), "edited\n")
        self.assertEqual((checkout / "new").read_bytes(), b"\0new")
        self.assertEqual(git(checkout, "diff", "--cached", "--name-only"), "new")
        self.assertEqual(
            (checkout / pointer.relative_to(self.repo)).read_bytes(),
            pointer.read_bytes(),
        )
        self.assertFalse((checkout / "private").exists())
        self.assertEqual((checkout / "research.py").read_text(), "result = 2")

    def test_untracked_source_round_trip(self):
        client = self._recovery_client()
        checkout = self.root / "fresh"
        git(self.root, "clone", "-q", self.repo, checkout)
        (self.repo / "file").write_text("staged")
        git(self.repo, "add", "file")
        (self.repo / "file").write_text("working")
        (self.repo / "src").mkdir()
        code = self.repo / "src/new job.py"
        code.write_bytes(b"print(42)\n")
        code.chmod(0o755)
        self.pointer()
        before = recovery.state(self.repo)
        preview = preempt.save_here(dry_run=True)
        self.assertIn("1 untracked file", preview)
        self.assertNotIn("skipped", preview)
        (self.repo / ".env").write_text("do not transfer")
        (self.repo / "private.py").write_text("do not transfer")
        (self.repo / "config.yaml").write_text("password: example")
        (self.repo / ".git/info/exclude").write_text("ignored.py\n")
        (self.repo / "ignored.py").write_text("do not transfer")
        (self.repo / "outside.py").symlink_to(self.root / "launch-project")
        (self.repo / "raw.py").write_bytes(b"\0binary")
        archive = self.root / "verified.tar.gz"
        with patch.object(
            preempt.subprocess, "run", side_effect=self.upload_to(archive, client)
        ):
            message = preempt.save_here()
        self.assertTrue(message.startswith("partial · saved · "), message)
        self.assertIn("1 untracked file · 5 untracked files skipped", message)
        self.assertEqual(recovery.state(self.repo), before)
        recovery.apply(checkout, archive, self.revision)
        self.assertEqual(recovery.state(checkout), before)
        self.assertEqual(recovery.pointers(checkout), recovery.pointers(self.repo))
        self.assertEqual((checkout / "src/new job.py").read_bytes(), code.read_bytes())
        self.assertTrue((checkout / "src/new job.py").stat().st_mode & 0o100)
        self.assertEqual(
            recovery.untracked(checkout) - recovery.pointers(checkout).keys(),
            {"src/new job.py"},
        )

    def test_changed_untracked_source_reports_partial(self):
        path = self.repo / "draft.py"
        path.write_text("first")

        def upload(*args, **kwargs):
            self.assertEqual(kwargs["sources"][0]["draft.py"][0], b"first")
            path.write_text("second")
            return "saved · verified"

        with patch.object(preempt, "backup", side_effect=upload):
            self.assertIn("partial · saved · verified", preempt.save_here())

    def test_reject_edits_during_upload(self):
        """Edits to existing paths matter even if the set of paths stays constant."""
        (self.repo / "file").write_text("first")
        for path in (self.repo / "file", self.pointer()):

            def upload(*args, path=path, **kwargs):
                path.write_text("b" * 64)
                return "saved"

            with (
                self.subTest(path=path),
                patch.object(preempt, "backup", side_effect=upload),
                self.assertRaisesRegex(RuntimeError, "changed during save"),
            ):
                preempt.save_here()

    def test_reject_unfinished_publications(self):
        with (
            patch.object(preempt, "backup", return_value="saved"),
            patch.object(preempt, "publications", side_effect=RuntimeError("pending")),
            self.assertRaisesRegex(RuntimeError, "saved.*pending"),
        ):
            preempt.save_here()

    def test_reject_wrong_branch(self):
        self._recovery_client()
        git(self.repo, "switch", "-qc", "separate")
        with self.assertRaisesRegex(ValueError, "launch branch"):
            preempt.save_here(dry_run=True)

    def test_reject_side_branch_and_stash(self):
        """No clean working tree can hide unsaved work on another branch."""
        git(self.repo, "switch", "-qc", "side")
        (self.repo / "file").write_text("another branch")
        git(self.repo, "commit", "-qam", "other")
        git(self.repo, "switch", "-q", "main")
        with patch.object(preempt, "backup") as backup:
            with self.assertRaisesRegex(ValueError, "other branches"):
                preempt.save_here()
            git(self.repo, "merge", "-q", "--ff-only", "side")
            (self.repo / "file").write_text("another stash")
            git(self.repo, "stash", "push", "-q")
            with self.assertRaisesRegex(ValueError, "stashes"):
                preempt.save_here()
            backup.assert_not_called()

    def remove_destination(self):
        git(self.repo, "rm", "-q", "viper.toml")
        git(self.repo, "commit", "-qm", "No cloud destination")
        (self.root / "launch-revision").write_text(git(self.repo, "rev-parse", "HEAD"))

    def test_reject_hidden_edits_without_destination(self):
        self.remove_destination()
        for flag in ("skip-worktree", "assume-unchanged"):
            with self.subTest(flag=flag):
                git(self.repo, "update-index", "--" + flag, "file")
                (self.repo / "file").write_text("hidden edit")
                self.assertEqual(git(self.repo, "status", "--porcelain"), "")
                with self.assertRaisesRegex(ValueError, "index"):
                    preempt.save_here()
                git(self.repo, "update-index", "--no-" + flag, "file")
                git(self.repo, "restore", "file")

    def test_reject_stash_without_destination(self):
        self.remove_destination()
        (self.repo / "file").write_text("only in stash")
        git(self.repo, "stash", "push", "-q")
        with self.assertRaisesRegex(ValueError, "no VIPER"):
            preempt.save_here()
