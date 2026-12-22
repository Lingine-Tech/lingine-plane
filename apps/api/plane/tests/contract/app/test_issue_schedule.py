# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

import pytest
from plane.db.models import Issue, Project, ProjectMember, State

pytestmark = pytest.mark.contract


def test_app_calendar_schedule(workspace, api_client, settings):
    settings.WEB_URL = "https://plane.example.invalid"
    user = workspace.owner
    project = Project.objects.create(workspace=workspace, name="Calendar", identifier="CAL")
    ProjectMember.objects.create(project=project, member=user, role=15)
    State.objects.create(project=project, name="Backlog", color="#000000", group="backlog", default=True)
    api_client.force_authenticate(user=user)
    root = f"/api/workspaces/{workspace.slug}/projects/{project.pk}/"
    url = root + "issues/"
    data = dict(
        name="Event",
        start_date="2026-08-31",
        target_date="2026-10-03",
        start_time="23:45",
        target_time="01:30",
        time_zone="Asia/Shanghai",
    )
    response = api_client.post(url, data, format="json")
    assert response.status_code == 201, response.data
    issue = Issue.objects.get()
    legacy = Issue.objects.create(project=project, workspace=workspace, name="All day", start_date="2026-09-06")
    params = dict(calendar_range="2026-09-01,2026-09-30", group_by="target_date", per_page=100)
    response = api_client.get(url, params)
    assert response.status_code == 200, response.data
    assert str(legacy.pk) in response.content.decode(), response.data
    assert str(issue.pk) in response.content.decode() and b"23:45" in response.content
    more = api_client.get(url, {"calendar_range": params["calendar_range"], "target_date": "None"})
    assert more.status_code == 200
    assert [row["id"] for row in more.json()["results"]] == [str(legacy.pk)]
    assert api_client.get(url, {"calendar_range": "2026-10-01,2026-09-01"}).status_code == 400
    detail = f"{url}{issue.pk}/"
    assert api_client.get(detail).json()["time_zone"] == "Asia/Shanghai"
    assert api_client.patch(detail, {"target_date": "2026-08-31"}, format="json").status_code == 400
    assert (
        api_client.post(
            root + "issue-dates/", {"updates": [{"id": str(issue.id), "target_date": "2026-08-31"}]}, format="json"
        ).status_code
        == 400
    )
    assert api_client.patch(detail, {"start_time": None, "target_time": None}, format="json").status_code == 204
    issue.refresh_from_db()
    assert issue.start_time is issue.target_time is issue.time_zone is None
