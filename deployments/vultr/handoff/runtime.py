# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Container-side evidence. Never return request logs or environment values."""

import hashlib
import importlib.metadata
import json
import os
import re
import stat
import struct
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


DIRECTORY_SIDECARS = frozenset(
    ("._api", "._authentication", "._settings", "api/._middleware")
)
SIDECARS = DIRECTORY_SIDECARS | frozenset(
    (
        "api/middleware/._api_authentication.py",
        "authentication/._feishu.py",
        "authentication/._urls.py",
        "settings/._common.py",
    )
)


def validate_group(role, approved):
    require(role in ("old", "green", "fallback") and type(approved) is dict)
    if approved:
        require(role in ("old", "fallback") and set(approved) == SIDECARS)
        require(
            all(
                isinstance(v, str) and re.fullmatch("[0-9a-f]{64}", v)
                for v in approved.values()
            )
        )
        require(len(set(approved.values())) == 1)


def provenance(data):
    # The only supported AppleDouble v2 layout has a 32-byte empty FinderInfo,
    # a single tightly packed extended attribute and an empty resource fork.
    require(len(data) == 163)
    require(
        struct.unpack_from(">II16sH", data)
        == (0x00051607, 0x00020000, b"Mac OS X        ", 2)
    )
    require(struct.unpack_from(">6I", data, 26) == (9, 50, 113, 2, 163, 0))
    require(data[50:84] == bytes(34))
    require(
        struct.unpack_from(">4s7I2H", data, 84)
        == (b"ATTR", 0, 163, 152, 11, 0, 0, 0, 0, 1)
    )
    require(
        struct.unpack_from(">IIHB21s", data, 120)
        == (152, 11, 0, 21, b"com.apple.provenance\0")
    )
    # Remaining 11 opaque bytes are authenticated by the full-file digest.


def read_regular(path):
    info = path.lstat()
    require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1)
    with os.fdopen(
        os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb"
    ) as stream:
        require(os.path.samestat(info, os.fstat(stream.fileno())))
        data = stream.read()
        require(
            os.path.samestat(info, path.lstat())
            and os.fstat(stream.fileno()).st_nlink == 1
        )
        return data


def validate_companions(root, approved):
    require(stat.S_ISDIR(root.lstat().st_mode))
    for key in approved:
        sidecar = Path(key)
        target = sidecar.with_name(sidecar.name[2:])
        path = root
        for component in target.parts[:-1]:
            path = path / component
            require(stat.S_ISDIR(path.lstat().st_mode))
        info = (path / target.name).lstat()
        if key in DIRECTORY_SIDECARS:
            require(stat.S_ISDIR(info.st_mode))
        else:
            require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1)


def python_digest(hashes):
    return digest({key: value for key, value in hashes.items() if key.endswith(".py")})


def inventory(root, role, approved):
    validate_group(role, approved)
    validate_companions(root, approved)
    hashes = {}
    actual = {}

    def fail(error):
        raise error

    for folder, dirs, names in os.walk(root, onerror=fail):
        for name in dirs:
            require(
                not name.startswith("._")
                and not name.endswith(".py")
                and not (Path(folder) / name).is_symlink()
            )
        for name in names:
            if not name.endswith(".py") and not name.startswith("._"):
                continue
            path = Path(folder) / name
            key = path.relative_to(root).as_posix()
            data = read_regular(path)
            hashes[key] = hashlib.sha256(data).hexdigest()
            if name.startswith("._"):
                require(key in approved)
                provenance(data)
                require(hashes[key] == approved[key])
                actual[key] = hashes[key]
    require(hashes and actual == approved)
    return hashes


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


def runtime(role, approved):
    legacy = role == "old"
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
    hashes = inventory(Path("plane"), role, approved)
    evidence["backend"] = python_digest(hashes)
    evidence["inventory"] = digest(hashes)
    evidence["apple_double"] = {k: hashes[k] for k in approved}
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
                else runtime(op, globals().get("APPROVED", {}))
                if op in ("old", "green", "fallback")
                else logs(*sys.argv[1:])
            )
        )
