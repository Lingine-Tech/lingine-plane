# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

import base64
import hashlib
import json
import secrets
import time
from urllib.parse import parse_qs, urlsplit

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from django.utils import timezone

from plane.authentication import feishu
from plane.db.models import (
    FeishuLoginIdentity,
    FeishuUserBinding,
    Issue,
    IssueAssignee,
    Project,
    ProjectMember,
    State,
    User,
    Workspace,
    WorkspaceMember,
)
from plane.license.models import Instance

pytestmark = pytest.mark.contract


@pytest.fixture
def account(workspace, settings, tmp_path, mocker):
    settings.FEISHU_LOGIN_ENABLED = True
    settings.FEISHU_APP_ID = "cli_test"
    settings.FEISHU_TENANT_KEY = "tenant"
    settings.FEISHU_WORKSPACE_SLUG = workspace.slug
    settings.WEB_URL = "https://plane.test"
    Instance.objects.create(instance_id="demo", is_setup_done=True, last_checked_at=timezone.now())
    row = FeishuUserBinding.objects.create(
        workspace=workspace, user=workspace.owner, app_id="cli_test", open_id="ou_me"
    )
    settings.FEISHU_LOGIN_MAP = tmp_path / "pins"
    settings.FEISHU_LOGIN_MAP.write_text(json.dumps(dict(issuer=feishu.issuer(), users={"ou_me": str(row.user_id)})))
    mocker.patch.object(feishu, "feishu_post", return_value={"expires_in": 3600, "access_token": "test"})
    info = mocker.patch.object(feishu.requests, "get").return_value
    info.status_code = 200
    info.json.return_value = {"code": 0, "data": {"tenant_key": "tenant", "open_id": "ou_me"}}
    return row


def flow(client):
    start = client.get("/auth/feishu/")
    params = parse_qs(urlsplit(start.url).query)
    assert params["code_challenge_method"] == ["S256"]
    return {"state": params["state"][0], "code": "code"}


def test_login(client, account):
    params = flow(client)
    response = client.get("/auth/feishu/callback/", params)
    assert response.status_code == 302
    assert client.session["_auth_user_id"] == str(account.user_id)
    verifier = feishu.feishu_post.call_args.args[1]["code_verifier"]
    assert len(verifier) >= 43
    assert client.get("/auth/feishu/callback/", params).status_code == 403


@pytest.mark.parametrize(
    "case",
    ["tenant", "app", "unknown", "disabled", "member", "unverified", "state", "duplicate", "conflict", "expired"],
)
def test_denied(client, account, settings, case, mocker):
    params = flow(client)
    data = feishu.requests.get.return_value.json.return_value["data"]
    if case == "tenant":
        data["tenant_key"] = "other"
    elif case == "app":
        settings.FEISHU_APP_ID = "other"
    elif case == "unknown":
        data["open_id"] = "ou_unknown"
    elif case == "disabled":
        account.user.is_active = False
        account.user.save()
    elif case == "member":
        WorkspaceMember.objects.filter(member=account.user).update(is_active=False)
    elif case == "unverified":
        settings.FEISHU_LOGIN_ENABLED = False
    elif case == "state":
        params["state"] = "wrong"
    elif case == "duplicate":
        mocker.patch.object(
            feishu.FeishuUserBinding.objects, "select_related"
        ).return_value.get.side_effect = FeishuUserBinding.MultipleObjectsReturned
    elif case == "conflict":
        settings.FEISHU_LOGIN_MAP.write_text(json.dumps(dict(issuer=feishu.issuer(), users={"ou_me": "other"})))
    else:
        mocker.patch.object(feishu, "time").time.return_value = time.time() + 400
    assert client.get("/auth/feishu/callback/", params).status_code == 403
    assert "_auth_user_id" not in client.session


@pytest.fixture
def proof(account, settings):
    key = Ed25519PrivateKey.generate()
    settings.LINGINE_PUBLIC_KEY = key.public_key().public_bytes_raw().hex()

    def sign(age=0, subject=account.open_id, *, path="/api/v1/users/me/", method="GET", body=b"", source=None):
        claims = [
            int(time.time()) - age,
            secrets.token_hex(16),
            source or feishu.issuer(),
            subject,
            "plane.read" if method == "GET" else "plane.write",
            method,
            path,
            hashlib.sha256(body).hexdigest(),
        ]
        payload = base64.urlsafe_b64encode(json.dumps(claims).encode())
        return {"HTTP_X_API_KEY": "lm3." + payload.decode() + "." + key.sign(payload).hex()}

    return sign


def test_service_proof(client, account, settings, employee, mocker, proof):
    active = mocker.patch.object(feishu, "active_employee")
    path = "/api/v1/users/me/"
    for version in ("lm1.", "lm2."):
        old = proof()["HTTP_X_API_KEY"].replace("lm3.", version)
        assert client.get(path, HTTP_X_API_KEY=old).status_code in (401, 403)
    assert client.get(path, **proof(subject="ou_new")).status_code in (401, 403)
    assert not User.objects.filter(email="new@corp.example").exists()
    assert client.get(path, **proof(60)).status_code in (401, 403)
    assert client.get(path + "?tamper=1", **proof()).status_code in (401, 403)
    headers = proof()
    response = client.get(path, **headers)
    assert response.status_code == 200 and response.json()["id"] == str(account.user_id)
    assert client.get(path, **headers).status_code in (401, 403)
    active.assert_called_once_with(account.open_id)
    active.side_effect = ValueError
    assert client.get(path, **proof()).status_code in (401, 403)
    mocker.stop(active)
    assert scan(client) == 302
    uid = client.session["_auth_user_id"]
    client.logout()
    response = client.get(path, **proof(subject="ou_new"))
    assert response.status_code == 200 and response.json()["id"] == uid
    WorkspaceMember.objects.filter(member_id=uid).update(is_active=False)
    assert client.get(path, **proof(subject="ou_new")).status_code in (401, 403)
    settings.LINGINE_PUBLIC_KEY = ""
    assert client.get(path, **proof()).status_code in (401, 403)


def test_signed_workspace_access(client, account, proof, mocker):
    mocker.patch.object(feishu, "active_employee")
    target = Workspace.objects.create(name="Target", slug="target-2", owner=account.user)
    project = Project.objects.create(workspace=target, name="Private", identifier="PRV", network=0)
    original = Project.objects.create(workspace=account.workspace, name="Original", identifier="PRV", network=0)
    ProjectMember.objects.create(project=original, member=account.user, role=15)
    source = f"/api/v1/workspaces/{account.workspace.slug}/"
    root = f"/api/v1/workspaces/{target.slug}/"
    listing = root + "projects-lite/"
    states = root + f"projects/{project.pk}/states/"

    def get(path):
        return client.get(path, **proof(path=path))

    assert get(listing).status_code == 403
    member = WorkspaceMember.objects.create(workspace=target, member=account.user, role=15)
    assert get(listing).json()["results"] == []
    assert get(states).status_code == 403
    ProjectMember.objects.create(project=project, member=account.user, role=15)
    assert get(states).status_code == 200
    state = State.objects.create(project=project, name="Ready", group="unstarted")
    issue = Issue.objects.create(project=project, state=state, name="Assigned")
    IssueAssignee.objects.create(project=project, issue=issue, assignee=account.user)
    mine = root + f"work-items/mine/?project={project.pk}&status=open"
    assert [row["id"] for row in get(mine).json()["results"]] == [str(issue.pk)]
    assert get(source + "work-items/mine/?project=PRV").json()["results"] == []
    assert client.get(mine, **proof(path=root + "work-items/mine/")).status_code == 403
    assert [item["id"] for item in get(listing).json()["results"]] == [str(project.pk)]
    assert [item["id"] for item in get(source + "projects-lite/").json()["results"]] == [str(original.pk)]
    assert get(source + f"projects/{project.pk}/states/").status_code == 403
    assert client.get(listing, **proof(path=source + "projects-lite/")).status_code == 403
    wrong = [*feishu.issuer()[:2], target.slug]
    assert client.get(listing, **proof(path=listing, source=wrong)).status_code == 403
    member.is_active = False
    member.save()
    assert get(mine).status_code == 403
    assert get(states).status_code == 403
    member.is_active = True
    member.save()
    WorkspaceMember.objects.filter(workspace=account.workspace, member=account.user).update(is_active=False)
    assert get(states).status_code == 403


def test_signed_workspace_write(client, account, proof, mocker):
    mocker.patch.object(feishu, "active_employee")
    target = Workspace.objects.create(name="Target", slug="other", owner=account.user)
    WorkspaceMember.objects.create(workspace=target, member=account.user, role=15)
    project = Project.objects.create(workspace=target, name="Private", identifier="PRV", network=0)
    member = ProjectMember.objects.create(project=project, member=account.user, role=5)
    State.objects.create(name="Backlog", color="#000000", group="backlog", default=True, project=project)
    path = f"/api/v1/workspaces/{target.slug}/projects/{project.pk}/work-items/"
    body = json.dumps(
        dict(
            name="Synthetic",
            start_date="2026-12-22",
            target_date="2026-12-23",
            start_time="23:45",
            target_time="00:15",
            time_zone="Asia/Shanghai",
        )
    ).encode()

    def create(data=body):
        headers = proof(path=path, method="POST", body=body)
        return client.post(path, data, content_type="application/json", **headers)

    assert create().status_code == 403
    member.role = 15
    member.save()
    assert create(b'{"name":"Changed"}').status_code == 403
    assert not Issue.objects.exists()
    assert create().status_code == 201
    item = Issue.objects.get()
    detail = f"{path}{item.pk}/"
    response = client.get(detail, **proof(path=detail))
    assert response.json()["start_time"] == "23:45"
    assert response.json()["target_time"] == "00:15"
    assert response.json()["time_zone"] == "Asia/Shanghai"

    def patch(**fields):
        payload = json.dumps(fields).encode()
        return client.patch(
            detail, payload, content_type="application/json", **proof(path=detail, method="PATCH", body=payload)
        )

    assert patch(target_date="2026-12-22").status_code == 400
    assert patch(target_time="01:01").status_code == 200
    assert patch(name="Renamed").json()["target_time"] == "01:01"
    assert patch(start_time=None, target_time=None).json()["time_zone"] is None
    assert (item.workspace_id, item.project_id, item.created_by_id) == (target.pk, project.pk, account.user_id)


@pytest.fixture
def employee(account, settings, mocker):
    settings.FEISHU_JIT_ENABLED = True
    data = feishu.requests.get.return_value.json.return_value["data"]
    data.update(
        open_id="ou_new", enterprise_email="New@Corp.example", name="新员工", avatar_url="https://img.example/a"
    )
    mocker.patch.object(feishu, "get_feishu_tenant_token", return_value="test")
    oauth = feishu.requests.get.return_value
    directory = mocker.Mock(status_code=200)
    employee = {
        **data,
        "employee_type": 1,
        "status": dict(is_activated=True, is_frozen=False, is_exited=False, is_resigned=False),
    }
    data["enterprise_email"] = "ignored@other.example"
    directory.json.return_value = {"code": 0, "data": {"user": employee}}
    feishu.requests.get.side_effect = lambda url, **kwargs: (
        directory if url.endswith("/contact/v3/users/ou_new") else oauth
    )
    return employee


def scan(client):
    return client.get("/auth/feishu/callback/", flow(client)).status_code


def test_provision_and_reuse(client, employee, account, settings):
    assert scan(client) == 302
    user = User.objects.get(pk=client.session["_auth_user_id"])
    assert user.email == "new@corp.example" and user.display_name == employee["name"]
    assert user.avatar == employee["avatar_url"] and not user.has_usable_password()
    assert not user.is_staff and not user.is_superuser
    assert user.profile.is_onboarded and user.profile.last_workspace_id == account.workspace_id
    membership = WorkspaceMember.objects.get(member=user)
    assert membership.role == 15 and membership.workspace_id == account.workspace_id
    assert feishu.resolve("ou_new").user_id == user.pk
    client.logout()
    settings.FEISHU_JIT_ENABLED = False
    employee.pop("enterprise_email")
    membership.role = 5
    membership.save()
    assert scan(client) == 302
    assert client.session["_auth_user_id"] == str(user.pk)
    membership.refresh_from_db()
    assert membership.role == 5


@pytest.mark.parametrize("case", ["off", "invalid", "missing", "collision", "tenant", "binding", "rollback", "pins"])
def test_no_registration(client, employee, account, settings, case, mocker):
    count = User.objects.count()
    if case == "off":
        settings.FEISHU_JIT_ENABLED = False
    elif case == "invalid":
        employee["enterprise_email"] = "invalid"
    elif case == "missing":
        employee["email"] = employee.pop("enterprise_email")
    elif case == "collision":
        employee["enterprise_email"] = account.user.email.upper()
    elif case == "tenant":
        feishu.requests.get.return_value.json.return_value["data"]["tenant_key"] = "foreign"
    elif case == "binding":
        FeishuUserBinding.objects.filter(pk=account.pk).update(open_id="ou_new")
    elif case == "pins":
        settings.FEISHU_LOGIN_MAP.write_text("{}")
    else:
        mocker.patch.object(feishu, "user_login", side_effect=RuntimeError)
    response = client.get("/auth/feishu/callback/", flow(client))
    assert response.status_code == 403
    assert ("联系管理员创建企业邮箱后重新扫码登录" in response.content.decode()) == (case == "missing")
    assert "_auth_user_id" not in client.session
    assert User.objects.count() == count and not FeishuLoginIdentity.objects.exists()


@pytest.mark.parametrize("case", ["inactive", "removed", "notification", "pin", "deleted"])
def test_no_reprovision(client, employee, account, settings, case):
    assert scan(client) == 302
    client.logout()
    user = FeishuLoginIdentity.objects.get().user
    if case == "inactive":
        User.objects.filter(pk=user.pk).update(is_active=False)
    elif case == "removed":
        WorkspaceMember.objects.filter(member=user).delete()
    elif case == "notification":
        FeishuUserBinding.objects.filter(user=user).update(open_id="ou_changed")
    elif case == "pin":
        settings.FEISHU_LOGIN_MAP.write_text(
            json.dumps(dict(issuer=feishu.issuer(), users={"ou_new": str(account.user_id)}))
        )
    else:
        user.delete()
    employee["enterprise_email"] = "second@corp.example"
    assert scan(client) == 403
    assert not User.objects.filter(email=employee["enterprise_email"]).exists()


def test_existing_login_preserves_credentials(client, account, settings, api_key_client):
    settings.FEISHU_JIT_ENABLED = True
    original = account.user.password
    assert scan(client) == 302
    account.user.refresh_from_db()
    assert account.user.password == original
    assert WorkspaceMember.objects.get(member=account.user, workspace=account.workspace).role == 20
    assert api_key_client.get("/api/v1/users/me/").json()["id"] == str(account.user_id)
    assert not FeishuLoginIdentity.objects.exists()


@pytest.mark.django_db(transaction=True)
def test_two_first_logins(employee):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    from django.db import connections
    from django.test import Client

    ready = Barrier(2)

    def login(code):
        try:
            browser = Client()
            params = flow(browser)
            params["code"] = code
            ready.wait(timeout=10)
            assert browser.get("/auth/feishu/callback/", params).status_code == 302
            return browser.session["_auth_user_id"]
        finally:
            connections.close_all()

    with ThreadPoolExecutor(max_workers=2) as pool:
        users = list(pool.map(login, ("one", "two")))
    assert users == [str(FeishuLoginIdentity.objects.get().user_id)] * 2
    assert User.objects.filter(email="new@corp.example").count() == 1


@pytest.mark.parametrize(
    "case", ["open_id", "external", "unknown", "is_activated", "is_frozen", "is_exited", "is_resigned", "error"]
)
def test_directory_rejection(client, employee, case, mocker):
    if case == "open_id":
        employee["open_id"] = "ou_other"
    elif case == "external":
        employee["employee_type"] = 3
    elif case == "unknown":
        employee["status"].pop("is_exited")
    elif case == "error":
        mocker.patch.object(feishu, "get_feishu_tenant_token", side_effect=RuntimeError)
    else:
        employee["status"][case] = not employee["status"][case]
    assert scan(client) == 403
    assert not FeishuLoginIdentity.objects.exists()
    assert "_auth_user_id" not in client.session
