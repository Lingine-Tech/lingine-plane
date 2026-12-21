# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import accept
import release
from handoff import runtime


class AcceptanceTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.addCleanup(os.chdir, os.getcwd())
        os.chdir(tmp.name)
        self.base = Path("base.json")
        self.base.write_text('{"sha":"old"}')
        self.base.chmod(0o600)

    def test_freeze_survives_interruption_and_blocks_old_launcher(self):
        release.require_classic()
        with (
            patch.object(Path, "unlink", side_effect=OSError),
            self.assertRaises(OSError),
        ):
            accept.freeze("plan")
        with self.assertRaises(ValueError):
            release.require_classic()
        accept.freeze("plan")
        self.assertFalse(self.base.exists())
        self.assertEqual(
            Path("base.json.before-web-first").read_text(), '{"sha":"old"}'
        )
        with self.assertRaises(ValueError):
            accept.freeze("other")
        # A shallow CI checkout may lack APP. Exercise the classic prepare
        # path with its new fence deliberately removed.
        with (
            patch.object(release, "require_classic"),
            self.assertRaises(FileNotFoundError),
        ):
            release.Plane(Path.cwd()).prepare("unused", Path.cwd())
        self.assertFalse(self.base.exists())

    def test_changed_backup_never_overwritten(self):
        backup = Path("base.json.before-web-first")
        backup.write_text("different")
        with self.assertRaises(ValueError):
            accept.freeze("p")
        self.assertTrue(self.base.exists())
        self.assertEqual(backup.read_text(), "different")

    def test_migration_reentry_and_commit_loss(self):
        state = {"phase": "prepare"}
        with (
            patch.object(
                accept, "schema", side_effect=[{"applied": None}, TimeoutError]
            ),
            self.assertRaises(TimeoutError),
        ):
            accept.migrate({}, state)
        state = json.loads(accept.STATE.read_text())
        self.assertEqual(state["phase"], "intent")
        with patch.object(
            accept, "schema", return_value={"applied": "timestamp"}
        ) as run:
            accept.migrate({}, state)
            self.assertEqual(run.call_count, 1)
        with (
            patch.object(accept, "schema", return_value={"applied": "other"}),
            self.assertRaises(ValueError),
        ):
            accept.migrate({}, {"phase": "prepare"})

    def test_atomic_save_failure_keeps_previous(self):
        accept.save(accept.STATE, {"phase": "active"})
        with (
            patch.object(os, "replace", side_effect=OSError),
            self.assertRaises(OSError),
        ):
            accept.save(accept.STATE, {"phase": "fallback"})
        self.assertEqual(json.loads(accept.STATE.read_text())["phase"], "active")

    def test_only_new_lines_and_rotation(self):
        path = Path("test.log")
        path.write_text("plane.api.request old\n")
        with patch.object(runtime, "Path", return_value=path):
            offset = json.dumps(runtime.logs("offset"))
            with path.open("a") as f:
                f.write("plane.api.request new\n")
            self.assertEqual(runtime.logs("count", offset, "old"), 0)
            self.assertEqual(runtime.logs("count", offset, "new"), 1)
            path.rename("rotated")
            path.touch()
            with self.assertRaises(RuntimeError):
                runtime.logs("count", offset, "new")

    def test_wrong_route_and_duplicate(self):
        plan = {
            "host": "example.org",
            "old": {"container": "a"},
            "green": {"container": "b"},
        }
        for counts in ([1, 0], [0, 2], [0, 1]):
            with (
                patch.object(accept, "inside", side_effect=[[], [], *counts, *counts]),
                patch.object(accept, "request", return_value="ok"),
                patch.object(accept.time, "sleep"),
            ):
                if counts == [0, 1]:
                    self.assertEqual(
                        accept.probe(plan, ["old", "green"], "green", "/"), "ok"
                    )
                else:
                    with self.assertRaises(ValueError):
                        accept.probe(plan, ["old", "green"], "green", "/")

    def test_edge_and_private(self):
        key = Path("key").absolute()
        key.write_text("1" * 64)
        key.chmod(0o600)
        plan = {
            "repo": 123,
            "secret": str(key),
            "ca": "ca",
            "private_ip": "192.0.2.1",
            "private_port": 443,
        }
        responses = [(404, {"X-Plane-Hook-Denied": "edge"}, b"")] * 5 + [
            (code, {}, b"") for code in [404, 403, 204]
        ]
        with patch.object(accept, "probe", side_effect=responses) as p:
            accept.hooks(plan, [], True)
            self.assertEqual(p.call_count, 8)
        with (
            patch.object(accept, "probe", return_value=(404, {}, b"")),
            self.assertRaises(ValueError),
        ):
            accept.hooks(plan, [], True)

    def test_web_only_and_fatal_logs(self):
        for log in [
            b"api entered RUNNING state\nproxy entered RUNNING state",
            b"entered FATAL state",
        ]:
            result = subprocess.CalledProcessError(
                3,
                "ctl",
                output=b"api RUNNING\nproxy RUNNING\nworker STOPPED\nbeat STOPPED",
            )
            with patch.object(accept, "execute", side_effect=[log, result]):
                if b"FATAL" in log:
                    with self.assertRaises(ValueError):
                        accept.supervisor("cid", False, False)
                else:
                    accept.supervisor("cid", False, False)

    def test_background_duplicate_consumer(self):
        plan = {
            "green": {"container": "id"},
            "queues": ["celery"],
            "rabbit": "broker",
            "vhost": "lab",
        }
        checks = [
            {"ok": "pong"},
            ["plane.bgtasks.cycle_schedule_task.process_cycle_schedules"],
            [{"name": "celery"}],
        ]
        for count in [1, 2]:
            with (
                patch.object(
                    accept, "inspect", return_value={"Config": {"Hostname": "web"}}
                ),
                patch.object(
                    accept,
                    "execute",
                    side_effect=[json.dumps({"celery@web": r}) for r in checks],
                ),
                patch.object(
                    release, "run", return_value=f"celery 0 0 {count}".encode()
                ),
            ):
                if count == 1:
                    accept.background(plan, "green")
                else:
                    with self.assertRaises(ValueError):
                        accept.background(plan, "green")

    def test_snapshot_rejects_drift(self):
        spec = {"container": "cid", "id": "digest", "image": "tag", "port": 8302}
        item = {
            "Id": "cid",
            "Image": "digest",
            "Config": {"Image": "tag"},
            "RestartCount": 0,
            "State": {"Status": "running", "StartedAt": "start", "OOMKilled": False},
            "NetworkSettings": {
                "Ports": {"80/tcp": [{"HostIp": "127.0.0.1", "HostPort": "8302"}]}
            },
        }
        with (
            patch.object(release, "run", return_value=b"digest"),
            patch.object(accept, "inspect", return_value=item),
        ):
            self.assertEqual(accept.snapshot(spec), ["cid", "start", "digest"])
            for delta in (
                {"Image": "moved"},
                {"RestartCount": 1},
                {"Id": "other"},
                {"Config": {"Image": "wrong"}},
            ):
                with patch.dict(item, delta), self.assertRaises(ValueError):
                    accept.snapshot(spec)
            with self.assertRaises(ValueError):
                accept.snapshot({**spec, "port": 8300})

    def test_staged_acceptance_and_failed_rollback(self):
        self.base.write_text(json.dumps({"image": "old", "id": "base"}))
        plan = {
            "host": "example.org",
            "proxy": 8301,
            "route_header": "Route",
            "queues": ["celery"],
            "tool_sha": "tool",
        }
        for i, name in enumerate(accept.ROLES):
            plan[name] = {
                "image": name,
                "container": str(i) * 64,
                "id": "sha256:" + str(i) * 64,
                "port": 9000 + i,
                "route": name,
                "assets": {},
            }
        for name in ("backup", "rehearsal"):
            Path(name).write_text(name)
            plan[name] = {"file": name, "sha256": accept.SHA(name.encode())}

        def verify(plan, state, source, phase):
            state["starts"] = dict.fromkeys(accept.ROLES, "start")

        with (
            patch.object(accept, "source_evidence", return_value={}),
            patch.object(release, "run", return_value=b"base"),
            patch.object(accept, "verify", side_effect=verify),
            patch.object(accept, "snapshot", return_value="start"),
            patch.object(
                accept,
                "schema",
                side_effect=[{"applied": x} for x in [None, None]]
                + [{"before": None, "applied": "tx"}]
                + [{"applied": "tx"}] * 9,
            ),
        ):
            accept.accept(plan, "prepare")
            with self.assertRaises(ValueError):
                accept.accept(plan, "active")
            for phase in ("migrate", "migrate", "web", "routed", "active", "active"):
                accept.accept(plan, phase)
            old = accept.STATE.read_bytes()
            with (
                patch.object(accept, "verify", side_effect=ValueError),
                self.assertRaises(ValueError),
            ):
                accept.accept(plan, "fallback")
            self.assertEqual(accept.STATE.read_bytes(), old)
            accept.accept(plan, "fallback")
            saved = json.loads(accept.STATE.read_text())
            self.assertEqual(saved["baseline"], saved["current"])
            self.assertEqual(
                [x["role"] for x in saved["history"]], ["green", "fallback"]
            )
            self.assertEqual(saved["migration_evidence"]["recorded"], "tx")

    def test_wrong_process_or_assets(self):
        roles = {name: [1] for name in ("gunicorn", "supervisord", "caddy")}
        roles.update(worker=[], beat=[])
        assets = dict.fromkeys(
            ("/app/web", "/app/admin", "plane/static-assets/collected-static"), "a"
        )
        source = dict.fromkeys(
            (
                "manage.py",
                "templates",
                "migrations_lockfile.txt",
                "/app/start.sh",
                "/etc/supervisor/conf.d/supervisor.conf",
                "fallback",
            ),
            "hash",
        )
        source["apple_double"] = {}
        source["inventory"] = {"fallback": "full"}
        result = dict(source, roles=roles, backend="hash", inventory="full", **assets)

        def check():
            accept.compare_runtime(
                result, {"assets": assets}, source, "fallback", "green"
            )

        check()
        for change in (
            {"backend": "green"},
            {"inventory": "changed"},
            {"apple_double": {"extra": "hash"}},
            {"roles": dict(roles, beat=[2])},
            {"migrations_lockfile.txt": "stale"},
            {"/app/admin": "wrong"},
        ):
            with patch.dict(result, change), self.assertRaises(ValueError):
                check()


class InventoryTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)
        self.root = self.folder / "plane"
        for key in runtime.SIDECARS - runtime.DIRECTORY_SIDECARS:
            path = self.root / key
            path.parent.mkdir(parents=True, exist_ok=True)
            path.with_name(path.name[2:]).write_bytes(b"pass\n")
        # Synthetic opaque value. Never embed a deployment digest or payload.
        self.data = (
            bytes.fromhex("0005160700020000")
            + b"Mac OS X        "
            + bytes.fromhex(
                "0002 00000009 00000032 00000071 00000002 000000a3 00000000"
            )
            + bytes(34)
            + b"ATTR"
            + bytes.fromhex("00000000 000000a3 00000098 0000000b")
            + bytes(14)
            + bytes.fromhex("0001 00000098 0000000b 0000 15")
            + b"com.apple.provenance\0"
            + bytes(range(11))
        )
        self.group = dict.fromkeys(runtime.SIDECARS, accept.SHA(self.data))
        self.path = self.root / min(runtime.SIDECARS)

    def populate(self):
        for key in self.group:
            (self.root / key).write_bytes(self.data)

    def test_clean_and_complete_inventory(self):
        clean = runtime.inventory(self.root, "green", {})
        self.assertEqual(len(clean), 4)
        for role in accept.ROLES:
            self.assertEqual(accept.expected_inventory(self.root, role, {}), clean)
        for role in ("old", "fallback"):
            expected = accept.expected_inventory(self.root, role, self.group)
            self.assertEqual(expected, {**clean, **self.group})
            self.assertEqual(len(expected), 12)
            self.assertEqual(
                runtime.python_digest(expected),
                runtime.digest(
                    {
                        **clean,
                        **{k: v for k, v in self.group.items() if k.endswith(".py")},
                    }
                ),
            )
            self.assertNotEqual(
                runtime.python_digest(expected), runtime.digest(expected)
            )
            with self.assertRaises(RuntimeError):
                runtime.inventory(self.root, role, self.group)
        self.populate()
        for role in ("old", "fallback"):
            self.assertEqual(runtime.inventory(self.root, role, self.group), expected)
            with self.assertRaises(RuntimeError):
                runtime.inventory(self.root, role, {})
            with self.assertRaises(RuntimeError):
                accept.expected_inventory(self.root, role, self.group)
        for group in ({}, self.group):
            with self.assertRaises(RuntimeError):
                runtime.inventory(self.root, "green", group)
        (self.root / "extra.py").write_text("pass")
        self.assertNotEqual(runtime.inventory(self.root, "old", self.group), expected)

    def test_reject_mutation_partial_extra_and_links(self):
        self.populate()

        def reject():
            with self.assertRaises(RuntimeError):
                runtime.inventory(self.root, "fallback", self.group)

        self.path.write_bytes(self.data[:-1] + b"X")
        reject()
        self.path.unlink()
        reject()
        origin = self.folder / "other"
        origin.write_bytes(self.data)
        self.path.symlink_to(origin)
        reject()
        self.path.unlink()
        os.link(origin, self.path)
        reject()
        self.path.unlink()
        self.path.write_bytes(self.data)
        (self.root / "._unknown.py").write_bytes(self.data)
        reject()

    def test_directory_targets_and_ancestors(self):
        for target in ("api/middleware", "api", "settings", "authentication"):
            path = self.root / target
            moved = self.folder / "original"
            path.rename(moved)
            for kind in ("missing", "file", "symlink"):
                if kind == "file":
                    path.write_text("not a directory")
                if kind == "symlink":
                    path.symlink_to(moved, target_is_directory=True)
                with (
                    self.subTest(target=target, kind=kind),
                    self.assertRaises((RuntimeError, OSError)),
                ):
                    accept.expected_inventory(self.root, "old", self.group)
                if kind != "missing":
                    path.unlink()
            moved.rename(path)
        self.populate()
        path = self.root / "api"
        path.rename(self.folder / "original")
        path.symlink_to(self.folder / "original", target_is_directory=True)
        with self.assertRaises(RuntimeError):
            runtime.inventory(self.root, "fallback", self.group)

    def test_exact_eight_only(self):
        self.assertEqual(len(self.group), 8)
        self.populate()
        for key in self.group:
            partial = self.group.copy()
            partial.pop(key)
            with self.assertRaises(RuntimeError):
                runtime.inventory(self.root, "old", partial)
            path = self.root / key
            path.unlink()
            with self.assertRaises(RuntimeError):
                runtime.inventory(self.root, "old", self.group)
            path.write_bytes(self.data)
        four = {k: v for k, v in self.group.items() if k.endswith(".py")}
        with self.assertRaises(RuntimeError):
            runtime.inventory(self.root, "old", four)
        (self.root / "._extra").write_bytes(self.data)
        with self.assertRaises(RuntimeError):
            runtime.inventory(self.root, "old", self.group)

    def test_invalid_structure_even_with_matching_hash(self):
        for offset in (
            0,
            5,
            9,
            25,
            29,
            33,
            37,
            41,
            45,
            49,
            55,
            84,
            99,
            103,
            119,
            123,
            127,
            130,
            141,
            151,
        ):
            data = bytearray(self.data)
            data[offset] ^= 1
            with self.subTest(offset=offset), self.assertRaises(RuntimeError):
                runtime.provenance(data)
        for malformed in (self.data[:-1], self.data + b"X", self.data[:8] + bytes(155)):
            for key in self.group:
                (self.root / key).write_bytes(malformed)
            with self.assertRaises(RuntimeError):
                runtime.inventory(
                    self.root, "old", dict.fromkeys(self.group, accept.SHA(malformed))
                )

    def test_manifest_pin_and_image_pair(self):
        path = self.folder / "approved.json"
        pair = {"old": "sha256:" + "1" * 64, "fallback": "sha256:" + "2" * 64}
        plan = {k: {"id": v} for k, v in pair.items()}
        self.assertEqual(accept.approved_group(plan), {})

        def pin(group):
            path.write_text(json.dumps({"images": pair, "files": group}))
            path.chmod(0o600)
            plan["apple_double"] = {
                "file": str(path),
                "sha256": accept.SHA(path.read_bytes()),
            }

        pin(self.group)
        # Simulate root ownership on non-root test runners.
        real = Path.lstat

        def owned(p):
            info = list(real(p))
            info[4] = 0
            return os.stat_result(info)

        with patch.object(Path, "lstat", owned):
            self.assertEqual(accept.approved_group(plan), self.group)
            with patch.dict(plan["old"], id="wrong"), self.assertRaises(ValueError):
                accept.approved_group(plan)
            path.write_bytes(b"{}")
            with self.assertRaises(ValueError):
                accept.approved_group(plan)
            key = next(iter(self.group))
            for group in (
                {},
                {key: self.group[key]},
                {**self.group, key: "a" * 64},
                {**self.group, "extra.py": "a" * 64},
                dict.fromkeys(self.group, "abcd"),
            ):
                pin(group)
                with self.assertRaises((RuntimeError, ValueError)):
                    accept.approved_group(plan)
            pin(self.group)
            path.chmod(0o644)
            with self.assertRaises(ValueError):
                accept.approved_group(plan)
        with self.assertRaises(ValueError):
            json.loads(
                '{"files":{}, "files":{}}', object_pairs_hook=accept.unique_fields
            )
