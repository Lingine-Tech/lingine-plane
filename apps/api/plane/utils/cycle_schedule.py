# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

from django.db import transaction
from django.utils import timezone
from rest_framework import serializers

from plane.db.models import Cycle, CycleOccurrence, CycleSchedule, Project


class CycleScheduleOptions(serializers.Serializer):
    cooldown_days = serializers.IntegerField(min_value=0, max_value=2147483647)
    future_cycles = serializers.IntegerField(min_value=1, max_value=3, allow_null=True)
    auto_rollover = serializers.BooleanField(default=False)


def cycle_bounds(start, end, tz):
    # Plane shows the cycle as completed after 23:59 in the project timezone.
    # Use the offset on each local date, including across daylight-saving transitions.
    return datetime.combine(start, time(0, 0, 1), tz), datetime.combine(end, time(23, 59), tz)


def check_cycle_overlap(project_id, start, end, *, exclude=None, scheduled_only=False):
    conflicts = Cycle.objects.filter(
        project_id=project_id, archived_at__isnull=True, start_date__lte=end, end_date__gte=start
    )
    if exclude:
        conflicts = conflicts.exclude(pk=exclude)
    if scheduled_only:
        conflicts = conflicts.filter(occurrence__isnull=False)
    if conflicts.exists():
        raise serializers.ValidationError({"detail": "A cycle already occupies the requested dates."})


def append_cycle(previous, schedule, project):
    # Caller holds the project row lock through both the overlap check and insert.
    tz = ZoneInfo(project.timezone)
    try:
        start = previous.cycle.end_date.astimezone(tz).date() + timedelta(days=schedule.cooldown_days + 1)
        end = start + timedelta(days=schedule.duration_days - 1)
        start_at, end_at = cycle_bounds(start, end, tz)
    except (OverflowError, ValueError) as exc:
        raise serializers.ValidationError({"schedule": "The cycle dates are outside the supported range."}) from exc
    check_cycle_overlap(project.pk, start_at, end_at)
    number = previous.number + 1
    suffix = f" - {number}"
    cycle = Cycle(
        project=project,
        name=schedule.name[: 255 - len(suffix)] + suffix,
        description=previous.cycle.description,
        owned_by_id=previous.cycle.owned_by_id,
        timezone=project.timezone,
        start_date=start_at,
        end_date=end_at,
    )
    cycle.save(created_by_id=schedule.created_by_id or cycle.owned_by_id)
    return CycleOccurrence.objects.create(
        cycle=cycle,
        schedule=schedule,
        number=number,
        rollover_pending=schedule.auto_rollover
        and (schedule.future_cycles is None or number <= schedule.future_cycles),
    )


class ScheduledCycleWrites:
    """Serialize date reservations across the Web API, external API and scheduler."""

    @transaction.atomic
    def create(self, validated_data):
        options = validated_data.pop("schedule", None)
        start = validated_data.get("start_date")
        end = validated_data.get("end_date")
        if options is None and (start is None or end is None):
            return super().create(validated_data)
        project = Project.objects.select_for_update().get(pk=validated_data["project_id"])
        if options is None:
            check_cycle_overlap(project.pk, start, end, scheduled_only=True)
            return super().create(validated_data)
        if start is None or end is None:
            raise serializers.ValidationError({"schedule": "Choose the first cycle's start and end dates."})
        tz = ZoneInfo(project.timezone)
        # Scheduled inputs retain the requested calendar dates through validation.
        first_day, last_day = start.date(), end.date()
        if first_day < timezone.localdate(timezone=tz) or last_day < first_day:
            raise serializers.ValidationError({"schedule": "Start today or later, with the end on or after the start."})
        start_at, end_at = cycle_bounds(first_day, last_day, tz)
        check_cycle_overlap(project.pk, start_at, end_at)
        cycle = super().create(dict(validated_data, start_date=start_at, end_date=end_at, timezone=project.timezone))
        schedule = CycleSchedule(
            project=project, name=cycle.name, duration_days=(last_day - first_day).days + 1, **options
        )
        schedule.save(created_by_id=cycle.created_by_id or cycle.owned_by_id)
        previous = CycleOccurrence.objects.create(
            schedule=schedule, number=1, cycle=cycle, rollover_pending=schedule.auto_rollover
        )
        for _ in range(schedule.future_cycles or 1):
            previous = append_cycle(previous, schedule, project)
        return cycle

    @transaction.atomic
    def update(self, instance, validated_data):
        if "schedule" in validated_data:
            raise serializers.ValidationError({"schedule": "Set the schedule when creating a cycle."})
        if "start_date" in validated_data or "end_date" in validated_data:
            project = Project.objects.select_for_update().get(pk=instance.project_id)
            if CycleOccurrence.objects.filter(cycle_id=instance.pk).exists():
                tz = ZoneInfo(project.timezone)
                for key in ("start_date", "end_date"):
                    if key in validated_data:
                        value = validated_data.pop(key)
                        if value is None or value.astimezone(tz).date() != getattr(instance, key).astimezone(tz).date():
                            raise serializers.ValidationError({key: "The schedule determines this cycle's dates."})
            else:
                start = validated_data.get("start_date", instance.start_date)
                end = validated_data.get("end_date", instance.end_date)
                if start and end:
                    check_cycle_overlap(project.pk, start, end, exclude=instance.pk, scheduled_only=True)
        return super().update(instance, validated_data)
