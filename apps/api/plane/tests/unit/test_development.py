# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

import hashlib
import hmac
import json
import os
import secrets

import pytest

from plane.app.github import references, target_state
from plane.db.models import (
    AgentRun,
    DevelopmentLink,
    GitHubDelivery,
    Issue,
    IssueAssignee,
    IssueLink,
    Project,
    ProjectMember,
    State,
    Workspace,
)

pytestmark = pytest.mark.unit


def test_rules():
    assert references("API", "api-1 API-1 xAPI-2 API-23x /API-42-title") == [1, 42]
    merged = dict(status="merged", base="dev", trusted=True)
    assert target_state([merged], {}) == "待测试"
    assert not target_state([merged, dict(merged, base="main")], {})
    assert not target_state([merged, dict(merged, status="draft")], {})
    assert not target_state([dict(merged, trusted=False)], {})


@pytest.fixture
def setup(workspace, create_user, api_client, settings):
    project = Project.objects.create(name="Example", identifier="EX", workspace=workspace)
    ProjectMember.objects.create(project=project, member=create_user, role=20)
    state = State.objects.create(project=project, name="Todo", group="unstarted")
    issue = Issue.objects.create(project=project, name="Example", state=state)
    IssueAssignee.objects.create(project=project, issue=issue, assignee=create_user)
    token = secrets.token_hex(32)
    settings.DEVELOPMENT_PROJECTS = {
        str(project.id): dict(
            enable_delegation=True,
            runner_sha256=hashlib.sha256(token.encode()).hexdigest(),
            repos={str(n): dict(name=f"example/repo{n}", installation=1) for n in (1, 2)},
        )
    }
    settings.DEVELOPMENT_WEBHOOK_SECRET = secrets.token_hex()
    api_client.force_authenticate(user=create_user)
    panel = f"/api/workspaces/{workspace.slug}/projects/{project.id}/issues/{issue.id}/development/"
    return issue, panel, token


def test_pull_only_default(setup, settings, api_client):
    issue, panel, token = setup
    config = settings.DEVELOPMENT_PROJECTS[str(issue.project_id)]
    config.pop("enable_delegation")
    for link in ["example/repo1/pull/7", "example/other/pull/8", "example/repo1/pull/7/"]:
        IssueLink.objects.create(project=issue.project, issue=issue, url="https://github.com/" + link)
    data = api_client.get(panel).json()
    assert not data["enabled"] and not data["runs"]
    assert [(row["number"], row["status"]) for row in data["artifacts"]] == [(7, "linked")]
    assert api_client.post(panel, dict(action="delegate", repo="1", text="test"), format="json").status_code == 404
    assert (
        api_client.post(
            f"/api/development/{issue.project_id}/runner/",
            dict(action="claim"),
            format="json",
            HTTP_AUTHORIZATION="Bearer " + token,
        ).status_code
        == 404
    )
    assert not AgentRun.objects.exists()


def test_webhook(setup, settings, api_client):
    issue, panel, _ = setup
    sha = "a" * 40

    def send(event, repo=1, installation=1, **payload):
        body = json.dumps(
            dict(payload, repository=dict(id=repo, full_name=f"example/repo{repo}"), installation=dict(id=installation))
        ).encode()
        signature = hmac.new(settings.DEVELOPMENT_WEBHOOK_SECRET.encode(), body, "sha256").hexdigest()
        result = api_client.post(
            "/api/development/github/",
            body,
            content_type="application/json",
            HTTP_X_GITHUB_EVENT=event,
            HTTP_X_HUB_SIGNATURE_256="sha256=" + signature,
        )
        assert result.status_code == 204

    assert api_client.post("/api/development/github/", {}, format="json").status_code == 403
    send("check_run", check_run=dict(id=4, name="build", head_sha=sha, conclusion="success"))
    send(
        "pull_request_review",
        pull_request=dict(number=1),
        action="submitted",
        review=dict(id=6, state="approved", user=dict(login="reviewer"), submitted_at="2026"),
    )
    send("push", ref="refs/heads/EX-1", commits=[dict(id=sha, message="test", timestamp="2026")])

    def pr(repo, merged=False, installation=1, revision="2026"):
        send(
            "pull_request",
            repo,
            installation,
            pull_request=dict(
                number=1,
                title="EX-1",
                state="open",
                merged=merged,
                updated_at=revision,
                head=dict(ref="feature", sha=sha, repo=dict(id=repo)),
                base=dict(ref="dev"),
            ),
        )

    IssueLink.objects.create(project=issue.project, issue=issue, url="https://github.com/example/repo1/pull/1")
    pr(1, installation=2)
    assert DevelopmentLink.objects.count() == 3
    pr(1)
    pr(2)
    pr(1, True)
    issue.refresh_from_db()
    assert issue.state.name == "Todo"
    pr(2, True)
    pr(2, True)
    pr(2, revision="2025")
    issue.refresh_from_db()
    assert issue.state.name == "待测试" and issue.completed_at is None
    assert not AgentRun.objects.exists()
    result = api_client.get(panel)
    assert result.status_code == 200
    assert sorted(a["kind"] for a in result.json()["artifacts"]) == ["ci", "commit", "pr", "pr", "review"]


def test_agent(setup, api_client, create_user):
    issue, panel, token = setup
    path = f"/api/development/{issue.project_id}/runner/"

    def human(action, **data):
        return api_client.post(panel, dict(action=action, **data), format="json")

    def agent(action, **data):
        return api_client.post(path, dict(action=action, **data), format="json", HTTP_AUTHORIZATION="Bearer " + token)

    assert api_client.post(path, {}, format="json").status_code == 403
    assert human("delegate", repo="1", text="implement").status_code == 201
    assert human("delegate", repo="1", text="again").status_code == 409
    run = agent("claim").json()
    assert run["context"]["branch"] == "feature/EX-1"
    assert agent("claim").status_code == 204
    key = run["id"]
    assert agent("question", id=key, version=1, text="Which?").status_code == 200
    assert human("reply", id=key, version=2, text="first").status_code == 200
    assert agent("progress", id=key, version=3, text="testing").status_code == 200
    assert agent("pr", id=key, version=4, text="https://github.com/example/repo2/pull/4").status_code == 400
    assert agent("pr", id=key, version=4, text="https://github.com/example/repo1/pull/4").status_code == 200
    assert agent("question", id=key, version=5, text="Again?").status_code == 200
    assert human("cancel", id=key, version=6, text="private draft").status_code == 200
    assert AgentRun.objects.get(pk=key).events[-1]["text"] == ""
    assert agent("complete", id=key, version=5, text="done").status_code == 409
    assert human("retry", id=key, text="private draft").status_code == 201
    retry = agent("claim").json()
    assert AgentRun.objects.get(pk=retry["id"]).events[0]["text"] == "implement"
    assert agent("complete", id=retry["id"], version=1, text="done").status_code == 200
    assert issue.assignees.filter(pk=create_user.id).exists()
    ProjectMember.objects.filter(project=issue.project).update(role=5)
    assert human("delegate", repo="1", text="guest").status_code == 403
    assert api_client.get(panel).status_code == 403


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("cancel", [False, True])
def test_live_runner(live_server, setup, api_client, cancel):
    import os
    from pathlib import Path
    import subprocess
    import sys
    import time

    issue, panel, token = setup
    runner = Path(__file__).resolve().parents[3] / "tools/development_runner.py"
    result = api_client.post(panel, dict(action="delegate", repo="1", text="test"), format="json")
    assert result.status_code == 201
    script = """
import json,sys,os
assert 'PLANE_RUNNER_TOKEN' not in os.environ
assert json.loads(input())['context']['branch']=='feature/EX-1'
print(json.dumps(dict(action='question',text='ready?')),flush=True)
assert json.loads(input())['text']=='yes'
print(json.dumps(dict(action='pr',text='https://github.com/example/repo1/pull/7')))
print(json.dumps(dict(action='complete',text='done')))
"""
    with subprocess.Popen(
        [
            sys.executable,
            str(runner),
            "--origin",
            live_server.url,
            "--project",
            str(issue.project_id),
            "--repository",
            "example/repo1",
            "--",
            sys.executable,
            "-c",
            script,
        ],
        env={**os.environ, "PLANE_RUNNER_TOKEN": token},
    ) as proc:
        try:
            for _ in range(100):
                run = api_client.get(panel).json()["runs"][0]
                if run["status"] == "waiting" or proc.poll() is not None:
                    break
                time.sleep(0.05)
            assert run["status"] == "waiting"
            assert (
                api_client.post(
                    panel,
                    dict(action="cancel" if cancel else "reply", id=run["id"], version=run["version"], text="yes"),
                    format="json",
                ).status_code
                == 200
            )
            assert proc.wait(timeout=10) == 0
            result = api_client.get(panel).json()["runs"][0]
            if cancel:
                assert result["status"] == "cancelled"
            else:
                assert result["status"] == "completed" and result["events"][-2]["type"] == "pr"
        finally:
            if proc.poll() is None:
                proc.kill()


def test_config_rejects_shared_repositories_and_credentials():
    from uuid import uuid4
    from django.core.exceptions import ImproperlyConfigured
    from plane.settings.development_integration import project_bindings

    def config(repo, token):
        return dict(repos={repo: dict(name="example/project", installation=1)}, runner_sha256=token * 64)

    first, second = str(uuid4()), str(uuid4())
    assert project_bindings(json.dumps({first: config("1", "a")}))
    for duplicate in (config("1", "b"), config("2", "a")):
        with pytest.raises(ImproperlyConfigured):
            project_bindings(json.dumps({first: config("1", "a"), second: duplicate}))


def test_revocation(setup, api_client, create_user):
    issue, panel, token = setup
    assert api_client.post(panel, dict(action="delegate", repo="1", text="work"), format="json").status_code == 201
    ProjectMember.objects.filter(member=create_user).update(is_active=False)
    response = api_client.post(
        f"/api/development/{issue.project_id}/runner/",
        dict(action="claim"),
        format="json",
        HTTP_AUTHORIZATION="Bearer " + token,
    )
    assert response.status_code == 403
    assert AgentRun.objects.get().status == "cancelled"


def test_executor_protocol(monkeypatch):
    from tools import codex_executor
    from pathlib import Path
    import builtins

    inputs = iter([json.dumps({"events": []}), json.dumps({"type": "reply", "text": "ok"})])
    monkeypatch.setattr(builtins, "input", lambda: next(inputs))
    emitted = []
    monkeypatch.setattr(codex_executor, "emit", lambda action, text: emitted.append((action, text)))

    def fake_cli(argv, **kwargs):
        assert argv[:2] == ["codex", "exec"] and argv[argv.index("--sandbox") + 1] == "workspace-write"
        action = "complete" if '"reply"' in kwargs["input"] else "question"
        Path(argv[argv.index("--output-last-message") + 1]).write_text(
            json.dumps(dict(action=action, text="test", pr=""))
        )

    monkeypatch.setattr(codex_executor.subprocess, "run", fake_cli)
    codex_executor.main()
    assert [a for a, _ in emitted] == ["progress", "question", "progress", "complete"]


def test_cross_project_denied(setup, api_client, settings, workspace):
    issue, panel, token = setup
    other = Project.objects.create(name="Other", identifier="OTHER", workspace=workspace)
    other_issue = Issue.objects.create(name="Other", project=other)
    settings.DEVELOPMENT_PROJECTS[str(other.id)] = dict(
        enable_delegation=True,
        runner_sha256=secrets.token_hex(32),
        repos={"3": dict(name="example/other", installation=2)},
    )
    assert api_client.get(panel.replace(str(issue.id), str(other_issue.id))).status_code == 404
    assert (
        api_client.post(
            f"/api/development/{other.id}/runner/",
            dict(action="claim"),
            format="json",
            HTTP_AUTHORIZATION="Bearer " + token,
        ).status_code
        == 403
    )
    assert not AgentRun.objects.exists()


def test_repository_hook_is_separate_from_app(setup, settings, api_client, monkeypatch):
    issue, panel, _ = setup
    repo_secret = secrets.token_hex(32)
    monkeypatch.setenv("DEVELOPMENT_REPO_SECRET_1", repo_secret)
    repos = settings.DEVELOPMENT_PROJECTS[str(issue.project_id)]["repos"]
    app_path = "/api/development/github/"
    path = app_path + "repositories/1/"
    body = dict(
        repository=dict(id=1, full_name="example/repo1"),
        action="opened",
        pull_request=dict(
            number=5,
            title="EX-1",
            state="open",
            draft=True,
            updated_at="2026-10-01T01:00:00Z",
            head=dict(ref="test", sha="a" * 40, repo=dict(id=1)),
            base=dict(ref="dev"),
        ),
    )

    def send(url=path, secret=repo_secret, **extra):
        raw = json.dumps(body | extra).encode()
        sig = "sha256=" + hmac.new(secret.encode(), raw, "sha256").hexdigest()
        return api_client.post(
            url, raw, content_type="application/json", HTTP_X_HUB_SIGNATURE_256=sig, HTTP_X_GITHUB_EVENT="pull_request"
        ).status_code

    assert send() == 403
    repos["1"] = dict(name="example/repo1", webhook="repository")
    assert send(secret=settings.DEVELOPMENT_WEBHOOK_SECRET) == 403
    assert send(app_path) == 403
    assert send(app_path, settings.DEVELOPMENT_WEBHOOK_SECRET) == 400
    assert send(installation=dict(id=1)) == 403
    assert send(repository=dict(id=2, full_name="example/repo2")) == 403
    assert send(repository=dict(id=1, full_name="other/repo1")) == 403
    assert not DevelopmentLink.objects.exists()
    assert send() == send() == 204
    assert DevelopmentLink.objects.count() == 1
    result = api_client.get(panel).json()
    assert result["artifacts"][0]["status"] == "draft"
    assert result["state_id"] == str(issue.state_id)
    assert result["updated_at"] and result["completed_at"] is None


def test_repository_binding_requires_explicit_mode():
    from django.core.exceptions import ImproperlyConfigured
    from plane.settings.development_integration import project_bindings
    from uuid import uuid4

    def binding(**extra):
        return project_bindings(json.dumps({str(uuid4()): {"repos": {"1": {"name": "example/project", **extra}}}}))

    assert binding(webhook="repository")
    assert binding(webhook="repository", organization_id=9)
    for value in (0, -1, True, "9", None):
        with pytest.raises(ImproperlyConfigured):
            binding(webhook="repository", organization_id=value)
    for invalid in (
        {},
        {"webhook": "repository", "installation": 1},
        {"webhook": "unknown"},
        {"installation": 1, "organization_id": 9},
    ):
        with pytest.raises(ImproperlyConfigured):
            binding(**invalid)


def test_organization_relay_authenticates_before_dedup(setup, settings, monkeypatch, api_client):
    from plane.db.models import GitHubDelivery

    issue, panel, _ = setup
    bindings = settings.DEVELOPMENT_PROJECTS[str(issue.project_id)]["repos"]
    keys = {1: secrets.token_hex(32), 2: secrets.token_hex(32)}
    for repo, key in keys.items():
        bindings[str(repo)] = dict(name=f"example/repo{repo}", webhook="repository", organization_id=9)
        monkeypatch.setenv(f"DEVELOPMENT_REPO_SECRET_{repo}", key)

    def relay(revision, *, repo=1, organization=9, secret=None, merged=False, delivery="first", changed=False):
        payload = dict(
            organization=dict(id=organization),
            repository=dict(id=repo, full_name=f"example/repo{repo}"),
            action="closed" if merged else "opened",
            pull_request=dict(
                number=7,
                title="EX-1 中文",
                state="closed" if merged else "open",
                merged=merged,
                updated_at=revision,
                head=dict(ref="feature", sha="b" * 40, repo=dict(id=repo)),
                base=dict(ref="dev"),
            ),
        )
        raw = json.dumps(payload, ensure_ascii=False, indent=1).encode()
        sig = "sha256=" + hmac.new((secret or keys[repo]).encode(), raw, "sha256").hexdigest()
        return api_client.post(
            f"/api/development/github/repositories/{repo}/",
            raw + (b" " if changed else b""),
            content_type="application/json",
            HTTP_X_HUB_SIGNATURE_256=sig,
            HTTP_X_GITHUB_EVENT="pull_request",
            HTTP_X_GITHUB_DELIVERY=delivery,
        ).status_code

    assert relay("2026", organization=10) == 403
    assert relay("2026", secret=keys[2]) == 403
    assert relay("2026", changed=True) == 403
    assert not GitHubDelivery.objects.exists()
    assert relay("2026") == relay("2026", delivery="retry") == 204
    assert GitHubDelivery.objects.count() == 1
    bindings["1"]["organization_id"] = 10
    assert relay("2026") == 403
    bindings["1"]["organization_id"] = 9
    monkeypatch.setenv("DEVELOPMENT_REPO_SECRET_2", keys[1])
    assert relay("2026") == 404
    monkeypatch.setenv("DEVELOPMENT_REPO_SECRET_2", keys[2])
    assert relay("2027", merged=True) == relay("2025", delivery="late") == 204
    assert DevelopmentLink.objects.get().data["status"] == "merged"
    assert relay("2026", repo=2, delivery="other") == 204
    assert DevelopmentLink.objects.count() == 2
    assert not AgentRun.objects.exists()
    assert len(api_client.get(panel).json()["artifacts"]) == 2


def test_link_only_requires_boolean():
    from uuid import uuid4
    from django.core.exceptions import ImproperlyConfigured
    from plane.settings.development_integration import project_bindings

    project = str(uuid4())

    def binding(value):
        config = {"repos": {"1": {"name": "example/repo", "installation": 1}}, "link_only": value}
        return project_bindings(json.dumps({project: config}))[project]

    for flag in (True, False):
        assert binding(flag)["link_only"] is flag
    for invalid in ("true", "false", 1, 0, None, [], {}):
        with pytest.raises(ImproperlyConfigured):
            binding(invalid)


@pytest.mark.parametrize("reference", ["body", "title", "branch"])
def test_link_only_pr_lifecycle(setup, settings, api_client, monkeypatch, reference):
    issue, panel, _ = setup
    config = settings.DEVELOPMENT_PROJECTS[str(issue.project_id)]
    config.update(link_only=True, open="Review", merged={"dev": "待测试"})
    config["repos"]["1"] = dict(name="example/repo1", webhook="repository", organization_id=9)
    secret = secrets.token_hex(32)
    monkeypatch.setenv("DEVELOPMENT_REPO_SECRET_1", secret)
    State.objects.create(project=issue.project, name="Review", group="started")
    original = Issue.objects.filter(pk=issue.pk).values().get()
    states = set(State.objects.filter(project=issue.project).values_list("pk", flat=True))
    key = f"EX-{issue.sequence_id}"

    def deliver(revision, status, expected):
        pr = dict(
            number=7,
            title=key if reference == "title" else "Feature",
            body=f"Related to {key}" if reference == "body" else None,
            head=dict(ref=f"feature/{key}" if reference == "branch" else "feature", sha="a" * 40, repo=dict(id=1)),
            base=dict(ref="dev"),
            state="closed" if status in ("closed", "merged") else "open",
            draft=status == "draft",
            merged=status == "merged",
            updated_at=f"2026-01-01T00:00:0{revision}Z",
        )
        raw = json.dumps(
            dict(repository=dict(id=1, full_name="example/repo1"), organization=dict(id=9), pull_request=pr)
        ).encode()
        response = api_client.post(
            "/api/development/github/repositories/1/",
            raw,
            content_type="application/json",
            HTTP_X_GITHUB_EVENT="pull_request",
            HTTP_X_HUB_SIGNATURE_256="sha256=" + hmac.new(secret.encode(), raw, "sha256").hexdigest(),
        )
        assert response.status_code == 204
        response = api_client.get(panel)
        assert response.status_code == 200
        (card,) = response.json()["artifacts"]
        assert card["kind"] == "pr" and card["status"] == expected
        assert card["url"] == "https://github.com/example/repo1/pull/7"
        assert Issue.objects.filter(pk=issue.pk).values().get() == original
        assert set(State.objects.filter(project=issue.project).values_list("pk", flat=True)) == states

    for revision, status in enumerate(("draft", "open", "closed", "open", "merged"), 1):
        deliver(revision, status, status)
    deliver(5, "merged", "merged")
    deliver(2, "closed", "merged")
    deliver(6, "open", "merged")
    assert DevelopmentLink.objects.get().issues == [issue.sequence_id]


@pytest.fixture
def organization(setup, settings, api_client, monkeypatch):
    issue, panel, _ = setup
    config = settings.DEVELOPMENT_PROJECTS[str(issue.project_id)]
    config.pop("enable_delegation")
    config.pop("runner_sha256")
    config.update(organization={"id": 9, "login": "example"})
    for name in ["In Progress", "Review", "待测试"]:
        State.objects.create(project=issue.project, name=name, group="started")
    secret = secrets.token_hex(32)
    monkeypatch.setenv("DEVELOPMENT_ORG_SECRET_9", secret)

    def send(
        repo,
        revision,
        status="open",
        *,
        title="EX-1",
        branch="work",
        body=None,
        base="dev",
        default="main",
        head=None,
        private=True,
        author="MEMBER",
        owner=9,
        org=9,
        base_id=None,
        name=None,
        signature=secret,
        expected=204,
        event="pull_request",
        number=7,
    ):
        payload = dict(
            repository=dict(
                id=repo,
                owner=dict(id=owner),
                full_name=name or f"example/repo{repo}",
                default_branch=default,
                private=private,
                fork=True,
            ),
            organization=dict(id=org),
            pull_request=dict(
                number=number,
                title=title,
                body=body,
                author_association=author,
                head=dict(ref=branch, sha="a" * 40, repo=dict(id=head or repo)),
                base=dict(ref=base, repo=dict(id=base_id or repo)),
                state="closed" if status in ("closed", "merged") else "open",
                draft=status == "draft",
                merged=status == "merged",
                updated_at=f"2026-01-01T00:00:{revision:02d}Z",
            ),
        )
        raw = json.dumps(payload, ensure_ascii=False).encode()
        response = api_client.post(
            "/api/development/github/organizations/9/",
            raw,
            content_type="application/json",
            HTTP_X_GITHUB_EVENT=event,
            HTTP_X_GITHUB_DELIVERY=secrets.token_hex(16),
            HTTP_X_HUB_SIGNATURE_256="sha256=" + hmac.new(signature.encode(), raw, "sha256").hexdigest(),
        )
        assert response.status_code == expected
        issue.refresh_from_db()
        return issue.state.name

    return issue, panel, config, send


def test_organization_panel_and_aggregation(organization, api_client):
    issue, panel, config, send = organization
    assert send(3, 1, "draft", title="", branch="feature/ex-1") == "In Progress"
    assert send(4, 2, title="", body="修复 EX-1", private=False) == "Review"
    assert send(3, 3, "draft") == "Review"
    assert send(4, 4, "merged", base="v2", default="v2") == "In Progress"
    assert send(3, 5, name="example/new") == "Review"
    assert send(3, 6, "merged", name="example/new", base="master", default="master") == "待测试"
    updated = issue.updated_at
    assert send(3, 6, "merged", name="example/new", base="master", default="master") == "待测试"
    assert send(3, 4) == "待测试"
    assert send(3, 7) == "待测试"
    assert issue.updated_at == updated and not issue.completed_at
    panel_data = api_client.get(panel).json()
    assert not panel_data["enabled"] and set(config["repos"]) == {"1", "2"}
    assert {card["url"] for card in panel_data["artifacts"]} == {
        "https://github.com/example/new/pull/7",
        "https://github.com/example/repo4/pull/7",
    }
    assert api_client.post(panel, {"action": "delegate"}, format="json").status_code == 404
    assert send(5, 8, "draft") == "In Progress"
    assert send(5, 9, "closed") == "In Progress"
    assert send(5, 10) == "Review"
    assert send(5, 11, "merged", base="release") == "Review"
    assert send(6, 12, "merged", base="main") == "Review"
    assert send(5, 13, "merged", title="removed", base="release") == "待测试"
    assert send(6, 14, "merged", base="main") == "待测试"
    assert send(5, 11, "merged", base="release") == "待测试"
    assert len(api_client.get(panel).json()["artifacts"]) == 3


def test_organization_scope(organization, settings, monkeypatch, api_client):
    issue, panel, config, send = organization
    send(3, 1, name=123, expected=400)
    for args in [
        dict(owner=8),
        dict(org=8),
        dict(base_id=8),
        dict(name="evil/repo"),
        dict(name="example"),
        dict(name="example/"),
        dict(name="/repo"),
        dict(name="example/sub/repo"),
        dict(name="example/."),
        dict(name="example/.."),
        dict(name="example/repo name"),
        dict(signature=settings.DEVELOPMENT_WEBHOOK_SECRET),
    ]:
        send(3, 1, expected=403, **args)
    send(3, 1, event="push")
    send(3, 1, private=False, author="NONE")
    send(3, 1, private=False, head=6)
    assert not DevelopmentLink.objects.exists() and not GitHubDelivery.objects.exists()
    send(3, 1, title="XX-1 aEX-1 EX-2 EX-1A")
    assert not DevelopmentLink.objects.get(repo=3).issues
    assert send(3, 2, head=6) == "Todo"
    assert send(4, 2, name="example/repo-4_test.v2") == "Review"
    assert send(4, 3, "merged") == "待测试"
    config["link_only"] = True
    assert send(5, 4) == "待测试"
    assert len(api_client.get(panel).json()["artifacts"]) == 3
    monkeypatch.setenv("DEVELOPMENT_REPO_SECRET_1", os.environ["DEVELOPMENT_ORG_SECRET_9"])
    send(5, 5, expected=404)
    config.pop("organization")
    send(5, 6, expected=404)
    assert not api_client.get(panel).json()["artifacts"]


@pytest.mark.parametrize("group", ["completed", "cancelled", "triage", "started", "unstarted", "archived"])
def test_organization_manual_and_terminal(organization, group):
    issue, _, _, send = organization
    assert send(3, 1) == "Review"
    if group == "archived":
        Issue.objects.filter(pk=issue.pk).update(archived_at="2026-01-01")
    else:
        state = State.objects.create(project=issue.project, name="Manual", group=group)
        Issue.objects.filter(pk=issue.pk).update(state=state)
    before = Issue.objects.filter(pk=issue.pk).values().get()
    send(3, 2, "merged")
    assert Issue.objects.filter(pk=issue.pk).values().get() == before


def test_organization_atomic_retry(organization, monkeypatch):
    issue, _, _, send = organization
    with monkeypatch.context() as patch:

        def fail(*args, **kwargs):
            raise RuntimeError("write failed")

        patch.setattr(Issue, "save", fail)
        with pytest.raises(RuntimeError, match="write failed"):
            send(3, 1)
    assert not DevelopmentLink.objects.exists()
    assert send(3, 1) == "Review"
    State.objects.filter(project=issue.project, name="待测试").update(group="completed")
    assert send(3, 2, "merged") == "Review"
    assert issue.completed_at is None


def test_organization_explicit_config():
    from django.core.exceptions import ImproperlyConfigured
    from plane.settings.development_integration import project_bindings

    key = "00000000-0000-4000-8000-000000000001"
    org = {"id": 9, "login": "example"}
    config = {"repos": {}, "organization": org}
    assert project_bindings(json.dumps({key: config}))[key] == config
    for bad in [
        {"repos": {}},
        dict(config, enable_delegation=True),
        dict(config, organization=dict(org, id=True)),
        dict(config, organization=dict(org, login="a/b")),
    ]:
        with pytest.raises(ImproperlyConfigured):
            project_bindings(json.dumps({key: bad}))


def test_organization_legacy_panel_and_permissions(organization, api_client):
    issue, panel, config, send = organization
    DevelopmentLink.objects.create(
        project=issue.project,
        repo=1,
        key="pr/7",
        revision="2025",
        issues=[1],
        data=dict(kind="pr", number=7, trusted=True, status="open", path="pull/7", sha="a" * 40, base="dev"),
    )
    assert send(4, 1, "merged") == "Review"
    assert {item["repo"] for item in api_client.get(panel).json()["artifacts"]} == {"example/repo1", "example/repo4"}
    assert send(1, 2, "merged") == "待测试"
    ProjectMember.objects.filter(project=issue.project).update(is_active=False)
    assert api_client.get(panel).status_code in (403, 404)


def test_organization_ambiguous_identifier(organization, settings, create_user):
    issue, _, config, send = organization
    workspace = Workspace.objects.create(name="Other", slug="other", owner=create_user)
    project = Project.objects.create(name="Other", identifier="EX", workspace=workspace)
    state = State.objects.create(project=project, name="Todo", group="unstarted")
    other = Issue.objects.create(project=project, name="Other", state=state)
    assert other.sequence_id == issue.sequence_id
    settings.DEVELOPMENT_PROJECTS[str(project.id)] = dict(config, repos={})
    assert send(3, 1) == "Todo"
    assert not DevelopmentLink.objects.exists()
    assert not GitHubDelivery.objects.exists()
    unique = Project.objects.create(name="Unique", identifier="OK", workspace=workspace)
    todo = State.objects.create(project=unique, name="Todo", group="unstarted")
    item = Issue.objects.create(project=unique, name="Unique", state=todo)
    settings.DEVELOPMENT_PROJECTS[str(unique.id)] = dict(config, repos={})
    assert send(4, 1, title="EX-1 OK-1") == "Todo"
    link = DevelopmentLink.objects.get(repo=4)
    assert link.project == unique and link.issues == [item.sequence_id]
    del settings.DEVELOPMENT_PROJECTS[str(project.id)]
    assert send(3, 1) == "Review"
    assert not DevelopmentLink.objects.filter(project=project).exists()


def test_organization_removal_arrives_first(organization, api_client):
    issue, panel, _, send = organization
    assert send(3, 3, title="private", body="unrelated") == "Todo"
    assert send(3, 2) == "Todo"
    assert send(3, 4, title="another") == "Todo"
    assert not api_client.get(panel).json()["artifacts"]
    assert not GitHubDelivery.objects.exists()
    marker = DevelopmentLink.objects.get(project=issue.project, repo=3)
    assert not marker.issues
    assert marker.data == {"organization_id": 9, "status": "open"}
    assert send(4, 1, "draft") == "In Progress"
    assert send(3, 5) == "Review"
    assert send(3, 6, title="removed") == "In Progress"
    assert send(3, 5, title="old EX-1") == "In Progress"
    assert len(api_client.get(panel).json()["artifacts"]) == 1


@pytest.mark.parametrize("reverse", [False, True])
@pytest.mark.parametrize("common", [False, True])
def test_organization_same_second_edits(organization, reverse, common):
    issue, _, _, send = organization
    other = Issue.objects.create(project=issue.project, name="Other", state=issue.state)
    titles = ["EX-1", ""]
    if common:
        titles = [f"{title} EX-{other.sequence_id}" for title in titles]
    if reverse:
        titles.reverse()
    first_state = send(3, 1, title=titles[0])
    for title in [titles[1], *titles]:
        assert send(3, 1, title=title) == first_state
        link = DevelopmentLink.objects.get(repo=3)
        assert link.issues == ([other.sequence_id] if common else [])
        if common:
            assert not link.data["trusted"]
        else:
            assert link.data == {"organization_id": 9, "status": "open"}
    assert send(3, 2, "draft") == "In Progress"
    assert DevelopmentLink.objects.get(repo=3).issues == [issue.sequence_id]


@pytest.mark.parametrize("repo", [1, 3])
def test_organization_transfer(organization, api_client, repo):
    issue, panel, config, send = organization
    assert send(4, 1, "draft") == "In Progress"
    # Leave another active PR that must not cause a transition on removal of a foreign link.
    config["link_only"] = True
    send(5, 2)
    config["link_only"] = False
    link = DevelopmentLink.objects.get(repo=5)
    link.pk = None
    link.repo = repo
    link.data.update(organization_id=8, title="private", full_name="old/private", status="merged")
    link.save()
    assert len(api_client.get(panel).json()["artifacts"]) == 2
    assert send(repo, 1) == "In Progress"
    link.refresh_from_db()
    assert link.data["organization_id"] == 8
    assert send(repo, 4, title="removed") == "In Progress"
    assert send(repo, 3) == "In Progress"
    link.refresh_from_db()
    assert link.issues == [] and link.data == {"organization_id": 9, "status": "open"}
    assert send(repo, 5, head=99) == "In Progress"
    link.refresh_from_db()
    assert not link.data["trusted"] and link.data["title"] == "EX-1"
    assert send(repo, 6) == "Review"
    link.refresh_from_db()
    assert link.data["trusted"]
    link.data.update(organization_id=8, title="private", full_name="old/private")
    link.save()
    send(repo, 6, title="EX-1 after transfer")
    link.refresh_from_db()
    assert link.issues == [] and link.data == {"organization_id": 9, "status": "open"}
