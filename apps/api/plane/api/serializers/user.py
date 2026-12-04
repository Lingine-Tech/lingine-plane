# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

from rest_framework import serializers

# Module imports
from plane.authentication.utils.password import is_password_strong
from plane.db.models import User

from .base import BaseSerializer


class UserLiteSerializer(BaseSerializer):
    """
    Lightweight user serializer for minimal data transfer.

    Provides essential user information including names, avatar, and contact details
    optimized for member lists, assignee displays, and user references.
    """

    avatar_url = serializers.CharField(
        help_text="Avatar URL",
        read_only=True,
    )

    class Meta:
        model = User
        fields = [
            "id",
            "first_name",
            "last_name",
            "email",
            "avatar",
            "avatar_url",
            "display_name",
            "email",
        ]
        read_only_fields = fields


class UserImportEntrySerializer(serializers.Serializer):
    id = serializers.UUIDField(read_only=True)
    email = serializers.EmailField(max_length=254)
    password = serializers.CharField(max_length=128, trim_whitespace=False, write_only=True, required=False)
    is_email_verified = serializers.BooleanField(read_only=True)
    temporary_password = serializers.CharField(read_only=True)
    email_sent = serializers.BooleanField(read_only=True)

    def validate_email(self, value):
        return value.lower()

    def validate_password(self, value):
        if not is_password_strong(value):
            raise serializers.ValidationError("Password is not strong enough.")
        return value


class UserImportSerializer(serializers.Serializer):
    users = UserImportEntrySerializer(many=True, allow_empty=False, max_length=10)
    send_credentials = serializers.BooleanField(default=False, write_only=True)

    def validate(self, attrs):
        sends_temporary_passwords = attrs["send_credentials"]
        for entry in attrs["users"]:
            if sends_temporary_passwords and "password" in entry:
                raise serializers.ValidationError({"users": "Omit passwords when sending generated credentials."})
            if not sends_temporary_passwords and "password" not in entry:
                raise serializers.ValidationError({"users": "Each imported account must include a password."})
        return attrs

    def validate_users(self, users):
        emails = {user["email"] for user in users}
        if len(emails) != len(users):
            raise serializers.ValidationError("Use each email only once per import.")
        return users
