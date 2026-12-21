# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

import hashlib
import hmac
import json
import os
import re

from django.conf import settings
from django.db import transaction
from django.http import HttpResponse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST

from plane.db.models import DevelopmentLink, GitHubDelivery, Project, Issue, State


def references(identifier, text):
    pattern = rf"(?<![a-z0-9]){re.escape(identifier)}-([1-9][0-9]{{0,8}})(?![a-z0-9])"
    return sorted({int(value) for value in re.findall(pattern, text, re.I | re.ASCII)})[:50]


def target_state(pulls, rules):
    active = [p for p in pulls if p["status"] != "closed"]
    if not active or any(not p["trusted"] for p in active):
        return None
    if any(p["status"] != "merged" for p in active):
        return rules.get("open")
    merged = {"dev": "待测试", **rules.get("merged", {})}
    targets = {merged.get(p["base"]) for p in active}
    return targets.pop() if len(targets) == 1 else None


def records(event, p, identifier):
    if event == "push":
        branch = p["ref"].removeprefix("refs/heads/")
        for commit in p["commits"]:
            sha = commit["id"]
            if re.fullmatch("[a-f0-9]{40}", sha):
                yield (
                    "commit/" + sha,
                    commit["timestamp"],
                    references(identifier, branch + " " + commit["message"]),
                    dict(
                        kind="commit",
                        sha=sha,
                        title=commit["message"][:200],
                        branch=branch,
                        status=sha[:8],
                        path="commit/" + sha,
                    ),
                )
    elif event == "pull_request":
        pr = p["pull_request"]
        number = int(pr["number"])
        head = pr["head"]
        state = (
            "merged"
            if pr.get("merged") or pr.get("merged_at")
            else "closed"
            if pr["state"] == "closed"
            else "draft"
            if pr.get("draft")
            else "open"
        )
        refs = references(identifier, " ".join([head["ref"], pr["title"], pr.get("body") or ""]))
        rank = {"draft": 0, "open": 1, "closed": 2, "merged": 3}[state]
        yield (
            f"pr/{number}",
            pr["updated_at"] + str(rank),
            refs,
            dict(
                kind="pr",
                number=number,
                title=pr["title"][:200],
                base=pr["base"]["ref"],
                branch=head["ref"],
                sha=head["sha"],
                trusted=(head.get("repo") or {}).get("id") == p["repository"]["id"],
                status=state,
                path=f"pull/{number}",
            ),
        )
    elif event == "pull_request_review":
        review = p["review"]
        number = int(p["pull_request"]["number"])
        yield (
            f"review/{review['id']}",
            (review["submitted_at"] or "") + str(int(p["action"] == "dismissed")),
            [],
            dict(
                kind="review",
                number=number,
                status=review["state"],
                title=review["user"]["login"],
                path=f"pull/{number}#pullrequestreview-{int(review['id'])}",
            ),
        )
    elif event in ("check_run", "workflow_run", "status"):
        run = p if event == "status" else p[event]
        sha = run.get("head_sha") or run.get("sha")
        if re.fullmatch("[a-f0-9]{40}", sha):
            revision = (
                run.get("completed_at") or run.get("updated_at") or run.get("started_at") or run.get("created_at") or ""
            )
            yield (
                f"{event}/{run['id']}",
                revision + str(int(bool(run.get("conclusion")))),
                [],
                dict(
                    kind="ci",
                    sha=sha,
                    title=run.get("name") or run.get("context"),
                    status=run.get("conclusion") or run.get("status") or run.get("state"),
                    path=f"commit/{sha}/checks",
                ),
            )


def ingest(project, repo, event, p, config):
    links = DevelopmentLink.objects.filter(project=project)
    changed = set()
    for key, revision, issues, data in records(event, p, project.identifier):
        existing = links.filter(repo=repo, key=key).first()
        if data["kind"] == "commit":
            if not issues:
                continue
            if existing:
                issues = sorted(set(issues + existing.issues))
                if existing.revision >= revision:
                    revision, data = existing.revision, existing.data
        elif existing and (existing.revision >= revision or existing.data["status"] == "merged"):
            continue
        if data["kind"] == "pr":
            changed.update(issues)
        DevelopmentLink.objects.update_or_create(
            project=project, repo=repo, key=key, defaults=dict(revision=revision, issues=issues, data=data)
        )
    if config.get("link_only") is True:
        return
    for issue in Issue.issue_objects.select_for_update(of=("self",)).filter(project=project, sequence_id__in=changed):
        pulls = list(
            links.filter(
                key__startswith="pr/", repo__in=config["repos"], issues__contains=[issue.sequence_id]
            ).values_list("data", flat=True)
        )
        name = target_state(pulls, config)
        if not name or issue.state.group in ("completed", "cancelled", "triage"):
            continue
        state = State.objects.filter(project=project, name=name, is_triage=False).exclude(group="cancelled").first()
        if (
            name == "待测试"
            and not state
            and not State.all_state_objects.filter(project=project, name=name, deleted_at=None).exists()
        ):
            state, _ = State.objects.get_or_create(
                project=project, name=name, defaults={"group": "started", "color": "#EAB308"}
            )
        if state and state.id != issue.state_id:
            if state.group == "completed" and any(
                p["status"] != "merged" or p["base"] == "dev" for p in pulls if p["status"] != "closed"
            ):
                continue
            issue.state = state
            issue.save(update_fields=["state", "updated_at"])


@csrf_exempt
@require_POST
def github(request, repository_id=None):
    app_secret = settings.DEVELOPMENT_WEBHOOK_SECRET
    secret = app_secret
    if repository_id is not None:
        secret = os.environ.get(f"DEVELOPMENT_REPO_SECRET_{repository_id}", "")
        if (
            not repository_id
            or secret == app_secret
            or any(
                other != str(repository_id)
                and binding.get("webhook") == "repository"
                and os.environ.get(f"DEVELOPMENT_REPO_SECRET_{other}") == secret
                for project in settings.DEVELOPMENT_PROJECTS.values()
                for other, binding in project["repos"].items()
            )
        ):
            return HttpResponse(status=404)
    if len(secret) < 32:
        return HttpResponse(status=404)
    expected = "sha256=" + hmac.new(secret.encode(), request.body, "sha256").hexdigest()
    if not hmac.compare_digest(expected.encode(), request.headers.get("X-Hub-Signature-256", "").encode()):
        return HttpResponse(status=403)
    event = request.headers.get("X-GitHub-Event")
    if event not in {"push", "pull_request", "pull_request_review", "check_run", "workflow_run", "status"}:
        return HttpResponse(status=204)
    try:
        p = json.loads(request.body)
        repo = p["repository"]["id"]
        if type(repo) is not int or repo <= 0:
            return HttpResponse(status=400)
        if repository_id is not None:
            if repo != repository_id or "installation" in p:
                return HttpResponse(status=403)
        elif type(p["installation"]["id"]) is not int:
            return HttpResponse(status=400)
        for project_id, config in settings.DEVELOPMENT_PROJECTS.items():
            binding = config["repos"].get(str(repo))
            if not binding or binding["name"].lower() != p["repository"]["full_name"].lower():
                continue
            if repository_id is not None:
                if binding.get("webhook") != "repository":
                    continue
                if "organization_id" in binding:
                    organization = (p.get("organization") or {}).get("id")
                    if type(organization) is not int or organization != binding["organization_id"]:
                        return HttpResponse(status=403)
            elif binding.get("installation") != p["installation"]["id"]:
                continue
            with transaction.atomic():
                project = Project.objects.select_for_update().filter(pk=project_id, archived_at=None).first()
                if not project:
                    break
                # Header IDs are unsigned. Deduplicate only after authenticating the body and its destination.
                digest = hashlib.sha256(request.body).hexdigest()
                if GitHubDelivery.objects.get_or_create(digest=digest)[1]:
                    ingest(project, repo, event, p, config)
                return HttpResponse(status=204)
    except (KeyError, ValueError, TypeError, AttributeError):
        return HttpResponse(status=400)
    return HttpResponse(status=403 if repository_id is not None else 204)
