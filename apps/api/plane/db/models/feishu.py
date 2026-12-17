# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

from django.core.validators import RegexValidator
from django.db import models

from .base import BaseModel


class FeishuUserBinding(BaseModel):
    workspace = models.ForeignKey("db.Workspace", on_delete=models.CASCADE)
    user = models.ForeignKey("db.User", on_delete=models.CASCADE)
    app_id = models.CharField(max_length=64)
    open_id = models.CharField(max_length=128, validators=[RegexValidator(r"\Aou_[A-Za-z0-9_-]+\Z")])

    class Meta:
        db_table = "feishu_user_bindings"
        constraints = [
            models.UniqueConstraint(
                fields=("workspace", "app_id", "user"),
                condition=models.Q(deleted_at__isnull=True),
                name="feishu_binding_workspace_user",
            ),
            models.UniqueConstraint(
                fields=("workspace", "app_id", "open_id"),
                condition=models.Q(deleted_at__isnull=True),
                name="feishu_binding_workspace_open_id",
            ),
        ]


class FeishuLoginIdentity(models.Model):
    """OAuth-only identity. Retain the subject even after account or workspace deletion."""

    workspace = models.ForeignKey("db.Workspace", null=True, on_delete=models.SET_NULL)
    user = models.OneToOneField("db.User", null=True, on_delete=models.SET_NULL)
    app_id = models.CharField(max_length=64)
    tenant_key = models.CharField(max_length=128)
    open_id = models.CharField(max_length=128)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "feishu_login_identities"
        constraints = [
            models.UniqueConstraint(fields=("app_id", "open_id"), name="feishu_login_subject"),
        ]
