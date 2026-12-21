# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Cross-version contract tests using only disposable local infrastructure."""

import inspect
import shutil
import subprocess
import sys
import tempfile
from contextlib import ExitStack
from pathlib import Path

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[2] / "apps/api/tools"))
from rehearse_upgrade import API, SEED, infrastructure

APP = "b4fa29ba382a80bd8592f2b211ab0df88640a873"
OLD = "e54fc192b9b51763b80f9ca7a03848c34fc0e28d"


def contract():
    import base64
    import hashlib
    import json
    import os
    import secrets
    import time
    from pathlib import Path
    from unittest.mock import patch

    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    from django.conf import settings
    from django.contrib.auth import get_user
    from django.contrib.auth.models import AnonymousUser
    from django.core.cache import cache
    from django.db import connection
    from django.test.utils import CaptureQueriesContext
    from plane.api.views.user import UserEndpoint
    from plane.authentication import feishu
    from plane.db.models import APIToken, FeishuUserBinding, User, Workspace
    from plane.db.models.session import SessionStore
    from plane.license.api.views.configuration import InstanceConfigurationEndpoint
    from plane.license.api.views.instance import InstanceEndpoint
    from plane.license.models import Instance, InstanceAdmin, InstanceConfiguration
    from rest_framework.test import APIRequestFactory, force_authenticate

    settings.DEBUG = False
    owner = User.objects.get(username="owner")
    guest = User.objects.get(username="guest")
    stage = os.environ["STAGE"]
    store = Path(os.environ["LAB_STATE"])
    subject = "ou_fixture"
    if stage == "seed":
        InstanceAdmin.objects.create(instance=Instance.objects.get(), user=owner)
        FeishuUserBinding.objects.create(
            user=owner,
            workspace=Workspace.objects.get(),
            app_id=settings.FEISHU_APP_ID,
            open_id=subject,
        )
        Path(settings.FEISHU_LOGIN_MAP).write_text(
            json.dumps({"issuer": feishu.issuer(), "users": {subject: str(owner.pk)}})
        )
        InstanceConfiguration.objects.update_or_create(
            key="ENABLE_SIGNUP", defaults={"value": "0", "category": "lab"}
        )
        APIToken.objects.create(user=guest)
        return
    factory = APIRequestFactory()
    instances = "/api/instances/"
    configs = instances + "configurations/"
    me = "/api/v1/users/me/"

    def view(path, user=None, value=None):
        req = (
            factory.get(path)
            if value is None
            else factory.patch(path, {"ENABLE_SIGNUP": value}, format="json")
        )
        if user:
            force_authenticate(req, user=user)
        endpoint = (
            InstanceEndpoint if path == instances else InstanceConfigurationEndpoint
        )
        return endpoint.as_view()(req)

    def read(value):
        for path, user in ((instances, None), (configs, owner)):
            cold = view(path, user)
            assert cold.status_code == 200 and cache.get(path) is not None
            with CaptureQueriesContext(connection) as queries:
                warm = view(path, user)
            assert warm.status_code == 200 and warm.data == cold.data
            assert not any("instance_configurations" in q["sql"] for q in queries)
            if path == instances:
                assert cold.data["config"]["enable_signup"] == (value == "1")
            else:
                assert (
                    next(x["value"] for x in cold.data if x["key"] == "ENABLE_SIGNUP")
                    == value
                )
        assert view(configs, guest).status_code in (401, 403)
        assert view(configs).status_code in (401, 403)

    def api(token, path=me):
        return UserEndpoint.as_view()(factory.get(path, HTTP_X_API_KEY=token))

    if stage == "begin":
        read(InstanceConfiguration.objects.get(key="ENABLE_SIGNUP").value)
        req = factory.get("/auth/feishu/")
        req.user = AnonymousUser()
        req.session = SessionStore()
        assert feishu.begin(req).status_code == 302
        req.session.save()
        store.write_text(
            json.dumps(
                {"flow": req.session["feishu_flow"], "session": req.session.session_key}
            )
        )
        return

    state = json.loads(store.read_text())
    flow = state["flow"]
    req = factory.get("/auth/feishu/callback/", {"state": flow[0], "code": "synthetic"})
    req.user = AnonymousUser()
    req.session = (
        SessionStore(session_key=state["session"])
        if stage == "consume"
        else SessionStore()
    )
    if stage == "replay":
        req.session["feishu_flow"] = flow
    assert 0 <= time.time() - flow[2] < 300
    with (
        patch.object(
            feishu,
            "feishu_post",
            return_value={"expires_in": 3600, "access_token": "fixture"},
        ) as provider,
        patch.object(feishu.requests, "get") as profile,
    ):
        profile.return_value.status_code = 200
        profile.return_value.json.return_value = {
            "code": 0,
            "data": {"open_id": subject, "tenant_key": settings.FEISHU_TENANT_KEY},
        }
        result = feishu.callback(req)
    if stage == "consume":
        provider.assert_called_once()
        profile.assert_called_once()
        assert provider.call_args.args[1]["code_verifier"] == flow[1]
        assert (
            provider.call_args.args[1]["redirect_uri"]
            == "https://testserver/auth/feishu/callback/"
        )
        assert result.status_code == 302 and req.session["_auth_user_id"] == str(
            owner.pk
        )
        state["authenticated"] = req.session.session_key
        nonce = secrets.token_hex(16)
        fields = [
            int(time.time()),
            nonce,
            feishu.issuer(),
            subject,
            "plane.read",
            "GET",
            me,
            hashlib.sha256(b"").hexdigest(),
        ]
        payload = base64.urlsafe_b64encode(json.dumps(fields).encode())
        key = Ed25519PrivateKey.from_private_bytes(
            bytes.fromhex(os.environ["LAB_SIGNER"])
        )
        token = "lm3." + payload.decode() + "." + key.sign(payload).hex()
        with patch.object(feishu, "active_employee") as directory:
            assert api(token, me + "?different=1").status_code in (401, 403)
            reply = api(token)
            assert reply.status_code == 200 and str(reply.data["id"]) == str(owner.pk)
            directory.assert_called_once_with(subject)
        state["issued"] = fields[0]
        state["token"] = token
        state["ttl"] = {}
        for k, limit in (
            ("lingine-used:" + nonce, 60000),
            ("feishu-used:" + flow[0], 310000),
        ):
            ttl = cache.pttl(k)
            assert 0 < ttl <= limit
            state["ttl"][k] = ttl
        assert all(cache.get(k) is not None for k in (configs, instances))
        current = InstanceConfiguration.objects.get(key="ENABLE_SIGNUP").value
        state["next"] = "1" if current == "0" else "0"
        assert view(configs, guest, state["next"]).status_code in (401, 403)
        assert all(cache.get(k) is not None for k in (configs, instances))
        assert view(configs, owner, state["next"]).status_code == 200
        assert all(cache.get(k) is None for k in (configs, instances))
        store.write_text(json.dumps(state))
        return
    assert stage == "replay" and result.status_code == 403
    provider.assert_not_called()
    profile.assert_not_called()
    req.session = SessionStore(session_key=state["authenticated"])
    assert get_user(req).pk == owner.pk
    assert 0 <= time.time() - state["issued"] < 30
    assert SessionStore(session_key=state["authenticated"])["_auth_user_id"] == str(
        owner.pk
    )
    with patch.object(feishu, "active_employee") as directory:
        assert api(state["token"]).status_code in (401, 403)
        directory.assert_not_called()
    for k, ttl in state["ttl"].items():
        assert 0 < cache.pttl(k) < ttl and not cache.add(k, True, 60)
    assert all(cache.get(k) is None for k in (configs, instances))
    read(state["next"])
    token = APIToken.objects.get(user=guest).token
    reply = api(token)
    assert reply.status_code == 200 and str(reply.data["id"]) == str(guest.pk)
    assert api(token + "invalid").status_code in (401, 403)


def main():
    if not __debug__ or (API / ".env").exists():
        raise RuntimeError("Require assertions and a clean checkout")
    with ExitStack() as stack:
        root = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        for name, sha in (("old", OLD), ("green", APP)):
            dest = root / name
            dest.mkdir()
            archive = subprocess.check_output(
                ["git", "archive", sha, "apps/api"], cwd=API.parents[1]
            )
            subprocess.run(["tar", "-xf", "-", "-C", dest], input=archive, check=True)
        old = root / "old/apps/api"
        green = root / "green/apps/api"
        fallback = root / "fallback"
        shutil.copytree(old, fallback)
        for f in (
            "plane/db/models/__init__.py",
            "plane/db/models/development.py",
            "plane/db/migrations/0131_development.py",
            "migrations_lockfile.txt",
        ):
            shutil.copyfile(green / f, fallback / f)
        _, env = infrastructure(stack)
        key = Ed25519PrivateKey.generate()
        env.update(
            WEB_URL="https://testserver",
            FEISHU_APP_ID="lab",
            FEISHU_APP_SECRET="lab",
            FEISHU_TENANT_KEY="lab",
            FEISHU_LOGIN_ENABLED="1",
            FEISHU_WORKSPACE_SLUG="upgrade-lab",
            FEISHU_LOGIN_MAP=str(root / "map"),
            LAB_STATE=str(root / "state"),
            LINGINE_PUBLIC_KEY=key.public_key().public_bytes_raw().hex(),
            LAB_SIGNER=key.private_bytes_raw().hex(),
        )

        def exercise(path, stage):
            body = (
                (SEED if stage == "seed" else "")
                + "\n"
                + inspect.getsource(contract)
                + "\ncontract()\n"
            )
            subprocess.run(
                [sys.executable, "manage.py", "shell"],
                input=body,
                text=True,
                cwd=path,
                env={**env, "STAGE": stage},
                stdout=subprocess.DEVNULL,
                check=True,
                timeout=60,
            )

        subprocess.run(
            [sys.executable, "manage.py", "migrate", "--noinput", "-v", "0"],
            cwd=green,
            env=env,
            check=True,
        )
        exercise(green, "seed")
        for start, end in (
            (old, green),
            (green, old),
            (green, fallback),
            (fallback, green),
        ):
            exercise(start, "begin")
            exercise(end, "consume")
            exercise(start, "replay")
            print(
                start.relative_to(root),
                end.relative_to(root),
                "contracts passed",
                flush=True,
            )


if __name__ == "__main__":
    main()
