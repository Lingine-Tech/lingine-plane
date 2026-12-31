# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from uuid import uuid4

import pytest
from django.db import connections
from django.utils import timezone
from rest_framework.test import APIClient

from plane.db.models import (
    Estimate,
    EstimatePoint,
    Issue,
    IssueAssignee,
    Module,
    ModuleIssue,
    ProjectMember,
    State,
    User,
    WorkItemLease,
    WorkspaceMember,
)
from plane.tests.contract.api.test_my_work_items import assigned, make_project

pytestmark = [pytest.mark.contract, pytest.mark.django_db]


@pytest.fixture
def task(workspace, create_user):
    project = make_project(workspace, create_user)
    issue = assigned(project, create_user)
    root = f"/api/v1/workspaces/{workspace.slug}/projects/{project.pk}/"
    return issue, root + f"work-items/{issue.pk}/lease/"


def send(client, url, token, action="claim", **fields):
    body = {"lease": token, "action": action, "operation_id": str(uuid4()), **fields}
    return client.post(url, body, format="json")


def test_lifecycle(api_key_client, task, create_user):
    issue, url = task
    token = str(uuid4())
    client = api_key_client
    op = str(uuid4())
    assert not client.get(url).json()["active"]
    result = send(client, url, token, operation_id=op)
    assert result.status_code == 200, result.content
    assert result.json()["owner"] == str(create_user.pk)
    assert token not in result.content.decode()
    assert result.json() == client.get(url).json() == send(client, url, token, operation_id=op).json()
    assert send(client, url, token, "renew", operation_id=op).json()["error"] == "operation_id_reused"
    assert send(client, url, token, "renew").json()["expires"] > result.json()["expires"]
    assert send(client, url, str(uuid4())).json()["error"] == "reserved"
    assert send(client, url, token, "progress", progress=48).json()["progress"] == 48
    mine = f"/api/v1/workspaces/{issue.workspace.slug}/work-items/mine/"
    assert client.get(mine).json()["results"][0]["lease"] == client.get(url).json()
    assert send(client, url, token, "finish").json()["error"] == "completion_state_required"
    release = str(uuid4())
    assert not send(client, url, token, "release", operation_id=release).json()["active"]
    other = str(uuid4())
    assert send(client, url, other).json()["progress"] == 48
    assert send(client, url, token, "release", operation_id=release).status_code == 200
    assert send(client, url, token, operation_id=op).json()["error"] == "stale_lease"
    assert send(client, url, other, "check").status_code == 200
    WorkItemLease.objects.filter(issue=issue).update(expires_at=timezone.now())
    assert send(client, url, other, "renew").json()["error"] == "stale_lease"
    assert send(client, url, token).status_code == 200
    completed = State.objects.create(project=issue.project, group="completed", name="Done")
    Issue.objects.filter(pk=issue.pk).update(state=completed)
    final = send(client, url, token, "finish").json()
    assert final["progress"] == 100 and not final["active"]
    assert send(client, url, other).json()["error"] == "closed_work_item"
    assert IssueAssignee.objects.get(issue=issue).assignee_id == create_user.id


def test_access(api_key_client, workspace, task, create_user):
    issue, url = task
    token = str(uuid4())
    assert send(api_key_client, url, token).status_code == 200
    other = User.objects.create(email="other@example.org", username="other")
    WorkspaceMember.objects.create(workspace=workspace, member=other, role=15)
    ProjectMember.objects.create(project=issue.project, member=other, role=15)
    client = APIClient()
    client.force_authenticate(user=other)
    assert send(client, url, token, "renew").json()["error"] == "stale_lease"
    foreign = make_project(workspace, create_user, "WEB")
    assert api_key_client.get(url.replace(str(issue.project_id), str(foreign.pk))).status_code == 404
    assert api_key_client.get(url.replace(f"/{workspace.slug}/", "/other/")).status_code in (403, 404)
    membership = ProjectMember.objects.filter(project=issue.project, member=other)
    membership.update(role=5)
    assert client.get(url).status_code == 404
    assert send(client, url, token).status_code == 403
    membership.update(is_active=False)
    assert client.get(url).status_code == 403
    WorkspaceMember.objects.filter(member=create_user).update(is_active=False)
    assert send(api_key_client, url, token, "renew").status_code == 403


@pytest.mark.django_db(transaction=True)
def test_concurrent_first_claim(task, api_token):
    _, url = task
    barrier = Barrier(2)

    def acquire(token):
        try:
            client = APIClient()
            client.credentials(HTTP_X_API_KEY=api_token.token)
            barrier.wait(timeout=10)
            return send(client, url, token).status_code
        finally:
            connections.close_all()

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(acquire, [str(uuid4()), str(uuid4())])) == [200, 409]


def test_metadata(api_key_client, workspace, create_user):
    project = make_project(workspace, create_user)
    estimate = Estimate.objects.create(project=project, name="Sizes", type="categories")
    point = EstimatePoint.objects.create(estimate=estimate, project=project, key=1, value="M")
    root = f"/api/v1/workspaces/{workspace.slug}/"
    path = root + f"projects/{project.id}/"
    points = path + f"estimates/{estimate.pk}/estimate-points/"
    assert api_key_client.get(points).json()[0]["id"] == str(point.pk)
    assert api_key_client.post(points, [], format="json").status_code == 405
    other = make_project(workspace, create_user, "WEB")
    assert api_key_client.get(points.replace(str(project.pk), str(other.pk))).status_code == 404
    issue = assigned(project, create_user)
    module = Module.objects.create(project=project, name="active")
    ModuleIssue.objects.create(project=project, module=module, issue=issue)
    archived = Module.objects.create(project=project, name="old", archived_at=timezone.now())
    ModuleIssue.objects.create(project=project, module=archived, issue=issue)
    removed = Module.objects.create(project=project, name="removed")
    ModuleIssue.objects.create(project=project, module=removed, issue=issue, deleted_at=timezone.now())
    for url in [path + f"work-items/{issue.pk}/", root + "work-items/QA-1/"]:
        assert "modules" not in api_key_client.get(url).json()
        assert api_key_client.get(url, {"expand": "modules"}).json()["modules"] == [str(module.pk)]
    ProjectMember.objects.filter(project=project).update(is_active=False)
    assert api_key_client.get(points).status_code == 403
