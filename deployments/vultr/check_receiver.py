# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Read-only addendum for the private receiver. Run under the existing lock."""

import argparse
import fcntl
import json
import os
import re
import secrets
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import accept as gate
from accept import SHA, require
from handoff import runtime

APPLICATION = "e6fb0cf67815e56a09dabb5a805cafba76c1e886"
ORG_APPLICATION = "6158552961aa4365827c41e6cdf6a28346d5a4b5"


def application(spec):
    return ORG_APPLICATION if "organization" in spec else APPLICATION


def proxy_evidence(spec):
    hot, cold = (Path(spec[k]) for k in ("hot", "cold"))
    require(not hot.samefile(cold), "need independent proxy exports")
    active, startup = (
        json.loads(gate.protected_file(path), object_pairs_hook=gate.unique_fields)
        for path in (hot, cold)
    )
    require(
        isinstance(active, dict)
        and active
        and runtime.digest(active) == runtime.digest(startup),
        "proxy hot/cold mismatch",
    )
    return runtime.digest(active)


def load(path):
    return json.loads(runtime.read_regular(path), object_pairs_hook=gate.unique_fields)


def receiver_snapshot(spec, green):
    cid = spec["container"]
    require(
        re.fullmatch("[0-9a-f]{64}", cid)
        and re.fullmatch("sha256:[0-9a-f]{64}", spec["id"]),
        "full receiver IDs required",
    )
    item = gate.inspect(cid)
    state = item["State"]
    require(
        item["Id"] == cid
        and item["Image"] == spec["id"] != green["id"]
        and item["Config"]["Image"] == spec["image"],
        "wrong private image",
    )
    require(
        state["Status"] == "running"
        and not state["Paused"]
        and not state["OOMKilled"]
        and not item["RestartCount"]
        and state.get("Health", {"Status": "healthy"})["Status"] == "healthy",
        "receiver unhealthy",
    )
    expected_ports = {}
    if "port" in spec:
        port = spec["port"]
        require(type(port) is int and 0 < port <= 65535, "invalid receiver port")
        expected_ports = {
            f"{port}/tcp": [{"HostIp": "127.0.0.1", "HostPort": str(port)}]
        }
    ports = {k: v for k, v in item["NetworkSettings"]["Ports"].items() if v}
    require(
        item["HostConfig"]["NetworkMode"] != "host" and ports == expected_ports,
        "unexpected receiver binding",
    )
    for m in item["Mounts"]:
        dest = Path(m["Destination"])
        for base in ("/app/backend", "/usr/local"):
            require(
                not dest.is_relative_to(base) and not Path(base).is_relative_to(dest),
                "receiver code hidden",
            )
    images = json.loads(
        gate.release.run("docker", "image", "inspect", green["id"], spec["image"])
    )
    layers = images[0]["RootFS"]["Layers"]
    require(
        layers
        and images[1]["Id"] == spec["id"]
        and images[1]["RootFS"]["Layers"][: len(layers)] == layers,
        "receiver not derived from green",
    )
    return [cid, state["StartedAt"], item["Image"]]


def expected_backend(spec):
    def git(*args):
        return subprocess.check_output(["git", "-C", HERE.parents[1], *args])

    app = application(spec)
    tool = spec["tool_sha"]
    require(
        re.fullmatch("[a-f0-9]{40}", tool)
        and git("merge-base", app, tool).decode().strip() == app,
        "wrong checker lineage",
    )
    for name in (*gate.TOOLS, "check_receiver.py"):
        require(
            (HERE / name).read_bytes()
            == git("show", tool + ":deployments/vultr/" + name),
            "checker drift",
        )
    with tempfile.TemporaryDirectory() as d:
        subprocess.run(
            ["tar", "-xf", "-", "-C", d],
            input=git("archive", app, "apps/api/plane"),
            check=True,
        )
        return runtime.digest(
            runtime.inventory(Path(d) / "apps/api/plane", "green", {})
        )


def binding(config, project, repo, organization=None):
    value = config[project]
    if organization is not None:
        require(
            set(config) == {project}
            and value.get("organization") == organization
            and value.get("link_only") is False
            and not value.get("runner_sha256")
            and set(value["repos"]) == {str(repo)},
            "wrong organization state scope",
        )
    require(
        value.get("link_only") is (organization is None)
        and value.get("enable_delegation", False) is False,
        "unexpected link or delegation mode",
    )
    b = value["repos"][str(repo)]
    require(b.get("webhook") == "repository", "wrong repository mode")
    if organization is not None:
        require(
            b["name"].split("/")[0].lower() == organization["login"].lower()
            and b.get("organization_id", organization["id"]) == organization["id"],
            "legacy owner mismatch",
        )
    return b


def receiver_evidence(plan, spec, state, expected):
    cid = spec["container"]
    roles = gate.inside(cid, "runtime.py", "processes")
    require(
        roles
        == {"gunicorn": [1], "worker": [], "beat": [], "supervisord": [], "caddy": []},
        "expected only exec Gunicorn",
    )
    # Run the exact schema and inventory helpers in PID 1's environment.
    # Only hashes and the non-secret repository binding leave the container.
    marker = "handoff:" + secrets.token_hex(24)
    saved = json.dumps(state["migration_evidence"]["recorded"])
    green = gate.inside(
        plan["green"]["container"],
        "schema.py",
        "renew",
        marker,
        state["identity"],
        saved,
    )
    code = """import os,sys
env=dict(x.split(b'=',1) for x in open('/proc/1/environ','rb').read().split(bytes(1)) if b'=' in x)
env[b'PGOPTIONS']=os.environb[b'PGOPTIONS']
os.execve(sys.executable,[sys.executable,'-',*sys.argv[1:]],env)"""
    payload = (
        b"__name__='receiver_check'\n"
        + (HERE / "handoff/runtime.py").read_bytes()
        + (HERE / "handoff/schema.py").read_bytes()
        + """
project,repo,marker,identity,saved,workspace,issue=sys.argv[1:]
cfg=settings.DEVELOPMENT_PROJECTS[project]
if workspace:
    from plane.db.models import Issue,State
    from plane.app.github import organization_secret
    require(set(settings.DEVELOPMENT_PROJECTS)=={project})
    require(len(organization_secret(cfg["organization"]["id"]))>=32)
    item=Issue.issue_objects.get(pk=issue,project_id=project,workspace__slug=workspace)
    names={"In Progress","Review","待测试"}
    require(set(State.objects.filter(project_id=project,group="started",is_triage=False,
                                     name__in=names).values_list("name",flat=True))==names)
    require(not cfg.get("runner_sha256"))
    require(set(cfg["repos"])=={repo})
binding=dict(link_only=cfg.get("link_only"),enable_delegation=cfg.get("enable_delegation",False),
             repos={repo:cfg["repos"][repo]},organization=cfg.get("organization"))
print(json.dumps([digest(inventory(Path("plane"),"green",{})),{project:binding},probe("read",marker,identity,saved)]))
""".encode()
    )
    result = gate.execute(
        cid,
        "python",
        "-c",
        code,
        spec["project"],
        str(plan["repo"]),
        marker,
        state["identity"],
        saved,
        spec["workspace"] if "organization" in spec else "",
        spec["issue"] if "organization" in spec else "",
        source=payload,
    )
    backend, config, actual = json.loads(result.splitlines()[-1])
    require(backend == expected, "receiver source mismatch")
    require(
        actual == green
        and actual["applied"] == state["applied"]
        and actual["runtime"] == state["runtime_identity"],
        "receiver database mismatch",
    )
    repository = binding(
        config, spec["project"], plan["repo"], spec.get("organization")
    )
    (master,) = state["web_pids"]["green"]["gunicorn"]
    previous = gate.execute(
        plan["green"]["container"],
        "python",
        "-",
        str(master),
        spec["project"],
        str(plan["repo"]),
        source=b"""
import sys,json,hashlib
pid,project,repo=sys.argv[1:]
env=dict(s.split(b'=',1) for s in open('/proc/'+pid+'/environ','rb').read().split(bytes(1)) if b'=' in s)
binding=json.loads(env[b'DEVELOPMENT_PROJECTS'])[project]['repos'][repo]
print(hashlib.sha256(json.dumps(binding,sort_keys=True).encode()).hexdigest())
""",
    )
    require(
        previous.decode() == runtime.digest(repository),
        "project or repository binding changed",
    )
    return repository


def check(plan, spec, unavailable):
    state = load(gate.STATE)
    marker = load(gate.MARKER)
    digest = SHA(json.dumps(plan, sort_keys=True).encode())
    require(
        marker["binding"] == state["binding"] == digest
        and state["phase"] == "active"
        and state["baseline"] == state["current"]
        and state["current"]["role"] == "green"
        and state["current"]["tool"] == plan["tool_sha"]
        and state["current"]["application"] == gate.APP
        and state["current"]["id"] == plan["green"]["id"]
        and state["current"]["container"] == plan["green"]["container"]
        and state["current"]["applied"]
        == state["migration_evidence"]["recorded"]
        == state["applied"]
        and state["applied"]
        and "base.json" in marker["history"]
        and not os.path.lexists("base.json"),
        "not the frozen active baseline",
    )
    for name, sha in marker["history"].items():
        require(
            SHA(Path(name + ".before-web-first").read_bytes()) == sha
            and (name == "base.json" or SHA(Path(name).read_bytes()) == sha),
            "history drift",
        )
    for name in ("backup", "rehearsal"):
        require(
            SHA(Path(plan[name]["file"]).read_bytes()) == plan[name]["sha256"],
            "original report changed",
        )
    source = gate.source_evidence(plan, installed=Path.cwd())
    require(source == state["current"]["source"], "changed baseline")
    extra = {}
    if "organization" in spec:
        gate.validate_organization(plan, spec)
        extra["proxy"] = proxy_evidence(spec)
        extra["spec"] = runtime.digest(spec)
        extra["authorized_get"] = "cookie" in spec and not unavailable
    expected = expected_backend(spec)
    before = receiver_snapshot(spec, plan["green"])
    repository = receiver_evidence(plan, spec, state, expected)
    gate.verify(plan, state, source, "active", receiver=spec, unavailable=unavailable)
    require(gate.schema(plan, state)["applied"] == state["applied"], "schema drift")
    require(receiver_snapshot(spec, plan["green"]) == before, "receiver replaced")
    if "organization" in spec:
        require(proxy_evidence(spec) == extra["proxy"], "proxy changed")
    print(
        json.dumps(
            {
                "binding": digest,
                "application": application(spec),
                **extra,
                "tool": spec["tool_sha"],
                "receiver": before,
                "backend": expected,
                "repository": runtime.digest(repository),
                "mode": "failure rehearsal"
                if unavailable
                else ("organization" if extra else "private link only"),
            }
        )
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("plan", type=Path)
    parser.add_argument("receiver", type=Path)
    parser.add_argument(
        "--unavailable", action="store_true", help="isolated proxy outage test only"
    )
    args = parser.parse_args()
    require(
        os.geteuid() == 0 and args.plan.is_absolute() and args.receiver.is_absolute(),
        "root and absolute paths required",
    )
    os.chdir(args.plan.parent)
    fd = int(os.environ["HANDOFF_LOCK_FD"])
    require(
        os.path.samestat(os.fstat(fd), (gate.ROOT / ".deploy.lock").stat()),
        "wrong deploy lock",
    )
    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    info = args.receiver.lstat()
    require(
        info.st_uid == 0 and info.st_mode & 0o077 == 0,
        "unprotected receiver specification",
    )
    check(load(args.plan), load(args.receiver), args.unavailable)
