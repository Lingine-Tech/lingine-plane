# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

import pytest
from django.core.exceptions import ValidationError

from plane.authentication.feishu import enterprise_email

pytestmark = pytest.mark.unit


def test_employee_email(settings):
    settings.FEISHU_JIT_DOMAINS = {"corp.example"}
    assert enterprise_email({"enterprise_email": " A@CORP.example "}) == "a@corp.example"


@pytest.mark.parametrize("value", [None, "", 1, "a", "a@sub.corp.example", "a@corp.example.org", "a@other.example"])
def test_reject_unapproved_address(settings, value):
    settings.FEISHU_JIT_DOMAINS = {"corp.example"}
    with pytest.raises((ValidationError, ValueError)):
        enterprise_email({"enterprise_email": value, "email": "fallback@corp.example"})
