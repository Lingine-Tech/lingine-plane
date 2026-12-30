# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

from datetime import date

import pytest
from django.utils import timezone

from plane.db.models import (
    Issue,
    IssueAssignee,
    IssueLabel,
    Label,
    Project,
    ProjectMember,
    State,
    User,
    Workspace,
    WorkspaceMember,
)

pytestmark = [pytest.mark.contract, pytest.mark.django_db]


@pytest.fixture
def mine(workspace):
    return f"/api/v1/workspaces/{workspace.slug}/work-items/mine/"


def make_project(workspace, user, identifier="QA", role=15):
    project = Project.objects.create(workspace=workspace, identifier=identifier, name=identifier)
    ProjectMember.objects.create(project=project, member=user, role=role)
    return project


def assigned(project, user, group="unstarted", **fields):
    state, _ = State.objects.get_or_create(project=project, name=group, group=group)
    issue = Issue(project=project, name="Login", state=state, **fields)
    issue.save(created_by_id=user.id)
    IssueAssignee.objects.create(issue=issue, project=project, assignee=user)
    return issue


def test_project_and_workspace_scope(api_key_client, mine, workspace, create_user):
    qa = make_project(workspace, create_user)
    issue = assigned(qa, create_user, priority="high")
    label = Label.objects.create(workspace=workspace, project=qa, name="Login")
    IssueLabel.objects.create(project=qa, issue=issue, label=label)
    other = make_project(workspace, create_user, "WEB")
    assigned(other, create_user)
    outside = Workspace.objects.create(name="Other", slug="other", owner=create_user)
    WorkspaceMember.objects.create(workspace=outside, member=create_user, role=20)
    assigned(make_project(outside, create_user), create_user)

    for selector in ("qa", str(qa.id)):
        response = api_key_client.get(mine, {"project": selector})
        assert response.status_code == 200
        page = response.json()
        assert page["total_count"] == 1
        (item,) = page["results"]
        assert item["id"] == str(issue.pk)
        assert item["identifier"] == "QA-1"
        assert item["project"] == {"id": str(qa.id), "identifier": "QA", "name": "QA"}
        assert item["state"]["group"] == "unstarted"
        assert item["labels"] == ["Login"]
        assert item["assignees"][0]["id"] == str(create_user.pk)
        assert "description_html" not in item
    assert api_key_client.get(mine).json()["total_count"] == 2
    assert api_key_client.get(mine, {"project": "unknown"}).json()["total_count"] == 0


def test_visibility_and_assignment(api_key_client, mine, workspace, create_user):
    project = make_project(workspace, create_user, role=5)
    own = assigned(project, create_user)
    foreign = assigned(project, create_user)
    Issue.objects.filter(pk=foreign.pk).update(created_by=None)
    removed = assigned(project, create_user)
    IssueAssignee.objects.filter(issue=removed).update(deleted_at=timezone.now())
    assigned(project, create_user, is_draft=True)
    assigned(project, create_user, archived_at=date.today())
    Issue.objects.create(name="Unassigned", project=project, state=own.state)
    assert [row["id"] for row in api_key_client.get(mine).json()["results"]] == [str(own.pk)]
    Project.objects.filter(pk=project.pk).update(guest_view_all_features=True)
    assert api_key_client.get(mine).json()["total_count"] == 2
    ProjectMember.objects.filter(project=project).update(deleted_at=timezone.now())
    assert api_key_client.get(mine).json()["total_count"] == 0
    WorkspaceMember.objects.filter(workspace=workspace).update(is_active=False)
    assert api_key_client.get(mine).status_code == 403


def test_shared_assignment_and_lost_project_access(api_key_client, mine, workspace, create_user):
    project = make_project(workspace, create_user)
    other = User.objects.create(email="other@plane.test", username="other")
    ProjectMember.objects.create(project=project, member=other, role=15)
    assigned(project, other)
    shared = assigned(project, other)
    IssueAssignee.objects.create(project=project, issue=shared, assignee=create_user)
    rows = api_key_client.get(mine, {"project": "QA"}).json()["results"]
    assert [row["id"] for row in rows] == [str(shared.id)]
    assert {user["id"] for user in rows[0]["assignees"]} == {str(create_user.id), str(other.id)}
    ProjectMember.objects.filter(project=project, member=create_user).update(is_active=False)
    assert api_key_client.get(mine, {"project": "QA"}).json()["total_count"] == 0


def test_filter_before_paging(api_key_client, mine, workspace, create_user):
    project = make_project(workspace, create_user)
    assigned(project, create_user, group="completed")
    assigned(project, create_user, group="cancelled")
    low = assigned(project, create_user, priority="low")
    high = assigned(project, create_user, group="started", priority="urgent")
    first = api_key_client.get(mine, {"per_page": 1}).json()
    assert first["total_count"] == 2
    assert first["results"][0]["id"] == str(high.pk)
    second = api_key_client.get(mine, {"per_page": 1, "cursor": first["next_cursor"]}).json()
    assert api_key_client.get(mine, {"per_page": 1, "page": 2}).json() == second
    assert api_key_client.get(mine, {"per_page": 1, "page": 3}).json()["results"] == []
    assert api_key_client.get(mine, {"page": 2, "cursor": first["next_cursor"]}).status_code == 400
    assert not second["next_page_results"]
    assert second["results"][0]["id"] == str(low.pk)
    for params, count in [
        ({"status": "all"}, 4),
        ({"status": "started"}, 1),
        ({"priority": "low"}, 1),
        ({"updated_after": high.updated_at.isoformat()}, 0),
    ]:
        assert api_key_client.get(mine, params).json()["total_count"] == count


def test_requires_authentication(api_client, mine):
    assert api_client.get(mine).status_code in (401, 403)


def test_bad_filters(api_key_client, mine):
    for key in ("status", "priority", "order_by", "updated_after", "cursor", "per_page"):
        assert api_key_client.get(mine, {key: "invalid"}).status_code == 400
    for page in ("", 0, -1, "bad", 2147483648):
        assert api_key_client.get(mine, {"page": page}).status_code == 400
    assert api_key_client.get(mine, {"project_id": "QA"}).status_code == 400
    assert api_key_client.get(mine, {"project": ""}).status_code == 400
    assert api_key_client.get(mine, {"project": ["QA", "WEB"]}).status_code == 400
    assert api_key_client.post(mine, {}, format="json").status_code == 405
