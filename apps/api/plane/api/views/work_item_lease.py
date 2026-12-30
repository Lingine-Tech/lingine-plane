# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

import hashlib
from datetime import timedelta

from django.db import transaction
from django.db.models import F
from django.utils import timezone
from drf_spectacular.utils import extend_schema
from rest_framework import serializers
from rest_framework.response import Response

from plane.api.views.base import BaseAPIView
from plane.api.views.issue import guest_cannot_view_issue
from plane.app.permissions import ProjectEntityPermission, WorkspaceMemberPermission
from plane.db.models import Issue, StateGroup, WorkItemLease, WorkItemLeaseOperation

LEASE_DURATION = timedelta(minutes=15)


class LeaseRequest(serializers.Serializer):
    action = serializers.ChoiceField(choices=["claim", "renew", "progress", "release", "finish", "check"])
    lease = serializers.UUIDField(write_only=True)
    operation_id = serializers.UUIDField(required=False)
    progress = serializers.IntegerField(min_value=0, max_value=99, required=False)

    def validate(self, attrs):
        action = attrs["action"]
        if action != "check" and "operation_id" not in attrs:
            raise serializers.ValidationError("An operation_id is required for changes.")
        if (action == "progress") != ("progress" in attrs):
            raise serializers.ValidationError("Provide progress only for the progress action.")
        return attrs


class LeaseStatus(serializers.Serializer):
    active = serializers.BooleanField()
    owner = serializers.UUIDField(allow_null=True)
    expires = serializers.FloatField()
    progress = serializers.IntegerField()


def snapshot(lease, now):
    active = bool(lease and lease.expires_at > now)
    return {
        "active": active,
        "owner": str(lease.owner_id) if active else None,
        "expires": lease.expires_at.timestamp() if active else 0,
        "progress": lease.progress if lease else 0,
    }


class WorkItemLeaseEndpoint(BaseAPIView):
    permission_classes = [WorkspaceMemberPermission, ProjectEntityPermission]
    serializer_class = LeaseRequest

    def get_issue(self, *, lock=False):
        issues = Issue.issue_objects.filter(
            workspace__slug=self.workspace_slug,
            workspace__deleted_at__isnull=True,
            project_id=self.project_id,
            project__workspace_id=F("workspace_id"),
            project__deleted_at__isnull=True,
        )
        if lock:
            # Serialize first acquisition too, when the lease row does not exist yet.
            issues = issues.select_for_update(of=("self",))
        issue = issues.get(pk=self.kwargs["issue_id"])
        if guest_cannot_view_issue(self.request.user.id, issue, self.workspace_slug):
            raise Issue.DoesNotExist()
        return issue

    @extend_schema(tags=["Work Items"], responses=LeaseStatus)
    def get(self, request, slug, project_id, issue_id):
        issue = self.get_issue()
        lease = WorkItemLease.objects.filter(issue=issue).first()
        return Response(snapshot(lease, timezone.now()))

    @extend_schema(tags=["Work Items"], responses=LeaseStatus)
    @transaction.atomic
    def post(self, request, slug, project_id, issue_id):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        action = data["action"]
        issue = self.get_issue(lock=True)
        lease = WorkItemLease.objects.filter(issue=issue).first()
        now = timezone.now()
        token = hashlib.sha256(data["lease"].bytes).hexdigest()
        active = lease and lease.expires_at > now
        owned = active and lease.owner_id == request.user.id and lease.token_digest == token
        if action == "check":
            if not owned:
                return Response({"error": "stale_lease"}, status=409)
            return Response(snapshot(lease, now))

        operations = WorkItemLeaseOperation.objects.filter(issue=issue, user=request.user)
        previous = operations.filter(operation_id=data["operation_id"]).first()
        digest = hashlib.sha256(f"{action}:{token}:{data.get('progress')}".encode()).hexdigest()
        if previous:
            if previous.request_digest != digest:
                return Response({"error": "operation_id_reused"}, status=409)
            if previous.result["active"]:
                if not owned:
                    return Response({"error": "stale_lease"}, status=409)
                return Response(snapshot(lease, now))
            return Response(previous.result)

        if action == "claim":
            if active and not owned:
                return Response({"error": "reserved"}, status=409)
            if issue.state and issue.state.group in (StateGroup.COMPLETED, StateGroup.CANCELLED):
                return Response({"error": "closed_work_item"}, status=409)
            if lease is None:
                lease = WorkItemLease(issue=issue)
            lease.owner = request.user
            lease.token_digest = token
            lease.expires_at = now + LEASE_DURATION
            if lease.progress == 100:
                lease.progress = 0
        elif not owned:
            return Response({"error": "stale_lease"}, status=409)
        elif action == "renew":
            lease.expires_at = now + LEASE_DURATION
        elif action == "progress":
            lease.progress = data["progress"]
        else:
            if action == "finish":
                if not issue.state or issue.state.group != StateGroup.COMPLETED:
                    return Response({"error": "completion_state_required"}, status=409)
                lease.progress = 100
            lease.expires_at = now
        lease.save()
        result = snapshot(lease, now)
        WorkItemLeaseOperation.objects.create(
            issue=issue, user=request.user, operation_id=data["operation_id"], request_digest=digest, result=result
        )
        return Response(result)
