# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

import uuid

from django.db import models


class GitHubDelivery(models.Model):
    digest = models.CharField(primary_key=True, max_length=64)
    received = models.DateTimeField(auto_now_add=True)


class DevelopmentLink(models.Model):
    project = models.ForeignKey("db.Project", on_delete=models.CASCADE)
    repo = models.BigIntegerField()
    key = models.CharField(max_length=100)
    revision = models.CharField(max_length=64)
    issues = models.JSONField(default=list)
    data = models.JSONField()

    class Meta:
        unique_together = ("project", "repo", "key")


class AgentRun(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4)
    issue = models.ForeignKey("db.Issue", on_delete=models.CASCADE)
    requester = models.ForeignKey("db.User", on_delete=models.CASCADE)
    repo = models.BigIntegerField()
    status = models.CharField(max_length=20, default="queued")
    events = models.JSONField(default=list)
    context = models.JSONField()
    created = models.DateTimeField(auto_now_add=True)
    updated = models.DateTimeField(auto_now=True)

    class Meta:
        indexes = [models.Index(fields=["status", "created"])]
