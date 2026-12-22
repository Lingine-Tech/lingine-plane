# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

from datetime import date, time

import pytest

from plane.api.serializers.issue import IssueSerializer
from plane.app.serializers.issue import IssueCreateSerializer
from plane.db.models import Issue


pytestmark = pytest.mark.unit


@pytest.mark.parametrize("serializer", [IssueSerializer, IssueCreateSerializer])
@pytest.mark.parametrize(
    "change,valid",
    [
        ({"target_time": "12:23"}, True),
        ({"start_time": "12:23:00"}, False),
        ({"start_time": "09:23:00"}, True),
        ({"start_time": "09:23:30"}, False),
        ({"target_time": "01:00", "target_date": "2026-03-09"}, True),
        ({"target_date": "2026-03-07"}, False),
        ({"start_time": "24:00"}, False),
        ({"start_time": "9:1"}, False),
        ({"time_zone": "localtime"}, False),
        ({"time_zone": "Mars/Test"}, False),
        ({"time_zone": None}, False),
        ({"start_time": "02:30"}, False),
        ({"start_time": None, "target_time": None}, True),
        ({"start_date": None}, True),
        ({"start_date": None, "start_time": "10:30"}, False),
    ],
)
def test_schedule_patch(serializer, change, valid):
    issue = Issue(
        start_date=date(2026, 3, 8),
        target_date=date(2026, 3, 8),
        start_time=time(9),
        target_time=time(11),
        time_zone="America/New_York",
    )
    patch = serializer(issue, data=change, partial=True)
    assert patch.is_valid() == valid, patch.errors
    if valid and "start_date" in change:
        assert patch.validated_data["start_time"] is None
    if valid and "target_time" in change and change["target_time"] is None:
        assert patch.validated_data["time_zone"] is None
