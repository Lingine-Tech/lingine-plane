# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

import json
from datetime import date
from unittest.mock import Mock

import pytest
import requests
from celery.exceptions import Retry
from django.core.management import call_command
from django.core.management.base import CommandError
from django.utils import timezone

from plane.bgtasks.feishu_notification_task import send_feishu_issue_notifications
from plane.utils.feishu import FEISHU_API
from plane.bgtasks.issue_activities_task import issue_activity
from plane.bgtasks.notification_task import notifications
from plane.db.models import (
    FeishuUserBinding,
    Issue,
    IssueAssignee,
    IssueSubscriber,
    Notification,
    Project,
    ProjectMember,
    State,
    User,
    WorkspaceMember,
)

pytestmark = pytest.mark.unit


@pytest.fixture
def issue(workspace, create_user):
    project = Project.objects.create(
        name="Test Project", identifier="TEST", workspace=workspace, created_by=create_user
    )
    ProjectMember.objects.create(project=project, member=create_user, role=20)
    issue = Issue.objects.create(name="测试任务", project=project)
    IssueAssignee.objects.create(project=project, issue=issue, assignee=create_user)
    return issue


@pytest.fixture
def feishu(issue, create_user, settings, mocker):
    settings.FEISHU_APP_ID = "cli_test"
    settings.FEISHU_APP_SECRET = "test-secret"
    settings.FEISHU_WORKSPACE_SLUG = issue.workspace.slug
    FeishuUserBinding.objects.create(workspace=issue.workspace, app_id="cli_test", user=create_user, open_id="ou_test")
    settings.APP_BASE_URL = "http://localhost:3000"
    mocker.patch.object(notifications, "delay", side_effect=notifications.run)

    def respond(url, **kwargs):
        response = Mock(status_code=200)
        response.json.return_value = {"code": 0, "tenant_access_token": "test-token"}
        return response

    return mocker.patch("plane.utils.feishu.requests.post", side_effect=respond)


def _activity(issue, actor, requested, previous=None, *, notification=False):
    issue_activity(
        type="issue.activity.created" if previous is None else "issue.activity.updated",
        requested_data=json.dumps(requested),
        current_instance=json.dumps(previous) if previous is not None else None,
        issue_id=str(issue.id),
        project_id=str(issue.project_id),
        actor_id=str(actor.id),
        epoch=int(timezone.now().timestamp()),
        notification=notification,
    )


def _send(issue, *, task_id="feishu-test", created=True, activity_ids=None):
    send_feishu_issue_notifications.apply(
        kwargs={
            "issue_id": str(issue.id),
            "project_id": str(issue.project_id),
            "created": created,
            "activity_ids": activity_ids or [],
        },
        task_id=task_id,
        throw=True,
    )


def test_creation_notifies_persisted_assignee(issue, create_user, feishu, mocker, django_capture_on_commit_callbacks):
    enqueue = mocker.patch.object(send_feishu_issue_notifications, "delay")
    with django_capture_on_commit_callbacks(execute=True):
        # A project default assignee can be saved without assignee_ids in the request.
        _activity(issue, create_user, {"name": issue.name})
        enqueue.assert_not_called()
    enqueue.assert_called_once_with(
        issue_id=str(issue.id), project_id=str(issue.project_id), created=True, activity_ids=[], notification_ids=[]
    )
    send_feishu_issue_notifications.apply(kwargs=enqueue.call_args.kwargs, throw=True)

    auth, message = feishu.call_args_list
    assert auth.args[0] == f"{FEISHU_API}/auth/v3/tenant_access_token/internal"
    assert auth.kwargs["json"] == {"app_id": "cli_test", "app_secret": "test-secret"}
    assert not auth.kwargs["allow_redirects"]
    assert message.args[0] == f"{FEISHU_API}/im/v1/messages?receive_id_type=open_id"
    assert message.kwargs["headers"] == {"Authorization": "Bearer test-token"}
    assert message.kwargs["json"]["receive_id"] == "ou_test"
    assert message.kwargs["json"]["msg_type"] == "interactive"
    card = json.loads(message.kwargs["json"]["content"])
    assert card["schema"] == "2.0"
    assert card["header"]["title"]["content"] == "有新任务分配给您"
    summary, button = card["body"]["elements"]
    assert summary["text"]["content"] == f"TEST-{issue.sequence_id} · 测试任务"
    assert button["behaviors"] == [
        {
            "type": "open_url",
            "default_url": f"http://localhost:3000/{issue.workspace.slug}/browse/TEST-{issue.sequence_id}",
        },
    ]


@pytest.mark.parametrize("change_properties", [False, True])
def test_assignment_and_field_changes_notify_only_relevant_assignees(
    change_properties, issue, create_user, feishu, settings, mocker, django_capture_on_commit_callbacks
):
    assignee = User.objects.create(email="assignee@example.com", username="assignee")
    WorkspaceMember.objects.create(workspace=issue.workspace, member=assignee, role=15)
    ProjectMember.objects.create(project=issue.project, member=assignee, role=15)
    IssueAssignee.objects.create(project=issue.project, issue=issue, assignee=assignee)
    FeishuUserBinding.objects.create(
        workspace=issue.workspace, app_id=settings.FEISHU_APP_ID, user=assignee, open_id="ou_added"
    )

    out_of_scope = User.objects.create(email="outsider@example.com", username="outsider")
    WorkspaceMember.objects.create(workspace=issue.workspace, member=out_of_scope, role=15)
    ProjectMember.objects.create(project=issue.project, member=out_of_scope, role=15, is_active=False)
    IssueAssignee.objects.create(project=issue.project, issue=issue, assignee=out_of_scope)
    FeishuUserBinding.objects.create(
        workspace=issue.workspace, app_id=settings.FEISHU_APP_ID, user=out_of_scope, open_id="ou_out"
    )

    before = {"assignee_ids": [str(create_user.id)]}
    after = {"assignee_ids": [str(create_user.id), str(assignee.id)]}
    if change_properties:
        old_state = State.objects.create(project=issue.project, name="待办", group="unstarted")
        new_state = State.objects.create(project=issue.project, name="进行中", group="started")
        before.update(state_id=str(old_state.id), priority="low", target_date=None)
        after.update(state_id=str(new_state.id), priority="high", target_date="2026-12-15")

    enqueue = mocker.patch.object(send_feishu_issue_notifications, "delay")
    with django_capture_on_commit_callbacks(execute=True):
        _activity(issue, create_user, after, before)
    enqueue.assert_called_once()
    send_feishu_issue_notifications.apply(kwargs=enqueue.call_args.kwargs, throw=True)

    messages = {
        call.kwargs["json"]["receive_id"]: json.loads(call.kwargs["json"]["content"])
        for call in feishu.call_args_list[1:]
    }
    assert len(messages) == feishu.call_count - 1
    assert messages["ou_added"]["header"]["title"]["content"] == "有新任务分配给您"
    if change_properties:
        assert set(messages) == {"ou_added", "ou_test"}
        assert messages["ou_test"]["header"]["title"]["content"] == "工作项有更新"
        for card in messages.values():
            text = card["body"]["elements"][1]["text"]["content"]
            assert "状态：待办 → 进行中" in text
            assert "优先级：低 → 高" in text
            assert "截止日期：未设置 → 2026-12-15" in text
    else:
        assert set(messages) == {"ou_added"}


@pytest.mark.parametrize(
    "overrides",
    [
        {"FEISHU_APP_SECRET": ""},
        {"FEISHU_WORKSPACE_SLUG": "different-workspace"},
        {"FEISHU_APP_ID": "cli_different_app"},
    ],
)
def test_no_external_request_without_valid_in_scope_binding(overrides, issue, feishu, settings):
    for name, value in overrides.items():
        setattr(settings, name, value)
    _send(issue)
    feishu.assert_not_called()


def test_timing_out_message_retries_with_same_uuid(issue, feishu, mocker):
    respond = feishu.side_effect

    def timeout_when_sending(url, **kwargs):
        if "/im/v1/" in url:
            raise requests.Timeout("example timeout")
        return respond(url, **kwargs)

    feishu.side_effect = timeout_when_sending
    retry = mocker.patch.object(send_feishu_issue_notifications, "retry", side_effect=Retry())
    with pytest.raises(Retry):
        _send(issue)
    retry.assert_called_once_with(countdown=10)
    first_message = feishu.call_args.kwargs["json"]

    feishu.side_effect = respond
    _send(issue)
    assert feishu.call_args.kwargs["json"] == first_message


def test_feishu_business_error_is_not_treated_as_success(issue, feishu, caplog):
    respond = feishu.side_effect

    def reject_message(url, **kwargs):
        response = respond(url, **kwargs)
        if "/im/v1/" in url:
            response.json.return_value = {"code": 230013, "msg": "sensitive recipient details"}
        return response

    feishu.side_effect = reject_message
    _send(issue)
    assert "Feishu code 230013" in caplog.text
    assert "sensitive recipient details" not in caplog.text


def test_inbox_dispatch_combines_assignee_summary_and_inbox_receivers(
    issue, create_user, feishu, mocker, django_capture_on_commit_callbacks
):
    if issue.state_id is None:
        issue.state = State.objects.create(project=issue.project, name="待办", group="unstarted")
        issue.save(update_fields=["state"])
    actor = User.objects.create(email="actor@example.com", username="actor")
    watcher = User.objects.create(email="watcher@example.com", username="watcher")
    for user in (actor, watcher):
        WorkspaceMember.objects.create(workspace=issue.workspace, member=user, role=15)
        ProjectMember.objects.create(project=issue.project, member=user, role=15)
    IssueSubscriber.objects.create(project=issue.project, issue=issue, subscriber=watcher)
    FeishuUserBinding.objects.create(workspace=issue.workspace, app_id="cli_test", user=watcher, open_id="ou_watcher")
    enqueue = mocker.patch.object(send_feishu_issue_notifications, "delay")

    with django_capture_on_commit_callbacks(execute=True):
        _activity(issue, actor, {"priority": "high"}, {"priority": "low"}, notification=True)
        enqueue.assert_not_called()
    enqueue.assert_called_once()
    assert len(enqueue.call_args.kwargs["notification_ids"]) == 2
    send_feishu_issue_notifications.apply(kwargs=enqueue.call_args.kwargs, throw=True)

    messages = {call.kwargs["json"]["receive_id"]: call.kwargs["json"] for call in feishu.call_args_list[1:]}
    assert feishu.call_count == 3
    assert set(messages) == {"ou_test", "ou_watcher"}
    for message in messages.values():
        card = json.loads(message["content"])
        assert card["body"]["elements"][1]["text"]["content"] == "优先级：低 → 高"


def test_feishu_forwards_a_deleted_issue_without_a_broken_link(
    issue, feishu, mocker, django_capture_on_commit_callbacks
):
    actor = User.objects.create(email="deleter@example.com", username="deleter")
    Issue.all_objects.filter(pk=issue.pk).update(deleted_at=timezone.now())
    enqueue = mocker.patch.object(send_feishu_issue_notifications, "delay")
    with django_capture_on_commit_callbacks(execute=True):
        issue_activity(
            type="issue.activity.deleted",
            requested_data=json.dumps({"issue_id": str(issue.id)}),
            current_instance=None,
            issue_id=str(issue.id),
            project_id=str(issue.project_id),
            actor_id=str(actor.id),
            epoch=int(timezone.now().timestamp()),
        )
    enqueue.assert_called_once()
    send_feishu_issue_notifications.apply(kwargs=enqueue.call_args.kwargs, throw=True)

    assert feishu.call_count == 2
    card = json.loads(feishu.call_args.kwargs["json"]["content"])
    assert card["header"]["title"]["content"] == "工作项已删除"
    assert all(element["tag"] != "button" for element in card["body"]["elements"])


def test_inbox_mentions_and_comments_are_forwarded_without_private_comment_body(issue, create_user, feishu):
    notification_ids = []
    for sender in ("in_app:issue_activities:mentioned", "in_app:issue_activities:assigned"):
        notification = Notification.objects.create(
            receiver=create_user,
            project=issue.project,
            workspace=issue.workspace,
            entity_name="issue",
            entity_identifier=issue.id,
            sender=sender,
            title="created a comment",
            data={"issue_activity": {"field": "comment", "verb": "created", "new_value": "PRIVATE BODY"}},
        )
        notification_ids.append(str(notification.id))
    send_feishu_issue_notifications.apply(
        kwargs={
            "issue_id": str(issue.id),
            "project_id": str(issue.project_id),
            "created": False,
            "activity_ids": [],
            "notification_ids": notification_ids,
        },
        throw=True,
    )
    assert feishu.call_count == 2
    card = json.loads(feishu.call_args.kwargs["json"]["content"])
    assert set(card["body"]["elements"][1]["text"]["content"].splitlines()) == {"有人提及了您", "有新评论"}
    assert "PRIVATE BODY" not in feishu.call_args.kwargs["json"]["content"]


def test_bind_update_and_remove_feishu_user(issue, create_user, feishu):
    args = ("bind_feishu_user", issue.workspace.slug, str(create_user.id))
    with pytest.raises(CommandError, match="valid Feishu open_id"):
        call_command(*args, "invalid-id")
    call_command(*args, "ou_updated")
    assert FeishuUserBinding.objects.get(user=create_user).open_id == "ou_updated"
    call_command(*args, "--remove")
    assert not FeishuUserBinding.objects.filter(user=create_user).exists()


def test_profile_exposes_feishu_only_to_self_and_workplace_members(issue, create_user, session_client, feishu):
    url = f"/api/workspaces/{issue.workspace.slug}/user-profile/{create_user.id}/"
    response = session_client.get(url)
    assert response.status_code == 200
    assert response.data["user_data"]["feishu"] == {
        "open_id": "ou_test",
        "chat_url": "https://applink.feishu.cn/client/chat/open?openId=ou_test",
    }

    viewer = User.objects.create(email="viewer@example.com", username="viewer")
    membership = WorkspaceMember.objects.create(workspace=issue.workspace, member=viewer, role=15)
    session_client.force_authenticate(user=viewer)
    response = session_client.get(url)
    assert response.status_code == 200
    assert response.data["user_data"]["feishu"]["open_id"] == "ou_test"

    membership.role = 5
    membership.save(update_fields=["role"])
    response = session_client.get(url)
    assert response.status_code == 200
    assert "feishu" not in response.data["user_data"]


@pytest.mark.parametrize("valid", [False, True])
def test_bulk_dates_emit_activity_after_valid_save(
    valid, issue, session_client, mocker, django_capture_on_commit_callbacks
):
    another = Issue.objects.create(name="Another work item", project=issue.project)
    url = f"/api/workspaces/{issue.workspace.slug}/projects/{issue.project_id}/issue-dates/"
    pending_updates = [{"id": str(issue.id), "target_date": "2026-12-15"}]
    if not valid:
        pending_updates.append({"id": str(another.id), "start_date": "2026-12-16", "target_date": "2026-12-15"})
    activity = mocker.patch("plane.app.views.issue.base.issue_activity.delay")
    with django_capture_on_commit_callbacks(execute=True):
        response = session_client.post(url, {"updates": pending_updates}, format="json")
        activity.assert_not_called()
    issue.refresh_from_db()

    if valid:
        assert response.status_code == 200
        assert issue.target_date == date(2026, 12, 15)
        activity.assert_called_once()
        assert json.loads(activity.call_args.kwargs["current_instance"]) == {"target_date": None}
        assert json.loads(activity.call_args.kwargs["requested_data"]) == {"target_date": "2026-12-15"}
    else:
        assert response.status_code == 400
        assert issue.target_date is None
        activity.assert_not_called()
