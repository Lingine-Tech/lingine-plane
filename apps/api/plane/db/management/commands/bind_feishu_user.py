# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

from uuid import UUID

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError
from django.db import IntegrityError

from plane.db.models import FeishuUserBinding, WorkspaceMember


class Command(BaseCommand):
    help = "Bind a Plane workspace member to an open_id from the configured Feishu app."

    def add_arguments(self, parser):
        parser.add_argument("workspace_slug")
        parser.add_argument("user_id", type=UUID)
        parser.add_argument("open_id", nargs="?")
        parser.add_argument("--remove", action="store_true", help="Remove the existing binding instead.")

    def handle(self, *args, workspace_slug, user_id, open_id, remove, **options):
        if not settings.FEISHU_APP_ID or workspace_slug != settings.FEISHU_WORKSPACE_SLUG:
            raise CommandError("Set FEISHU_APP_ID and use the workspace configured in FEISHU_WORKSPACE_SLUG.")
        if remove == bool(open_id):
            raise CommandError("Pass an open_id or --remove, not both.")

        membership = WorkspaceMember.objects.filter(
            workspace__slug=workspace_slug, workspace__deleted_at__isnull=True, member_id=user_id
        ).first()
        if membership is None:
            raise CommandError("Plane user is not a member of this workspace.")

        key = {"workspace_id": membership.workspace_id, "app_id": settings.FEISHU_APP_ID, "user_id": user_id}
        if remove:
            # The binding is disposable; removing it must also free the Open ID for rebinding.
            FeishuUserBinding.objects.filter(**key).delete(soft=False)
            self.stdout.write(self.style.SUCCESS("Feishu binding removed."))
            return

        if not membership.is_active or not membership.member.is_active:
            raise CommandError("Plane user is not an active member of this workspace.")
        binding = FeishuUserBinding(**key, open_id=open_id)
        try:
            binding.full_clean(exclude={"created_by", "updated_by"}, validate_unique=False, validate_constraints=False)
            FeishuUserBinding.objects.update_or_create(**key, defaults={"open_id": open_id})
        except ValidationError as exc:
            raise CommandError("Enter a valid Feishu open_id from the configured app.") from exc
        except IntegrityError as exc:
            raise CommandError("This Feishu open_id is already bound to another member of this workspace.") from exc
        self.stdout.write(self.style.SUCCESS("Feishu binding saved."))
