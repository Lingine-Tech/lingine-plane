# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

import json
import logging
from collections import defaultdict
from uuid import NAMESPACE_URL, uuid5

from celery import shared_task
from django.conf import settings
from django.db import transaction
from django.db.models import Q

from plane.db.models import (
    FeishuUserBinding,
    Issue,
    IssueActivity,
    IssueAssignee,
    Notification,
    ProjectMember,
    WorkspaceMember,
)
from plane.db.models.project import ROLE
from plane.utils.feishu import FeishuRequestError, feishu_post, get_feishu_tenant_token

logger = logging.getLogger("plane.worker")

CHANGE_LABELS = {"state": "状态", "priority": "优先级", "target_date": "截止日期"}
PRIORITY_LABELS = {"urgent": "紧急", "high": "高", "medium": "中", "low": "低", "none": "无"}


def enqueue_feishu_issue_notifications(*, project, issue_id, event_type, activity_ids, notification_ids=None):
    created = event_type == "issue.activity.created"
    activity_ids = activity_ids if event_type == "issue.activity.updated" else []
    if (
        not issue_id
        or not (created or activity_ids or notification_ids)
        or not settings.FEISHU_APP_ID
        or not settings.FEISHU_APP_SECRET
        or settings.FEISHU_WORKSPACE_SLUG != project.workspace.slug
    ):
        return
    transaction.on_commit(
        lambda: send_feishu_issue_notifications.delay(
            issue_id=str(issue_id),
            project_id=str(project.id),
            created=created,
            activity_ids=activity_ids,
            notification_ids=notification_ids or [],
            **({"deleted": True} if event_type == "issue.activity.deleted" else {}),
        ),
        robust=True,
    )


def _change_line(field: str, old: str | None, new: str | None) -> str:
    if field == "priority":
        old, new = PRIORITY_LABELS.get(old, old), PRIORITY_LABELS.get(new, new)
    old = "未设置" if old in (None, "", "None") else old
    new = "未设置" if new in (None, "", "None") else new
    return f"{CHANGE_LABELS[field]}：{old} → {new}"


def _inbox_line(notification: Notification) -> str:
    activity = (notification.data or {}).get("issue_activity") or {}
    field = activity.get("field")
    if notification.sender.endswith(":mentioned"):
        return "有人提及了您"
    if field in CHANGE_LABELS:
        return _change_line(field, activity.get("old_value"), activity.get("new_value"))
    if field == "comment":
        return {"created": "有新评论", "updated": "评论有更新", "deleted": "有评论已删除"}.get(
            activity.get("verb"), "评论有更新"
        )
    return notification.title.strip() or "工作项有更新"


def _card(heading: str, work_item: str, changes: list[str], issue_url: str | None) -> dict:
    body = [
        {"tag": "div", "text": {"tag": "plain_text", "content": work_item}},
    ]
    if changes:
        body.append({"tag": "div", "text": {"tag": "plain_text", "content": "\n".join(dict.fromkeys(changes))}})
    if issue_url:
        body.append(
            {
                "tag": "button",
                "type": "primary",
                "text": {"tag": "plain_text", "content": "在 Plane 查看"},
                "behaviors": [{"type": "open_url", "default_url": issue_url}],
            }
        )
    return {
        "schema": "2.0",
        "header": {"template": "blue", "title": {"tag": "plain_text", "content": heading}},
        "body": {"elements": body},
    }


@shared_task(bind=True, max_retries=3, ignore_result=True)
def send_feishu_issue_notifications(
    self,
    *,
    issue_id: str,
    project_id: str,
    created: bool,
    activity_ids: list[str],
    notification_ids: list[str] | None = None,
    deleted: bool = False,
) -> None:
    if not all((settings.FEISHU_APP_ID, settings.FEISHU_APP_SECRET, settings.FEISHU_WORKSPACE_SLUG)):
        return

    issue = (
        Issue.all_objects.filter(
            pk=issue_id,
            project_id=project_id,
            workspace__slug=settings.FEISHU_WORKSPACE_SLUG,
            workspace__deleted_at__isnull=True,
            project__deleted_at__isnull=True,
            deleted_at__isnull=not deleted,
            is_draft=False,
        )
        .select_related("workspace", "project")
        .first()
    )
    if issue is None:
        return

    scope = {"issue_id": issue.id, "project_id": issue.project_id, "workspace_id": issue.workspace_id}
    added = set()
    changes = []
    change_ids = set()
    for activity in IssueActivity.objects.filter(pk__in=activity_ids, **scope).order_by("created_at", "id"):
        if activity.field == "assignees" and activity.new_identifier:
            added.add((activity.new_identifier, str(activity.id)))
        elif activity.field in CHANGE_LABELS:
            change_ids.add(str(activity.id))
            changes.append(_change_line(activity.field, activity.old_value, activity.new_value))

    inbox = defaultdict(list)
    for notification in Notification.objects.filter(
        pk__in=notification_ids or [],
        entity_name="issue",
        entity_identifier=issue.id,
        project_id=issue.project_id,
        workspace_id=issue.workspace_id,
    ).order_by("created_at", "id"):
        inbox[notification.receiver_id].append(notification)

    if not (created or added or changes or inbox):
        return

    workspace_members = WorkspaceMember.objects.filter(workspace_id=issue.workspace_id, is_active=True)
    project_members = ProjectMember.objects.filter(
        project_id=issue.project_id,
        workspace_id=issue.workspace_id,
        is_active=True,
        member__is_active=True,
        member_id__in=workspace_members.values("member_id"),
    )
    if not issue.project.guest_view_all_features:
        project_members = project_members.filter(Q(role__gt=ROLE.GUEST.value) | Q(member_id=issue.created_by_id))

    assignees = set(IssueAssignee.objects.filter(**scope).values_list("assignee_id", flat=True))
    added_assignees = {user_id for user_id, _ in added}
    assigned = assignees if created else assignees & added_assignees
    assignee_updates = assignees if changes else set()
    bindings = list(
        FeishuUserBinding.objects.filter(
            workspace_id=issue.workspace_id,
            app_id=settings.FEISHU_APP_ID,
            user_id__in=assigned | assignee_updates | inbox.keys(),
        )
        .filter(user_id__in=project_members.values("member_id"))
        .order_by("user_id")
    )
    if not bindings:
        return

    try:
        token = get_feishu_tenant_token()
    except FeishuRequestError as exc:
        logger.warning("Feishu notification authentication failed: %s", exc)
        if exc.retryable:
            raise self.retry(countdown=10 * 2**self.request.retries) from None
        return

    identifier = f"{issue.project.identifier}-{issue.sequence_id}"
    base_url = settings.APP_BASE_URL or settings.WEB_URL
    issue_url = None
    if base_url and not deleted:
        issue_url = f"{base_url.rstrip('/')}/{issue.workspace.slug}/browse/{identifier}"
    retry_needed = False
    for binding in bindings:
        recipient = binding.user_id
        heading = "工作项有更新"
        if deleted:
            heading = "工作项已删除"
        elif recipient in assigned:
            heading = "有新任务分配给您"
        lines = list(changes) if recipient in assignee_updates else []
        for notification in inbox.get(recipient, []):
            activity_id = ((notification.data or {}).get("issue_activity") or {}).get("id")
            if not notification.sender.endswith(":mentioned") and (
                (recipient in assignee_updates and activity_id in change_ids)
                or (recipient in assigned and (recipient, activity_id) in added)
            ):
                continue
            lines.append(_inbox_line(notification))

        try:
            feishu_post(
                "im/v1/messages?receive_id_type=open_id",
                {
                    "receive_id": binding.open_id,
                    "msg_type": "interactive",
                    "content": json.dumps(
                        _card(heading, f"{identifier} · {issue.name}", lines, issue_url), ensure_ascii=False
                    ),
                    # Feishu deduplicates per message UUID; reuse it on Celery retry.
                    "uuid": uuid5(NAMESPACE_URL, f"{self.request.id}:{recipient}").hex,
                },
                token=token,
            )
        except FeishuRequestError as exc:
            logger.warning("Feishu notification delivery failed: %s", exc)
            retry_needed |= exc.retryable

    if retry_needed:
        raise self.retry(countdown=10 * 2**self.request.retries)
