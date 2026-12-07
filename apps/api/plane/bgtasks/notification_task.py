# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

# Python imports
import json


# Module imports
from plane.bgtasks.feishu_notification_task import enqueue_feishu_issue_notifications
from plane.utils.exception_logger import log_exception
from plane.db.models import (
    IssueMention,
    IssueSubscriber,
    Project,
    User,
    IssueAssignee,
    Issue,
    State,
    EmailNotificationLog,
    Notification,
    IssueComment,
    IssueActivity,
    UserNotificationPreference,
    ProjectMember,
    WorkspaceMember,
)
from plane.db.models.project import ROLE
from django.db.models import Q, Subquery

# Third Party imports
from celery import shared_task
from bs4 import BeautifulSoup


# =========== Issue Description Html Parsing and notification Functions ======================


def update_mentions_for_issue(issue, project, new_mentions, removed_mention):
    aggregated_issue_mentions = []
    for mention_id in new_mentions:
        aggregated_issue_mentions.append(
            IssueMention(
                mention_id=mention_id,
                issue=issue,
                project=project,
                workspace_id=project.workspace_id,
            )
        )

    IssueMention.objects.bulk_create(aggregated_issue_mentions, batch_size=100)
    IssueMention.objects.filter(issue=issue, mention__in=removed_mention).delete()


def get_new_mentions(requested_instance, current_instance):
    # requested_data is the newer instance of the current issue
    # current_instance is the older instance of the current issue, saved in the database

    # extract mentions from both the instance of data
    mentions_older = extract_mentions(current_instance)

    mentions_newer = extract_mentions(requested_instance)

    # Getting Set Difference from mentions_newer
    new_mentions = [mention for mention in mentions_newer if mention not in mentions_older]

    return new_mentions


# Get Removed Mention
def get_removed_mentions(requested_instance, current_instance):
    # requested_data is the newer instance of the current issue
    # current_instance is the older instance of the current issue, saved in the database

    # extract mentions from both the instance of data
    mentions_older = extract_mentions(current_instance)
    mentions_newer = extract_mentions(requested_instance)

    # Getting Set Difference from mentions_newer
    removed_mentions = [mention for mention in mentions_older if mention not in mentions_newer]

    return removed_mentions


# Adds mentions as subscribers
def extract_mentions_as_subscribers(project_id, issue_id, mentions):
    # mentions is an array of User IDs representing the FILTERED set of mentioned users

    bulk_mention_subscribers = []

    for mention_id in mentions:
        # If the particular mention has not already been subscribed to the issue, he must be sent the mentioned notification # noqa: E501
        if (
            not IssueSubscriber.objects.filter(
                issue_id=issue_id,
                subscriber_id=mention_id,
                project_id=project_id,
                is_workspace_admin_subscription=False,
            ).exists()
            and not IssueAssignee.objects.filter(
                project_id=project_id, issue_id=issue_id, assignee_id=mention_id
            ).exists()
            and not Issue.objects.filter(project_id=project_id, pk=issue_id, created_by_id=mention_id).exists()
            and ProjectMember.objects.filter(project_id=project_id, member_id=mention_id, is_active=True).exists()
        ):
            project = Project.objects.get(pk=project_id)

            bulk_mention_subscribers.append(
                IssueSubscriber(
                    workspace_id=project.workspace_id,
                    project_id=project_id,
                    issue_id=issue_id,
                    subscriber_id=mention_id,
                )
            )
    return bulk_mention_subscribers


# Parse Issue Description & extracts mentions
def extract_mentions(issue_instance):
    try:
        # issue_instance has to be a dictionary passed, containing the description_html and other set of activity data. # noqa: E501
        mentions = []
        # Convert string to dictionary
        data = json.loads(issue_instance)
        html = data.get("description_html")
        soup = BeautifulSoup(html, "html.parser")
        mention_tags = soup.find_all("mention-component", attrs={"entity_name": "user_mention"})

        mentions = [mention_tag["entity_identifier"] for mention_tag in mention_tags]

        return list(set(mentions))
    except Exception:
        return []


# =========== Comment Parsing and notification Functions ======================
def extract_comment_mentions(comment_value):
    try:
        mentions = []
        soup = BeautifulSoup(comment_value, "html.parser")
        mentions_tags = soup.find_all("mention-component", attrs={"entity_name": "user_mention"})
        for mention_tag in mentions_tags:
            mentions.append(mention_tag["entity_identifier"])
        return list(set(mentions))
    except Exception:
        return []


def get_new_comment_mentions(new_value, old_value):
    mentions_newer = extract_comment_mentions(new_value)
    if old_value is None:
        return mentions_newer

    mentions_older = extract_comment_mentions(old_value)
    # Getting Set Difference from mentions_newer
    new_mentions = [mention for mention in mentions_newer if mention not in mentions_older]

    return new_mentions


def create_mention_notification(project, notification_comment, issue, actor_id, mention_id, issue_id, activity):
    return Notification(
        workspace=project.workspace,
        sender="in_app:issue_activities:mentioned",
        triggered_by_id=actor_id,
        receiver_id=mention_id,
        entity_identifier=issue_id,
        entity_name="issue",
        project=project,
        message=notification_comment,
        data={
            "issue": {
                "id": str(issue_id),
                "name": str(issue.name),
                "identifier": str(issue.project.identifier),
                "sequence_id": issue.sequence_id,
                "state_name": issue.state.name if issue.state else "",
                "state_group": issue.state.group if issue.state else "",
            },
            "issue_activity": {
                "id": str(activity.get("id")),
                "verb": str(activity.get("verb")),
                "field": str(activity.get("field")),
                "actor": str(activity.get("actor_id")),
                "new_value": str(activity.get("new_value")),
                "old_value": str(activity.get("old_value")),
                "old_identifier": (str(activity.get("old_identifier")) if activity.get("old_identifier") else None),
                "new_identifier": (str(activity.get("new_identifier")) if activity.get("new_identifier") else None),
            },
        },
    )


ADMIN_ONLY_ACTIVITY_ENTITIES = {"cycle", "module", "issue_reaction", "comment_reaction", "issue_vote"}


def workspace_admin_subscribers(issue, *, deleted):
    workspace_admins = WorkspaceMember.objects.filter(
        workspace_id=issue.workspace_id, role=ROLE.ADMIN.value, is_active=True, member__is_bot=False
    ).values("member_id")
    project_members = ProjectMember.objects.filter(
        project_id=issue.project_id,
        workspace_id=issue.workspace_id,
        is_active=True,
        member__is_active=True,
        member_id__in=Subquery(workspace_admins),
    )
    if not issue.project.guest_view_all_features:
        project_members = project_members.filter(Q(role__gt=ROLE.GUEST.value) | Q(member_id=issue.created_by_id))
    admin_ids = set(project_members.values_list("member_id", flat=True))

    if not deleted and admin_ids:
        existing = IssueSubscriber.objects.filter(issue_id=issue.id, subscriber_id__in=admin_ids).values_list(
            "subscriber_id", flat=True
        )
        IssueSubscriber.objects.bulk_create(
            [
                IssueSubscriber(
                    workspace_id=issue.workspace_id,
                    project_id=issue.project_id,
                    issue_id=issue.id,
                    subscriber_id=admin_id,
                    is_workspace_admin_subscription=True,
                )
                for admin_id in admin_ids.difference(existing)
            ],
            batch_size=100,
            ignore_conflicts=True,
        )
    return admin_ids


@shared_task
def notifications(
    type,
    issue_id,
    project_id,
    actor_id,
    subscriber,
    issue_activities_created,
    requested_data,
    current_instance,
    admin_only=False,
):
    if not issue_id or type.startswith("issue_draft."):
        return

    created_notifications = []
    deleted = type == "issue.activity.deleted"
    admin_only = admin_only or deleted or type.split(".", 1)[0] in ADMIN_ONLY_ACTIVITY_ENTITIES
    activities = []
    project = None
    try:
        activities = json.loads(issue_activities_created) if issue_activities_created else []
        issue = (
            Issue.all_objects.filter(
                pk=issue_id,
                project_id=project_id,
                project__deleted_at__isnull=True,
                workspace__deleted_at__isnull=True,
                deleted_at__isnull=not deleted,
                is_draft=False,
            )
            .select_related("project__workspace", "state")
            .first()
        )
        if issue is None:
            return
        project = issue.project
        state_name = issue.state.name if issue.state else ""
        state_group = issue.state.group if issue.state else ""
        if activities or not admin_only:
            # Create Notifications
            bulk_notifications = []
            bulk_email_logs = []

            """
            Mention Tasks
            1. Perform Diffing and Extract the mentions, that mention notification needs to be sent
            2. From the latest set of mentions, extract the users which are not a subscribers & make them subscribers
            """

            # get the list of active project members
            project_members = ProjectMember.objects.filter(project_id=project_id, is_active=True).values_list(
                "member_id", flat=True
            )

            issue_subscriptions = IssueSubscriber.objects.filter(
                workspace_id=issue.workspace_id, project_id=project_id, issue_id=issue_id
            )
            new_mentions = []
            removed_mention = []
            comment_mentions = []
            mention_subscribers = []
            comment_mention_subscribers = []
            if not admin_only:
                project_member_ids = {str(member) for member in project_members}
                new_mentions = list(
                    set(get_new_mentions(requested_instance=requested_data, current_instance=current_instance))
                    & project_member_ids
                )
                removed_mention = get_removed_mentions(
                    requested_instance=requested_data, current_instance=current_instance
                )
                mention_subscribers = extract_mentions_as_subscribers(
                    project_id=project_id, issue_id=issue_id, mentions=extract_mentions(issue_instance=requested_data)
                )

                all_comment_mentions = []
                for activity in activities:
                    if activity.get("issue_comment") is not None:
                        new_value = activity.get("new_value")
                        all_comment_mentions.extend(extract_comment_mentions(new_value))
                        comment_mentions.extend(
                            get_new_comment_mentions(new_value=new_value, old_value=activity.get("old_value"))
                        )
                comment_mentions = list(set(comment_mentions) & project_member_ids)
                comment_mention_subscribers = extract_mentions_as_subscribers(
                    project_id=project_id, issue_id=issue_id, mentions=all_comment_mentions
                )

                if subscriber and str(actor_id) in project_member_ids:
                    subscription, _ = IssueSubscriber.objects.get_or_create(
                        workspace_id=issue.workspace_id,
                        project_id=project_id,
                        issue_id=issue_id,
                        subscriber_id=actor_id,
                    )
                    if subscription.is_workspace_admin_subscription:
                        IssueSubscriber.objects.filter(pk=subscription.pk).update(is_workspace_admin_subscription=False)

            admin_ids = workspace_admin_subscribers(issue, deleted=deleted) if activities else set()
            # Mentions have their own notification, and users do not get inbox copies of their own changes.
            excluded_ids = set(new_mentions + comment_mentions + [str(actor_id)])
            if admin_only:
                issue_subscribers = [(admin_id, True) for admin_id in admin_ids if str(admin_id) not in excluded_ids]
            else:
                issue_subscribers = (
                    issue_subscriptions.filter(
                        Q(is_workspace_admin_subscription=False) | Q(subscriber_id__in=admin_ids),
                        subscriber_id__in=Subquery(project_members),
                    )
                    .exclude(subscriber_id__in=excluded_ids)
                    .values_list("subscriber_id", "is_workspace_admin_subscription")
                )

            issue_assignees = set(
                IssueAssignee.objects.filter(
                    issue_id=issue_id,
                    project_id=project_id,
                    assignee__in=Subquery(project_members),
                ).values_list("assignee", flat=True)
            )

            for subscriber, is_admin_subscription in issue_subscribers:
                if issue.created_by_id and issue.created_by_id == subscriber:
                    sender = "in_app:issue_activities:created"
                elif subscriber in issue_assignees and issue.created_by_id not in issue_assignees:
                    sender = "in_app:issue_activities:assigned"
                else:
                    sender = "in_app:issue_activities:subscribed"

                preference = None
                if not is_admin_subscription:
                    preference = UserNotificationPreference.objects.filter(user_id=subscriber).first()

                for issue_activity in activities:
                    activity_issue = issue_activity.get("issue") or (issue_activity.get("issue_detail") or {}).get("id")
                    if activity_issue != issue_id:
                        continue

                    field = issue_activity.get("field")
                    is_creation = type == "issue.activity.created" and field is None
                    admin_activity = is_creation or field == "description"
                    if admin_activity and subscriber not in admin_ids:
                        continue

                    send_email = False
                    if preference is None or admin_activity:
                        pass
                    elif issue_activity.get("field") == "state" and preference.state_change:
                        send_email = True
                    elif (
                        issue_activity.get("field") == "state"
                        and preference.issue_completed
                        and State.objects.filter(
                            project_id=project_id,
                            pk=issue_activity.get("new_identifier"),
                            group="completed",
                        ).exists()
                    ):
                        send_email = True
                    elif issue_activity.get("field") == "comment" and preference.comment:
                        send_email = True
                    elif preference.property_change:
                        send_email = True
                    else:
                        send_email = False

                    # If activity is of issue comment fetch the comment
                    issue_comment = (
                        IssueComment.objects.filter(
                            id=issue_activity.get("issue_comment"),
                            issue_id=issue_id,
                            project_id=project_id,
                            workspace_id=project.workspace_id,
                        ).first()
                        if issue_activity.get("issue_comment")
                        else None
                    )

                    # Create in app notification
                    bulk_notifications.append(
                        Notification(
                            workspace=project.workspace,
                            sender=sender,
                            triggered_by_id=actor_id,
                            receiver_id=subscriber,
                            entity_identifier=issue_id,
                            entity_name="issue",
                            project=project,
                            title=issue_activity.get("comment"),
                            data={
                                "issue": {
                                    "id": str(issue_id),
                                    "name": str(issue.name),
                                    "identifier": str(issue.project.identifier),
                                    "sequence_id": issue.sequence_id,
                                    "state_name": state_name,
                                    "state_group": state_group,
                                },
                                "issue_activity": {
                                    "id": str(issue_activity.get("id")),
                                    "verb": str(issue_activity.get("verb")),
                                    "field": "issue" if is_creation else str(field),
                                    "actor": str(issue_activity.get("actor_id")),
                                    "new_value": str(issue_activity.get("new_value")),
                                    "old_value": str(issue_activity.get("old_value")),
                                    "issue_comment": str(
                                        issue_comment.comment_stripped if issue_comment is not None else ""
                                    ),
                                    "old_identifier": (
                                        str(issue_activity.get("old_identifier"))
                                        if issue_activity.get("old_identifier")
                                        else None
                                    ),
                                    "new_identifier": (
                                        str(issue_activity.get("new_identifier"))
                                        if issue_activity.get("new_identifier")
                                        else None
                                    ),
                                },
                            },
                        )
                    )
                    # Create email notification
                    if send_email:
                        bulk_email_logs.append(
                            EmailNotificationLog(
                                triggered_by_id=actor_id,
                                receiver_id=subscriber,
                                entity_identifier=issue_id,
                                entity_name="issue",
                                data={
                                    "issue": {
                                        "id": str(issue_id),
                                        "name": str(issue.name),
                                        "identifier": str(issue.project.identifier),
                                        "project_id": str(issue.project.id),
                                        "workspace_slug": str(issue.project.workspace.slug),
                                        "sequence_id": issue.sequence_id,
                                        "state_name": state_name,
                                        "state_group": state_group,
                                    },
                                    "issue_activity": {
                                        "id": str(issue_activity.get("id")),
                                        "verb": str(issue_activity.get("verb")),
                                        "field": str(issue_activity.get("field")),
                                        "actor": str(issue_activity.get("actor_id")),
                                        "new_value": str(issue_activity.get("new_value")),
                                        "old_value": str(issue_activity.get("old_value")),
                                        "issue_comment": str(
                                            issue_comment.comment_stripped if issue_comment is not None else ""
                                        ),
                                        "old_identifier": (
                                            str(issue_activity.get("old_identifier"))
                                            if issue_activity.get("old_identifier")
                                            else None
                                        ),
                                        "new_identifier": (
                                            str(issue_activity.get("new_identifier"))
                                            if issue_activity.get("new_identifier")
                                            else None
                                        ),
                                        "activity_time": issue_activity.get("created_at"),
                                    },
                                },
                            )
                        )

            # -------------------------------------------------------------------------------------------------------- #

            # Mentioning an admin also gives them the ordinary subscription they would otherwise get.
            mention_subscriptions = mention_subscribers + comment_mention_subscribers
            if mention_subscriptions:
                issue_subscriptions.filter(
                    subscriber_id__in=[subscription.subscriber_id for subscription in mention_subscriptions],
                    is_workspace_admin_subscription=True,
                ).update(is_workspace_admin_subscription=False)
                IssueSubscriber.objects.bulk_create(mention_subscriptions, batch_size=100, ignore_conflicts=True)

            last_activity = IssueActivity.objects.filter(issue_id=issue_id).order_by("-created_at").first()

            actor = User.objects.get(pk=actor_id)

            for mention_id in comment_mentions:
                if mention_id != actor_id:
                    preference = UserNotificationPreference.objects.get(user_id=mention_id)
                    for issue_activity in activities:
                        notification = create_mention_notification(
                            project=project,
                            issue=issue,
                            notification_comment=f"{actor.display_name} has mentioned you in a comment in issue {issue.name}",  # noqa: E501
                            actor_id=actor_id,
                            mention_id=mention_id,
                            issue_id=issue_id,
                            activity=issue_activity,
                        )

                        # check for email notifications
                        if preference.mention:
                            bulk_email_logs.append(
                                EmailNotificationLog(
                                    triggered_by_id=actor_id,
                                    receiver_id=mention_id,
                                    entity_identifier=issue_id,
                                    entity_name="issue",
                                    data={
                                        "issue": {
                                            "id": str(issue_id),
                                            "name": str(issue.name),
                                            "identifier": str(issue.project.identifier),
                                            "sequence_id": issue.sequence_id,
                                            "state_name": state_name,
                                            "state_group": state_group,
                                            "project_id": str(issue.project.id),
                                            "workspace_slug": str(issue.project.workspace.slug),
                                        },
                                        "issue_activity": {
                                            "id": str(issue_activity.get("id")),
                                            "verb": str(issue_activity.get("verb")),
                                            "field": str("mention"),
                                            "actor": str(issue_activity.get("actor_id")),
                                            "new_value": str(issue_activity.get("new_value")),
                                            "old_value": str(issue_activity.get("old_value")),
                                            "old_identifier": (
                                                str(issue_activity.get("old_identifier"))
                                                if issue_activity.get("old_identifier")
                                                else None
                                            ),
                                            "new_identifier": (
                                                str(issue_activity.get("new_identifier"))
                                                if issue_activity.get("new_identifier")
                                                else None
                                            ),
                                            "activity_time": issue_activity.get("created_at"),
                                        },
                                    },
                                )
                            )
                        bulk_notifications.append(notification)

            for mention_id in new_mentions:
                if mention_id != actor_id:
                    preference = UserNotificationPreference.objects.get(user_id=mention_id)
                    if (
                        last_activity is not None
                        and last_activity.field == "description"
                        and actor_id == str(last_activity.actor_id)
                    ):
                        bulk_notifications.append(
                            Notification(
                                workspace=project.workspace,
                                sender="in_app:issue_activities:mentioned",
                                triggered_by_id=actor_id,
                                receiver_id=mention_id,
                                entity_identifier=issue_id,
                                entity_name="issue",
                                project=project,
                                message=f"You have been mentioned in the issue {issue.name}",
                                data={
                                    "issue": {
                                        "id": str(issue_id),
                                        "name": str(issue.name),
                                        "identifier": str(issue.project.identifier),
                                        "sequence_id": issue.sequence_id,
                                        "state_name": state_name,
                                        "state_group": state_group,
                                        "project_id": str(issue.project.id),
                                        "workspace_slug": str(issue.project.workspace.slug),
                                    },
                                    "issue_activity": {
                                        "id": str(last_activity.id),
                                        "verb": str(last_activity.verb),
                                        "field": str(last_activity.field),
                                        "actor": str(last_activity.actor_id),
                                        "new_value": str(last_activity.new_value),
                                        "old_value": str(last_activity.old_value),
                                        "old_identifier": (
                                            str(issue_activity.get("old_identifier"))
                                            if issue_activity.get("old_identifier")
                                            else None
                                        ),
                                        "new_identifier": (
                                            str(issue_activity.get("new_identifier"))
                                            if issue_activity.get("new_identifier")
                                            else None
                                        ),
                                    },
                                },
                            )
                        )
                        if preference.mention:
                            bulk_email_logs.append(
                                EmailNotificationLog(
                                    triggered_by_id=actor_id,
                                    receiver_id=subscriber,
                                    entity_identifier=issue_id,
                                    entity_name="issue",
                                    data={
                                        "issue": {
                                            "id": str(issue_id),
                                            "name": str(issue.name),
                                            "identifier": str(issue.project.identifier),
                                            "sequence_id": issue.sequence_id,
                                            "state_name": state_name,
                                            "state_group": state_group,
                                        },
                                        "issue_activity": {
                                            "id": str(last_activity.id),
                                            "verb": str(last_activity.verb),
                                            "field": "mention",
                                            "actor": str(last_activity.actor_id),
                                            "new_value": str(last_activity.new_value),
                                            "old_value": str(last_activity.old_value),
                                            "old_identifier": (
                                                str(issue_activity.get("old_identifier"))
                                                if issue_activity.get("old_identifier")
                                                else None
                                            ),
                                            "new_identifier": (
                                                str(issue_activity.get("new_identifier"))
                                                if issue_activity.get("new_identifier")
                                                else None
                                            ),
                                            "activity_time": str(last_activity.created_at),
                                        },
                                    },
                                )
                            )
                    else:
                        for issue_activity in activities:
                            notification = create_mention_notification(
                                project=project,
                                issue=issue,
                                notification_comment=f"You have been mentioned in the issue {issue.name}",
                                actor_id=actor_id,
                                mention_id=mention_id,
                                issue_id=issue_id,
                                activity=issue_activity,
                            )
                            if preference.mention:
                                bulk_email_logs.append(
                                    EmailNotificationLog(
                                        triggered_by_id=actor_id,
                                        receiver_id=subscriber,
                                        entity_identifier=issue_id,
                                        entity_name="issue",
                                        data={
                                            "issue": {
                                                "id": str(issue_id),
                                                "name": str(issue.name),
                                                "identifier": str(issue.project.identifier),
                                                "sequence_id": issue.sequence_id,
                                                "state_name": state_name,
                                                "state_group": state_group,
                                            },
                                            "issue_activity": {
                                                "id": str(issue_activity.get("id")),
                                                "verb": str(issue_activity.get("verb")),
                                                "field": str("mention"),
                                                "actor": str(issue_activity.get("actor_id")),
                                                "new_value": str(issue_activity.get("new_value")),
                                                "old_value": str(issue_activity.get("old_value")),
                                                "old_identifier": (
                                                    str(issue_activity.get("old_identifier"))
                                                    if issue_activity.get("old_identifier")
                                                    else None
                                                ),
                                                "new_identifier": (
                                                    str(issue_activity.get("new_identifier"))
                                                    if issue_activity.get("new_identifier")
                                                    else None
                                                ),
                                                "activity_time": issue_activity.get("created_at"),
                                            },
                                        },
                                    )
                                )
                            bulk_notifications.append(notification)

            if not admin_only:
                update_mentions_for_issue(
                    issue=issue,
                    project=project,
                    new_mentions=new_mentions,
                    removed_mention=removed_mention,
                )
            # Bulk create notifications
            created_notifications = Notification.objects.bulk_create(bulk_notifications, batch_size=100)
            EmailNotificationLog.objects.bulk_create(bulk_email_logs, batch_size=100, ignore_conflicts=True)
    except Exception as e:
        log_exception(e)
    finally:
        if project is not None:
            # Combine persisted inbox notifications with the assignment/assignee summary in one card.
            enqueue_feishu_issue_notifications(
                project=project,
                issue_id=issue_id,
                event_type=type,
                activity_ids=[activity["id"] for activity in activities],
                notification_ids=[str(notification.id) for notification in created_notifications],
            )
