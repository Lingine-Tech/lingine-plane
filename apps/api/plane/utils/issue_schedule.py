# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

import re
from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from django.db.models import Q

from rest_framework import serializers


class MinuteField(serializers.TimeField):
    def __init__(self):
        super().__init__(required=False, allow_null=True, format="%H:%M", input_formats=["%H:%M", "%H:%M:%S"])

    def to_internal_value(self, value):
        if isinstance(value, str) and not re.fullmatch(r"[0-9]{2}:[0-9]{2}(:00)?", value):
            raise serializers.ValidationError("Use minute precision (HH:mm).")
        result = super().to_internal_value(value)
        if result.second or result.microsecond or result.tzinfo:
            raise serializers.ValidationError("Use minute precision (HH:mm).")
        return result


class ScheduleFields(serializers.Serializer):
    start_time = MinuteField()
    target_time = MinuteField()


def validate_schedule(attrs, instance):
    """Validate the merged schedule so a PATCH cannot invert an existing interval."""
    if not attrs.keys() & {"start_date", "target_date", "start_time", "target_time", "time_zone"}:
        return

    def current(key):
        return attrs.get(key, getattr(instance, key, None))

    start, end = current("start_date"), current("target_date")
    if start and end and start > end:
        raise serializers.ValidationError("Start date cannot exceed target date")

    for side in ("start", "target"):
        # Legacy clients clear dates without knowing about the corresponding clocks.
        if attrs.get(f"{side}_date", False) is None and current(f"{side}_time") and f"{side}_time" not in attrs:
            attrs[f"{side}_time"] = None
    if not current("start_time") and not current("target_time"):
        if attrs.get("time_zone"):
            raise serializers.ValidationError({"time_zone": "Set a time first."})
        if "time_zone" in attrs or current("time_zone"):
            attrs["time_zone"] = None
        return
    try:
        key = current("time_zone") or ""
        if key.startswith(("posix/", "right/")) or key in {"localtime", "posixrules"}:
            raise ValueError
        zone = ZoneInfo(key)
    except (ValueError, ZoneInfoNotFoundError):
        raise serializers.ValidationError({"time_zone": "Choose an IANA time zone."}) from None

    instants = []
    for side in ("start", "target"):
        clock = current(f"{side}_time")
        if clock is None:
            continue
        day = current(f"{side}_date")
        if not day:
            raise serializers.ValidationError({f"{side}_date": "A time requires a date."})
        local = datetime.combine(day, clock, zone)
        try:
            instant = local.astimezone(UTC)
        except OverflowError:
            raise serializers.ValidationError({f"{side}_date": "Date out of range."}) from None
        if instant.astimezone(zone) != local:
            raise serializers.ValidationError({f"{side}_time": "This local time does not exist."})
        instants.append(instant)
    if len(instants) == 2 and instants[0] > instants[1]:
        raise serializers.ValidationError({"target_time": "End time cannot precede start time."})


def calendar_issues(queryset, window):
    """Fetch overlapping intervals, including dates shifted by the viewer's UTC offset."""
    if not window:
        return queryset

    try:
        start, end = (date.fromisoformat(value) for value in window.split(","))
        if start > end:
            raise ValueError
        # Two IANA zones can differ by up to 26 hours. Clip exactly in the viewer.
        lower = start - timedelta(days=2)
        upper = end + timedelta(days=2)
    except (ValueError, OverflowError):
        raise serializers.ValidationError({"calendar_range": "Expected two ISO dates."}) from None
    return queryset.filter(
        Q(start_date__lte=upper, target_date__gte=lower)
        | Q(start_date__isnull=True, target_date__range=(lower, upper))
        | Q(target_date__isnull=True, start_date__range=(lower, upper))
    )


class DateChangeSerializer(serializers.Serializer):
    start_date = serializers.DateField(required=False)
    target_date = serializers.DateField(required=False)

    def validate(self, attrs):
        validate_schedule(attrs, self.instance)
        return attrs
