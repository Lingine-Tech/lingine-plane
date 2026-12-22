# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

import hashlib
import hmac
import re

from django.conf import settings
from django.db import transaction
from django.db.models import Q
from django.shortcuts import get_object_or_404
from rest_framework.response import Response
from rest_framework.views import APIView

from plane.app.github import project_links
from plane.app.permissions import ProjectEntityPermission
from plane.app.views.base import BaseAPIView
from plane.db.models import AgentRun, Issue, IssueLink, ProjectMember, WorkspaceMember

ACTIVE = ("queued", "running", "waiting")


def member(user, project):
    return (
        user.is_active
        and not user.is_bot
        and ProjectMember.objects.filter(project=project, member=user, is_active=True, role__gte=15).exists()
        and WorkspaceMember.objects.filter(
            workspace=project.workspace, member=user, is_active=True, role__gte=15
        ).exists()
    )


def snapshot(run):
    return dict(
        id=str(run.id),
        status=run.status,
        events=[dict(event, sequence=n) for n, event in enumerate(run.events)],
        repo=str(run.repo),
        version=len(run.events),
    )


def message(data):
    value = data.get("text", "")
    return value.strip() if isinstance(value, str) and len(value) <= 4000 and "\x00" not in value else ""


def branch(issue):
    return f"feature/{issue.project.identifier}-{issue.sequence_id}"


def delegation_enabled(config):
    return (
        not config.get("organization") and config.get("enable_delegation") is True and bool(config.get("runner_sha256"))
    )


def linked_pulls(issue, repos, artifacts):
    # MCP link writes a normal issue link. It cannot attest to a PR's lifecycle.
    allowed = {binding["name"].lower(): binding["name"] for binding in repos.values()}
    seen = {item["url"].lower() for item in artifacts}
    links = IssueLink.objects.filter(issue=issue, project=issue.project, workspace=issue.workspace)
    for url in links.values_list("url", flat=True):
        match = re.fullmatch(r"https://github\.com/([\w.-]+/[\w.-]+)/pull/([1-9][0-9]{0,9})/?", url)
        if not match:
            continue
        name = allowed.get(match[1].lower())
        canonical = url.rstrip("/")
        if name and canonical.lower() not in seen:
            seen.add(canonical.lower())
            yield dict(
                key="pr/" + match[2],
                kind="pr",
                number=int(match[2]),
                repo=name,
                url=canonical,
                title="",
                status="linked",
            )


class Development(BaseAPIView):
    permission_classes = [ProjectEntityPermission]

    @transaction.atomic
    def handle(self, request, slug, project_id, issue_id):
        config = settings.DEVELOPMENT_PROJECTS.get(str(project_id))
        if not config:
            return Response({} if request.method == "GET" else None, status=200 if request.method == "GET" else 404)
        enabled = delegation_enabled(config)
        if request.method != "GET" and not enabled:
            return Response(status=404)
        repos = config["repos"].copy()
        issues = Issue.issue_objects.filter(workspace__slug=slug, project_id=project_id)
        if request.method == "POST":
            issues = issues.select_for_update(of=("self",))
        issue = get_object_or_404(issues, id=issue_id)
        if not member(request.user, issue.project):
            return Response(status=403)
        runs = AgentRun.objects.filter(issue=issue).order_by("-created")
        if request.method == "GET":
            links = project_links(issue.project, config)
            direct = list(links.filter(issues__contains=[issue.sequence_id]).order_by("-revision")[:200])
            for link in direct:
                if "full_name" in link.data:
                    repos[str(link.repo)] = {"name": link.data["full_name"]}
            related = Q(pk__in=[])
            for link in direct:
                related |= Q(repo=link.repo, data__kind="ci", data__sha=link.data["sha"])
                if link.data["kind"] == "pr":
                    related |= Q(repo=link.repo, data__kind="review", data__number=link.data["number"])
            artifacts = []
            for link in direct + list(links.filter(related).order_by("-revision")[:200]):
                name = link.data.get("full_name") or repos[str(link.repo)]["name"]
                artifacts.append(
                    dict(**link.data, key=link.key, repo=name, url=f"https://github.com/{name}/{link.data['path']}")
                )
            artifacts.extend(linked_pulls(issue, repos, artifacts))
            return Response(
                dict(
                    state_id=issue.state_id,
                    updated_at=issue.updated_at,
                    completed_at=issue.completed_at,
                    branch=branch(issue),
                    repos={k: v["name"] for k, v in repos.items()},
                    enabled=enabled,
                    artifacts=artifacts,
                    runs=[snapshot(r) for r in runs[:10]] if enabled else [],
                )
            )
        data = request.data
        if not isinstance(data, dict):
            return Response(status=400)
        action = data.get("action")
        last = runs.select_for_update().first()
        text = message(data) if action in ("delegate", "reply") else ""
        if action in ("delegate", "retry"):
            if last and last.status in ACTIVE:
                return Response(status=409)
            if action == "retry":
                if not last or last.status not in ("failed", "cancelled") or str(last.id) != data.get("id"):
                    return Response(status=409)
                text = last.events[0]["text"]
                repo = str(last.repo)
            else:
                repo = str(data.get("repo"))
            if not text or repo not in repos or not config.get("runner_sha256"):
                return Response(status=400)
            run = AgentRun.objects.create(
                issue=issue,
                repo=int(repo),
                requester=request.user,
                events=[dict(type=action, text=text)],
                context=dict(
                    issue=str(issue.id),
                    branch=branch(issue),
                    repository=repos[repo]["name"],
                    title=issue.name,
                    description=(issue.description_stripped or "")[:16000],
                ),
            )
            return Response(snapshot(run), status=201)
        if not last or str(last.id) != data.get("id") or data.get("version") != len(last.events):
            return Response(status=409)
        if action == "reply" and text and last.status == "waiting":
            last.status = "running"
        elif action == "cancel" and last.status in ACTIVE:
            last.status = "cancelled"
        else:
            return Response(status=409)
        last.events.append(dict(type=action, text=text, user=str(request.user.id)))
        last.save()
        return Response(snapshot(last))

    get = post = handle


class Runner(APIView):
    authentication_classes = []
    permission_classes = []

    @transaction.atomic
    def post(self, request, project_id):
        config = settings.DEVELOPMENT_PROJECTS.get(str(project_id), {})
        if not delegation_enabled(config):
            return Response(status=404)
        auth = request.headers.get("Authorization", "")
        digest = hashlib.sha256(auth.removeprefix("Bearer ").encode()).hexdigest()
        if (
            not auth.startswith("Bearer ")
            or len(auth) < 39
            or not hmac.compare_digest(config.get("runner_sha256", ""), digest)
        ):
            return Response(status=403)
        data = request.data
        if not isinstance(data, dict):
            return Response(status=400)
        action = data.get("action")
        runs = AgentRun.objects.filter(issue__project_id=project_id)
        if action == "claim":
            if data.get("repository"):
                runs = runs.filter(context__repository=data["repository"])
            run = (
                runs.select_for_update(skip_locked=True, of=("self",))
                .filter(status="queued")
                .order_by("created")
                .first()
            )
            if not run:
                return Response(status=204)
        else:
            if not re.fullmatch("[a-f0-9]{8}-(?:[a-f0-9]{4}-){3}[a-f0-9]{12}", str(data.get("id"))):
                return Response(status=400)
            run = get_object_or_404(runs.select_for_update(), pk=data["id"])
        if (
            not Issue.issue_objects.filter(pk=run.issue_id).exists()
            or not member(run.requester, run.issue.project)
            or config["repos"].get(str(run.repo), {}).get("name") != run.context["repository"]
        ):
            run.status = "cancelled"
            run.save()
            return Response(status=403)
        if action == "poll":
            return Response(snapshot(run))
        if action == "claim":
            run.status = "running"
        else:
            if (run.status != "running" and not (action == "fail" and run.status == "waiting")) or data.get(
                "version"
            ) != len(run.events):
                return Response(status=409)
            text = message(data)
            status = {
                "progress": "running",
                "question": "waiting",
                "complete": "completed",
                "fail": "failed",
                "pr": "running",
            }
            if not isinstance(action, str) or action not in status or not text:
                return Response(status=400)
            if action == "pr" and not re.fullmatch(
                r"https://github\.com/" + re.escape(run.context["repository"]) + r"/pull/[1-9][0-9]{0,9}", text
            ):
                return Response(status=400)
            run.status = status[action]
            run.events.append(dict(type=action, text=text))
        run.save()
        return Response(dict(**snapshot(run), context=run.context))
