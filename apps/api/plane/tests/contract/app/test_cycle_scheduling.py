# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from threading import Barrier
from zoneinfo import ZoneInfo

import pytest
from django.db import connections
from django.urls import resolve
from freezegun import freeze_time
from rest_framework import status

from plane.bgtasks.cycle_schedule_task import process_cycle_schedules
from plane.db.models import Cycle, CycleIssue, Issue, IssueAssignee, Module, ModuleIssue, Project, ProjectMember, State

pytestmark = [pytest.mark.contract, pytest.mark.django_db]


@pytest.fixture
def clock():
    # Load the URLconf and its date subclasses before freezing Python's clock.
    resolve("/api/v1/users/me/")
    with freeze_time("2026-03-01 18:00:00+00:00") as frozen:
        yield frozen


@pytest.fixture
def project(workspace, create_user):
    project = Project.objects.create(
        name="Scheduling", identifier="SCH", workspace=workspace, timezone="America/Los_Angeles"
    )
    ProjectMember.objects.create(project=project, member=create_user, role=15)
    return project


@pytest.fixture
def post_cycle(project, session_client, clock, mock_celery):
    url = f"/api/workspaces/{project.workspace.slug}/projects/{project.id}/cycles/"

    def post(start="2026-03-01", end="2026-03-07", name="Sprint", **fields):
        return session_client.post(url, {"name": name, "start_date": start, "end_date": end, **fields}, format="json")

    return post


def schedule(future_cycles=1, cooldown_days=0, auto_rollover=False):
    return {"cooldown_days": cooldown_days, "future_cycles": future_cycles, "auto_rollover": auto_rollover}


def cycle_dates(project):
    tz = ZoneInfo(project.timezone)
    return [
        (cycle.start_date.astimezone(tz).date(), cycle.end_date.astimezone(tz).date())
        for cycle in Cycle.objects.filter(project=project).order_by("start_date")
    ]


def add_issue(cycle, group, **fields):
    state, _ = State.all_state_objects.get_or_create(project=cycle.project, name=group, defaults={"group": group})
    issue = Issue.objects.create(project=cycle.project, name=group, state=state, **fields)
    CycleIssue.objects.create(project=cycle.project, cycle=cycle, issue=issue)
    return issue


def issue_ids(cycle):
    return set(CycleIssue.objects.filter(cycle=cycle).values_list("issue_id", flat=True))


def test_create_without_schedule_keeps_dated_cycle_and_draft(project, post_cycle, clock):
    dated = post_cycle()
    draft = post_cycle(None, None, name="Draft")
    assert dated.status_code == status.HTTP_201_CREATED, dated.data
    assert draft.status_code == status.HTTP_201_CREATED, draft.data

    clock.move_to("2026-04-01 12:00:00+00:00")
    process_cycle_schedules.run()
    assert Cycle.objects.filter(project=project).count() == 2
    assert Cycle.objects.filter(pk=dated.data["id"], start_date__isnull=False, end_date__isnull=False).exists()
    assert Cycle.objects.filter(pk=draft.data["id"], start_date=None, end_date=None).exists()


@pytest.mark.parametrize(
    ("future_cycles", "cooldown", "expected_days"),
    [
        (1, 0, [(1, 7), (8, 14)]),
        (2, 2, [(1, 7), (10, 16), (19, 25)]),
        (3, 0, [(1, 7), (8, 14), (15, 21), (22, 28)]),
    ],
)
def test_finite_schedule_creates_all_rounds(project, post_cycle, future_cycles, cooldown, expected_days):
    response = post_cycle(schedule=schedule(future_cycles=future_cycles, cooldown_days=cooldown))
    assert response.status_code == status.HTTP_201_CREATED, response.data
    cycles = list(Cycle.objects.filter(project=project).order_by("start_date"))
    assert str(cycles[0].id) == str(response.data["id"])
    assert cycles[0].name == "Sprint"
    assert all("Sprint" in cycle.name for cycle in cycles[1:])
    assert len({cycle.name for cycle in cycles}) == len(cycles)
    assert cycle_dates(project) == [(date(2026, 3, start), date(2026, 3, end)) for start, end in expected_days]


@pytest.mark.parametrize(
    ("now", "expected_status"),
    [
        ("2026-03-02 07:59:00+00:00", status.HTTP_201_CREATED),  # March 1 locally
        ("2026-03-02 08:00:00+00:00", status.HTTP_400_BAD_REQUEST),  # March 2 locally
    ],
)
def test_first_round_can_start_today_until_project_midnight(project, post_cycle, clock, now, expected_status):
    clock.move_to(now)
    response = post_cycle(schedule=schedule())
    assert response.status_code == expected_status, response.data
    if expected_status == status.HTTP_201_CREATED:
        assert cycle_dates(project)[0] == (date(2026, 3, 1), date(2026, 3, 7))
    else:
        assert not Cycle.objects.filter(project=project).exists()


@pytest.mark.parametrize(
    "fields",
    [
        {"schedule": schedule(future_cycles=0)},
        {"schedule": schedule(future_cycles=4)},
        {"schedule": schedule(cooldown_days=-1)},
        {"schedule": schedule(cooldown_days=1.5)},
        {"schedule": schedule(), "start": None, "end": None},
    ],
)
def test_invalid_schedule_creates_no_cycles(project, post_cycle, fields):
    response = post_cycle(**fields)
    assert response.status_code == status.HTTP_400_BAD_REQUEST, response.data
    assert not Cycle.objects.filter(project=project).exists()


def test_conflict_on_last_round_rolls_back_entire_schedule(project, post_cycle, clock):
    existing = post_cycle("2026-03-21", "2026-03-22", name="Release")
    assert existing.status_code == status.HTTP_201_CREATED, existing.data

    response = post_cycle(schedule=schedule(future_cycles=2))
    assert response.status_code in (status.HTTP_400_BAD_REQUEST, status.HTTP_409_CONFLICT), response.data
    clock.move_to("2026-03-30 12:00:00+00:00")
    process_cycle_schedules.run()
    assert str(Cycle.objects.get(project=project).id) == str(existing.data["id"])


def test_forever_schedule_catches_up_and_keeps_one_future_round(project, post_cycle, clock):
    response = post_cycle(schedule=schedule(future_cycles=None, auto_rollover=True))
    assert response.status_code == status.HTTP_201_CREATED, response.data
    expected = [(date(2026, 3, 1), date(2026, 3, 7)), (date(2026, 3, 8), date(2026, 3, 14))]
    assert cycle_dates(project) == expected
    first = Cycle.objects.get(pk=response.data["id"])
    issue = add_issue(first, "started")

    # The worker missed two cycle endings, including the daylight-saving transition.
    clock.move_to("2026-03-16 18:00:00+00:00")
    process_cycle_schedules.run()
    expected.extend([(date(2026, 3, 15), date(2026, 3, 21)), (date(2026, 3, 22), date(2026, 3, 28))])
    assert cycle_dates(project) == expected
    cycles = list(Cycle.objects.filter(project=project).order_by("start_date"))
    assert CycleIssue.objects.get(issue=issue).cycle_id == cycles[2].id

    process_cycle_schedules.run()
    assert list(Cycle.objects.filter(project=project).order_by("start_date")) == cycles
    assert CycleIssue.objects.get(issue=issue).cycle_id == cycles[2].id


@pytest.mark.django_db(transaction=True)
def test_overlapping_workers_extend_and_roll_over_once(project, post_cycle, clock, caplog):
    response = post_cycle(schedule=schedule(future_cycles=None, auto_rollover=True))
    assert response.status_code == status.HTTP_201_CREATED, response.data
    first, second = Cycle.objects.filter(project=project).order_by("start_date")
    issue = add_issue(first, "started")
    clock.move_to("2026-03-08 12:00:00+00:00")
    barrier = Barrier(2)

    def run_worker():
        try:
            barrier.wait(timeout=10)
            process_cycle_schedules.run()
        finally:
            connections.close_all()

    with ThreadPoolExecutor(max_workers=2) as pool:
        workers = [pool.submit(run_worker) for _ in range(2)]
        for worker in workers:
            worker.result(timeout=30)

    assert not any(record.levelname == "ERROR" for record in caplog.records)
    assert Cycle.objects.filter(project=project).count() == 3
    assert CycleIssue.objects.get(issue=issue).cycle_id == second.id
    first.refresh_from_db()
    assert first.progress_snapshot["started_issues"] == 1


def test_conflicting_forever_successor_keeps_work_in_its_own_schedule(project, post_cycle, clock):
    response = post_cycle(schedule=schedule(future_cycles=None, auto_rollover=True))
    assert response.status_code == status.HTTP_201_CREATED, response.data
    first, second = Cycle.objects.filter(project=project).order_by("start_date")
    issue = add_issue(second, "started")
    other = post_cycle("2026-03-15", "2026-03-21", name="Release", schedule=schedule())
    assert other.status_code == status.HTTP_201_CREATED, other.data
    original_ids = set(Cycle.objects.filter(project=project).values_list("id", flat=True))

    clock.move_to("2026-03-15 19:00:00+00:00")
    for _ in range(2):
        process_cycle_schedules.run()
        assert CycleIssue.objects.get(issue=issue).cycle_id == second.id
        assert set(Cycle.objects.filter(project=project).values_list("id", flat=True)) == original_ids


def test_rollover_filters_work_at_local_cycle_end_before_cooldown(project, post_cycle, clock, create_user):
    response = post_cycle(schedule=schedule(cooldown_days=2, auto_rollover=True))
    assert response.status_code == status.HTTP_201_CREATED, response.data
    first, second = Cycle.objects.filter(project=project).order_by("start_date")
    backlog = add_issue(first, "backlog")
    unstarted = add_issue(first, "unstarted")
    started = add_issue(first, "started")
    completed = add_issue(first, "completed")
    cancelled = add_issue(first, "cancelled")
    triage = add_issue(first, "triage")
    draft = add_issue(first, "started", is_draft=True)
    archived = add_issue(first, "started", archived_at=date(2026, 3, 1))
    moving = {backlog.id, unstarted.id, started.id}
    staying = {completed.id, cancelled.id, triage.id, draft.id, archived.id}

    sequence_id = started.sequence_id
    IssueAssignee.objects.create(project=project, issue=started, assignee=create_user)
    module = Module.objects.create(project=project, name="Delivery")
    ModuleIssue.objects.create(project=project, module=module, issue=started)

    # UTC is already March 8, but the March 7 cycle in Los Angeles is still open.
    clock.move_to("2026-03-08 07:58:59+00:00")
    process_cycle_schedules.run()
    assert issue_ids(first) == moving | staying
    assert not issue_ids(second)

    clock.move_to(first.end_date + timedelta(microseconds=1))
    process_cycle_schedules.run()
    assert issue_ids(first) == staying
    assert issue_ids(second) == moving
    started.refresh_from_db()
    assert started.sequence_id == sequence_id
    assert list(started.assignees.all()) == [create_user]
    assert ModuleIssue.objects.get(issue=started).module_id == module.id
    first.refresh_from_db()
    snapshot = first.progress_snapshot
    assert snapshot["started_issues"] == 1

    # Reopening a completed issue after rollover exposes a worker that replays it.
    completed.state = unstarted.state
    completed.save()
    process_cycle_schedules.run()
    assert issue_ids(first) == staying
    assert issue_ids(second) == moving
    first.refresh_from_db()
    assert first.progress_snapshot == snapshot


@pytest.mark.parametrize("auto_rollover", [False, True])
def test_final_cycle_has_no_rollover_target(project, post_cycle, clock, auto_rollover):
    response = post_cycle(schedule=schedule(auto_rollover=auto_rollover))
    assert response.status_code == status.HTTP_201_CREATED, response.data
    first, final = Cycle.objects.filter(project=project).order_by("start_date")
    first_issue = add_issue(first, "unstarted")
    final_issue = add_issue(final, "started")
    following = post_cycle("2026-03-15", "2026-03-21", name="Release")
    assert following.status_code == status.HTTP_201_CREATED, following.data

    clock.move_to("2026-03-08 12:00:00+00:00")
    process_cycle_schedules.run()
    expected_cycle = final if auto_rollover else first
    assert CycleIssue.objects.get(issue=first_issue).cycle_id == expected_cycle.id

    clock.move_to("2026-03-15 12:00:00+00:00")
    for _ in range(2):
        process_cycle_schedules.run()
        assert CycleIssue.objects.get(issue=first_issue).cycle_id == expected_cycle.id
        assert CycleIssue.objects.get(issue=final_issue).cycle_id == final.id
        assert Cycle.objects.filter(project=project).count() == 3
