# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Rehearse migration 0131 with disposable data. Never accepts remote endpoints."""

import json
import os
from pathlib import Path
import secrets
import socket
import subprocess
import sys
import tempfile
import time
from contextlib import contextmanager, ExitStack

import requests

API = Path(__file__).resolve().parents[1]
BASE = "4c370543fa2ae6003c2f3d31a17633d563cc02c9"

SEED = """
import os,json,uuid
from django.utils import timezone
from plane.db.models import User,Workspace,WorkspaceMember,Project,ProjectMember,Issue,IssueAssignee,State,IssueComment
from plane.license.models import Instance
from django.db import transaction
with transaction.atomic():
    Instance.objects.create(instance_name="Lab",instance_id=str(uuid.uuid4()),current_version="1",domain=os.environ['WEB_URL'],last_checked_at=timezone.now(),is_setup_done=True)
    def user(name):
        u=User.objects.create(username=name,email=name+'@example.invalid')
        u.set_password(os.environ['LAB_PASSWORD'])
        u.save()
        return u
    owner=user('owner')
    guest=user('guest')
    w=Workspace.objects.create(name='Upgrade fixture',slug='upgrade-lab',owner=owner)
    p=Project.objects.create(name='Upgrade fixture',identifier='LAB',workspace=w)
    for person,role in [(owner,20),(guest,5)]:
        WorkspaceMember.objects.create(member=person,workspace=w,role=role)
        ProjectMember.objects.create(member=person,project=p,role=role)
    todo=State.objects.create(project=p,name='Todo',group='unstarted',default=True)
    State.objects.create(project=p,name='Review',group='started')
    item=Issue.objects.create(project=p,name="Preserve this item",state=todo,created_by=owner)
    IssueAssignee.objects.create(project=p,issue=item,assignee=owner)
    IssueComment.objects.create(project=p,issue=item,actor=owner,comment_html="<p>Fixture only</p>")
    print(json.dumps(dict(project=str(p.id),issue=str(item.id))))
"""


def docker(*args, **kwargs):
    return subprocess.check_output(["docker", *args], **kwargs).decode().strip()


def infrastructure(stack):
    if docker("context", "inspect", "--format", "{{.Endpoints.docker.Host}}").startswith(
        "unix://"
    ) is False or os.getenv("DOCKER_HOST"):
        raise RuntimeError("Select a local Unix-socket Docker context without DOCKER_HOST")
    name = "plane-lab-" + secrets.token_hex(6)
    docker("network", "create", name)
    stack.callback(docker, "network", "rm", name)

    def start(key, image, port, settings, *args):
        cname = name + "-" + key
        # Pass credentials through the environment instead of command line arguments.
        flags = [arg for k in settings for arg in ("-e", k)]
        cid = docker(
            "run",
            "--rm",
            "-d",
            "--network",
            name,
            "--name",
            cname,
            "-p",
            f"127.0.0.1::{port}",
            *flags,
            image,
            *args,
            env={**os.environ, **settings},
        )
        stack.callback(docker, "rm", "-f", cid)
        return docker("port", cid, str(port)).split(":")[-1]

    db, cache, mq, obj = [secrets.token_hex(24) for _ in range(4)]
    pg = start("db", "postgres:15.7-alpine", 5432, dict(POSTGRES_PASSWORD=db, POSTGRES_DB="lab"))
    red = start(
        "cache",
        "valkey/valkey:7.2.11-alpine",
        6379,
        dict(LAB_PASS=cache),
        "sh",
        "-c",
        'exec valkey-server --requirepass "$LAB_PASS"',
    )
    rabbit = start(
        "mq", "rabbitmq:3.13.6-management-alpine", 5672, dict(RABBITMQ_DEFAULT_USER="lab", RABBITMQ_DEFAULT_PASS=mq)
    )
    storage = start(
        "store",
        "pgsty/silo:RELEASE.2026-09-16T00-00-00Z",
        9000,
        dict(MINIO_ROOT_USER="labstore", MINIO_ROOT_PASSWORD=obj),
        "server",
        "/export",
    )
    for _ in range(60):
        if (
            subprocess.call(["docker", "exec", name + "-db", "pg_isready", "-U", "postgres"], stdout=subprocess.DEVNULL)
            == 0
        ):
            break
        time.sleep(1)
    else:
        raise RuntimeError("PostgreSQL did not start")
    docker(
        "exec",
        name + "-store",
        "sh",
        "-c",
        'for i in $(seq 1 45); do mc alias set local http://127.0.0.1:9000 "$MINIO_ROOT_USER" '
        '"$MINIO_ROOT_PASSWORD" 2>/dev/null && break; sleep 1; done; mc mb local/lab-uploads',
    )
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        origin = f"http://127.0.0.1:{sock.getsockname()[1]}"
    print("Disposable stack", name, origin, flush=True)
    return name + "-db", dict(
        PATH=os.environ["PATH"],
        DJANGO_SETTINGS_MODULE="plane.settings.test",
        EMAIL_HOST="test-smtp.invalid",
        SECRET_KEY=secrets.token_hex(40),
        WEB_URL=origin,
        APP_BASE_URL=origin,
        ALLOWED_HOSTS="127.0.0.1,localhost,testserver",
        USE_MINIO="1",
        LAB_PASSWORD=secrets.token_hex(24),
        DATABASE_URL=f"postgres://postgres:{db}@127.0.0.1:{pg}/lab",
        REDIS_URL=f"redis://:{cache}@127.0.0.1:{red}/0",
        RABBITMQ_HOST="127.0.0.1",
        RABBITMQ_PORT=rabbit,
        RABBITMQ_USER="lab",
        RABBITMQ_PASSWORD=mq,
        AWS_ACCESS_KEY_ID="labstore",
        AWS_SECRET_ACCESS_KEY=obj,
        AWS_S3_ENDPOINT_URL=f"http://127.0.0.1:{storage}",
        AWS_S3_BUCKET_NAME="lab-uploads",
        AWS_EC2_METADATA_DISABLED="true",
    )


def snapshot(container, db, tables=None):
    def query(sql):
        return docker(
            "exec", container, "psql", "-U", "postgres", "-d", db, "-XAt", "-v", "ON_ERROR_STOP=1", "-c", sql
        ).splitlines()

    if tables is None:
        tables = query(
            "select tablename from pg_tables where schemaname='public' "
            "and tablename not in ('django_migrations','django_content_type','auth_permission') order by 1"
        )
    sql = [
        f"""select '{t}',count(*),md5(coalesce(string_agg(md5(to_jsonb(x)::text),''
        order by md5(to_jsonb(x)::text)),'')) from "{t}" x"""
        for t in tables
    ]
    return {line.split("|")[0]: line.split("|")[1:] for line in query(";".join(sql))}


@contextmanager
def server(folder, env):
    origin = env["WEB_URL"]
    with subprocess.Popen(
        [sys.executable, "manage.py", "runserver", origin.split("//")[1], "--noreload"],
        env=env,
        cwd=folder,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    ) as proc:
        try:
            for _ in range(60):
                if proc.poll() is not None:
                    raise RuntimeError("Local server failed to start")
                try:
                    with socket.create_connection(("127.0.0.1", int(origin.split(":")[-1])), timeout=1):
                        break
                except OSError:
                    time.sleep(0.25)
            else:
                raise RuntimeError("Server timeout")
            yield
        finally:
            proc.terminate()
            proc.wait(timeout=10)


def smoke(folder, env, ids, development=False):
    host = env["WEB_URL"]
    url = f"{host}/api/workspaces/upgrade-lab/projects/{ids['project']}/issues/{ids['issue']}/"
    with server(folder, env):
        for name in ("owner", "guest"):
            with requests.Session() as session:
                session.trust_env = False
                token = session.get(host + "/auth/get-csrf-token/", timeout=10).json()["csrf_token"]
                response = session.post(
                    host + "/auth/sign-in/",
                    data=dict(email=name + "@example.invalid", password=env["LAB_PASSWORD"], csrfmiddlewaretoken=token),
                    allow_redirects=False,
                    timeout=10,
                )
                assert response.status_code == 302 and "error_code" not in response.headers["Location"]
                if name == "guest":
                    assert session.patch(url, json={"name": "unauthorized"}, timeout=10).status_code == 403
                else:
                    assert session.get(url, timeout=10).json()["name"] == "Preserve this item"
                if development:
                    assert session.get(url + "development/", timeout=10).status_code == (
                        403 if name == "guest" else 200
                    )
    print("Password login, item read and guest denial passed", flush=True)


def main():
    if not __debug__ or (API / ".env").exists():
        raise RuntimeError("Use a clean checkout without apps/api/.env and enable assertions")
    with ExitStack() as stack:
        temp = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        archive = subprocess.check_output(["git", "archive", BASE, "apps/api"], cwd=API.parents[1])
        subprocess.run(["tar", "-x", "-C", str(temp)], input=archive, check=True)
        old = temp / "apps/api"
        container, env = infrastructure(stack)

        def manage(folder, *args, source=None):
            return subprocess.check_output(
                [sys.executable, "manage.py", *args], cwd=folder, env=env, input=source, text=True
            )

        manage(old, "migrate", "--noinput")
        ids = json.loads(manage(old, "shell", source=SEED).splitlines()[-1])
        smoke(old, env, ids)
        before = snapshot(container, "lab")
        backup = subprocess.check_output(["docker", "exec", container, "pg_dump", "-U", "postgres", "-Fc", "lab"])
        docker("exec", container, "createdb", "-U", "postgres", "restore")
        docker(
            "exec", "-i", container, "pg_restore", "--exit-on-error", "-U", "postgres", "-d", "restore", input=backup
        )
        assert snapshot(container, "restore") == before
        manage(API, "migrate", "--noinput")
        assert snapshot(container, "lab", before) == before
        print(len(before), "baseline tables matched after restore and upgrade", flush=True)
        env["DEVELOPMENT_PROJECTS"] = json.dumps(
            {ids["project"]: {"repos": {"1": {"name": "example/lab", "installation": 1}}}}
        )
        smoke(API, env, ids, True)
        subprocess.run(
            [
                sys.executable,
                "-m",
                "pytest",
                "-q",
                "plane/tests/unit/test_development.py",
                "plane/tests/contract/app/test_authentication.py",
                "plane/tests/contract/app/test_feishu_login.py",
                "plane/tests/contract/app/test_issue_id_project_scope_app.py",
                "plane/tests/contract/app/test_guest_issue_subresource_scope_app.py",
                "plane/tests/contract/app/test_project_member_is_active_authz.py",
                "plane/tests/unit/test_feishu_jit.py",
                "plane/tests/unit/bg_tasks/test_feishu_notification_task.py",
            ],
            cwd=API,
            env=env,
            check=True,
        )
        manage(API, "migrate", "db", "0130", "--noinput")
        env.pop("DEVELOPMENT_PROJECTS")
        smoke(old, env, ids)
        env["DATABASE_URL"] = env["DATABASE_URL"].rsplit("/", 1)[0] + "/restore"
        smoke(old, env, ids)
        print("Schema rollback and independent backup recovery passed")


if __name__ == "__main__":
    main()
