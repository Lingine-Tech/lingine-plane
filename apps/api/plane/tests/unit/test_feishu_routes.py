# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

from uuid import uuid4

import pytest

from plane.authentication import feishu

pytestmark = pytest.mark.unit


def test_route_limits(settings):
    settings.FEISHU_WORKSPACE_SLUG = "source"
    project_id = uuid4()
    prefix = f"/api/v1/workspaces/target-2/projects/{project_id}/"
    lease = prefix + f"work-items/{project_id}/lease/"
    points = prefix + f"estimates/{project_id}/estimate-points/"
    assert feishu.allowed_route("GET", lease)
    assert feishu.allowed_route("POST", lease)
    assert not feishu.allowed_route("PATCH", lease)
    assert feishu.allowed_route("GET", points)
    assert not feishu.allowed_route("POST", points)
    assert feishu.allowed_route("GET", prefix + "cycles/")
    assert feishu.allowed_route("POST", prefix + f"cycles/{project_id}/transfer-issues/")
    assert not feishu.allowed_route("DELETE", prefix + "work-items/")
    assert not feishu.allowed_route("POST", prefix + "members/")
    assert feishu.allowed_route("GET", "/api/v1/workspaces/other/projects-lite/")
    mine = "/api/v1/workspaces/other/work-items/mine/"
    assert feishu.allowed_route("GET", mine)
    assert not feishu.allowed_route("POST", mine)
    assert not feishu.allowed_route("GET", mine + "other/")
    for slug in ("", "..", "a/b", "a%2Fb", "a" * 49):
        assert not feishu.allowed_route("GET", f"/api/v1/workspaces/{slug}/projects-lite/")
