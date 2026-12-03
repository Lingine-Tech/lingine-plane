# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

import pytest

from plane.api.serializers.user import UserImportSerializer


pytestmark = pytest.mark.unit
PASSWORD = "Quartz-Herb!River_829-Ladder"


def test_normalizes_email():
    serializer = UserImportSerializer(data={"users": [{"email": "  New@Example.com  ", "password": PASSWORD}]})

    assert serializer.is_valid(), serializer.errors
    assert serializer.validated_data["users"][0]["email"] == "new@example.com"


@pytest.mark.parametrize(
    "users",
    [
        [],
        [{"email": f"new-{index}@example.com", "password": PASSWORD} for index in range(11)],
        [{"email": "new@example.com", "password": PASSWORD}, {"email": " New@Example.com ", "password": PASSWORD}],
        [{"email": "not-an-email", "password": PASSWORD}],
        [{"email": "new@example.com", "password": "password"}],
    ],
    ids=["empty", "too-many", "duplicate", "invalid-email", "weak-password"],
)
def test_rejects_invalid_batch(users):
    serializer = UserImportSerializer(data={"users": users})

    assert not serializer.is_valid()
    assert "users" in serializer.errors


@pytest.mark.parametrize(
    ("send_credentials", "password", "valid"),
    [(False, None, False), (True, None, True), (True, PASSWORD, False)],
)
def test_generated_credential_mode_is_explicit(send_credentials, password, valid):
    entry = {"email": "new@example.invalid"}
    if password:
        entry["password"] = password
    serializer = UserImportSerializer(data={"send_credentials": send_credentials, "users": [entry]})
    assert serializer.is_valid() is valid
