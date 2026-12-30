# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

from uuid import UUID

from django.db.models import Case, F, Prefetch, When
from django.utils import timezone
from drf_spectacular.utils import extend_schema, extend_schema_field
from rest_framework import serializers

from plane.api.serializers.project import ProjectLiteSerializer
from plane.api.serializers.state import StateLiteSerializer
from plane.api.views.base import BaseAPIView
from plane.api.views.issue import visible_issue_q
from plane.api.views.work_item_lease import LeaseStatus, snapshot
from plane.app.permissions import WorkspaceEntityPermission
from plane.db.models import Issue, IssueAssignee, IssueLabel, Project
from plane.db.models.state import StateGroup
from plane.utils.issue_schedule import ScheduleFields
from plane.utils.order_queryset import PRIORITY_ORDER, STATE_ORDER
from plane.utils.openapi import CURSOR_PARAMETER, PER_PAGE_PARAMETER, create_paginated_response


class MyWorkItemFilters(serializers.Serializer):
    project = serializers.CharField(
        required=False, help_text="Project identifier or UUID. Omit for all visible projects."
    )
    status = serializers.ChoiceField(choices=["open", "all", *STATE_ORDER], default="open")
    page = serializers.IntegerField(
        required=False, min_value=1, max_value=2147483647, help_text="One-based page number, exclusive with cursor."
    )
    priority = serializers.ChoiceField(choices=Issue.PRIORITY_CHOICES, required=False)
    updated_after = serializers.DateTimeField(required=False)
    order_by = serializers.ChoiceField(
        choices=["priority", "-updated_at", "updated_at", "target_date", "sequence_id"], default="priority"
    )

    def validate_project(self, value):
        try:
            return UUID(value)
        except ValueError:
            if len(value) > Project._meta.get_field("identifier").max_length:
                raise serializers.ValidationError("Expected a project identifier or UUID.")
            return value.upper()


class AssignedUserSerializer(serializers.Serializer):
    # Keep the name fields used by query_work_items without exposing email addresses.
    id = serializers.UUIDField(source="assignee_id")
    display_name = serializers.CharField(source="assignee.display_name")
    first_name = serializers.CharField(source="assignee.first_name")
    last_name = serializers.CharField(source="assignee.last_name")


class MyWorkItemSerializer(ScheduleFields, serializers.ModelSerializer):
    project = ProjectLiteSerializer(fields=["id", "identifier", "name"], read_only=True)
    state = StateLiteSerializer(read_only=True)
    identifier = serializers.SerializerMethodField()
    lease = serializers.SerializerMethodField()
    labels = serializers.SlugRelatedField(source="label_issue", slug_field="label__name", many=True, read_only=True)
    assignees = AssignedUserSerializer(source="issue_assignee", many=True, read_only=True)

    class Meta:
        model = Issue
        fields = [
            "id",
            "identifier",
            "lease",
            "sequence_id",
            "name",
            "project",
            "state",
            "priority",
            "labels",
            "assignees",
            "start_date",
            "target_date",
            "start_time",
            "target_time",
            "time_zone",
            "updated_at",
        ]

    @extend_schema_field(LeaseStatus)
    def get_lease(self, issue):
        return snapshot(getattr(issue, "work_lease", None), timezone.now())

    def get_identifier(self, issue) -> str:
        return f"{issue.project.identifier}-{issue.sequence_id}"


class MyWorkItemsEndpoint(BaseAPIView):
    permission_classes = [WorkspaceEntityPermission]
    serializer_class = MyWorkItemSerializer

    @extend_schema(
        tags=["Work Items"],
        operation_id="list_my_work_items",
        summary="List my assigned work items across the workspace or in one project",
        parameters=[MyWorkItemFilters, CURSOR_PARAMETER, PER_PAGE_PARAMETER],
        responses={200: create_paginated_response(MyWorkItemSerializer, "PaginatedMyWorkItems")},
    )
    def get(self, request, slug):
        if len(request.query_params.getlist("project")) > 1:
            raise serializers.ValidationError({"project": "Specify one project per request."})
        # Preserve explicit empty filters: QueryDict otherwise treats them as omitted HTML form fields.
        filters = MyWorkItemFilters(data=request.query_params.dict())
        unknown = set(request.query_params) - filters.fields.keys() - {"cursor", "per_page", "format"}
        if unknown:
            raise serializers.ValidationError({"query": "Unsupported filters: " + ", ".join(sorted(unknown))})
        filters.is_valid(raise_exception=True)
        params = filters.validated_data
        issues = Issue.issue_objects.filter(
            visible_issue_q(request.user),
            workspace__slug=slug,
            workspace__deleted_at__isnull=True,
            project__workspace_id=F("workspace_id"),
            project__deleted_at__isnull=True,
            project__project_projectmember__deleted_at__isnull=True,
            project__project_projectmember__workspace_id=F("workspace_id"),
            issue_assignee__assignee=request.user,
            issue_assignee__deleted_at__isnull=True,
            issue_assignee__project_id=F("project_id"),
            issue_assignee__workspace_id=F("workspace_id"),
        )
        project = params.get("project")
        if isinstance(project, UUID):
            issues = issues.filter(project_id=project)
        elif project:
            issues = issues.filter(project__identifier=project)

        if params["status"] == "open":
            issues = issues.exclude(state__group__in=[StateGroup.COMPLETED, StateGroup.CANCELLED])
        elif params["status"] != "all":
            issues = issues.filter(state__group=params["status"])
        if "priority" in params:
            issues = issues.filter(priority=params["priority"])
        if "updated_after" in params:
            issues = issues.filter(updated_at__gt=params["updated_after"])

        order = params["order_by"]
        if order == "priority":
            order = Case(*[When(priority=value, then=rank) for rank, value in enumerate(PRIORITY_ORDER)])
        issues = (
            issues.select_related("project", "state", "work_lease")
            .defer(
                "description_json",
                "description_binary",
                "description_html",
                "description_stripped",
                "work_lease__token_digest",
            )
            .prefetch_related(
                Prefetch(
                    "issue_assignee",
                    queryset=IssueAssignee.objects.select_related("assignee").only(
                        "issue_id",
                        "assignee_id",
                        "assignee__display_name",
                        "assignee__first_name",
                        "assignee__last_name",
                    ),
                ),
                Prefetch(
                    "label_issue",
                    queryset=IssueLabel.objects.filter(label__deleted_at__isnull=True).select_related("label"),
                ),
            )
            .order_by(order, "project_id", "sequence_id", "id")
        )
        return self.paginate(
            request,
            queryset=issues,
            page_number=params.get("page"),
            default_per_page=20,
            max_per_page=100,
            on_results=lambda rows: self.get_serializer(rows, many=True).data,
        )
