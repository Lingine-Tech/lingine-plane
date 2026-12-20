# GitHub development panel and Agent runs

Both integrations are off by default. The existing Plane session and origin checks apply to the panel, including Feishu sessions. Work item assignment is independent of delegation. This implementation draws on [Linear GitHub](https://linear.app/docs/github), [Agents in Linear](https://linear.app/docs/agents-in-linear) and [Agent sessions](https://linear.app/developers/agent-interaction). It uses Plane endpoints, without a Linear account.

## Configure the receiving API

1. Apply migrations with `uv run python manage.py migrate` from apps/api. Deploy the matching web build. No new Python packages are needed.
2. Install a GitHub App only on the selected repositories. Use JSON webhooks at `https://plane.example.org/api/development/github/` with TLS validation. Select read-only metadata, contents, pull requests, checks, actions and commit statuses as needed. Subscribe to push, pull request, pull request review, check run, workflow run and status. Do not grant write access. This receiver needs neither a private key nor an OAuth token.
3. Set a fresh random webhook secret (at least 32 characters) as both the App webhook secret and API `DEVELOPMENT_WEBHOOK_SECRET`. Preserve raw request bytes and signature headers at the proxy. See [GitHub signature verification](https://docs.github.com/en/webhooks/using-webhooks/validating-webhook-deliveries). Configure request body and timeout limits for expected push sizes.
4. Set `DEVELOPMENT_PROJECTS` on API instances to a single JSON object like the one below. Use the actual Plane project UUID, numeric repository ID as a string, installation ID as an integer and canonical owner/name. Never commit local values. Reload all API processes after changes.

```json
{
  "00000000-0000-4000-8000-000000000001": {
    "repos": {
      "101": { "installation": 42, "name": "example/client" },
      "102": { "installation": 42, "name": "example/server" }
    },
    "open": "In Progress",
    "merged": { "dev": "待测试", "main": "Done" }
  }
}
```

Each repository may map to one project. Choose projects whose active members may see repository metadata. No separate GitHub membership check is performed. Restrict access to the database and backups. The API stores delivery hashes, artifact metadata, delegation snapshots and run events. Plan retention and deletion before enabling the feature. Removing a binding stops new intake and hides its artifacts but does not erase historical run messages.

## Use the work item panel

Copy a branch such as `feature/EX-42`. A branch or commit message associates a push. A head branch, title or body associates a PR. Use standalone keys, up to 50 per record. Reviews join by repository and PR number, checks by repository and commit SHA. The panel refreshes every ten seconds, showing the most recent 200 direct and 200 related records and ten runs. The issue header may need a reload after automation.

The receiver verifies HMAC-SHA256 and the installation, repository ID and name. A hash of the signed body deduplicates retries even if delivery headers change. A project lock serializes updates. Per-record revisions reject older snapshots. Merged PRs stay merged. At equal PR timestamps merged wins over closed, open and draft in that order. This is webhook-only ingestion. There is no historical backfill, GitHub API reconciliation or guarantee about events not yet delivered. Monitor failed deliveries and redeliver from GitHub.

Closed unmerged PRs do not count. Fork PRs block automatic changes. Any open or draft PR prevents a merge transition. Optional `open` maps to an existing nonterminal state. Otherwise every linked merged PR across configured repositories must resolve to the same target state. Unmapped branches and conflicting rules leave state unchanged. The default dev target is 待测试, created in the started group if absent. A dev merge cannot set a completed state. Other target states must exist. Completed, cancelled, archived, draft and triage work items are left alone. Checks and reviews provide context. Use GitHub branch protection to enforce them. Agent completion never completes the work item.

## Enable delegation

Generate a separate high-entropy bearer token per project using a secret manager. Store only its lowercase SHA-256 hex digest as `runner_sha256` alongside `repos` in that project's configuration. Provide the original token as `PLANE_RUNNER_TOKEN` to the runner alone. Do not share tokens across projects. Rotate by replacing the digest and restarting the API and runner.

Active human members or admins of both project and workspace can delegate, reply, cancel and retry. Select the repository and enter the task explicitly. Only a session write can enqueue work. Webhooks, comments, mentions and MCP work item creation never enqueue work. The runner rechecks the requester and repository on claim and subsequent requests. The snapshot includes the work item UUID, title, stripped description (up to 16,000 characters), branch, repository and explicit request. Treat every field and reply as untrusted. Never include secrets. Any eligible member can see the event history.

### Local process

Run the following from a dedicated disposable checkout of the selected repository. Keep both scripts in a trusted location outside the checkout. Use a separate OS account or container per job with limited filesystem access, restricted egress, no production credentials, a trusted PATH and a pre-authenticated Codex CLI. Verify the CLI supports `exec --ephemeral --ignore-user-config --sandbox workspace-write --output-schema`. The runner only forwards PATH and LANG to this subprocess. Do not run on a shared developer machine with ambient permissions. The runner does not provision a sandbox or verify the checkout origin.

```sh
python3 /opt/plane/tools/development_runner.py \
  --origin https://plane.example.org --project "$PROJECT_UUID" --repository example/client \
  -- python3 /opt/plane/tools/codex_executor.py
```

Each invocation claims at most one job. Schedule repeated invocations in clean checkouts, retaining the resulting diff for review. The included adapter performs local work, asks up to ten questions and reports results. It does not publish changes. Review code and authorize publication separately. Include the work item key in the published PR. An executor can report a PR URL in its event stream. Plane checks URL shape and repository. The signed webhook supplies actual PR status.

An alternative fixed executable receives the claim as one JSON line on stdin. Write one flushed JSON line per event on stdout, e.g. `{"action":"question","text":"Which test suite?"}`. After a question wait for a reply line before continuing. Other actions are progress, pr, complete and fail. A PR event accepts only an HTTPS pull URL on the selected github.com repository. Send diagnostics to stderr. Never evaluate task text as shell code. Terminal events end the process. Cancellation invalidates writes immediately and the runner polls every two seconds to stop the local process group. Network outages or a killed runner may require cancel and retry in the panel. Inspect the old checkout before retrying.

### Supervised Orca chat

Use an isolated dedicated chat bound to the intended checkout. Run the same runner with `--orca "$ORCA_SESSION_ID"` instead of the trailing command and separator. Review the context, then type SEND to forward via `orca agent send`. Report progress from the operator terminal with lines like `progress Running tests`, `question Which target?`, `pr https://github.com/example/client/pull/7`, `complete Tests passed` or `fail Build failed`. Review each reply before typing SEND again. This mode deliberately avoids publishing a chat transcript. Stop an already dispatched Orca turn manually on cancellation. Existing Plane MCP work item tools can provide additional context under their own user permissions. No MCP credential is required by the runner.

## Verification and rollback

Run `uv run pytest plane/tests/unit/test_development.py` against an isolated test database. The live server test uses a real HTTP runner and a scripted executor. The Codex protocol test mocks CLI output. No test contacts GitHub, Orca or a model. Run `pnpm --filter web test` and `pnpm --filter web check:types` after building workspace dependencies.

Before rollout, test signed deliveries, repository access, cancellation, credential revocation and the selected executor in a staging project. Stop runners, cancel open jobs, remove the project mappings and disable webhook delivery to switch off. Keep the migration in place to preserve history.

## Disposable upgrade rehearsal

Use a clean checkout with the full Git history including `4c370543f`, a local Unix-socket Docker context, Python dependencies from the locked backend environment and no `apps/api/.env`. From `apps/api` run

```sh
uv sync --locked
uv run python tools/rehearse_upgrade.py
```

The script extracts the old API with Git archive and uses the same locked interpreter for both revisions. It starts its own PostgreSQL, Valkey, RabbitMQ and S3-compatible containers on a fresh network with loopback-only random ports and random credentials. Django runs on loopback with test settings, an in-memory mail backend and no notification consumers. The script does not read production data, use an existing database or accept deployment URLs. Do not add real service credentials to the test settings.

The rehearsal signs in two synthetic users over HTTP, checks work item visibility and guest write denial, dumps the seeded database, restores into a second database and compares per-table row counts and content digests before and after migration. It excludes Django migration records, content types and permission definitions that are expected to change. It exercises the upgraded panel permissions and focused regression suite. It then reverses the schema migration on the first database and starts the old API against each database in turn. The backup stays in process memory. The temporary source tree, containers and network are removed on exit. After a forced termination, inspect the exact printed stack name and remove only its four containers and network.

Reversing migration 0131 discards development records and leaves previously applied work item changes in place. A point-in-time database restore is required to recover prior state values. Preserve any subsequent writes before a real rollback. Fixture checks cannot establish the integrity of unexamined production records.

### Separate network integration check

The rehearsal deliberately makes no GitHub writes. For an authorized private test repository, first inspect branch automation and release triggers. Use a unique disposable base branch and a separate feature branch containing the synthetic issue key. Open a draft against the disposable base only. Check the installation-scoped delivery, artifact URLs, review state, retained human owner and absence of queued runs before delegation. Delegate explicitly, confirm a question and reply, report the existing PR and check that completion leaves the issue nonterminal. Close without merging and verify the default branch SHA, workflow runs and deletion of only the two test refs.

A local fallback can read a real PullRequestEvent and fetch its PR and commit by ID from the repository API. Validate both branch names and the head SHA before replay. Construct a local webhook envelope with a synthetic installation ID and use the disposable webhook secret to sign the raw body. Record this as API replay. It does not prove GitHub App delivery, TLS routing or installation credentials. Do not forward private payloads to third-party webhook capture services.
