# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Exercise the exact stdin migrator on disposable PostgreSQL and Valkey."""

import json
import secrets
import shutil
import subprocess
import sys
import tempfile
from contextlib import ExitStack
from pathlib import Path

import psycopg

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[2] / "apps/api/tools"))
from rehearse_upgrade import API, infrastructure


def main():
    if (API / ".env").exists() or not __debug__:
        raise RuntimeError("Use clean source with assertions enabled")
    with ExitStack() as stack:
        folder = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        old = folder / "apps/api"
        archive = subprocess.check_output(
            ["git", "archive", "e54fc192b9b51763b80f9ca7a03848c34fc0e28d", "apps/api"],
            cwd=API.parents[1],
        )
        subprocess.run(["tar", "-x", "-C", folder], input=archive, check=True)
        compat = folder / "compat"
        shutil.copytree(old, compat)
        for name in (
            "plane/db/models/__init__.py",
            "plane/db/models/development.py",
            "plane/db/migrations/0131_development.py",
            "migrations_lockfile.txt",
        ):
            shutil.copyfile(API / name, compat / name)
        _, env = infrastructure(stack)
        subprocess.run(
            [sys.executable, "manage.py", "migrate", "--noinput", "-v", "0"],
            cwd=old,
            env=env,
            check=True,
        )
        env["PGOPTIONS"] = "-c lock_timeout=2s -c statement_timeout=30s"
        marker = secrets.token_hex(24)

        def probe(path, mode, identity="", fail=False):
            r = subprocess.run(
                [sys.executable, "-", mode, marker, identity],
                cwd=path,
                check=False,
                input=(HERE / "schema.py").read_bytes(),
                env=env,
                capture_output=True,
            )
            if fail:
                assert (
                    r.returncode and b"Schema or identity invariant failed" in r.stderr
                )
                return
            if r.returncode:
                raise RuntimeError(r.stderr.decode()[-1500:])
            return json.loads(r.stdout.splitlines()[-1])

        before = probe(API, "seed")
        assert before == probe(old, "legacy") == probe(compat, "read")
        probe(API, "apply", "wrong", True)
        assert before == probe(API, "read")
        with psycopg.connect(env["DATABASE_URL"]) as db:
            db.execute("LOCK TABLE projects IN SHARE MODE")
            blocked = subprocess.run(
                [sys.executable, "-", "apply", marker, before["identity"]],
                cwd=API,
                env=env,
                input=(HERE / "schema.py").read_bytes(),
                capture_output=True,
                check=False,
                timeout=30,
            )
            assert blocked.returncode and b"lock timeout" in blocked.stderr
        assert before == probe(API, "read")
        applied = probe(API, "apply", before["identity"])["applied"]
        assert (
            applied
            and probe(API, "read")["applied"]
            == probe(compat, "read")["applied"]
            == applied
        )
        probe(API, "apply", before["identity"], True)
        assert probe(old, "legacy") == before
        subprocess.run(
            [
                sys.executable,
                "manage.py",
                "shell",
                "-c",
                f"from django.core.cache import cache; cache.delete('{marker}:transaction')",
            ],
            env=env,
            cwd=API,
            check=True,
        )
        probe(API, "read", fail=True)
        marker = secrets.token_hex(24)
        for path, mode in ((API, "renew"), (compat, "read")):
            result = subprocess.run(
                [
                    sys.executable,
                    "-",
                    mode,
                    marker,
                    before["identity"],
                    json.dumps(applied),
                ],
                cwd=path,
                env=env,
                input=(HERE / "schema.py").read_bytes(),
                capture_output=True,
                check=True,
            )
            assert json.loads(result.stdout.splitlines()[-1])["applied"] == applied
        print("Verified 0131, legacy, compatibility and failed proof recovery")


if __name__ == "__main__":
    main()
