# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Manual Web-first acceptance. Install alongside the pinned release launcher."""

import argparse
import fcntl
import hashlib
import hmac
import http.client
import ipaddress
import json
import os
import re
import secrets
import shutil
import ssl
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from uuid import UUID

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import release
from handoff import runtime

APP = "b4fa29ba382a80bd8592f2b211ab0df88640a873"
OLD = "e54fc192b9b51763b80f9ca7a03848c34fc0e28d"
ROOT = Path("/root/docker/plane")
MARKER = Path("web-first.json")
STATE = Path("handoff-state.json")
TOOLS = (
    "release.py",
    "accept.py",
    "github-deploy",
    "handoff/legacy.py",
    "handoff/schema.py",
    "handoff/runtime.py",
)
ROLES = ("old", "green", "fallback")


def SHA(data):
    return hashlib.sha256(data).hexdigest()


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def syncdir(folder):
    fd = os.open(folder, os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def save(path, value):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
        f.write(json.dumps(value, sort_keys=True).encode())
        f.flush()
        os.fsync(f.fileno())
    os.replace(f.name, path)
    syncdir(path.parent)


def archive(path):
    backup = path.with_name(path.name + ".before-web-first")
    if path.exists():
        require(
            path.is_file()
            and not path.is_symlink()
            and path.stat().st_mode & 0o077 == 0,
            "insecure historical file",
        )
        if not backup.exists():
            with backup.open("xb") as f:
                os.fchmod(f.fileno(), path.stat().st_mode & 0o777)
                f.write(path.read_bytes())
                f.flush()
                os.fsync(f.fileno())
            syncdir(path.parent)
        require(
            backup.read_bytes() == path.read_bytes()
            and backup.stat().st_mode == path.stat().st_mode,
            "historical conflict",
        )
    require(backup.is_file() and not backup.is_symlink(), "missing verified archive")
    return SHA(backup.read_bytes())


def freeze(binding):
    if MARKER.exists():
        require(json.loads(MARKER.read_text())["binding"] == binding, "plan changed")
    else:
        history = {
            n: archive(Path(n))
            for n in ("base.json", "current.json", "baseline.json")
            if Path(n).exists()
        }
        require("base.json" in history, "missing baseline")
        save(MARKER, {"binding": binding, "history": history})
    for name, digest in json.loads(MARKER.read_text())["history"].items():
        require(archive(Path(name)) == digest, "historical digest mismatch")
    if Path("base.json").exists():
        Path("base.json").unlink()
        syncdir(Path("."))
    require(not os.path.lexists("base.json"), "classic release still enabled")


def execute(cid, *args, source=None):
    if args[0] == "celery" or (
        args[:2] == ("python", "-")
        and args[2] in ("seed", "read", "apply", "legacy", "renew")
    ):
        # AIO exports plane.env before exec. docker exec alone omits those variables.
        args = (
            "python",
            "-c",
            """import os,sys
from pathlib import Path
pids=[]
for p in Path("/proc").glob("[0-9]*"):
    try:
        if "supervisord" in [Path(a).name for a in (p/"cmdline").read_bytes().decode().split(chr(0))[:2]]:
            pids.append(p)
    except FileNotFoundError:
        continue
pid,=pids
env=dict(x.split(b"=",1) for x in (pid/"environ").read_bytes().split(bytes(1)) if b"=" in x)
env[b"PGOPTIONS"]=os.environb[b"PGOPTIONS"]
os.execvpe(sys.argv[1],sys.argv[1:],env)""",
            *args,
        )
    return release.run(
        "docker",
        "exec",
        "-i",
        "-w",
        "/app/backend",
        "-e",
        "PGOPTIONS=-c lock_timeout=2s -c statement_timeout=30s",
        cid,
        *args,
        input=source,
        timeout=120,
    )


def inside(cid, script, *args):
    result = execute(
        cid, "python", "-", *args, source=(HERE / "handoff" / script).read_bytes()
    )
    return json.loads(result.splitlines()[-1])


def inspect(ref):
    (item,) = json.loads(release.run("docker", "inspect", "--type", "container", ref))
    return item


def snapshot(spec, running=True):
    item = inspect(spec["container"])
    require(
        item["Id"] == spec["container"]
        and item["Image"] == spec["id"]
        and release.run(
            "docker", "image", "inspect", "-f", "{{.Id}}", spec["image"]
        ).decode()
        == spec["id"]
        and item["Config"]["Image"] == spec["image"],
        "image or container mismatch",
    )
    state = item["State"]
    require(
        item["RestartCount"] == 0
        and not state["OOMKilled"]
        and state["Status"] == ("running" if running else "exited")
        and (running or state["ExitCode"] == 0),
        "restart or unhealthy exit",
    )
    if running:
        require(
            not state.get("Paused")
            and not state.get("Restarting")
            and state.get("Health", {"Status": "healthy"})["Status"] == "healthy",
            "unhealthy container",
        )
        require(
            item["NetworkSettings"]["Ports"]["80/tcp"]
            == [{"HostIp": "127.0.0.1", "HostPort": str(spec["port"])}],
            "unexpected Web binding",
        )
    return [item["Id"], state["StartedAt"], item["Image"]]


def request(host, path, port=443, address=None, post=False, headers=None, ca=None):
    if ca:
        require(ipaddress.ip_address(address).is_private, "private IP required")
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        context.load_verify_locations(cafile=ca)
        conn = http.client.HTTPSConnection(address, port, timeout=6, context=context)
    elif address:
        conn = http.client.HTTPConnection(address, port, timeout=6)
    else:
        conn = http.client.HTTPSConnection(host, timeout=6)
    try:
        conn.request(
            "POST" if post else "GET",
            path,
            b"{}" if post else None,
            {"Host": host, "Connection": "close", **(headers or {})},
        )
        r = conn.getresponse()
        return r.status, r.headers, r.read()
    finally:
        conn.close()


def probe(plan, live, target, path, **kwargs):
    positions = {k: inside(plan[k]["container"], "runtime.py", "offset") for k in live}
    token = secrets.token_hex(24)
    result = request(plan["host"], path + "?handoff_probe=" + token, **kwargs)
    for attempt in range(6):
        time.sleep(0.25)
        counts = {
            k: inside(plan[k]["container"], "runtime.py", "count", json.dumps(v), token)
            for k, v in positions.items()
        }
        require(
            all(v <= int(k == target) for k, v in counts.items()),
            "duplicate or wrong upstream",
        )
        if counts == {k: int(k == target) for k in live} and attempt:
            return result
    raise ValueError("probe did not hit exactly the expected backend")


def health(plan, live, target, proxy=False):
    port = plan["proxy"] if proxy else plan[target]["port"]
    for path in ("/api/instances/", "/", "/god-mode/"):
        if path.startswith("/api"):
            code, headers, data = probe(
                plan, live, target, path, address="127.0.0.1", port=port
            )
            info = json.loads(data)
            require(
                info["instance"] and info["config"]["is_feishu_enabled"] is True,
                "instance or login unavailable",
            )
        else:
            code, headers, data = request(plan["host"], path, port, "127.0.0.1")
            require(b"<html" in data.lower(), "invalid Web or Admin")
        require(code == 200, "HTTP health failed")
        if proxy:
            require(
                headers.get(plan["route_header"]) == plan[target]["route"],
                "wrong proxy target",
            )


def protected_file(path):
    info = path.lstat()
    require(
        path.is_absolute() and info.st_uid == 0 and not info.st_mode & 0o077,
        "expected protected root-only file",
    )
    return runtime.read_regular(path)


def validate_organization(plan, spec):
    org = spec["organization"]
    require(
        type(org["id"]) is int
        and org["id"] > 0
        and re.fullmatch("[A-Za-z0-9-]+", org["login"])
        and re.fullmatch("[A-Za-z0-9_-]+", spec["workspace"])
        and all(str(UUID(spec[k])) == spec[k] for k in ("project", "issue"))
        and plan["private_port"] == 18443
        and plan["ca"],
        "invalid organization probe scope",
    )


def panel_probes(plan, live, spec, unavailable, local):
    prefix = f"/api/workspaces/{spec['workspace']}/projects/"
    suffix = f"/issues/{spec['issue']}/development/"
    path = prefix + spec["project"] + suffix
    options = {"address": "127.0.0.1", "port": plan["proxy"]} if local else {}
    target = None if unavailable else "receiver"
    for headers in (
        ({}, {"Cookie": None})
        if "cookie" in spec and not local and not unavailable
        else ({},)
    ):
        if headers:
            value = protected_file(Path(spec["cookie"])).rstrip(b"\n")
            require(value and all(32 <= c < 127 for c in value), "invalid session file")
            headers["Cookie"] = value.decode("ascii")
        code, _, data = probe(plan, live, target, path, headers=headers, **options)
        if unavailable:
            require(code in (502, 503, 504), "panel failed open")
        elif headers:
            require(code == 200, "member cannot read panel")
            panel = json.loads(data)
            require(
                panel["enabled"] is False
                and not panel["runs"]
                and isinstance(panel["artifacts"], list)
                and panel["branch"]
                and panel["state_id"],
                "unexpected panel",
            )
        else:
            require(code in (401, 403), "anonymous panel access")
    # An adjacent project and an unsigned POST must stay on the ordinary origin.
    other = prefix + str(UUID(int=UUID(spec["project"]).int ^ 1)) + suffix
    for endpoint, post in ((other, False), (path, True)):
        code, _, _ = probe(plan, live, "green", endpoint, post=post, **options)
        require(code in (401, 403, 404), "panel scope escaped")


def organization_probes(plan, live, spec, unavailable, local):
    validate_organization(plan, spec)
    org = spec["organization"]["id"]
    prefix = "/api/development/github/organizations/"
    path = f"{prefix}{org}/"
    other = f"{prefix}{org + 1}/"
    options = {"address": "127.0.0.1", "port": plan["proxy"]} if local else {}
    for endpoint in (path, path.rstrip("/"), other):
        code, headers, _ = probe(
            plan,
            live,
            None,
            endpoint,
            post=True,
            headers={"X-Plane-Hook-Denied": "spoof"},
            **options,
        )
        require(
            code == 404 and headers.get("X-Plane-Hook-Denied") == "edge",
            "public organization hook exposed",
        )
    panel_probes(plan, live, spec, unavailable, local)
    if local:
        return
    private = {
        "address": plan["private_ip"],
        "port": plan["private_port"],
        "ca": plan["ca"],
    }
    key = protected_file(Path(spec["org_secret"])).rstrip(b"\n")
    legacy = protected_file(Path(plan["secret"])).rstrip(b"\n")
    require(
        len(key) >= 32 and len(legacy) >= 32 and key != legacy, "invalid forwarding key"
    )
    old = f"/api/development/github/repositories/{int(plan['repo'])}/"
    for endpoint, post in (
        (other, True),
        (old, True),
        (path.rstrip("/"), True),
        (path, False),
    ):
        code, _, _ = probe(plan, live, None, endpoint, post=post, **private)
        require(code in (404, 405), "private route too broad")
    for secret, expected in ((legacy, 403), (key, 204)):
        code, _, _ = probe(
            plan,
            live,
            None if unavailable else "receiver",
            path,
            post=True,
            headers={
                "Content-Type": "application/json",
                "X-GitHub-Event": "handoff_probe",
                "X-GitHub-Delivery": secrets.token_hex(16),
                "X-Hub-Signature-256": "sha256="
                + hmac.new(secret, b"{}", "sha256").hexdigest(),
            },
            **private,
        )
        require(
            code in (502, 503, 504) if unavailable else code == expected,
            "organization probe failed",
        )


def hooks(
    plan, live, private, local=False, *, private_target="green", unavailable=False
):
    prefix = "/api/development/github/"
    repo = str(int(plan["repo"]))
    path = prefix + "repositories/" + repo + "/"
    other = prefix + "repositories/" + str(int(repo) + 1) + "/"
    for endpoint in (prefix, prefix.rstrip("/"), path, path.rstrip("/"), other):
        code, headers, _ = probe(
            plan,
            live,
            None,
            endpoint,
            post=True,
            headers={"X-Plane-Hook-Denied": "spoof"},
            **({"address": "127.0.0.1", "port": plan["proxy"]} if local else {}),
        )
        require(
            code == 404 and headers.get("X-Plane-Hook-Denied") == "edge",
            "public hook exposed",
        )
    if "organization" in plan.get("receiver", {}) and (private or local):
        organization_probes(plan, live, plan["receiver"], unavailable, local)
        return
    if private:
        secret_file = Path(plan["secret"])
        require(
            secret_file.is_absolute() and secret_file.stat().st_mode & 0o077 == 0,
            "unprotected secret",
        )
        key = secret_file.read_bytes().rstrip(b"\n")
        require(len(key) >= 32, "invalid private key")
        for endpoint, secret, status in (
            (other, b"invalid", 404),
            (path, b"invalid", 403),
            (path, key, 204),
        ):
            code, _, _ = probe(
                plan,
                live,
                None if endpoint == other or unavailable else private_target,
                endpoint,
                post=True,
                address=plan["private_ip"],
                port=plan["private_port"],
                ca=plan["ca"],
                headers={
                    "Content-Type": "application/json",
                    "X-GitHub-Event": "handoff_probe",
                    "X-GitHub-Delivery": secrets.token_hex(16),
                    "X-Hub-Signature-256": "sha256="
                    + hmac.new(secret, b"{}", "sha256").hexdigest(),
                },
            )
            if unavailable and endpoint != other:
                require(code in (502, 503, 504), "private route did not fail closed")
            else:
                require(code == status, "private hook isolation failed")


def unique_fields(items):
    result = dict(items)
    require(len(result) == len(items), "duplicate JSON field")
    return result


def approved_group(plan):
    if "apple_double" not in plan:
        return {}
    ref = plan["apple_double"]
    require(set(ref) == {"file", "sha256"}, "invalid private inventory reference")
    path = Path(ref["file"])
    info = path.lstat()
    require(
        path.is_absolute() and info.st_uid == 0 and info.st_mode & 0o077 == 0,
        "unprotected private inventory",
    )
    data = runtime.read_regular(path)
    require(SHA(data) == ref["sha256"], "private inventory changed")
    manifest = json.loads(data, object_pairs_hook=unique_fields)
    require(
        set(manifest) == {"images", "files"}
        and manifest["images"] == {k: plan[k]["id"] for k in ("old", "fallback")},
        "wrong image pair",
    )
    group = manifest["files"]
    require(bool(group), "empty private inventory")
    runtime.validate_group("old", group)
    return group


def expected_inventory(root, role, group):
    hashes = runtime.inventory(root, role, {})
    runtime.validate_group(role, group)
    runtime.validate_companions(root, group)
    return {**hashes, **group}


def source_evidence(plan, *, installed=HERE):
    group = approved_group(plan)
    repo = Path(plan["repo_path"])

    def git(*args):
        return subprocess.check_output(["git", "-C", str(repo), *args])

    tool = plan["tool_sha"]
    require(
        re.fullmatch("[a-f0-9]{40}", tool)
        and git("merge-base", APP, tool).decode().strip() == APP,
        "invalid tool lineage",
    )
    require(
        git(
            "diff",
            "--name-only",
            APP,
            tool,
            "--",
            ".dockerignore",
            "pnpm-workspace.yaml",
            ".npmrc",
        )
        == b"",
        "build inputs changed",
    )
    for name in TOOLS:
        require(
            (installed / name).read_bytes()
            == git("show", tool + ":deployments/vultr/" + name),
            "unverified installed tool",
        )
    with tempfile.TemporaryDirectory() as temp:
        src = Path(temp)
        subprocess.run(["tar", "-x", "-C", temp], input=git("archive", APP), check=True)
        hashes = release.manifest(src)
        require(
            not git(
                "diff",
                "--name-only",
                APP,
                tool,
                "--",
                "apps",
                "packages",
                "deployments/aio",
                "deployments/vultr/handoff/Dockerfile",
                "deployments/vultr/handoff/supervisor.conf",
                "pnpm-lock.yaml",
                "package.json",
                "turbo.json",
                "patches",
            ),
            "tool also changes application",
        )
        backend = src / "apps/api/plane"
        result = {
            "hashes": hashes,
            "apple_double": group,
            "inventory": {},
            "migrations_lockfile.txt": SHA(
                (src / "apps/api/migrations_lockfile.txt").read_bytes()
            ),
            "/app/start.sh": SHA(
                (src / "deployments/aio/community/start.sh").read_bytes()
            ),
            "/etc/supervisor/conf.d/supervisor.conf": SHA(
                (src / "deployments/vultr/handoff/supervisor.conf").read_bytes()
            ),
        }
        result["manage.py"] = SHA((src / "apps/api/manage.py").read_bytes())
        result["templates"] = SHA(
            json.dumps(
                {
                    str(p.relative_to(src / "apps/api/templates")): SHA(p.read_bytes())
                    for p in (src / "apps/api/templates").rglob("*")
                    if p.is_file()
                },
                sort_keys=True,
            ).encode()
        )
        for name in ("green", "old", "fallback"):
            if name == "old":
                shutil.rmtree(backend)
                subprocess.run(
                    ["tar", "-x", "-C", temp],
                    input=git("archive", OLD, "apps/api/plane"),
                    check=True,
                )
            if name == "fallback":
                for path in (
                    "db/models/__init__.py",
                    "db/models/development.py",
                    "db/migrations/0131_development.py",
                ):
                    (backend / path).write_bytes(
                        git("show", APP + ":apps/api/plane/" + path)
                    )
            hashes = expected_inventory(backend, name, {} if name == "green" else group)
            result[name] = runtime.python_digest(hashes)
            result["inventory"][name] = runtime.digest(hashes)
        return result


def supervisor(cid, legacy, owner):
    if legacy:
        logs = release.run(
            "docker", "logs", "--tail", "2000", cid, stderr=subprocess.STDOUT
        )
        logs += b"\n" + execute(cid, "cat", "/app/supervisord.log")
        require(
            b"exited: migrator (exit status 0; expected)" in logs,
            "missing legacy migration record",
        )
    else:
        logs = execute(cid, "cat", "/app/logs/supervisor.log")
        try:
            status = execute(
                cid,
                "supervisorctl",
                "-c",
                "/etc/supervisor/conf.d/supervisor.conf",
                "status",
            )
        except subprocess.CalledProcessError as exc:
            if exc.returncode != 3 or owner:
                raise
            status = exc.stdout
        lines = [line.split() for line in status.decode().splitlines()]
        require(
            len(lines) == 4
            and {row[0] for row in lines} == {"api", "proxy", "worker", "beat"},
            "unexpected Supervisor programs",
        )
        for role, actual, *_ in lines:
            expected = role in ("api", "proxy") or owner
            require(
                actual == ("RUNNING" if expected else "STOPPED"),
                "Supervisor role mismatch",
            )
            if expected:
                require(
                    (role + " entered RUNNING state").encode() in logs,
                    "missing startup log",
                )
    require(
        not any(
            x in logs for x in (b"entered FATAL state", b"SIGKILL", b"not expected")
        ),
        "Supervisor errors",
    )


def background(plan, owner):
    cid = plan[owner]["container"]
    node = "celery@" + inspect(cid)["Config"]["Hostname"]
    for op in ("ping", "registered", "active_queues"):
        result = json.loads(
            execute(
                cid, "celery", "-A", "plane", "inspect", op, "--timeout", "8", "--json"
            )
        )
        require(list(result) == [node], "unexpected worker owner")
        data = result[node]
        if op == "ping":
            require(data.get("ok") == "pong", "no Celery pong")
        if op == "registered":
            require(
                "plane.bgtasks.cycle_schedule_task.process_cycle_schedules" in data,
                "missing task",
            )
        if op == "active_queues":
            require(
                sorted(q["name"] for q in data) == sorted(plan["queues"]),
                "unexpected queues",
            )
    lines = (
        release.run(
            "docker",
            "exec",
            plan["rabbit"],
            "rabbitmqctl",
            "-q",
            "list_queues",
            "-p",
            plan["vhost"],
            "name",
            "messages_ready",
            "messages_unacknowledged",
            "consumers",
        )
        .decode()
        .splitlines()
    )
    for q in plan["queues"]:
        rows = [line.split() for line in lines if line.split()[:1] == [q]]
        require(
            len(rows) == 1 and len(rows[0]) == 4 and rows[0][-1] == "1",
            "missing or duplicate consumer",
        )


def compare_runtime(evidence, spec, source, name, owner):
    roles = evidence["roles"]
    for role in ("gunicorn", "supervisord", "caddy", "worker", "beat"):
        require(
            len(roles[role]) == int(role not in ("worker", "beat") or name == owner),
            "unexpected process ownership",
        )
    expected = {} if name == "green" else source["apple_double"]
    runtime.validate_group(name, expected)
    require(evidence["apple_double"] == expected, "AppleDouble evidence mismatch")
    require(
        evidence["inventory"] == source["inventory"][name], "full inventory mismatch"
    )
    require(evidence["backend"] == source[name], "backend source mismatch")
    for key in ("manage.py", "templates"):
        require(evidence[key] == source[key], "backend entry or templates changed")
    if name != "old":
        for key in (
            "migrations_lockfile.txt",
            "/app/start.sh",
            "/etc/supervisor/conf.d/supervisor.conf",
        ):
            require(evidence[key] == source[key], "entrypoint changed")

        for path in ("/app/web", "/app/admin", "plane/static-assets/collected-static"):
            require(evidence[path] == spec["assets"][path], "asset inventory mismatch")


def schema(plan, state, mode="read"):
    committed = state["phase"] in ("active", "fallback")
    marker = "handoff:" + secrets.token_hex(24) if committed else state["marker"]
    saved = json.dumps(state["migration_evidence"]["recorded"]) if committed else ""
    result = inside(
        plan["green"]["container"],
        "schema.py",
        "renew" if committed else mode,
        marker,
        state.get("identity", ""),
        saved,
    )
    require(
        result["runtime"] == state["runtime_identity"],
        "migration process uses different credentials",
    )
    if mode == "seed":
        state["identity"] = result["identity"]
    require(
        result["identity"] == state["identity"],
        "database or authentication settings changed",
    )
    if (
        state["phase"] not in ("active", "fallback")
        and mode != "apply"
        and inspect(plan["old"]["container"])["State"]["Running"]
    ):
        old = inside(
            plan["old"]["container"],
            "schema.py",
            "legacy",
            state["marker"],
            state["identity"],
        )
        require(old["runtime"] == result["runtime"], "legacy identity mismatch")
    if mode != "apply":
        other = inside(
            plan["fallback"]["container"],
            "schema.py",
            "read",
            marker,
            state["identity"],
            saved,
        )
        require(other == result, "fallback database or cache mismatch")
    return result


def migrate(plan, state):
    result = schema(plan, state)
    if not result["applied"]:
        require(not state.get("applied"), "schema unexpectedly reverted")
        if state["phase"] == "prepare":
            state["phase"] = "intent"
            save(STATE, state)
        require(state["phase"] == "intent", "invalid migration phase")
        applied = schema(plan, state, "apply")
        require(
            applied["before"] is None and applied["applied"],
            "missing migration success",
        )
        result = schema(plan, state)
        require(result["applied"] == applied["applied"], "migration changed")
        state["migration"] = "applied"
    else:
        require(
            state["phase"] == "intent" or state.get("applied") == result["applied"],
            "unowned migration",
        )
        state.setdefault("migration", "recovered committed transaction")
    state["applied"] = result["applied"]


def verify(plan, state, source, phase, *, receiver=None, unavailable=False):
    final = phase in ("active", "fallback")
    owner = phase if phase == "fallback" else "green" if final else "old"
    target = "green" if phase == "routed" else owner
    live = ROLES[1:] if final else ROLES
    before = {k: snapshot(plan[k], k in live) for k in ROLES}
    for name in live:
        item = inspect(plan[name]["container"])
        if name != "old":
            require(
                not item["Config"]["Entrypoint"]
                and item["Config"]["Cmd"] == ["/app/start.sh"]
                and item["Config"]["WorkingDir"] == "/app",
                "unexpected effective command",
            )
            for mount in item["Mounts"]:
                dest = Path(mount["Destination"])
                for protected in (
                    "/app/backend",
                    "/app/web",
                    "/app/admin",
                    "/app/proxy",
                    "/app/start.sh",
                    "/etc/supervisor",
                    "/usr/local",
                ):
                    require(
                        not dest.is_relative_to(protected)
                        and not Path(protected).is_relative_to(dest),
                        "mount hides image files",
                    )
        if phase != "prepare" or name != "old":
            require(
                item["HostConfig"]["RestartPolicy"]["Name"] in ("", "no"),
                "automatic restart not fenced",
            )
    require(before == state.setdefault("starts", before), "container replaced")
    if final:
        retired = inspect(plan["old"]["container"])
        require(
            retired["HostConfig"]["RestartPolicy"]["Name"] in ("", "no"),
            "old restart policy",
        )
    if not final:
        old = release.Plane(ROOT)
        require(
            state.setdefault("env", SHA(old.env.read_bytes()))
            == SHA(old.env.read_bytes()),
            "Compose environment drift",
        )
        require(
            old.container() == plan["old"]["container"]
            and old.compose("config", "--images", "plane").decode()
            == plan["old"]["image"],
            "legacy Compose drift",
        )
    role_snapshot = {}
    for k in live:
        cid = plan[k]["container"]
        # Keep private digests out of docker exec arguments and tracebacks.
        approved = {} if k == "green" else source["apple_double"]
        runtime.validate_group(k, approved)
        script = (HERE / "handoff/runtime.py").read_bytes()
        payload = b"APPROVED = " + json.dumps(approved).encode() + b"\n" + script
        result = json.loads(
            execute(cid, "python", "-", k, source=payload).splitlines()[-1]
        )
        role_snapshot[k] = result["roles"]
        web_pids = {
            role: result["roles"][role] for role in ("gunicorn", "supervisord", "caddy")
        }
        require(
            state.setdefault("web_pids", {}).setdefault(k, web_pids) == web_pids,
            "web process restarted",
        )
        compare_runtime(result, plan[k], source, k, owner)
        for key in ("identity", "packages"):
            require(
                state.setdefault("runtime_" + key, result[key]) == result[key],
                "runtime drift: " + key,
            )
        if k == "old":
            execute(
                cid,
                "python",
                "-",
                "check",
                source=(HERE / "handoff/legacy.py").read_bytes(),
            )
        supervisor(cid, k == "old", k == owner)
        health(plan, live, k)
    health(plan, live, target, True)
    background(plan, owner)
    if phase in ("web", "routed", "active", "fallback"):
        targets = live
        if receiver is not None:
            require(phase == "active", "receiver requires active baseline")
            plan = {**plan, "receiver": receiver}
            targets = (*live, "receiver")
        hooks(plan, targets, False, local=True, unavailable=unavailable)
        code, headers, data = probe(plan, targets, target, "/api/instances/")
        require(
            code == 200
            and json.loads(data)["instance"]
            and headers.get(plan["route_header"]) == plan[target]["route"],
            "wrong public origin",
        )
        hooks(
            plan,
            targets,
            phase == "active",
            private_target="receiver" if receiver is not None else "green",
            unavailable=unavailable,
        )
    for k in live:
        require(
            inside(plan[k]["container"], "runtime.py", "processes") == role_snapshot[k],
            "process changed during checks",
        )
    require(
        before == {k: snapshot(plan[k], k in live) for k in ROLES},
        "container changed during verification",
    )


def accept(plan, phase):
    require(
        plan["host"]
        and plan["route_header"]
        and len({plan[k]["route"] for k in ROLES}) == 3,
        "invalid proxy targets",
    )
    require(
        len(set([plan[k]["port"] for k in ROLES] + [plan["proxy"]])) == 4,
        "ports overlap",
    )
    require(
        plan["queues"] and len({plan[k]["container"] for k in ROLES}) == 3,
        "invalid inventory",
    )
    for k in ROLES:
        require(
            re.fullmatch("sha256:[a-f0-9]{64}", plan[k]["id"])
            and re.fullmatch("[a-f0-9]{64}", plan[k]["container"]),
            "full immutable IDs required",
        )
    require(len({plan[k]["id"] for k in ROLES}) == 3, "images must be distinct")
    source = source_evidence(plan)
    binding = SHA(json.dumps(plan, sort_keys=True).encode())
    if not MARKER.exists():
        require(phase == "prepare", "prepare first")
        previous = json.loads(
            Path(
                "current.json" if Path("current.json").exists() else "base.json"
            ).read_text()
        )
        require(previous["image"] == plan["old"]["image"], "recorded image mismatch")
        base = json.loads(Path("base.json").read_text())
        if Path("baseline.json").exists():
            baseline = json.loads(Path("baseline.json").read_text())
            require(baseline["sha"] == base["sha"], "baseline revision changed")
            release.changed(
                baseline["hashes"], previous.get("hashes", baseline["hashes"])
            )
        require(
            release.run(
                "docker", "image", "inspect", "-f", "{{.Id}}", base["image"]
            ).decode()
            == base["id"],
            "base tag moved",
        )
    freeze(binding)
    state = (
        json.loads(STATE.read_text())
        if STATE.exists()
        else {
            "phase": "initial",
            "marker": "handoff:" + secrets.token_hex(24),
            "binding": binding,
        }
    )
    require(state["binding"] == binding, "state changed")
    allowed = {
        "prepare": ["initial", "prepare"],
        "migrate": ["prepare", "intent", "migrate"],
        "web": ["migrate", "web"],
        "routed": ["web", "routed"],
        "active": ["routed", "active", "fallback"],
        "fallback": ["routed", "active", "fallback"],
    }
    require(state["phase"] in allowed[phase], "out of order")
    for name in ("backup", "rehearsal"):
        receipt = plan[name]
        evidence = Path(receipt["file"]).read_bytes()
        require(
            evidence and SHA(evidence) == receipt["sha256"],
            "missing independent evidence",
        )
    require(
        plan["backup"]["sha256"] != plan["rehearsal"]["sha256"],
        "independent records required",
    )
    verify(plan, state, source, phase)
    if phase == "prepare":
        require(
            not schema(plan, state, "seed" if state["phase"] == "initial" else "read")[
                "applied"
            ],
            "unexpected schema",
        )
    elif phase == "migrate":
        migrate(plan, state)
        verify(plan, state, source, phase)
    else:
        require(state["applied"] == schema(plan, state)["applied"], "schema drift")
    if phase in ("active", "fallback"):
        name = "green" if phase == "active" else "fallback"
        record = {
            "application": APP,
            "legacy": OLD,
            "tool": plan["tool_sha"],
            "role": name,
            "image": plan[name]["image"],
            "id": plan[name]["id"],
            "container": plan[name]["container"],
            "source": source,
            "assets": plan[name]["assets"],
            "applied": state["applied"],
        }
        if state.get("current") != record:
            state.setdefault("history", []).append(record)
            state.update(baseline=record, current=record)
    require(
        state["starts"]
        == {
            k: snapshot(plan[k], k != "old" or phase not in ("active", "fallback"))
            for k in ROLES
        },
        "container changed",
    )
    if phase == "migrate":
        state["migration_evidence"] = {
            "source": APP,
            "container": plan["green"]["container"],
            "target": "db.0131_development",
            "recorded": state["applied"],
            "result": state["migration"],
        }
    state["phase"] = phase
    state.setdefault("journal", []).append({"phase": phase, "time": time.time_ns()})
    save(STATE, state)
    print("Verified", phase, plan["tool_sha"], state.get("migration", "pending"))


if __name__ == "__main__":
    os.umask(0o077)
    parser = argparse.ArgumentParser()
    parser.add_argument("plan", type=Path)
    parser.add_argument(
        "phase", choices=("prepare", "migrate", "web", "routed", "active", "fallback")
    )
    args = parser.parse_args()
    require(args.plan.is_absolute(), "absolute plan path required")
    plan = json.loads(args.plan.read_text(), object_pairs_hook=unique_fields)
    os.chdir(HERE)
    require(os.geteuid() == 0, "root installation required")
    with (
        (ROOT / ".deploy.lock").open("a")
        if not os.getenv("HANDOFF_LOCK_FD")
        else os.fdopen(os.dup(int(os.environ["HANDOFF_LOCK_FD"])), "a") as lock
    ):
        require(
            os.path.samestat(os.fstat(lock.fileno()), (ROOT / ".deploy.lock").stat()),
            "wrong lock descriptor",
        )
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        accept(plan, args.phase)
