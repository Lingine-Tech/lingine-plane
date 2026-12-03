# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

from urllib.parse import parse_qs, urlsplit

import pytest
from django.contrib.auth.tokens import PasswordResetTokenGenerator
from django.db import IntegrityError
from django.test import Client
from django.urls import reverse
from django.utils import timezone
from rest_framework import status

from plane.authentication.utils.initial_password import InitialPasswordTokenGenerator, generate_initial_password
from plane.authentication.utils.password import is_password_strong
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


@pytest.fixture
def smtp(settings, mocker):
    settings.APP_BASE_URL = "https://plane.example.invalid"
    mocker.patch(
        "plane.api.views.user.get_email_configuration",
        return_value=("smtp.example.invalid", "mailer", "smtp-test-secret", 587, "1", "0", "mailer@example.invalid"),
    )
    connection = mocker.MagicMock()
    connection.__enter__.return_value = connection
    connection.send_messages.return_value = 1
    transport = mocker.patch("plane.api.views.user.get_connection", return_value=connection)
    return transport, connection


def test_emails_unique_generated_passwords_and_redacts_the_admin_response(
    api_key_client, instance_admin, smtp, audit_task
):
    transport, connection = smtp
    response = api_key_client.post(
        URL,
        {"send_credentials": True, "users": [{"email": "first@example.invalid"}, {"email": "second@example.invalid"}]},
        format="json",
    )
    assert response.status_code == status.HTTP_201_CREATED
    assert response.headers["Cache-Control"] == "no-store"
    rows = response.json()["users"]
    assert len({row["temporary_password"] for row in rows}) == 2
    assert connection.send_messages.call_count == 2
    assert transport.call_args.kwargs["use_tls"] is True
    assert transport.call_args.kwargs["backend"] == "django.core.mail.backends.smtp.EmailBackend"
    for row, delivery in zip(rows, connection.send_messages.call_args_list, strict=True):
        user = User.objects.get(email=row["email"])
        password = row["temporary_password"]
        message = delivery.args[0][0]
        assert row["email_sent"] is True
        assert is_password_strong(password) and user.check_password(password) and user.password != password
        assert user.is_password_reset_required and not user.is_email_verified
        assert message.to == [user.email]
        assert "Sign in to Plane: https://plane.example.invalid" in message.body
        assert f"Login email: {user.email}" in message.body
        assert f"Temporary password: {password}" in message.body
    audit = audit_task.call_args.kwargs["log_data"]
    assert audit["body"] == audit["response_body"] == "[REDACTED]"


def test_unconfirmed_mail_delivery_preserves_created_account(api_key_client, instance_admin, smtp):
    smtp[1].send_messages.side_effect = OSError("simulated mail delivery failure")
    response = api_key_client.post(
        URL, {"send_credentials": True, "users": [{"email": "new@example.invalid"}]}, format="json"
    )
    assert response.status_code == status.HTTP_201_CREATED
    row = response.json()["users"][0]
    assert row["email_sent"] is False
    assert User.objects.get(email="new@example.invalid").check_password(row["temporary_password"])


def test_unencrypted_smtp_rejects_batch_before_saving_users(api_key_client, instance_admin, smtp, mocker):
    mocker.patch(
        "plane.api.views.user.get_email_configuration",
        return_value=("smtp.example.invalid", None, None, 25, "0", "0", "mailer@example.invalid"),
    )
    response = api_key_client.post(
        URL, {"send_credentials": True, "users": [{"email": "new@example.invalid"}]}, format="json"
    )
    assert response.status_code == status.HTTP_503_SERVICE_UNAVAILABLE
    assert not User.objects.filter(email="new@example.invalid").exists()
    smtp[0].assert_not_called()


@pytest.mark.parametrize(
    ("sign_in_path", "remote_addr"),
    [
        ("/auth/sign-in/", "127.0.0.21"),
        ("/auth/spaces/sign-in/", "127.0.0.22"),
        ("/api/instances/admins/sign-in/", "127.0.0.23"),
    ],
)
def test_initial_password_must_be_changed_before_login(instance_admin, settings, sign_in_path, remote_addr):
    settings.APP_BASE_URL = "https://plane.example.invalid"
    temporary_password = generate_initial_password()
    user = User(email="first-login@example.invalid", username="first-login", is_password_reset_required=True)
    user.set_password(temporary_password)
    user.save()
    Profile.objects.get_or_create(user=user)
    if sign_in_path.startswith("/api/instances/"):
        InstanceAdmin.objects.create(user=user, instance=Instance.objects.get())

    # All three entry points share the same throttle cache in the test stack.
    client = Client(HTTP_USER_AGENT="Plane Test Browser", REMOTE_ADDR=remote_addr)
    response = client.post(sign_in_path, {"email": user.email, "password": temporary_password})
    target = urlsplit(response["Location"])
    assert target.path == "/accounts/reset-password/"
    assert "_auth_user_id" not in client.session
    assert response["Cache-Control"] == "no-store"
    params = parse_qs(target.query)
    uid, token = params["uidb64"][0], params["token"][0]
    assert InitialPasswordTokenGenerator().check_token(user, token)
    assert not PasswordResetTokenGenerator().check_token(user, token)

    reset_path = f"/auth/reset-password/{uid}/{token}/"
    reused = client.post(reset_path, {"password": temporary_password})
    assert urlsplit(reused["Location"]).path.rstrip("/") == "/accounts/reset-password"
    user.refresh_from_db()
    assert user.is_password_reset_required

    changed = client.post(reset_path, {"password": PASSWORD})
    assert urlsplit(changed["Location"]).path.rstrip("/") == "/sign-in"
    user.refresh_from_db()
    assert user.check_password(PASSWORD) and not user.check_password(temporary_password)
    assert not user.is_password_reset_required and not user.is_email_verified
    assert not InitialPasswordTokenGenerator().check_token(user, token)

    client.post(reverse("sign-in"), {"email": user.email, "password": PASSWORD})
    assert client.session["_auth_user_id"] == str(user.id)
