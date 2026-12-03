# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

import pytest
from django.db import IntegrityError
from django.utils import timezone
from rest_framework import status

from plane.db.models import Profile, User, WorkspaceMember
from plane.license.models import Instance, InstanceAdmin


pytestmark = [pytest.mark.contract, pytest.mark.django_db]
URL = "/api/v1/users/import/"
PASSWORD = "Quartz-Herb!River_829-Ladder"


@pytest.fixture
def instance_admin(create_user, settings, monkeypatch):
    settings.SKIP_ENV_VAR = False
    monkeypatch.setenv("ENABLE_EMAIL_PASSWORD", "1")
    instance = Instance.objects.create(instance_id="test-instance", last_checked_at=timezone.now(), is_setup_done=True)
    InstanceAdmin.objects.create(user=create_user, instance=instance)
    return create_user


@pytest.fixture(autouse=True)
def audit_task(mocker):
    return mocker.patch("plane.middleware.logger.process_logs.delay")


def test_instance_admin_imports_unverified_regular_users(api_key_client, instance_admin, audit_task, monkeypatch):
    # An instance administrator can provision users without enabling public registration.
    monkeypatch.setenv("ENABLE_SIGNUP", "0")
    response = api_key_client.post(
        URL,
        {
            "users": [
                {"email": " Alice@Example.com ", "password": PASSWORD, "is_email_verified": True, "is_superuser": True},
                {"email": "bob@example.com", "password": "Meadow-Orbit#Mint_490-Shelter"},
            ]
        },
        format="json",
    )

    assert response.status_code == status.HTTP_201_CREATED, response.data
    alice = User.objects.get(email="alice@example.com")
    bob = User.objects.get(email="bob@example.com")
    assert response.json() == {
        "users": [{"id": str(user.id), "email": user.email, "is_email_verified": False} for user in [alice, bob]]
    }
    assert alice.check_password(PASSWORD)
    assert bob.check_password("Meadow-Orbit#Mint_490-Shelter")
    assert not alice.is_superuser
    assert not alice.is_staff
    assert Profile.objects.filter(user__in=[alice, bob]).count() == 2
    assert not WorkspaceMember.objects.filter(member__in=[alice, bob]).exists()
    audit = audit_task.call_args.kwargs["log_data"]
    assert (audit["path"], audit["response_code"]) == (URL, status.HTTP_201_CREATED)
    assert audit["body"] == audit["response_body"] == "[REDACTED]"


def test_workspace_admin_key_does_not_grant_instance_import(api_key_client, workspace):
    response = api_key_client.post(URL, {"users": [{"email": "new@example.com", "password": PASSWORD}]}, format="json")

    assert response.status_code == status.HTTP_403_FORBIDDEN
    assert not User.objects.filter(email="new@example.com").exists()


def test_instance_admin_session_without_key_cannot_import(api_client, instance_admin):
    api_client.force_login(instance_admin)
    response = api_client.post(URL, {"users": [{"email": "new@example.com", "password": PASSWORD}]}, format="json")

    assert response.status_code == status.HTTP_401_UNAUTHORIZED
    assert not User.objects.filter(email="new@example.com").exists()


def test_existing_email_rejects_entire_batch(api_key_client, instance_admin):
    response = api_key_client.post(
        URL,
        {
            "users": [
                {"email": "new@example.com", "password": PASSWORD},
                {"email": instance_admin.email.upper(), "password": PASSWORD},
            ]
        },
        format="json",
    )

    assert response.status_code == status.HTTP_409_CONFLICT
    assert not User.objects.filter(email="new@example.com").exists()
    instance_admin.refresh_from_db()
    assert not instance_admin.check_password(PASSWORD)


def test_password_authentication_setting_is_respected(api_key_client, instance_admin, monkeypatch):
    monkeypatch.setenv("ENABLE_EMAIL_PASSWORD", "0")
    response = api_key_client.post(URL, {"users": [{"email": "new@example.com", "password": PASSWORD}]}, format="json")

    assert response.status_code == status.HTTP_403_FORBIDDEN
    assert not User.objects.filter(email="new@example.com").exists()


def test_invalid_batch_is_not_logged_or_partially_created(api_key_client, instance_admin, audit_task):
    response = api_key_client.post(
        URL,
        {"users": [{"email": "new@example.com", "password": PASSWORD}, {"email": "bad", "password": "password"}]},
        format="json",
    )

    assert response.status_code == status.HTTP_400_BAD_REQUEST
    assert not User.objects.filter(email="new@example.com").exists()
    audit = audit_task.call_args.kwargs["log_data"]
    assert audit["body"] == audit["response_body"] == "[REDACTED]"


def test_rolls_back_user_if_profile_creation_fails(api_key_client, instance_admin, mocker):
    mocker.patch("plane.api.views.user.Profile.objects.create", side_effect=IntegrityError)
    response = api_key_client.post(URL, {"users": [{"email": "new@example.com", "password": PASSWORD}]}, format="json")

    assert response.status_code == status.HTTP_400_BAD_REQUEST
    assert not User.objects.filter(email="new@example.com").exists()
