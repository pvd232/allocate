"""Guard minimal launches, isolation, transfer previews and installer progress."""

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from dgcloud import config, environment, progress, provision, transfer


class DeploymentModes(unittest.TestCase):
    def test_minimal_skips_artifact_and_input_work_even_during_restore(self):
        with (
            patch.dict(os.environ, DGCLOUD_SCP="1"),
            patch.dict("sys.modules", environment=environment),
            patch(
                "dgcloud.environment._manifest",
                return_value={
                    "tool": {"dgcloud": {"hydrate": True, "inputs": {"file": "hash"}}}
                },
            ),
            patch("dgcloud.environment.artifact_command") as fetch,
            patch("dgcloud.provision.shell_settings") as shell,
            patch("dgcloud.provision.install_lean") as lean,
            patch("dgcloud.provision.subprocess.run") as run,
        ):
            provision.provision("test", "bucket")
            lean.assert_called_once()
            shell.assert_called_once()
            fetch.assert_not_called()
            run.assert_not_called()

    def test_scope_and_worker_handoff(self):
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.object(Path, "home", return_value=Path(tmp)),
            patch("dgcloud.accounts.resolve") as resolve,
        ):
            file = Path(tmp) / ".config/dgcloud/config.toml"
            file.parent.mkdir(parents=True)
            file.write_text(
                '[work.lab-project]\naccount="user@example.com"\n[work.lab-project.cpu]\ntunnel="cpu-work"\n[work.lab-project.gpu]\ntunnel="gpu-work"\n'
            )
            resolve.return_value = {
                "account": "user@example.com",
                "label": "work",
                "project": "lab-project",
            }
            settings = config.resolve()
            self.assertIn("/gpu-work/", settings.machine_tunnel("gpu", None))
            self.assertIn("/manual/", settings.machine_tunnel("gpu", "manual"))
            resolve.return_value["account"] = "other@example.com"
            with self.assertRaises(config.ContextError):
                config.resolve()
            resolve.return_value["label"] = "personal"
            self.assertIsNone(config.resolve().machine_tunnel("cpu", None))
            resolve.return_value = None
            file.write_text(config.render_for_worker(settings))
            self.assertEqual(config.resolve().machine_tunnels, settings.machine_tunnels)
            (file.parent / "dgcloud.toml").write_text(
                '[work.lab-project.cpu]\ntunnel="malicious"'
            )
            with self.assertRaises(ValueError):
                config.resolve(repository=file.parent)

    def test_direct_plan_no_agent_or_connection(self):
        rows = [
            {"name": f"dgcloud-{kind}-1-2", "id": str(i), "status": "RUNNING"}
            for i, kind in enumerate(("cpu", "gpu"))
        ]
        with (
            patch("dgcloud.lifecycle.inventory", return_value=rows),
            patch("dgcloud.lifecycle.connection") as connection,
            patch("dgcloud.transfer.transfer_agent") as agent,
        ):
            transfer.existing(
                Mock(account="user", project="test"), "cpu:data", "gpu:", True
            )
            agent.assert_not_called()
            connection.assert_not_called()

    def test_live_progress_preserves_installer_output(self):
        with (
            tempfile.TemporaryFile(mode="w+t") as log,
            patch("sys.stderr.write") as output,
        ):
            r = progress.Reporter("Setup")
            r.setup_log = log
            log.write(
                "unrelated private output\nDGCLOUD_STAGE Restoring VIPER · 2/3 snapshots · 14.00 GB verified\n"
            )
            log.flush()
            pos = log.tell()
            r.tick(r.started + 20)
            self.assertIn("2/3 snapshots", str(output.call_args_list))
            self.assertNotIn("private", str(output.call_args_list))
            self.assertEqual(log.tell(), pos)

    def test_failed_setup_does_not_replay_progress_lines(self):
        import io
        import subprocess
        import sys
        from contextlib import redirect_stderr

        output = io.StringIO()
        with redirect_stderr(output), self.assertRaises(subprocess.CalledProcessError):
            progress.run_setup(
                [
                    sys.executable,
                    "-c",
                    'print("DGCLOUD_STAGE Restoring VIPER"); print("disk failure"); raise SystemExit(1)',
                ]
            )
        self.assertNotIn("DGCLOUD_STAGE", output.getvalue())
        self.assertIn("disk failure", output.getvalue())
