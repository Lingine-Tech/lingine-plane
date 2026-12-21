# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Container-side evidence. Never return request logs or environment values."""

import hashlib
import importlib.metadata
import json
import os
import sys
from pathlib import Path


def require(ok):
    if not ok:
        raise RuntimeError("Unexpected container evidence")


def files(root):
    root = Path(root)
    result = {}
    for path in sorted(root.rglob("*")):
        if path.is_file() and "__pycache__" not in path.parts and path.suffix != ".pyc":
            result[str(path.relative_to(root))] = hashlib.sha256(
                path.read_bytes()
            ).hexdigest()
    require(result)
    return result


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def processes():
    result = {}
    for entry in Path("/proc").glob("[0-9]*"):
        try:
            args = [
                Path(x).name
                for x in (entry / "cmdline").read_bytes().decode().split("\0")
                if x
            ]
            if not args:
                continue
            role = next(
                (
                    x
                    for x in ["gunicorn", "supervisord", "caddy", "celery"]
                    if x in args[:2]
                ),
                None,
            )
            if role == "celery":
                role = next((x for x in ["worker", "beat"] if x in args), None)
            if role:
                result[int(entry.name)] = (
                    role,
                    int((entry / "stat").read_text().rsplit(") ", 1)[1].split()[1]),
                )
        except FileNotFoundError:
            continue
    return {
        role: [
            pid
            for pid, (name, parent) in result.items()
            if name == role and result.get(parent, (None,))[0] != role
        ]
        for role in ("gunicorn", "supervisord", "caddy", "worker", "beat")
    }


def runtime(legacy):
    roles = processes()
    (api,) = roles["gunicorn"]
    env = dict(
        x.split(b"=", 1)
        for x in Path(f"/proc/{api}/environ").read_bytes().split(b"\0")
        if b"=" in x
    )
    keys = "SECRET_KEY DATABASE_URL REDIS_URL AMQP_URL WEB_URL FEISHU_APP_ID FEISHU_APP_SECRET FEISHU_WORKSPACE_SLUG FEISHU_LOGIN_MAP FEISHU_TENANT_KEY FEISHU_LOGIN_ENABLED FEISHU_JIT_ENABLED LINGINE_PUBLIC_KEY COOKIE_DOMAIN"
    require(
        all(
            env.get(k)
            for k in (b"SECRET_KEY", b"DATABASE_URL", b"REDIS_URL", b"AMQP_URL")
        )
    )
    identity = digest([env.get(k.encode(), b"").hex() for k in keys.split()])
    evidence = {
        "roles": roles,
        "identity": identity,
        "packages": digest(
            sorted((p.name, p.version) for p in importlib.metadata.distributions())
        ),
    }
    evidence["backend"] = digest(
        {
            str(p.relative_to("plane")): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in Path("plane").rglob("*.py")
        }
    )
    evidence["manage.py"] = hashlib.sha256(Path("manage.py").read_bytes()).hexdigest()
    evidence["templates"] = digest(files("templates"))
    if not legacy:
        require(roles["supervisord"] == [1])
        for path in (
            "migrations_lockfile.txt",
            "/app/start.sh",
            "/etc/supervisor/conf.d/supervisor.conf",
        ):
            evidence[path] = hashlib.sha256(Path(path).read_bytes()).hexdigest()
        for folder in (
            "/app/web",
            "/app/admin",
            "plane/static-assets/collected-static",
        ):
            evidence[folder] = digest(files(folder))
    return evidence


def logs(mode, cursor=None, token=None):
    path = Path("/app/logs/error/api.err.log")
    with path.open("rb") as stream:
        info = os.fstat(stream.fileno())
        if mode == "offset":
            return [info.st_dev, info.st_ino, info.st_size]
        dev, ino, size = json.loads(cursor)
        require((dev, ino) == (info.st_dev, info.st_ino) and info.st_size >= size)
        stream.seek(size)
        count = sum(
            token.encode() in line and b"plane.api.request" in line for line in stream
        )
        require(path.stat().st_ino == ino)
        return count


if __name__ == "__main__":
    op = sys.argv[1]
    if op == "assets":
        print(
            json.dumps(
                {
                    p: digest(files(p))
                    for p in (
                        "/app/web",
                        "/app/admin",
                        "plane/static-assets/collected-static",
                    )
                }
            )
        )
    else:
        print(
            json.dumps(
                processes()
                if op == "processes"
                else runtime(op == "old")
                if op in ("old", "new")
                else logs(*sys.argv[1:])
            )
        )
