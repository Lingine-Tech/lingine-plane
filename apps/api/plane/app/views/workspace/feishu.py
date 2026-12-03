# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

import logging
import re

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import validate_email
from django.db import IntegrityError
from django.shortcuts import get_object_or_404
from django.utils.decorators import method_decorator
from django.views.decorators.cache import never_cache
from rest_framework import status
from rest_framework.response import Response

from plane.app.permissions import ROLE, allow_permission
from plane.app.views.base import BaseAPIView
from plane.db.models import FeishuUserBinding, WorkspaceMember
from plane.utils.feishu import FeishuRequestError, feishu_chat_url, feishu_post, get_feishu_tenant_token

logger = logging.getLogger("plane.external")


def _binding_scope(slug, user_id):
    member = get_object_or_404(
        WorkspaceMember,
        workspace__slug=slug,
        workspace__deleted_at__isnull=True,
        member_id=user_id,
        member__is_active=True,
        member__is_bot=False,
        is_active=True,
    )
    return {"workspace_id": member.workspace_id, "app_id": settings.FEISHU_APP_ID, "user_id": user_id}


class WorkspaceMemberFeishuEndpoint(BaseAPIView):
    @method_decorator(never_cache)
    @allow_permission(allowed_roles=[ROLE.ADMIN], level="WORKSPACE")
    def get(self, request, slug, user_id):
        if not (settings.FEISHU_APP_ID and settings.FEISHU_APP_SECRET and slug == settings.FEISHU_WORKSPACE_SLUG):
            return Response({"enabled": False, "open_id": None})

        open_id = (
            FeishuUserBinding.objects.filter(**_binding_scope(slug, user_id)).values_list("open_id", flat=True).first()
        )
        return Response({"enabled": True, "open_id": open_id})

    @allow_permission(allowed_roles=[ROLE.ADMIN], level="WORKSPACE")
    def post(self, request, slug, user_id):
        if not (settings.FEISHU_APP_ID and settings.FEISHU_APP_SECRET and slug == settings.FEISHU_WORKSPACE_SLUG):
            return Response({"code": "not_configured"}, status=status.HTTP_503_SERVICE_UNAVAILABLE)

        scope = _binding_scope(slug, user_id)
        contact = request.data.get("contact") if isinstance(request.data, dict) else None
        if not isinstance(contact, str) or len(contact) > 254:
            return Response({"code": "invalid_contact"}, status=status.HTTP_400_BAD_REQUEST)
        contact = contact.strip()
        if "@" in contact:
            try:
                validate_email(contact)
            except ValidationError:
                return Response({"code": "invalid_contact"}, status=status.HTTP_400_BAD_REQUEST)
            payload = {"emails": [contact]}
        else:
            mobile = re.sub(r"[\s()-]", "", contact)
            if not re.fullmatch(r"\+?[0-9]{6,15}", mobile):
                return Response({"code": "invalid_contact"}, status=status.HTTP_400_BAD_REQUEST)
            payload = {"mobiles": [mobile]}

        try:
            result = feishu_post(
                "contact/v3/users/batch_get_id?user_id_type=open_id",
                payload,
                token=get_feishu_tenant_token(),
            )
        except FeishuRequestError as exc:
            logger.warning("Feishu workspace member lookup failed: %s", exc)
            return Response({"code": "lookup_failed"}, status=status.HTTP_502_BAD_GATEWAY)

        data = result.get("data")
        users = (data.get("user_list") or []) if isinstance(data, dict) else []
        if not isinstance(users, list):
            return Response({"code": "lookup_failed"}, status=status.HTTP_502_BAD_GATEWAY)
        open_ids = {
            row["user_id"]
            for row in users
            if isinstance(row, dict) and isinstance(row.get("user_id"), str) and row["user_id"]
        }
        if not open_ids:
            return Response({"code": "not_found"}, status=status.HTTP_404_NOT_FOUND)
        if len(open_ids) != 1:
            return Response({"code": "ambiguous_contact"}, status=status.HTTP_409_CONFLICT)
        open_id = open_ids.pop()
        try:
            FeishuUserBinding(**scope, open_id=open_id).full_clean(
                exclude={"created_by", "updated_by"}, validate_unique=False, validate_constraints=False
            )
            FeishuUserBinding.objects.update_or_create(**scope, defaults={"open_id": open_id})
        except ValidationError:
            return Response({"code": "lookup_failed"}, status=status.HTTP_502_BAD_GATEWAY)
        except IntegrityError:
            return Response({"code": "already_bound"}, status=status.HTTP_409_CONFLICT)
        return Response({"enabled": True, "open_id": open_id, "chat_url": feishu_chat_url(open_id)})
