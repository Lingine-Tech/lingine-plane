# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

import secrets
from urllib.parse import urlencode

from django.contrib.auth.tokens import PasswordResetTokenGenerator
from django.http import HttpResponseRedirect
from django.utils.encoding import smart_bytes
from django.utils.http import urlsafe_base64_encode

from plane.authentication.utils.host import base_host


class InitialPasswordTokenGenerator(PasswordResetTokenGenerator):
    # Proving knowledge of an admin-issued password must not also verify the mailbox.
    key_salt = "plane.authentication.initial_password.InitialPasswordTokenGenerator"

    def check_token(self, user, token):
        return bool(user and user.is_active and user.is_password_reset_required and super().check_token(user, token))


def generate_initial_password() -> str:
    # 192 bits of randomness, plus characters required by the reset form's complexity rules.
    return f"{secrets.token_urlsafe(24)}!Aa0"


def initial_password_redirect(request, user) -> HttpResponseRedirect | None:
    if not user.is_password_reset_required:
        return None
    params = urlencode(
        {
            "uidb64": urlsafe_base64_encode(smart_bytes(user.id)),
            "token": InitialPasswordTokenGenerator().make_token(user),
            "email": user.email,
        }
    )
    origin = base_host(request=request, is_app=True)
    response = HttpResponseRedirect(f"{origin.rstrip('/')}/accounts/reset-password/?{params}")
    response["Cache-Control"] = "no-store"
    return response
