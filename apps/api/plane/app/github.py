# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

import hashlib
import hmac
import json
import os
import re
from collections import Counter

from django.conf import settings
from django.db import transaction
from django.db.models import Q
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
        if config.get("organization") and data["kind"] == "pr":
            # Only the organization route may replace an attested PR.
            if existing and "organization_id" in existing.data:
                continue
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
    if config.get("link_only") is True or config.get("organization"):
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


def project_links(project, config):
    scope = Q(repo__in=config["repos"]) & ~Q(data__has_key="organization_id")
    if org := config.get("organization"):
        scope |= Q(data__organization_id=org["id"])
    return DevelopmentLink.objects.filter(scope, project=project)


def organization_target(pulls):
    active = [p for p in pulls if p["trusted"] and p["status"] != "closed"]
    if any(p["status"] == "open" for p in active):
        return "Review"
    if any(p["status"] == "draft" for p in active):
        return "In Progress"
    if active and all(
        p["status"] == "merged" and p["base"] in ("dev", "main", p.get("default_branch")) for p in active
    ):
        return "待测试"


def update_organization_state(issue, links):
    if (
        issue.completed_at
        or not issue.state
        or issue.state.is_triage
        or issue.state.group not in ("started", "unstarted", "backlog")
    ):
        return
    pulls = links.filter(key__startswith="pr/", issues__contains=[issue.sequence_id]).values_list("data", flat=True)
    name = organization_target(pulls)
    if not name:
        return
    # Reserve repo zero for a project-local state checkpoint. Never return it as a card.
    checkpoint = dict(project=issue.project, repo=0, key=f"state/{issue.id}")
    previous = DevelopmentLink.objects.filter(**checkpoint).first()
    if previous and previous.data["state"] != str(issue.state_id):
        return
    if not previous and issue.state.group == "started" and issue.state.name not in ("In Progress", "Review", "待测试"):
        return
    state = State.objects.filter(project=issue.project, name=name, group="started", is_triage=False).first()
    if not state:
        return
    if state.id != issue.state_id:
        issue.state = state
        issue.save(update_fields=["state", "updated_at"])
    DevelopmentLink.objects.update_or_create(
        **checkpoint, defaults=dict(revision=issue.updated_at.isoformat(), data={"state": str(state.id)})
    )


def ingest_organization(project, config, payload, trusted):
    repository = payload["repository"]
    repo = repository["id"]
    links = project_links(project, config)
    key, revision, refs, data = next(records("pull_request", payload, project.identifier))
    # The project lock serializes deliveries. Compare against the physical unique key
    # even when a repository transfer has put the row outside the current scope.
    identity = dict(project=project, repo=repo, key=key)
    existing = DevelopmentLink.objects.select_for_update().filter(**identity).first()
    marker = {"organization_id": config["organization"]["id"], "status": data["status"]}
    if existing:
        if existing.revision > revision:
            return
        visible = links.filter(pk=existing.pk).exists()
        if existing.revision == revision:
            # Same-second edits are unordered. Never add references or advance state on a tie.
            common = sorted(set(existing.issues).intersection(refs)) if visible else []
            resolved = marker
            if common:
                resolved = existing.data.copy()
                if existing.issues != refs or not trusted or resolved["base"] != data["base"]:
                    resolved["trusted"] = False
            if existing.issues != common or existing.data != resolved:
                existing.issues, existing.data = common, resolved
                existing.save(update_fields=["issues", "data"])
            return False
        if not visible:
            existing = None
        elif existing.data["status"] == "merged" and data["status"] != "merged":
            return
    issues = list(
        Issue.issue_objects.select_for_update(of=("self",)).filter(project=project, sequence_id__in=refs).order_by("pk")
    )
    # Empty markers never appear in issue queries or require a delivery log.
    if not issues and not (existing and existing.issues):
        DevelopmentLink.objects.update_or_create(**identity, defaults=dict(revision=revision, issues=[], data=marker))
        return False
    removed = set(existing.issues if existing else ()) - set(refs)
    data.update(
        organization_id=config["organization"]["id"],
        full_name=repository["full_name"],
        default_branch=repository["default_branch"],
        trusted=trusted,
    )
    # Names change, repository IDs do not. Refresh URLs on older cards as well.
    known = links.filter(repo=repo, data__has_key="full_name")
    newest = known.order_by("-revision").first()
    if newest and newest.revision[:20] > revision[:20]:
        data["full_name"] = newest.data["full_name"]
    for link in known.exclude(data__full_name=data["full_name"]):
        link.data["full_name"] = data["full_name"]
        link.save(update_fields=["data"])
    DevelopmentLink.objects.update_or_create(
        **identity,
        defaults=dict(revision=revision, issues=sorted(i.sequence_id for i in issues), data=data if issues else marker),
    )
    if config.get("link_only") or not trusted or data["status"] == "closed":
        return True
    # An edit can leave a different set of active PRs on the old issue.
    if removed and existing.data["trusted"]:
        issues.extend(
            Issue.issue_objects.select_for_update(of=("self",)).filter(project=project, sequence_id__in=removed)
        )
    for issue in issues:
        update_organization_state(issue, links)
    return True


@transaction.atomic
def organization_event(org_id, payload, digest):
    repository = payload["repository"]
    org = payload["organization"]
    pr = payload["pull_request"]
    base = pr["base"]["repo"]
    name = repository["full_name"]
    if not isinstance(name, str):
        return HttpResponse(status=400)
    owner, _, short = name.partition("/")
    if (
        type(org["id"]) is not int
        or org["id"] != org_id
        or type(repository["owner"]["id"]) is not int
        or repository["owner"]["id"] != org_id
        or type(base["id"]) is not int
        or base["id"] != repository["id"]
        or base.get("full_name", name).lower() != name.lower()
        or not re.fullmatch(r"[A-Za-z0-9-]+", owner)
        or short in (".", "..")
        or not re.fullmatch(r"[A-Za-z0-9_.-]+", short)
    ):
        return HttpResponse(status=403)
    if (
        repository.get("name", short).lower() != short.lower()
        or repository["owner"].get("login", owner).lower() != owner.lower()
        or org.get("login", owner).lower() != owner.lower()
    ):
        return HttpResponse(status=403)
    projects = {
        key: config
        for key, config in settings.DEVELOPMENT_PROJECTS.items()
        if config.get("organization", {}).get("id") == org_id
        and config["organization"]["login"].lower() == owner.lower()
    }
    if not projects:
        return HttpResponse(status=403)
    if (
        type(pr["number"]) is not int
        or pr["number"] <= 0
        or pr["state"] not in ("closed", "open")
        or not re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", pr["updated_at"])
        or not isinstance(repository["default_branch"], str)
        or not repository["default_branch"]
        or type(pr["draft"]) is not bool
        or type(pr.get("merged", False)) is not bool
        or not isinstance(pr["base"]["ref"], str)
        or not isinstance(pr["head"]["sha"], str)
        or not isinstance(pr["title"], str)
        or not isinstance(pr["head"]["ref"], str)
    ):
        return HttpResponse(status=400)
    head = pr["head"].get("repo") or {}
    trusted = type(head.get("id")) is int and head["id"] == repository["id"]
    if repository.get("private") is not True and (
        not trusted or pr.get("author_association") not in ("OWNER", "MEMBER", "COLLABORATOR")
    ):
        return HttpResponse(status=204)
    if GitHubDelivery.objects.filter(digest=digest).exists():
        return HttpResponse(status=204)
    changed = False
    active = list(Project.objects.select_for_update().filter(pk__in=projects, archived_at=None).order_by("pk"))
    identifiers = Counter(project.identifier.upper() for project in active)
    for project in active:
        # An organization webhook has no workspace discriminator.
        if identifiers[project.identifier.upper()] != 1:
            continue
        if ingest_organization(project, projects[str(project.id)], payload, trusted):
            changed = True
    if changed:
        GitHubDelivery.objects.get_or_create(digest=digest)
    return HttpResponse(status=204)


def organization_secret(org_id):
    if not any(c.get("organization", {}).get("id") == org_id for c in settings.DEVELOPMENT_PROJECTS.values()):
        return ""
    key = f"DEVELOPMENT_ORG_SECRET_{org_id}"
    secret = os.environ.get(key, "")
    if secret == settings.DEVELOPMENT_WEBHOOK_SECRET or any(
        k != key and k.startswith(("DEVELOPMENT_REPO_SECRET_", "DEVELOPMENT_ORG_SECRET_")) and v == secret
        for k, v in os.environ.items()
    ):
        return ""
    return secret


@csrf_exempt
@require_POST
def github(request, repository_id=None, organization_id=None):
    app_secret = settings.DEVELOPMENT_WEBHOOK_SECRET
    secret = organization_secret(organization_id) if organization_id is not None else app_secret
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
    if organization_id is not None and event != "pull_request":
        return HttpResponse(status=204)
    if event not in {"push", "pull_request", "pull_request_review", "check_run", "workflow_run", "status"}:
        return HttpResponse(status=204)
    try:
        p = json.loads(request.body)
        repo = p["repository"]["id"]
        if type(repo) is not int or not 0 < repo < 2**63:
            return HttpResponse(status=400)
        if organization_id is not None:
            return organization_event(organization_id, p, hashlib.sha256(request.body).hexdigest())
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
