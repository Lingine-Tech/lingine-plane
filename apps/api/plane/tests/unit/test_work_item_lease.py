# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

from uuid import uuid4

import pytest

from plane.api.views.work_item_lease import LeaseRequest

pytestmark = pytest.mark.unit


@pytest.mark.parametrize("action, progress", [("progress", 100), ("progress", -1), ("renew", 0), ("progress", None)])
def test_invalid_progress(action, progress):
    body = {"lease": str(uuid4()), "operation_id": str(uuid4()), "action": action}
    if progress is not None:
        body["progress"] = progress
    assert not LeaseRequest(data=body).is_valid()


def test_private_lease_and_operation():
    body = {"lease": str(uuid4()), "action": "claim"}
    assert not LeaseRequest(data=body).is_valid()
    check = LeaseRequest(data=dict(body, action="check"))
    assert check.is_valid()
    assert "lease" not in check.data
    assert not LeaseRequest(data={"action": "check"}).is_valid()
