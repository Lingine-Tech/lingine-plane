# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Exercise forward and fallback ORM deletion on a disposable database."""

from contextlib import ExitStack
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

from rehearse_upgrade import API, SEED, infrastructure


def run(folder, src, env):
    r = subprocess.run(
        [sys.executable, "manage.py", "shell"], cwd=folder, env=env, input=src, text=True, capture_output=True
    )
    print(r.stdout, r.stderr, flush=True)
    r.check_returncode()
    return r.stdout


if __name__ == "__main__":
    if not __debug__ or (API / ".env").exists():
        raise RuntimeError("Use a clean checkout without .env and enable assertions")
    with ExitStack() as stack:
        lab = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        (lab / "base").mkdir()
        archive = subprocess.check_output(
            ["git", "archive", "e54fc192b9b51763b80f9ca7a03848c34fc0e28d", "apps/api"], cwd=API.parents[1]
        )
        subprocess.run(["tar", "-x", "-C", str(lab / "base")], input=archive, check=True)
        shutil.copytree(lab / "base", lab / "compat")
        for name in (
            "plane/db/models/__init__.py",
            "plane/db/models/development.py",
            "plane/db/migrations/0131_development.py",
            "migrations_lockfile.txt",
        ):
            shutil.copyfile(API / name, lab / "compat/apps/api" / name)
        container, env = infrastructure(stack)
        env["REDIS_URL"] = env["REDIS_URL"].rsplit("/", 1)[0] + "/1"
        base = lab / "base/apps/api"
        compat = lab / "compat/apps/api"
        for folder in (base, API):
            subprocess.run(
                [sys.executable, "manage.py", "migrate", "--noinput"],
                cwd=folder,
                env=env,
                stdout=subprocess.DEVNULL,
                check=True,
            )
            if folder == base:
                run(base, SEED, env)
                run(
                    base,
                    """from django.core.cache import cache
from plane.db.models.session import SessionStore
session = SessionStore()
session["oauth_probe"] = "pending"
session.save()
assert cache.add("lingine-used:handoff", True, 60)
assert cache.add("feishu-used:handoff", True, 310)
cache.set("/api/instances/", "old", 600)
""",
                    env,
                )
        run(
            API,
            """from plane.db.models import *
project = Project.objects.get()
Project.objects.create(name="Links only",identifier="LINKS",workspace=project.workspace)
AgentRun.objects.create(issue=Issue.objects.get(),requester=User.objects.get(username="guest"),repo=1,context={})
DevelopmentLink.objects.create(project=project,repo=1,key="pr/1",revision="1",data={})
""",
            env,
        )
        for folder in (API, compat):
            run(
                folder,
                """from django.core.cache import cache
from plane.db.models.session import Session, SessionStore
assert SessionStore(session_key=Session.objects.get().session_key)["oauth_probe"] == "pending"
cache.delete("/api/instances/")
assert cache.get("/api/instances/") is None
for key, lifetime in [("lingine-used:handoff", 60), ("feishu-used:handoff", 310)]:
    assert not cache.add(key, True, lifetime)
    assert 0 < cache.ttl(key) <= lifetime
print("Session, targeted invalidation and replay markers passed")
""",
                env,
            )
        for folder in (base, API, compat):
            print(folder, flush=True)
            result = run(
                folder,
                """from plane.db.models import Issue,Project,User
from django.db import transaction,connection,IntegrityError
from unittest.mock import patch
from plane.bgtasks.deletion_task import soft_delete_related_objects
for cls in [Issue,User,Project]:
 for soft in ([False] if cls==User else [True,False]):
    try:
     with transaction.atomic(), patch.object(soft_delete_related_objects,'delay',soft_delete_related_objects.run):
        filters={User:{"username":"guest"},Project:{"identifier":"LAB"},Issue:{}}
        o=cls.objects.get(**filters[cls])
        if cls==User:o.delete()
        else:o.delete(soft=soft)
        with connection.cursor() as c:
            c.execute("SET CONSTRAINTS ALL IMMEDIATE")
            c.execute("select (select count(*) from db_agentrun),(select count(*) from db_developmentlink)")
            print(cls.__name__,soft,c.fetchone())
        transaction.set_rollback(True)
    except IntegrityError as e:print(cls.__name__,soft,"blocked",e.__cause__.diag.constraint_name)
try:
 with transaction.atomic():
    # Exercise the project FK independently from the run tied to the issue.
    link_only=Project.objects.get(identifier="LINKS")
    with connection.cursor() as c:
        c.execute("UPDATE db_developmentlink SET project_id=%s", [link_only.pk])
        link_only.delete(soft=False)
        c.execute("SET CONSTRAINTS ALL IMMEDIATE")
        c.execute("SELECT count(*) FROM db_developmentlink")
        print("Link only",c.fetchone())
    transaction.set_rollback(True)
except IntegrityError as e:print("Link only blocked",e.__cause__.diag.constraint_name)
""",
                env,
            )

            assert "Issue True (1, 1)" in result and "Project True (1, 1)" in result
            if folder == base:
                assert result.count("False blocked db_agentrun_") == 3
                assert "Link only blocked db_developmentlink_project_id" in result
            else:
                assert "Issue False (0, 1)" in result and "User False (0, 1)" in result
                assert "Project False (0, 0)" in result
                assert "Link only (0,)" in result
