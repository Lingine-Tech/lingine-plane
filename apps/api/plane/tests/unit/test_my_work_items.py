# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

from uuid import uuid4

import pytest

from plane.api.views.my_work_items import MyWorkItemFilters

pytestmark = pytest.mark.unit


def test_my_work_item_defaults_and_project_selectors():
    project_id = uuid4()
    for raw, expected in [(" qa ", "QA"), (str(project_id), project_id)]:
        filters = MyWorkItemFilters(data={"project": raw})
        assert filters.is_valid(), filters.errors
        assert filters.validated_data == {"project": expected, "status": "open", "order_by": "priority"}


@pytest.mark.parametrize("selector", ["", "   ", "invalid-project-uuid"])
def test_invalid_project_does_not_expand_to_workspace(selector):
    filters = MyWorkItemFilters(data={"project": selector})
    assert not filters.is_valid()
    assert "project" in filters.errors
