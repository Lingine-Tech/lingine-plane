# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

# Python imports
import os
from uuid import uuid4

# Django imports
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
from plane.db.models import Profile, User
from plane.license.api.permissions.instance import InstanceAdminPermission
from plane.license.utils.instance_value import get_configuration_value
from plane.utils.openapi.decorators import user_docs
from plane.utils.openapi import USER_EXAMPLE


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
            "Email addresses are not marked as verified, and no workspace membership is created."
        ),
        request=UserImportSerializer,
        responses={
            201: UserImportSerializer,
            400: OpenApiResponse(description="Invalid import payload"),
            403: OpenApiResponse(description="Instance administrator required; password login must be enabled"),
            409: OpenApiResponse(description="One or more addresses are already registered"),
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

        users = []
        with transaction.atomic():
            for entry in entries:
                user = User(email=entry["email"], username=uuid4().hex, is_email_verified=False)
                user.set_password(entry["password"])
                user.save()
                Profile.objects.create(user=user)
                users.append(user)

        return Response(self.get_serializer({"users": users}).data, status=status.HTTP_201_CREATED)
