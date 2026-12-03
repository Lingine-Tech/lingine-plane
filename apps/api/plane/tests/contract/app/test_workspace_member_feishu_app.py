# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

from unittest.mock import Mock

import pytest

from plane.db.models import FeishuUserBinding, User, WorkspaceMember
from plane.utils.feishu import FEISHU_API

pytestmark = pytest.mark.contract


@pytest.fixture
def target(workspace, settings):
    settings.FEISHU_APP_ID = "cli_test"
    settings.FEISHU_APP_SECRET = "test-secret"
    settings.FEISHU_WORKSPACE_SLUG = workspace.slug
    user = User.objects.create(username="binding-target", email="target@example.invalid")
    WorkspaceMember.objects.create(workspace=workspace, member=user, role=15)
    return user


@pytest.fixture
def feishu(mocker):
    upstream = mocker.patch("plane.utils.feishu.requests.post")

    def respond(rows, *, code=0):
        auth = Mock(status_code=200)
        auth.json.return_value = {"code": 0, "tenant_access_token": "test-token"}
        lookup = Mock(status_code=200)
        lookup.json.return_value = {"code": code, "data": {"user_list": rows}}
        upstream.side_effect = [auth, lookup]
        return upstream

    return respond


def _url(workspace, target):
    return f"/api/workspaces/{workspace.slug}/members/{target.id}/feishu/"


@pytest.mark.parametrize(
    ("contact", "lookup_payload"),
    [
        ("employee@example.invalid", {"emails": ["employee@example.invalid"]}),
        ("+1 (202) 555-0104", {"mobiles": ["+12025550104"]}),
    ],
)
def test_admin_lookup_creates_and_updates_binding(session_client, workspace, target, feishu, contact, lookup_payload):
    url = _url(workspace, target)
    assert session_client.get(url).data == {"enabled": True, "open_id": None}

    upstream = feishu([{"user_id": "ou_first"}])
    response = session_client.post(url, {"contact": contact}, format="json")
    assert response.status_code == 200
    assert response.data == {
        "enabled": True,
        "open_id": "ou_first",
        "chat_url": "https://applink.feishu.cn/client/chat/open?openId=ou_first",
    }
    assert upstream.call_args.args[0] == f"{FEISHU_API}/contact/v3/users/batch_get_id?user_id_type=open_id"
    assert upstream.call_args.kwargs["headers"] == {"Authorization": "Bearer test-token"}
    assert upstream.call_args.kwargs["json"] == lookup_payload
    binding = FeishuUserBinding.objects.get(workspace=workspace, user=target, app_id="cli_test")
    assert binding.open_id == "ou_first"

    feishu([{"user_id": "ou_updated"}])
    assert session_client.post(url, {"contact": contact}, format="json").status_code == 200
    assert session_client.get(url).data["open_id"] == "ou_updated"
    binding.refresh_from_db()
    assert binding.open_id == "ou_updated"


@pytest.mark.parametrize("role", [5, 15, 20])
def test_members_list_only_exposes_active_same_app_chat_links(session_client, workspace, target, create_user, role):
    WorkspaceMember.objects.filter(workspace=workspace, member=create_user).update(role=role)
    FeishuUserBinding.objects.create(workspace=workspace, user=target, app_id="cli_test", open_id="ou_target")
    FeishuUserBinding.objects.create(workspace=workspace, user=create_user, app_id="cli_other", open_id="ou_other_app")
    url = f"/api/workspaces/{workspace.slug}/members/"
    response = session_client.get(url)
    assert response.status_code == 200
    rows = {str(row["member"]["id"]): row for row in response.data}
    if role == 5:
        assert all("feishu_chat_url" not in row for row in rows.values())
        return
    assert rows[str(target.id)]["feishu_chat_url"] == "https://applink.feishu.cn/client/chat/open?openId=ou_target"
    assert rows[str(create_user.id)]["feishu_chat_url"] is None

    WorkspaceMember.objects.filter(workspace=workspace, member=target).update(is_active=False)
    rows = {str(row["member"]["id"]): row for row in session_client.get(url).data}
    assert rows[str(target.id)]["feishu_chat_url"] is None


@pytest.mark.parametrize("role", [5, 15])
def test_non_admin_cannot_read_or_bind_feishu(session_client, workspace, target, create_user, feishu, role):
    WorkspaceMember.objects.filter(workspace=workspace, member=create_user).update(role=role)
    upstream = feishu([{"user_id": "ou_never_bound"}])
    url = _url(workspace, target)
    assert session_client.get(url).status_code == 403
    assert session_client.post(url, {"contact": "employee@example.invalid"}, format="json").status_code == 403
    upstream.assert_not_called()
    assert not FeishuUserBinding.objects.filter(workspace=workspace, user=target).exists()


def test_admin_cannot_lookup_non_member_or_suspended_member(session_client, workspace, target, feishu):
    upstream = feishu([{"user_id": "ou_not_allowed"}])
    url = _url(workspace, target)
    WorkspaceMember.objects.filter(workspace=workspace, member=target).update(is_active=False)
    assert session_client.post(url, {"contact": "employee@example.invalid"}, format="json").status_code == 404
    WorkspaceMember.objects.filter(workspace=workspace, member=target).delete(soft=False)
    assert session_client.post(url, {"contact": "employee@example.invalid"}, format="json").status_code == 404
    upstream.assert_not_called()


@pytest.mark.parametrize(
    ("rows", "upstream_code", "response_code", "error"),
    [
        ([], 0, 404, "not_found"),
        ([{"user_id": "ou_first"}, {"user_id": "ou_second"}], 0, 409, "ambiguous_contact"),
        ([{"user_id": "ou_someone_else"}], 0, 409, "already_bound"),
        ([{"user_id": "malformed"}], 0, 502, "lookup_failed"),
        ([], 99991672, 502, "lookup_failed"),
    ],
)
def test_lookup_failure_leaves_binding_unchanged(
    session_client, workspace, target, create_user, feishu, rows, upstream_code, response_code, error
):
    FeishuUserBinding.objects.create(
        workspace=workspace, app_id="cli_test", user=create_user, open_id="ou_someone_else"
    )
    binding = FeishuUserBinding.objects.create(
        workspace=workspace, app_id="cli_test", user=target, open_id="ou_previous"
    )
    feishu(rows, code=upstream_code)
    response = session_client.post(_url(workspace, target), {"contact": "employee@example.invalid"}, format="json")
    assert response.status_code == response_code
    assert response.data == {"code": error}
    binding.refresh_from_db()
    assert binding.open_id == "ou_previous"


def test_invalid_contact_and_disabled_app_do_not_call_feishu(session_client, workspace, target, feishu, settings):
    upstream = feishu([{"user_id": "ou_never_bound"}])
    url = _url(workspace, target)
    assert session_client.post(url, {"contact": "abc"}, format="json").data == {"code": "invalid_contact"}
    settings.FEISHU_WORKSPACE_SLUG = "another-workspace"
    assert session_client.get(url).data == {"enabled": False, "open_id": None}
    assert session_client.post(url, {"contact": "employee@example.invalid"}, format="json").status_code == 503
    upstream.assert_not_called()
