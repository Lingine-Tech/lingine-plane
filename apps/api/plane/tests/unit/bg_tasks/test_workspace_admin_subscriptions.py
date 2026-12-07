# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

import json

import pytest
from django.utils import timezone

from plane.bgtasks.issue_activities_task import issue_activity
from plane.bgtasks.notification_task import notifications
from plane.db.models import (
    Cycle,
    EmailNotificationLog,
    Issue,
    IssueActivity,
    IssueSubscriber,
    Notification,
    Project,
    ProjectMember,
    User,
    WorkspaceMember,
)

pytestmark = pytest.mark.unit


@pytest.fixture
def report_issue(workspace, create_user, mocker):
    project = Project.objects.create(
        name="Private project", identifier="PVT", workspace=workspace, network=0, guest_view_all_features=False
    )
    ProjectMember.objects.create(project=project, member=create_user, role=20)
    actor, _ = add_member(project, "actor", workspace_role=15, project_role=15)
    mocker.patch.object(notifications, "delay", side_effect=notifications.run)
    issue = Issue.objects.create(name="An existing issue", project=project, created_by=actor)
    return issue, actor


def add_member(project, name, *, workspace_role, project_role=None, workspace_active=True, project_active=True):
    user = User.objects.create(email=f"{name}@example.com", username=name)
    membership = WorkspaceMember.objects.create(
        workspace=project.workspace, member=user, role=workspace_role, is_active=workspace_active
    )
    if project_role is not None:
        ProjectMember.objects.create(project=project, member=user, role=project_role, is_active=project_active)
    return user, membership


def run_activity(issue, actor, requested, previous=None, *, kind="issue.activity.updated", notification=True):
    issue_activity(
        type=kind,
        requested_data=json.dumps(requested),
        current_instance=json.dumps(previous) if previous is not None else None,
        issue_id=str(issue.id) if kind != "cycle.activity.created" else None,
        project_id=str(issue.project_id),
        actor_id=str(actor.id),
        epoch=int(timezone.now().timestamp()),
        notification=notification,
    )


def test_first_update_subscribes_and_notifies_every_eligible_admin(report_issue, create_user):
    issue, actor = report_issue
    second_admin, _ = add_member(issue.project, "second-admin", workspace_role=20, project_role=20)
    watcher, _ = add_member(issue.project, "watcher", workspace_role=15, project_role=15)
    IssueSubscriber.objects.create(issue=issue, project=issue.project, subscriber=watcher)
    add_member(issue.project, "project-admin-only", workspace_role=15, project_role=20)
    add_member(issue.project, "no-project-access", workspace_role=20)
    add_member(issue.project, "inactive-project-member", workspace_role=20, project_role=20, project_active=False)
    add_member(issue.project, "inactive-workspace-member", workspace_role=20, project_role=20, workspace_active=False)
    add_member(issue.project, "restricted-project-guest", workspace_role=20, project_role=5)

    for previous, requested in (("low", "high"), ("high", "urgent")):
        run_activity(issue, actor, {"priority": requested}, {"priority": previous})

    automatic_subscribers = IssueSubscriber.objects.filter(issue=issue, is_workspace_admin_subscription=True)
    assert set(automatic_subscribers.values_list("subscriber_id", flat=True)) == {create_user.id, second_admin.id}
    assert Notification.objects.filter(entity_identifier=issue.id).count() == 6
    for user in (create_user, second_admin, watcher):
        assert Notification.objects.filter(entity_identifier=issue.id, receiver=user).count() == 2
    assert not EmailNotificationLog.objects.filter(receiver_id__in=[create_user.id, second_admin.id]).exists()


def test_unchanged_work_item_does_not_add_automatic_subscriptions(report_issue, create_user):
    issue, actor = report_issue
    run_activity(issue, actor, {"priority": "low"}, {"priority": "low"})

    assert not IssueSubscriber.objects.filter(issue=issue, subscriber=create_user).exists()
    assert not Notification.objects.filter(entity_identifier=issue.id, receiver=create_user).exists()


def test_role_demotion_removes_automatic_subscription_and_keeps_manual_one(report_issue, session_client):
    issue, actor = report_issue
    admin, membership = add_member(issue.project, "demoted-admin", workspace_role=20, project_role=20)
    manual_issue = Issue.objects.create(name="Manually followed", project=issue.project, created_by=actor)
    IssueSubscriber.objects.create(issue=manual_issue, project=issue.project, subscriber=admin)
    run_activity(issue, actor, {"priority": "high"}, {"priority": "low"})
    assert IssueSubscriber.objects.filter(issue=issue, subscriber=admin, is_workspace_admin_subscription=True).exists()

    response = session_client.patch(
        f"/api/workspaces/{issue.workspace.slug}/members/{membership.id}/", {"role": 15}, format="json"
    )
    assert response.status_code == 200, response.data
    assert not IssueSubscriber.objects.filter(issue=issue, subscriber=admin).exists()
    assert IssueSubscriber.objects.filter(issue=manual_issue, subscriber=admin).exists()
    run_activity(issue, actor, {"priority": "urgent"}, {"priority": "high"})
    run_activity(manual_issue, actor, {"priority": "urgent"}, {"priority": "high"})
    assert Notification.objects.filter(entity_identifier=issue.id, receiver=admin).count() == 1
    assert Notification.objects.filter(entity_identifier=manual_issue.id, receiver=admin).count() == 1


def test_admin_receives_creation_description_and_batch_updates(report_issue, create_user):
    issue, actor = report_issue
    run_activity(issue, actor, {"name": issue.name}, kind="issue.activity.created")
    run_activity(issue, actor, {"description_html": "<p>one</p>"}, {"description_html": "<p>before</p>"})
    run_activity(issue, actor, {"description_html": "<p>two</p>"}, {"description_html": "<p>one</p>"})
    run_activity(issue, actor, {"target_date": "2026-12-15"}, {"target_date": None}, notification=False)

    inbox = Notification.objects.filter(entity_identifier=issue.id, receiver=create_user)
    assert inbox.count() == 4
    assert inbox.filter(data__issue_activity__verb="created").exists()
    assert inbox.filter(data__issue_activity__new_value="<p>two</p>").exists()
    assert inbox.filter(data__issue_activity__field="target_date").exists()
    assert IssueActivity.objects.filter(issue=issue, field="description").count() == 1


def test_bulk_cycle_move_subscribes_admin_on_each_affected_issue(report_issue, create_user):
    issue, actor = report_issue
    other_issue = Issue.objects.create(name="Another issue", project=issue.project, created_by=actor)
    cycle = Cycle.objects.create(name="This week", project=issue.project, owned_by=actor)
    run_activity(
        issue,
        actor,
        {},
        {
            "updated_cycle_issues": [
                {"issue_id": str(item.id), "new_cycle_id": str(cycle.id)} for item in (issue, other_issue)
            ]
        },
        kind="cycle.activity.created",
    )
    assert set(IssueSubscriber.objects.filter(subscriber=create_user).values_list("issue_id", flat=True)) == {
        issue.id,
        other_issue.id,
    }
    assert Notification.objects.filter(receiver=create_user, data__issue_activity__field="cycles").count() == 2


def test_deleted_issue_notifies_admin_without_adding_subscription(report_issue, create_user):
    issue, actor = report_issue
    Issue.all_objects.filter(pk=issue.pk).update(deleted_at=timezone.now())
    run_activity(issue, actor, {"issue_id": str(issue.id)}, kind="issue.activity.deleted", notification=False)

    notification = Notification.objects.get(entity_identifier=issue.id, receiver=create_user)
    assert notification.data["issue_activity"]["verb"] == "deleted"
    assert not IssueSubscriber.objects.filter(issue=issue).exists()
