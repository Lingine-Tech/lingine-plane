# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

# Python imports
import logging
import os
from uuid import uuid4

# Django imports
from django.core.mail import EmailMessage, get_connection
from django.db import transaction

# Third party imports
from rest_framework import status
from rest_framework.parsers import JSONParser
from rest_framework.response import Response
from drf_spectacular.utils import OpenApiResponse

# Module imports
from plane.api.serializers import UserLiteSerializer
from plane.api.serializers.user import UserImportSerializer
from plane.api.views.base import BaseAPIView
from plane.authentication.utils.host import base_host
from plane.authentication.utils.initial_password import generate_initial_password
from plane.db.models import Profile, User
from plane.license.api.permissions.instance import InstanceAdminPermission
from plane.license.utils.instance_value import get_configuration_value, get_email_configuration
from plane.utils.openapi.decorators import user_docs
from plane.utils.openapi import USER_EXAMPLE

logger = logging.getLogger("plane.api")


def _send_initial_passwords(credentials, email_config, login_url):
    host, username, smtp_password, port, use_tls, use_ssl, sender = email_config
    sent = set()
    try:
        # Always use SMTP, even when the development default mail backend logs email bodies.
        with get_connection(
            backend="django.core.mail.backends.smtp.EmailBackend",
            host=host,
            port=int(port),
            username=username,
            password=smtp_password,
            use_tls=use_tls == "1",
            use_ssl=use_ssl == "1",
            timeout=5,
        ) as connection:
            for user, initial_password in credentials:
                message = EmailMessage(
                    subject="Your Plane account is ready",
                    body=(
                        f"Sign in to Plane: {login_url}\n\n"
                        f"Login email: {user.email}\n"
                        f"Temporary password: {initial_password}\n\n"
                        "You must change this password before you can use Plane."
                    ),
                    from_email=sender,
                    to=[user.email],
                    connection=connection,
                )
                if message.send():
                    sent.add(user.id)
    except Exception as error:
        # SMTP errors can include addresses and message content; only log the exception type.
        logger.warning("Initial password mail was not fully delivered (%s)", type(error).__name__)
    return sent


class UserEndpoint(BaseAPIView):
    serializer_class = UserLiteSerializer
    model = User

    @user_docs(
        operation_id="get_current_user",
        summary="Get current user",
        description="Retrieve the authenticated user's profile information including basic details.",
        responses={
            200: OpenApiResponse(
                description="Current user profile",
                response=UserLiteSerializer,
                examples=[USER_EXAMPLE],
            ),
        },
    )
    def get(self, request):
        """Get current user

        Retrieve the authenticated user's profile information including basic details.
        Returns user data based on the current authentication context.
        """
        serializer = UserLiteSerializer(request.user)
        return Response(serializer.data, status=status.HTTP_200_OK)


class UserImportEndpoint(BaseAPIView):
    permission_classes = [InstanceAdminPermission]
    parser_classes = [JSONParser]
    serializer_class = UserImportSerializer

    @user_docs(
        operation_id="import_users",
        summary="Import new user accounts",
        description=(
            "Create up to ten new accounts using an instance administrator's API key. "
            "The entire batch is rejected if an address is already registered. "
            "Set send_credentials=true and omit passwords to generate and email temporary passwords over TLS. "
            "The administrator receives those passwords once in the creation response, with delivery status. "
            "Email addresses are not marked as verified, and no workspace membership is created."
        ),
        request=UserImportSerializer,
        responses={
            201: UserImportSerializer,
            400: OpenApiResponse(description="Invalid import payload"),
            403: OpenApiResponse(description="Instance administrator required; password login must be enabled"),
            409: OpenApiResponse(description="One or more addresses are already registered"),
            503: OpenApiResponse(description="Password email requires SMTP over TLS and a configured Plane URL"),
        },
    )
    def post(self, request):
        (email_password_enabled,) = get_configuration_value(
            [{"key": "ENABLE_EMAIL_PASSWORD", "default": os.environ.get("ENABLE_EMAIL_PASSWORD")}]
        )
        if email_password_enabled == "0":
            return Response(
                {"error": "Email/password authentication is disabled."},
                status=status.HTTP_403_FORBIDDEN,
            )

        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        entries = serializer.validated_data["users"]
        if User.objects.filter(email__in=[entry["email"] for entry in entries]).exists():
            return Response(
                {"error": "One or more email addresses are already registered."},
                status=status.HTTP_409_CONFLICT,
            )

        send_credentials = serializer.validated_data["send_credentials"]
        if send_credentials:
            email_config = get_email_configuration()
            host, _, _, port, use_tls, use_ssl, sender = email_config
            login_url = base_host(request=request, is_app=True)
            try:
                valid_port = 0 < int(port) <= 65535
            except (TypeError, ValueError):
                valid_port = False
            if not all((host, sender, login_url, valid_port)) or (use_tls == "1") == (use_ssl == "1"):
                return Response(
                    {"error": "Configure the Plane URL and SMTP with either TLS or SSL to email temporary passwords."},
                    status=status.HTTP_503_SERVICE_UNAVAILABLE,
                )

        users = []
        credentials = []
        with transaction.atomic(durable=send_credentials):
            for entry in entries:
                user = User(
                    email=entry["email"],
                    username=uuid4().hex,
                    is_email_verified=False,
                    is_password_reset_required=send_credentials,
                )
                password = generate_initial_password() if send_credentials else entry["password"]
                user.set_password(password)
                user.save()
                Profile.objects.create(user=user)
                users.append(user)
                if send_credentials:
                    credentials.append((user, password))

        data = self.get_serializer({"users": users}).data
        if send_credentials:
            # Send only after creation. Never put the plaintext in a persistent Celery message.
            sent = _send_initial_passwords(credentials, email_config, login_url)
            for row, (user, password) in zip(data["users"], credentials, strict=True):
                row["temporary_password"] = password
                row["email_sent"] = user.id in sent
        return Response(data, status=status.HTTP_201_CREATED, headers={"Cache-Control": "no-store"})
