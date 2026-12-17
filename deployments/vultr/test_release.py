# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

import unittest
from unittest.mock import patch

import release


class ReleaseTests(unittest.TestCase):
    def setUp(self):
        self.sha = "a" * 40
        self.run = {
            "repository": {"full_name": release.REPO},
            "head_repository": {"full_name": release.REPO},
            "head_sha": self.sha,
            "head_branch": "production",
            "path": release.WORKFLOW,
            "event": "push",
            "status": "in_progress",
        }
        self.jobs = [{"name": "verify", "conclusion": "success"}]
        self.head = self.sha
        self.actions = []
        mock = patch("release.download", return_value="source")
        self.download = mock.start()
        self.addCleanup(mock.stop)

    def api(self, path):
        return {
            "actions/runs/42": self.run,
            "actions/runs/42/jobs": {"jobs": self.jobs},
            "git/ref/heads/production": {"object": {"sha": self.head}},
        }[path]

    def deploy(self, fail=None, supersede=False):
        def adapter(action, sha, source):
            self.assertEqual((sha, source), (self.sha, "source"))
            self.actions.append(action)
            if action == fail:
                raise RuntimeError
            if supersede:
                self.head = "b" * 40

        release.release(self.api, self.sha, "42", None, adapter)

    def test_command(self):
        command = f"deploy {self.sha} 42"
        self.assertEqual(release.parse(command), (self.sha, "42"))
        for bad in [
            "",
            "deploy main 42",
            command + "; exit",
            command + "\n",
            command + " extra",
        ]:
            with self.assertRaises(ValueError):
                release.parse(bad)

    def test_reject_unverified(self):
        for key, value in [
            ("head_branch", "main"),
            ("event", "pull_request"),
            ("path", "other"),
            ("head_sha", "b" * 40),
            ("status", "completed"),
            ("head_repository", {"full_name": "other/repo"}),
        ]:
            with patch.dict(self.run, {key: value}), self.assertRaises(ValueError):
                self.deploy()
        self.jobs[0]["conclusion"] = "failure"
        with self.assertRaises(ValueError):
            self.deploy()
        self.download.assert_not_called()

    def test_superseded(self):
        self.deploy(supersede=True)
        self.deploy()
        self.assertEqual(self.actions, ["prepare"])
        self.download.assert_called_once()

    def test_success(self):
        self.deploy()
        self.assertEqual(self.actions, ["prepare", "activate", "check", "commit"])

    def test_failures(self):
        for stage in ["prepare", "activate", "check", "commit"]:
            self.actions.clear()
            with self.assertRaises(RuntimeError):
                self.deploy(fail=stage)
            self.assertEqual(
                self.actions[-1], "prepare" if stage == "prepare" else "rollback"
            )


class PlaneTests(unittest.TestCase):
    def setUp(self):
        import tempfile
        from pathlib import Path

        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def test_component_plan(self):
        base = release.manifest(self.root)
        for path, expected in [
            ("deployments/vultr/release.py", []),
            ("apps/api/plane/authentication/feishu.py", ["api"]),
            ("apps/api/templates/login.html", ["api"]),
            ("apps/web/button.tsx", ["web"]),
            ("apps/admin/index.tsx", ["admin"]),
            ("packages/shared/foo.ts", ["web", "admin"]),
        ]:
            file = self.root / path
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_text("change")
            self.assertEqual(
                release.changed(base, release.manifest(self.root)), expected
            )
            file.unlink()
        for path in [
            "apps/api/plane/db/migrations/0131_new.py",
            "apps/api/uv.lock",
            "apps/proxy/Caddyfile",
        ]:
            file = self.root / path
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_text("change")
            with self.assertRaises(ValueError):
                release.changed(base, release.manifest(self.root))
            file.unlink()

    def test_switch_and_rollback(self):
        plane = release.Plane(self.root)
        plane.before = "running"
        plane.old = b"PLANE_IMAGE=old\nOTHER=kept\n"
        plane.previous = "old"
        plane.image = "new"
        plane.candidate = plane.old.replace(b"old", b"new")
        plane.env.write_bytes(plane.old)
        with (
            patch.object(plane, "container", return_value=plane.before),
            patch.object(plane, "up") as up,
            patch.object(plane, "health") as health,
            patch("release.atomic", wraps=release.atomic) as write,
        ):
            plane.env.write_bytes(b"drift")
            with self.assertRaises(ValueError):
                plane.activate()
            write.assert_not_called()
            plane.env.write_bytes(plane.old)
            plane.image = "old"
            plane.activate()
            up.assert_not_called()
            plane.image = "new"
            with patch("release.Path", return_value=self.root / "previous.env"):
                plane.activate()
            self.assertEqual(plane.env.read_bytes(), plane.candidate)
            plane.rollback()
            self.assertEqual(plane.env.read_bytes(), plane.old)
            self.assertEqual(up.call_count, 2)
            health.assert_called_once_with("old")
