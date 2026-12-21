# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.


import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import accept
import check_receiver as check


class ReceiverTests(unittest.TestCase):
    def test_binding(self):
        config = {"link_only": True, "repos": {"1": {"webhook": "repository"}}}
        self.assertEqual(check.binding({"p": config}, "p", 1), config["repos"]["1"])
        for change in (
            {"link_only": "true"},
            {"link_only": False},
            {"enable_delegation": True},
            {"repos": {"1": {"installation": 1}}},
        ):
            with patch.dict(config, change), self.assertRaises(ValueError):
                check.binding({"p": config}, "p", 1)
        with self.assertRaises(KeyError):
            check.binding({"p": config}, "p", 2)

    def test_private_target_and_outage(self):
        with tempfile.TemporaryDirectory() as d:
            key = Path(d) / "key"
            key.write_text("x" * 64)
            key.chmod(0o600)
            plan = {
                "secret": str(key),
                "repo": "1",
                "private_ip": "10.0.0.1",
                "private_port": 18443,
                "ca": "file",
            }
            live = ("green", "fallback", "receiver")
            edge = (404, {"X-Plane-Hook-Denied": "edge"}, b"")
            for args, codes, target in (
                ({}, [403, 204], "green"),
                ({"private_target": "receiver"}, [403, 204], "receiver"),
                ({"private_target": "receiver", "unavailable": True}, [502, 503], None),
            ):
                with patch.object(
                    accept,
                    "probe",
                    side_effect=[edge] * 6 + [(c, {}, b"") for c in codes],
                ) as probe:
                    accept.hooks(plan, live, True, **args)
                    self.assertEqual(
                        [c.args[2] for c in probe.call_args_list],
                        [None] * 6 + [target, target],
                    )
            with (
                patch.object(
                    accept, "probe", side_effect=[edge] * 6 + [(403, {}, b"")]
                ),
                self.assertRaises(ValueError),
            ):
                accept.hooks(
                    plan, live, True, private_target="receiver", unavailable=True
                )

    def test_real_count_rejects_old_duplicate_and_fallback(self):
        live = ("green", "fallback", "receiver")
        plan = {k: {"container": k} for k in live}
        plan["host"] = "test.invalid"
        for counts in ([1, 0, 0], [1, 0, 1], [0, 1, 0], [0, 0, 2], [0, 0, 1]):
            with (
                patch.object(
                    accept, "inside", side_effect=[[], [], [], *counts, *counts]
                ),
                patch.object(accept, "request", return_value="ok"),
                patch.object(accept.time, "sleep"),
            ):
                if counts[-1] == 1 and not sum(counts[:2]):
                    self.assertEqual(accept.probe(plan, live, "receiver", "/"), "ok")
                else:
                    with self.assertRaises(ValueError):
                        accept.probe(plan, live, "receiver", "/")

    def test_receiver_snapshot(self):
        spec = {"id": "sha256:" + "1" * 64, "image": "candidate", "container": "2" * 64}
        green = {"id": "sha256:" + "3" * 64}
        item = {
            "Id": spec["container"],
            "Image": spec["id"],
            "State": {
                "Status": "running",
                "OOMKilled": False,
                "Paused": False,
                "StartedAt": "start",
            },
            "Config": {"Image": "candidate"},
            "RestartCount": 0,
            "HostConfig": {"NetworkMode": "lab"},
            "NetworkSettings": {"Ports": {}},
            "Mounts": [],
        }
        images = [
            {"RootFS": {"Layers": ["base"]}},
            {"Id": spec["id"], "RootFS": {"Layers": ["base", "delta"]}},
        ]
        with (
            patch.object(accept, "inspect", return_value=item),
            patch.object(
                accept.release, "run", side_effect=lambda *args: json.dumps(images)
            ),
        ):
            self.assertEqual(check.receiver_snapshot(spec, green)[1], "start")
            for change in (
                {"RestartCount": 1},
                {"Image": "other"},
                {"Mounts": [{"Destination": "/app/backend/plane"}]},
                {"HostConfig": {"NetworkMode": "host"}},
            ):
                with patch.dict(item, change), self.assertRaises(ValueError):
                    check.receiver_snapshot(spec, green)
            ports = item["NetworkSettings"]["Ports"]
            ports.update(
                {
                    "80/tcp": None,
                    "8304/tcp": [{"HostIp": "127.0.0.1", "HostPort": "8304"}],
                }
            )
            with self.assertRaises(ValueError):
                check.receiver_snapshot(spec, green)
            spec["port"] = 8304
            self.assertEqual(check.receiver_snapshot(spec, green)[1], "start")
            for change in (
                {"HostIp": "0.0.0.0"},
                {"HostIp": "::"},
                {"HostPort": "8305"},
            ):
                with (
                    patch.dict(ports["8304/tcp"][0], change),
                    self.assertRaises(ValueError),
                ):
                    check.receiver_snapshot(spec, green)
            with (
                patch.dict(ports, {"80/tcp": ports["8304/tcp"]}),
                self.assertRaises(ValueError),
            ):
                check.receiver_snapshot(spec, green)
            images[1]["RootFS"]["Layers"] = ["other"]
            with self.assertRaises(ValueError):
                check.receiver_snapshot(spec, green)

    def test_wrong_database_or_disabled_flag(self):
        spec = {"container": "receiver", "project": "p"}
        plan = {"green": {"container": "green"}, "repo": 1}
        state = {
            "identity": "db",
            "runtime_identity": "env",
            "applied": "tx",
            "migration_evidence": {"recorded": "tx"},
            "web_pids": {"green": {"gunicorn": [10]}},
        }
        roles = {
            "gunicorn": [1],
            "worker": [],
            "beat": [],
            "supervisord": [],
            "caddy": [],
        }
        green = {"runtime": "env", "applied": "tx", "identity": "db"}
        repo = {"webhook": "repository", "name": "example/repo"}
        for flag, identity in ((True, "db"), (False, "db"), (True, "other")):
            config = {"p": {"link_only": flag, "repos": {"1": repo}}}
            payload = json.dumps(
                ["expected", config, {**green, "identity": identity}]
            ).encode()
            with (
                patch.object(accept, "inside", side_effect=[roles, green]),
                patch.object(
                    accept,
                    "execute",
                    side_effect=[payload, check.runtime.digest(repo).encode()],
                ),
            ):
                if flag and identity == "db":
                    self.assertEqual(
                        check.receiver_evidence(plan, spec, state, "expected"), repo
                    )
                else:
                    with self.assertRaises(ValueError):
                        check.receiver_evidence(plan, spec, state, "expected")
