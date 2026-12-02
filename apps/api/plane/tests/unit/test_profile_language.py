# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

import pytest

from plane.db.models import Profile

pytestmark = pytest.mark.unit


def test_profile_defaults_to_simplified_chinese():
    assert Profile().language == "zh-CN"


def test_profile_preserves_explicit_language():
    assert Profile(language="en").language == "en"
