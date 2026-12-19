"""Exercise project-scoped upload, download, and nested save identity."""

import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from dgcloud import deploy_keys, transfer


class Transfers(unittest.TestCase):
    def test_endpoints(self):
        self.assertEqual(
            transfer.endpoint("./data", "gpu:"), ("gpu", ".", Path.cwd() / "data", True)
        )
        self.assertEqual(
            transfer.endpoint("cpu:results/", "./results"),
            ("cpu", "results/", Path.cwd() / "results", False),
        )
        for a, b in [
            ("cpu:", "gpu:"),
            ("x", "y"),
            ("x", "gpu:../../x"),
            ("gpu:/tmp", "x"),
            ("x", "gpu:.git/config"),
            ("x", "gpu:x;ls"),
            ("gpu:.env", "x"),
        ]:
            with self.subTest(a=a, b=b), self.assertRaises(ValueError):
                transfer.endpoint(a, b)

    def test_plan_does_not_connect(self):
        with (
            patch(
                "dgcloud.lifecycle.select",
                return_value={"name": "dgcloud-gpu-1-1", "status": "RUNNING"},
            ),
            patch("dgcloud.lifecycle.connection") as connect,
        ):
            transfer.existing(
                SimpleNamespace(account="user", project="test"),
                "gpu:data",
                "./data",
                True,
            )
            connect.assert_not_called()

    def test_copy_pins_identity_and_disables_agent(self):
        cloud = SimpleNamespace(project="project", account="user")
        vm = {"name": "dgcloud-gpu-1-2", "id": "123", "zone": "us-west4-a"}

        def run(cmd, **kwargs):
            wrapper = Path(cmd[cmd.index("-e") + 1]).read_text()
            for token in [
                "-a gpu",
                vm["name"],
                "launch-project",
                "--partial-dir",
                "--temp-dir",
            ]:
                self.assertIn(token, wrapper)
            self.assertIn("--exclude=.git", cmd)
            self.assertIn("--progress", cmd)
            return SimpleNamespace(returncode=0)

        with (
            patch("dgcloud.ssh_config.alias", return_value="Host gpu") as alias,
            patch("dgcloud.accounts.ssh_name", return_value="gpu"),
            patch("dgcloud.transfer.subprocess.run", side_effect=run),
        ):
            transfer.copy(cloud, vm, Path("/tmp/data"), ".", True)
            alias.assert_called_once_with(
                vm["name"],
                "123",
                short="gpu",
                project="project",
                account="user",
                zone=vm["zone"],
                forward_agent=False,
            )

    def test_nested_key_scoped_to_one_owner_project_and_worker(self):
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch("dgcloud.deploy_keys.subprocess.run") as send,
            patch("dgcloud.leases.save"),
        ):
            key = Path(tmp) / "fixture"
            key.write_text("fixture")
            identity = deploy_keys.WorkerIdentity(
                "owner", "lab", "example/repo", key, key.stat(), "fp"
            )
            lease = {
                "owner": "owner",
                "project": "lab",
                "id": "10",
                "name": "dgcloud-gpu-2-1",
                "save_key": "fp",
            }
            host = (lease.copy(), ["ssh"], [])
            for field in ("owner", "project", "id", "save_key"):
                with self.assertRaises((RuntimeError, ValueError)):
                    deploy_keys.inherit(host, dict(lease, **{field: "other"}), identity)
            send.assert_not_called()
            deploy_keys.inherit(host, lease, identity)
            self.assertEqual(send.call_count, 1)
            self.assertNotIn("fixture", str(send.call_args.args))
            self.assertNotIn("github_deploy_key", lease)
            self.assertEqual(lease["github_parent_repository"], "example/repo")
