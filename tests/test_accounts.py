"""Exercise real commands with a temporary home and an offline SDK."""

import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

from dgcloud import accounts, cli, config, ssh_config


class Accounts(unittest.TestCase):
    def setUp(self):
        home = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(
            patch.dict(
                os.environ,
                {
                    "HOME": home,
                    "CLOUDSDK_CONFIG": home + "/shared",
                    "GOOGLE_APPLICATION_CREDENTIALS": "shared.json",
                    "CLOUDSDK_AUTH_IMPERSONATE_SERVICE_ACCOUNT": "shared-user",
                },
                clear=True,
            )
        )
        self.enterContext(patch("os.umask"))
        self.enterContext(patch("sys.stdin.isatty", return_value=True))
        self.enterContext(patch("dgcloud.lifecycle.local_name", return_value=None))
        self.enterContext(patch("dgcloud.onboarding.repository", return_value=None))
        self.enterContext(patch("subprocess.run", side_effect=self.provider))
        self.enterContext(
            patch("subprocess.Popen", side_effect=AssertionError("unexpected process"))
        )
        self.enterContext(
            patch("urllib.request.urlopen", side_effect=AssertionError("network"))
        )
        self.enterContext(
            patch("builtins.input", side_effect=AssertionError("unexpected prompt"))
        )
        self.enterContext(redirect_stdout(io.StringIO()))
        self.email = "first@example.org"
        self.visible = "one-project"
        self.denied = False
        self.logins = 0

    def provider(self, argv, *, env, **kwargs):
        self.assertEqual(argv[0], "gcloud")
        self.assertNotIn("GOOGLE_APPLICATION_CREDENTIALS", env)
        self.assertNotIn("CLOUDSDK_AUTH_IMPERSONATE_SERVICE_ACCOUNT", env)
        folder = Path(env["CLOUDSDK_CONFIG"])
        self.assertIn(accounts.root(), folder.parents)
        path = folder / "application_default_credentials.json"
        result = ""
        if argv[1:3] == ["auth", "login"]:
            self.assertIn("--update-adc", argv)
            self.logins += 1
            path.write_text(
                json.dumps(
                    {
                        "account": self.email,
                        "refresh_token": "fake-" + self.email,
                        "client_id": "offline",
                    }
                )
            )
        elif argv[1:3] == ["auth", "list"]:
            result = self.email
        elif argv[1:3] == ["projects", "list"]:
            result = self.visible
        elif argv[1:4] == ["auth", "application-default", "set-quota-project"]:
            if self.denied:
                raise subprocess.CalledProcessError(1, argv)
            data = json.loads(path.read_text())
            data["quota_project_id"] = argv[4]
            path.write_text(json.dumps(data))
        else:
            self.fail(str(argv))
        return subprocess.CompletedProcess(argv, 0, stdout=result)

    def invoke(self, command):
        with patch.object(sys, "argv", ["dgcloud", *command.split()]):
            return cli.main()

    def test_first_init_and_repeat(self):
        with (
            patch("builtins.input", return_value="personal"),
            patch("dgcloud.onboarding.run", return_value=0) as setup,
        ):
            self.invoke("init")
            self.invoke("init")
            self.assertTrue(setup.call_args.args[0].admin)
            self.assertEqual(self.logins, 1)
            self.assertEqual(setup.call_args.args[1].project, "one-project")
            self.invoke("init --plan")
            self.assertFalse(setup.call_args.args[0].admin)
            self.assertEqual(self.logins, 1)

    def test_restore_project_across_accounts_and_lifecycle(self):
        self.invoke("account add personal")
        self.invoke("project switch two-project")
        self.email = "second@example.org"
        self.invoke("account add work")
        self.assertEqual(config.resolve().project, "one-project")
        self.invoke("account switch personal")
        self.assertEqual(self.logins, 2)
        for command in (
            "cpu --bare --plan",
            "gpu --bare --duration 1h --plan",
            "status",
            "start cpu",
            "stop cpu",
            "release cpu",
            "save cpu",
            "doctor gcp",
            "init --plan",
            "image list",
            "nat list",
            "ssh cpu",
            "time",
            "cost",
            "restore --list",
        ):

            def verify(parser, args, settings, *rest):
                self.assertEqual(settings.account, "first@example.org")
                self.assertEqual(os.environ["CLOUDSDK_CORE_PROJECT"], "two-project")
                self.assertEqual(
                    os.environ["GOOGLE_CLOUD_QUOTA_PROJECT"], "two-project"
                )
                self.assertNotIn(
                    "CLOUDSDK_AUTH_IMPERSONATE_SERVICE_ACCOUNT", os.environ
                )
                self.assertIn(str(settings.profile), accounts.sdk_prefix())
                path = Path(os.environ["GOOGLE_APPLICATION_CREDENTIALS"])
                self.assertEqual(
                    json.loads(path.read_text())["account"], settings.account
                )
                raise RuntimeError("test failure")

            with (
                self.subTest(command=command),
                patch("dgcloud.onboarding.repository", return_value=Path.home()),
                patch("dgcloud.cli._run_configured", side_effect=verify),
                self.assertRaisesRegex(RuntimeError, "test failure"),
            ):
                self.invoke(command)
            self.assertEqual(
                os.environ["GOOGLE_APPLICATION_CREDENTIALS"], "shared.json"
            )
            self.assertEqual(
                os.environ["CLOUDSDK_AUTH_IMPERSONATE_SERVICE_ACCOUNT"], "shared-user"
            )

    def test_failed_switch_leaves_selection_and_files_unchanged(self):
        self.invoke("account add personal")
        self.invoke("account add work")
        before = accounts.read()
        self.denied = True
        for cmd in (
            "account switch personal",
            "project switch other-project",
            "account add new",
        ):
            with self.assertRaises(ValueError):
                self.invoke(cmd)
            self.assertEqual(accounts.read(), before)
        self.assertEqual(len(list(accounts.root().glob("login-*"))), 2)
        self.invoke("account remove work")
        with self.assertRaises(config.ContextError):
            config.resolve()
        self.assertEqual(len(list(accounts.root().glob("login-*"))), 1)

    def test_isolation_and_ambiguous_projects(self):
        self.visible = "one-project\ntwo-project"
        with patch("builtins.input", return_value="2"):
            self.invoke("account add me")
        user = accounts.root().parent / "config.toml"
        user.write_text('[tunnel]\nproject="old-project"\nsecret="work"')
        self.assertIsNone(config.resolve().tunnel_secret)
        self.assertEqual(config.resolve().project, "two-project")
        with self.assertRaises(config.ContextError):
            config.resolve(gcp_project="other-project")
        (Path.home() / "dgcloud.toml").write_text('[gcp]\naccount="other@example.org"')
        with self.assertRaises(config.ContextError):
            config.resolve(repository=Path.home())
        accounts.adc(config.resolve().profile, "two-project").write_text("{}")
        with self.assertRaises(config.ContextError):
            config.resolve()

    def test_alias_keeps_original_login_and_shared_shortcut(self):
        self.invoke("account add personal")
        settings = config.resolve()
        original = "Host cpu\n    HostName other-host\n"
        with (
            accounts.credentials(settings),
            patch("subprocess.run", return_value=subprocess.CompletedProcess([], 0)),
            patch("shutil.which", return_value="/bin/gcloud"),
        ):
            block = ssh_config.alias(
                "allocate-cpu-123-4",
                "42",
                short="cpu",
                project=settings.project,
                account=settings.account,
                zone="us-east4-a",
            )
            self.assertIn("Host cpu-personal-one-project\n", block)
            self.assertIn(f"CLOUDSDK_CONFIG={settings.profile}", block)
            merged = ssh_config.update(
                original,
                block,
                "cpu",
                project=settings.project,
                account=settings.account,
            )
            self.assertIn(original, merged)
            self.assertEqual(
                ssh_config.update(
                    merged,
                    "",
                    "cpu",
                    project=settings.project,
                    account=settings.account,
                ),
                original,
            )

    def test_discover_known_emails_before_login(self):
        shared = Path(os.environ["CLOUDSDK_CONFIG"])
        shared.mkdir()
        (shared / "credentials.db").touch()
        with (
            patch(
                "subprocess.check_output",
                return_value="other@example.org\nfirst@example.org\n",
            ),
            patch("builtins.input", return_value="2"),
        ):
            self.invoke("account add personal")
        self.assertEqual(config.resolve().account, self.email)

    def test_read_only_commands_leave_new_customer_untouched(self):
        with (
            patch("dgcloud.config._context", return_value={}),
            patch("dgcloud.onboarding.run"),
        ):
            for cmd in (
                "init --plan",
                "init --json",
                "init --non-interactive",
                "doctor",
                "account list",
            ):
                self.invoke(cmd)
        self.assertFalse(accounts.root().exists())
        self.assertEqual(self.logins, 0)

    def test_wrong_credentials_cannot_replace_active_account(self):
        self.invoke("account add personal")
        self.email = "second@example.org"
        self.invoke("account add work")
        before = accounts.read()
        folder = accounts.directory(before["accounts"]["personal"])
        path = folder / "application_default_credentials.json"
        data = json.loads(path.read_text())
        data["account"] = self.email
        path.write_text(json.dumps(data))
        with self.assertRaises(config.ContextError):
            self.invoke("account switch personal")
        self.assertEqual(accounts.read(), before)

    def test_setup_reports_access_without_role_instructions(self):
        self.invoke("account add personal")
        with (
            patch("dgcloud.onboarding.Cloud"),
            patch(
                "dgcloud.onboarding.gcp_setup.initialize",
                return_value=[
                    {"name": "worker", "status": "error", "detail": "403", "fix": "IAM"}
                ],
            ),
            patch("dgcloud.onboarding._network", return_value=[]),
            redirect_stdout(io.StringIO()) as out,
        ):
            self.assertEqual(self.invoke("init"), 1)
            self.assertIn("owner", out.getvalue())
            self.assertNotIn("IAM", out.getvalue())
            self.assertNotIn("Worker access", out.getvalue())
