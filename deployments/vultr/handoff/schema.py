# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Read via stdin inside the pinned backend. The caller owns the host lock."""

import hashlib
import json
import os
import sys

import django

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "plane.settings.production")

from django.conf import settings
from django.core.cache import cache
from django.core.management import call_command
from django.db import connection, transaction
from django.db.migrations.executor import MigrationExecutor

django.setup()
target = ("db", "0131_development")
tables = {"db_developmentlink", "db_agentrun", "db_githubdelivery"}


def require(ok):
    if not ok:
        raise RuntimeError("Schema or identity invariant failed")


def inspect_schema():
    executor = MigrationExecutor(connection)
    applied = executor.loader.applied_migrations
    require(("db", "0130_feishu_login_identity") in applied)
    plan = [
        (m.app_label, m.name, backwards)
        for m, backwards in executor.migration_plan(executor.loader.graph.leaf_nodes())
    ]
    found = tables.intersection(connection.introspection.table_names())
    if target not in applied:
        require(plan == [(*target, False)] and not found)
        return None
    require(not plan and found == tables)
    with connection.cursor() as c:
        c.execute("""SELECT conrelid::regclass::text, confrelid::regclass::text,
                     condeferrable, condeferred, confdeltype, convalidated
                     FROM pg_constraint WHERE contype='f'
                     AND conrelid IN ('db_agentrun'::regclass,'db_developmentlink'::regclass)""")
        require(
            sorted(c.fetchall())
            == [
                ("db_agentrun", "issues", True, True, "a", True),
                ("db_agentrun", "users", True, True, "a", True),
                ("db_developmentlink", "projects", True, True, "a", True),
            ]
        )
        c.execute(
            "SELECT applied, xmin::text FROM django_migrations WHERE app=%s AND name=%s",
            target,
        )
        (row,) = c.fetchall()
        return {"timestamp": row[0].isoformat(), "transaction": row[1]}


def probe(mode, marker, expected=None, saved=""):
    with transaction.atomic(), connection.cursor() as c:
        c.execute("SELECT pg_try_advisory_xact_lock(hashtext('plane-web-first-0131'))")
        require(c.fetchone()[0])
        legacy = mode == "legacy"
        before = None if legacy else inspect_schema()
        if mode == "renew":
            require(
                saved
                and before == json.loads(saved)
                and cache.add(marker, marker, 86400)
            )
        if mode == "seed":
            require(before is None and cache.add(marker, marker, 86400))
        require(cache.get(marker) == marker and not cache.add(marker, marker, 86400))
        require(0 < cache.ttl(marker) <= 86400)
        require(settings.SESSION_ENGINE == "plane.db.models.session")
        require(
            not any(
                p.get("enable_delegation")
                for p in getattr(settings, "DEVELOPMENT_PROJECTS", {}).values()
            )
        )
        keys = (
            "SECRET_KEY",
            "DATABASE_URL",
            "REDIS_URL",
            "AMQP_URL",
            "WEB_URL",
            "FEISHU_APP_ID",
            "FEISHU_APP_SECRET",
            "FEISHU_WORKSPACE_SLUG",
            "FEISHU_LOGIN_MAP",
            "FEISHU_TENANT_KEY",
            "FEISHU_LOGIN_ENABLED",
            "FEISHU_JIT_ENABLED",
            "LINGINE_PUBLIC_KEY",
            "COOKIE_DOMAIN",
        )
        c.execute(
            "SELECT current_database(), 'sessions'::regclass::oid, 'issues'::regclass::oid"
        )
        digest = hashlib.sha256(
            json.dumps(
                [
                    c.fetchone(),
                    [os.getenv(k) for k in keys],
                    settings.SESSION_COOKIE_NAME,
                    settings.SESSION_COOKIE_SECURE,
                    settings.SESSION_COOKIE_AGE,
                    settings.CSRF_COOKIE_DOMAIN,
                    cache.key_prefix,
                    cache.version,
                ]
            ).encode()
        ).hexdigest()
        runtime = hashlib.sha256(
            json.dumps([os.environb.get(k.encode(), b"").hex() for k in keys]).encode()
        ).hexdigest()
        if expected:
            require(digest == expected)
        if mode == "apply":
            require(before is None and expected)
            call_command("migrate", *target, interactive=False, verbosity=0)
            applied = inspect_schema()
            c.execute("SELECT (txid_current() % 4294967296)::text")
            require(applied and applied["transaction"] == c.fetchone()[0])
            # Persist independent proof before COMMIT. A rollback leaves a
            # stale value which cannot match another transaction's row.
            cache.set(marker + ":transaction", applied, 86400)
            require(cache.get(marker + ":transaction") == applied)
    after = None if legacy else inspect_schema()
    if after:
        require(
            (json.loads(saved) if saved else cache.get(marker + ":transaction"))
            == after
        )
    if legacy or after:
        call_command("migrate", check_unapplied=True, interactive=False, verbosity=0)
    return {"before": before, "applied": after, "identity": digest, "runtime": runtime}


if __name__ == "__main__":
    print(json.dumps(probe(*sys.argv[1:])))
