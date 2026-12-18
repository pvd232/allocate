"""Exercise bucket routing, creation, worker grants and deletion offline."""

import io
import unittest
from contextlib import redirect_stdout
from unittest.mock import Mock

from dgcloud import buckets, project
from dgcloud.cli import parse_cli
from tests.test_project import STORE


class BucketTests(unittest.TestCase):
    def setUp(self):
        self.cloud = Mock(
            project="demo-project",
            account="me@example.org",
            service_account="worker@example.org",
        )
        self.name = buckets.default(self.cloud)
        self.info = dict(
            STORE, name=self.name, labels=buckets.labels(self.cloud), metageneration="3"
        )
        self.number = {"projectNumber": "456"}

    def run_cli(self, *words):
        _, args = parse_cli(["bucket", *words])
        with redirect_stdout(io.StringIO()) as out:
            buckets.run(self.cloud, args)
        return out.getvalue()

    def test_scope(self):
        self.cloud.call.side_effect = [
            STORE,
            self.number,
            STORE,
            {"projectNumber": "999"},
        ]
        self.assertEqual(buckets.select(self.cloud, STORE["name"]), STORE["name"])
        self.assertEqual(buckets.select(self.cloud, STORE["name"]), self.name)
        self.cloud.account = "you@example.org"
        self.assertNotEqual(buckets.default(self.cloud), self.name)
        self.cloud.account = "me@example.org"
        self.cloud.project = "other-project"
        self.assertNotEqual(buckets.default(self.cloud), self.name)

    def test_create_and_repair(self):
        policy = {
            "etag": "v1",
            "bindings": [
                {
                    "role": "roles/storage.objectUser",
                    "members": ["user:other@example.org"],
                }
            ],
        }
        self.cloud.call.side_effect = [
            self.number,
            None,
            {},
            self.info,
            policy,
            {},
            self.info,
            self.info,
            self.number,
            policy,
            self.info,
        ]
        self.run_cli("create", "--plan")
        self.cloud.call.assert_not_called()
        self.run_cli("create")
        calls = self.cloud.call.call_args_list
        self.assertEqual(
            calls[2].args[0:2], (project.STORAGE + "?project=demo-project", "POST")
        )
        self.assertEqual(calls[2].args[2]["labels"], self.info["labels"])
        self.assertEqual(
            calls[5].args, (project.STORAGE + "/" + self.name + "/iam", "PUT", policy)
        )
        self.assertIn("user:other@example.org", policy["bindings"][0]["members"])
        for binding in policy["bindings"]:
            self.assertIn("serviceAccount:worker@example.org", binding["members"])
        self.run_cli("update")
        self.assertEqual(self.cloud.call.call_count, 11)

    def test_expiry_only_changes_own_recovery_prefix(self):
        other = {
            "action": {"type": "Delete"},
            "condition": {"age": 90, "matchesPrefix": ["other/"]},
        }
        info = dict(self.info, lifecycle={"rule": [other]})
        buckets.expire_saves(self.cloud, info)
        url, method, body = self.cloud.call.call_args.args
        self.assertTrue(url.endswith("?ifMetagenerationMatch=3"))
        self.assertEqual(method, "PATCH")
        self.assertEqual(
            body["lifecycle"]["rule"],
            [
                other,
                {
                    "action": {"type": "Delete"},
                    "condition": {
                        "age": 30,
                        "matchesPrefix": [
                            f"allocate/recovery/{self.info['labels']['owner']}/"
                        ],
                    },
                },
            ],
        )
        buckets.expire_saves(self.cloud, info | body)
        self.cloud.call.assert_called_once()

    def test_read_and_delete(self):
        other = dict(self.info, name="other-bucket", labels={})
        self.cloud.call.side_effect = [
            {"items": [self.info, other]},
            self.info,
            self.number,
            other,
            self.number,
            self.info,
            self.number,
            {"items": [{}]},
            self.info,
            self.number,
            {},
            self.info,
            self.number,
            {},
            None,
        ]
        self.assertEqual(self.run_cli().strip(), "gs://" + self.name)
        self.assertIn(self.name, self.run_cli("inspect"))
        with self.assertRaisesRegex(ValueError, "unmanaged"):
            self.run_cli("delete", "other-bucket")
        with self.assertRaisesRegex(ValueError, "contains data"):
            self.run_cli("delete", self.name)
        self.assertIn("Would delete", self.run_cli("delete", self.name, "--plan"))
        self.assertIn("Deleted", self.run_cli("delete", self.name))
        self.cloud.call.assert_called_with(
            project.STORAGE + "/" + self.name + "?ifMetagenerationMatch=3", "DELETE"
        )
