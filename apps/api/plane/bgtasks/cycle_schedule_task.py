# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

import logging

from celery import shared_task
from django.db import transaction
from django.db.models import Exists, OuterRef
from django.utils import timezone

from plane.db.models import CycleOccurrence, CycleSchedule, Project
from plane.utils.cycle_schedule import append_cycle
from plane.utils.cycle_transfer_issues import transfer_cycle_issues

logger = logging.getLogger("plane.worker")


@transaction.atomic
def extend_schedule(schedule_id, now):
    schedule = CycleSchedule.objects.get(pk=schedule_id)
    project = Project.objects.select_for_update().get(pk=schedule.project_id)
    last = schedule.occurrences.select_related("cycle").order_by("-number").first()
    if not last or last.cycle.deleted_at or last.cycle.archived_at:
        return
    while last.cycle.start_date <= now:
        last = append_cycle(last, schedule, project)


@transaction.atomic
def rollover(source_id, now):
    source = CycleOccurrence.objects.select_related("cycle", "schedule").select_for_update().get(pk=source_id)
    if (
        not source.rollover_pending
        or source.cycle.deleted_at
        or source.cycle.archived_at
        or source.cycle.end_date > now
    ):
        return
    target = source.schedule.occurrences.filter(
        number=source.number + 1, cycle__archived_at__isnull=True, cycle__deleted_at__isnull=True
    ).first()
    if target is None:
        return
    result = transfer_cycle_issues(
        slug=source.cycle.workspace.slug,
        project_id=source.cycle.project_id,
        cycle_id=source.cycle_id,
        new_cycle_id=target.cycle_id,
        request=None,
        user_id=source.cycle.owned_by_id,
        scheduled_catchup=True,
    )
    if not result["success"]:
        raise RuntimeError(result["error"])
    source.rollover_pending = False
    source.save(update_fields=["rollover_pending"])


@shared_task
def process_cycle_schedules():
    now = timezone.now()
    active = CycleOccurrence.objects.filter(
        cycle__deleted_at__isnull=True,
        cycle__archived_at__isnull=True,
        schedule__project__deleted_at__isnull=True,
        schedule__project__archived_at__isnull=True,
    )
    later = CycleOccurrence.objects.filter(schedule_id=OuterRef("schedule_id"), number__gt=OuterRef("number"))
    to_extend = active.filter(schedule__future_cycles__isnull=True, cycle__start_date__lte=now).filter(~Exists(later))
    for schedule_id in to_extend.values_list("schedule_id", flat=True):
        try:
            extend_schedule(schedule_id, now)
        except Exception:
            logger.exception("Could not extend cycle schedule %s", schedule_id)

    # After downtime, move items in round order so they reach the proper successor.
    pending = active.filter(rollover_pending=True, cycle__end_date__lte=now).order_by("schedule_id", "number")
    failed = set()
    for source_id, schedule_id in pending.values_list("cycle_id", "schedule_id"):
        if schedule_id in failed:
            continue
        try:
            rollover(source_id, now)
        except Exception:
            failed.add(schedule_id)
            logger.exception("Could not roll over cycle %s", source_id)
