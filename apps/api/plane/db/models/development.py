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


class WorkItemLease(models.Model):
    issue = models.OneToOneField("db.Issue", primary_key=True, on_delete=models.CASCADE, related_name="work_lease")
    owner = models.ForeignKey("db.User", on_delete=models.CASCADE)
    token_digest = models.CharField(max_length=64)
    expires_at = models.DateTimeField()
    progress = models.PositiveSmallIntegerField(default=0)


class WorkItemLeaseOperation(models.Model):
    """Deduplicate retries even after the lease is released or taken over."""

    issue = models.ForeignKey("db.Issue", on_delete=models.CASCADE)
    user = models.ForeignKey("db.User", on_delete=models.CASCADE)
    operation_id = models.UUIDField()
    request_digest = models.CharField(max_length=64)
    result = models.JSONField()

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["issue", "user", "operation_id"], name="unique_work_lease_operation")
        ]
