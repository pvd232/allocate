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

    def test_worker_uses_private_route_from_either_end(self):
        rows = [
            {"name": f"dgcloud-{kind}-1-2", "id": str(i), "status": "RUNNING"}
            for i, kind in enumerate(("cpu", "gpu"))
        ]
        cloud = SimpleNamespace(account="worker", project="test")
        for i in (0, 1):
            with (
                patch("dgcloud.lifecycle.inventory", return_value=rows),
                patch("dgcloud.lifecycle.local_name", return_value=rows[i]["name"]),
                patch(
                    "dgcloud.metadata.read",
                    side_effect=[(str(i), None), ("test", None)],
                ),
                patch("dgcloud.peers.root", return_value=Path.cwd()),
                patch(
                    "dgcloud.peers.transport", return_value=(["ssh", "-a"], "10.1.1.1")
                ) as route,
                patch("dgcloud.transfer.subprocess.run") as run,
                patch("dgcloud.lifecycle.connection") as iap,
            ):
                transfer.existing(cloud, "cpu:README.md", "gpu:README.md", False)
                iap.assert_not_called()
                route.assert_called_once_with(rows[i], rows[1 - i])
                self.assertEqual(run.call_args.args[0][-1 - i], "10.1.1.1:README.md")

    def test_permanent_denial_stops_immediately(self):
        from dgcloud import project

        denied = SimpleNamespace(
            returncode=1, stderr=b"Required 'compute.instances.get' permission"
        )
        with (
            patch.object(project, "ssh_route", return_value=([], [])),
            patch.object(project.subprocess, "run", return_value=denied) as run,
            patch.object(project.time, "sleep") as sleep,
        ):
            with self.assertRaisesRegex(RuntimeError, "compute.instances.get"):
                project.connection(None, None)
            run.assert_called_once()
            sleep.assert_not_called()

    def test_shell_uses_paired_worker_only(self):
        from dgcloud import peers

        rows = [
            {"name": f"dgcloud-{kind}-1-2", "id": str(i), "status": "RUNNING"}
            for i, kind in enumerate(("cpu", "gpu"))
        ]
        cloud = SimpleNamespace(project="work")
        with (
            patch("dgcloud.lifecycle.inventory", return_value=rows),
            patch("dgcloud.lifecycle.local_name", return_value=rows[0]["name"]),
            patch(
                "dgcloud.metadata.read", side_effect=[("0", None), ("work", None)] * 2
            ),
            patch("dgcloud.peers.transport", return_value=None) as route,
            patch("dgcloud.peers.subprocess.call", return_value=0) as run,
        ):
            with self.assertRaisesRegex(RuntimeError, "pair-shell"):
                peers.login(cloud, "gpu", None)
            run.assert_not_called()
            route.return_value = (["ssh", "-a"], "10.1.1.1")
            self.assertEqual(peers.login(cloud, "gpu", None), 0)
            route.assert_called_with(rows[0], rows[1], shell=True)
            run.assert_called_once_with(["ssh", "-a", "10.1.1.1"])
