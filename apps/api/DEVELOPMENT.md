# GitHub development panel and employee-initiated work

The GitHub receiver and optional web delegation are off by default. The existing Plane session and origin checks apply to the panel, including Feishu sessions. Work item assignment is independent of delegation. This implementation draws on [Linear GitHub](https://linear.app/docs/github), [Agents in Linear](https://linear.app/docs/agents-in-linear) and [Agent sessions](https://linear.app/developers/agent-interaction). It uses Plane endpoints, without a Linear account.

## 按项目获取本人负责的工单

个人 API Token 和公用 MCP 的签名请求均按当前员工身份查询。部署 Plane 后，在公用 Lingine MCP 读取 `skill://lingine-plane/SKILL.md`，调用 `query_work_items` 并传 `{"workspace":"demo","project":"QA","scope":"mine","status":"open"}`。MCP 的 scope=mine 统一走下方接口。省略 status 对应 status=all 和 order_by=sequence_id，兼容含历史工单的查询。

普通 HTTP 客户端可用个人设置中的 API Token 调用同一查询。将站点根地址、工作区 slug、项目代号或 UUID 和令牌分别配置为以下环境变量。

```bash
curl --fail-with-body -sS -G "$PLANE_URL/api/v1/workspaces/$PLANE_WORKSPACE/work-items/mine/" \
  -H "X-Api-Key: $PLANE_API_KEY" \
  --data-urlencode "project=$PLANE_PROJECT" --data-urlencode "status=open"
```

- 省略 project 时汇总工作区内本人可见且分配给本人的工单。项目代号忽略大小写，空值或重复传入 project 返回 400。已归档、草稿、Intake 待分诊项和已删除数据均排除。
- status 默认 open，另支持 all、backlog、unstarted、started、completed、cancelled。priority 支持 urgent、high、medium、low、none。updated_after 只查询更新时间晚于给定 ISO 8601 时间的工单。
- order_by 默认 priority，另支持 target_date、sequence_id、updated_at、-updated_at。per_page 默认 20，最大 100。可直接传 page（从 1 开始）读取目标页，或在 next_page_results 为真时把 next_cursor 作为 cursor 续查。page 和 cursor 二选一，保持筛选和排序一致。
- 使用 results 中的 project.id 和 id 拼出 `/api/v1/workspaces/{slug}/projects/{project_id}/work-items/{id}/`，读取详情、按项目状态 UUID 更新 state、通过 comments/ 和 links/ 写回结果。每行 lease 给出占用和进度，优先选择 active=false 的工单。查询只读，多个客户端可见同一任务。需要互斥执行时使用下方租约。

## REST 和 MCP 共用的工单租约

先在 apps/api 执行 `uv run python manage.py migrate`，部署 Plane 后再升级 MCP。工作区和项目的有效成员按工单可见范围查询。写操作要求项目成员或管理员。持有租约的员工身份来自认证，工单负责人保持原值。

在工单详情路径后追加 `lease/`。GET 返回 active、owner（员工 UUID 或 null）、expires（Unix 秒，失效为 0）和 progress。POST 在同一工单上串行处理，认领时直接以 POST 结果为准。请求示例中的两个 UUID 均由客户端随机生成。

```json
{"action":"claim","lease":"<会话私有 UUID>","operation_id":"<操作 UUID>"}
```

- claim 占用 15 分钟，renew 从当前时间续租 15 分钟。progress 额外传整数 progress（0–99），保留原到期时间。release 释放并保留进度。finish 要求工单已进入 completed 组，将进度置为 100 并释放。已完成和已取消的工单拒绝新认领。
- 同一会话沿用 lease。每次变更新建 operation_id，网络中断时用原参数原号重试。check 仅校验当前员工与私有 lease，可省略 operation_id。变更前可用 check 核实占用。状态、评论和链接接口独立校验权限，租约用于参与该协议的客户端之间协调。
- HTTP 409 的 error 为 reserved 时换一张工单或等交接，stale_lease 时停止写入并重新核对。operation_id_reused 表示同一员工在此工单复用了不同参数，completion_state_required 表示尚未完成，closed_work_item 表示已关闭。
- 详情加 `?expand=modules` 可读有效模块 UUID。读取项目的 estimate 后，GET 项目路径下的 `estimates/{estimate_id}/estimate-points/` 获取全部配置档位。

## 员工使用示例

在已打开、已授权的 Agent 中分两次说明需求。

1. 「用 Lingine MCP 查询我在 example 工作区 EX 项目中负责的未完成工单。列出编号、标题和状态，先不要认领。」Agent 用 `query_work_items` 的 `scope=mine` 和 `status=open` 分页，按需回读详情。
2. 「请检查 EX-42 的范围和占用，仅认领这张已有工单。不要新建、改派、推送或创建 PR。」Agent 先读详情与 `prepare_development` 结果，再用现有工单 UUID 调用 `claim_work`。若其他会话已持有有效租约，停止并协调。后续需要关联已有 PR 时，明确给出该 PR 的完整链接。

领取不会打开新会话或启动本地执行器。私有 lease 只在原会话中保存，不要粘贴到评论或 PR。交接时用 `release` 释放。若只看到查询和建单等 Plane 工具，请连接具备工程权限的完整 Lingine MCP 并刷新工具目录。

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
    "merged": { "dev": "待测试" }
  }
}
```

Each repository may map to one project. Choose projects whose active members may see repository metadata. No separate GitHub membership check is performed. Restrict access to the database and backups. The API stores delivery hashes, artifact metadata, delegation snapshots and run events. Plan retention and deletion before enabling the feature. Removing a binding stops new intake and hides its artifacts but does not erase historical run messages.

## Organization-wide PR forwarding

Enable only the intended Plane project UUIDs in `DEVELOPMENT_PROJECTS`. Keep existing `repos` for historical links, or use an empty object. Add this project-level configuration on the receiver and the API serving the development panel.

```json
{
  "00000000-0000-4000-8000-000000000001": {
    "organization": { "id": 9, "login": "example" },
    "repos": {},
    "link_only": true
  }
}
```

1. Use the existing private HTTPS receiver. Set `DEVELOPMENT_ORG_SECRET_9` on the relay and receiver to an independent random 32-byte value encoded as hex. Keep GitHub, App and repository keys separate. No new migrations or runner credentials are needed.
2. After GitHub verification, forward only new `pull_request` deliveries to `POST /api/development/github/organizations/9/` using the raw bytes, original event and delivery headers, and a fresh HMAC as described below. Switch off parallel repository forwarding for these PRs. Do not replay history. The signed organization and base repository must agree with the destination. Same-repository PRs qualify even in organization-owned forks. External heads in private repositories are link-only. Public repositories require a same-repository head and OWNER, MEMBER or COLLABORATOR author association.
3. Verify the authenticated `GET /api/workspaces/<slug>/projects/<project_id>/issues/<issue_id>/development/` on a matching issue. Existing project and workspace checks still apply. Keys come from the head branch, title or body. Matching uses the project identifier and actual issue sequence. The receiver skips identifiers shared by multiple active projects in the organization. Unmatched PRs retain one version marker per project, repository and PR, without title or body. Repository transfers retain version ordering across organizations. Only the current organization’s cards and explicitly configured legacy repositories are visible. Signed body digests suppress retries for linked changes. PR update time orders changes, with merged, closed, open and draft in descending priority for ties. Same-second edits at equal priority retain only their common issue references. Conflicting references suspend automation for that PR until a newer version arrives. The receiver cannot undo a state transition already applied by the first delivery.
4. Pre-create In Progress, Review and 待测试 in the started group. Set `link_only` to false for state changes. Organization mode disables delegation and replaces legacy state rules. Open PRs take priority over drafts across repositories. Only merges to dev, main or each repository's default branch qualify for 待测试. Closing without merging leaves state alone. An edit removes stale references and recalculates remaining active links. Missing target states leave links intact. Manual moves away from the last recorded automation state suspend changes until the state matches again. Terminal, triage, archived and draft issues are protected.
5. Set `link_only` back to true to stop state changes while retaining cards. To roll back fully, stop forwarding, remove the organization option and secret, and reload the previous configuration. Dynamic repositories disappear from the panel. Existing database writes remain.

## Reuse an existing organization webhook for selected repositories

Use the existing trusted receiver as a relay. Skip the direct webhook setup below. Apply migrations and configure the API with one project per repository in `DEVELOPMENT_PROJECTS`. Leave delegation disabled.

```json
{
  "00000000-0000-4000-8000-000000000001": {
    "repos": { "101": { "name": "example/client", "webhook": "repository", "organization_id": 9 } },
    "open": "Review",
    "merged": { "dev": "待测试" }
  }
}
```

Pin the numeric organization ID for organization traffic. Plane checks it against the signed `organization.id` when configured. Repository mode requires the exact numeric repository ID, matching owner/name (case-insensitive) and absence of the `installation` field. Keep App deliveries on the App endpoint with their installation binding.

1. Verify GitHub's original signature over the raw bytes at the relay. Allowlist the organization, repository ID and full name. Queue the event independently before notification filtering. Keep destinations fixed in trusted configuration.
2. Generate a separate random 32-byte secret encoded as hex for each repository. Inject the same hex string into the relay and API (`DEVELOPMENT_REPO_SECRET_101` for repository 101). Keep the organization and App secrets separate. Reload API instances before enabling forwarding. Reusing another configured repository key disables both repository routes.
3. Permit only HTTPS `POST /api/development/github/repositories/101/` from the relay. Send the unchanged JSON bytes with `Content-Type: application/json`, original `X-GitHub-Event` and `X-GitHub-Delivery`, and a fresh `X-Hub-Signature-256` equal to `sha256=` plus the lowercase hex HMAC-SHA256 of the bytes using the secret string as UTF-8. Forward only needed events from `push`, `pull_request`, `pull_request_review`, `check_run`, `workflow_run` and `status`. Avoid logging payloads, keys or signatures.
4. Treat 204 as final, including duplicate bodies, ignored events and unmatched issue keys. Delivery IDs are for tracing. The signed body digest controls retries. Investigate 400 (malformed), 403 (signature or binding), 404 (disabled or wrong route) and other permanent 4xx errors. Retry timeouts, 429 and 5xx with bounded exponential backoff and jitter, respecting Retry-After. Preserve the bytes and delivery ID. To stop forwarding, disable the relay destination before withdrawing its key and mapping.

### Isolated relay test

From a clean `apps/api` without a local `.env`, run `uv sync` with the pinned uv version and start Docker. Run the following in a private shell. Give the local relay the same temporary secret via its environment.

```sh
lab=$(mktemp -d)
export DEVELOPMENT_REPO_SECRET_101=$(openssl rand -hex 32)
.venv/bin/python tools/development_lab.py --repo 101=example/client --organization-id 9 --ready "$lab/ready.json"
```

Each run uses separate containers, loopback ports and a new project. Repeat `--repo` with distinct keys to exercise multiple repositories. Wait for the ready file, then use its `origin` plus the repository path. Send a synthetic same-repository PR with `LAB-1` in its title. Check the seeded issue and delivery records via the reported `db_container`. Send SIGTERM to the script or press Ctrl-C to remove the ready file and stack. Unset temporary secrets and remove the empty directory.

## Repository webhook without an App installation

Use a dedicated repository webhook only when the repository has no App installation for this integration. Configure exactly one project per numeric repository ID. Replace its App binding in `DEVELOPMENT_PROJECTS` with the following shape.

```json
{
  "00000000-0000-4000-8000-000000000001": {
    "repos": { "101": { "name": "example/client", "webhook": "repository" } },
    "open": "In Progress",
    "merged": { "dev": "待测试" }
  }
}
```

Generate a fresh random secret of at least 32 bytes and inject it as `DEVELOPMENT_REPO_SECRET_101` using the repository ID suffix. Never reuse an App or another repository's secret. Reload the API. On a company-controlled HTTPS hostname allow only POST to the exact path `/api/development/github/repositories/101/` and deny other requests at the edge. The origin should listen only on loopback or a private network. Limit body size and request duration. Disable request body logging. Check that the wrong path and method return 404 at the edge and that a POST with a bad signature returns 403.

Configure a new repository webhook with this URL, TLS verification, JSON content type and the corresponding secret. Subscribe only to pull requests for PR tracking. For a temporary test, additionally restrict the receiver to the disposable base and head refs. GitHub sends repository-wide events even if the receiver ignores unrelated branches. The receiver requires a matching signed repository ID and full name and rejects installation payloads. The App endpoint still requires the App secret and installation ID. A ping validates delivery but creates no artifact.

For direct testing, open the authenticated work item before creating a draft PR. Keep the tab visible. Compare GitHub's delivery IDs, responses and timestamps to the receiver log and the transitions on the same page, then verify the stored PR state. A non-merged close updates the card without completing the work item. Delete the temporary hook first, verify the original hook list, then remove the test ingress and credentials. Close the disposable PR and delete its branches without merging. Do not use private payloads with external request capture services.

## Use the work item panel

Copy a branch such as `feature/EX-42`. A branch or commit message associates a push. A head branch, title or body associates a PR. Use standalone keys, up to 50 per record. Reviews join by repository and PR number, checks by repository and commit SHA. The visible panel schedules another read three seconds after each response. It shows up to 200 direct records and 200 related records plus mapped PR links and, when explicitly enabled, ten runs. Tabs pause while hidden or offline and request an immediate update on focus, visibility or reconnection. Readers of the same work item share a request in the same tab. The last reader leaving aborts any pending read. Temporary failures retain the last good result and back off exponentially from six to sixty seconds, respecting longer Retry-After headers. Access failures clear the panel. The workflow state and completion time are updated only from a newer server snapshot. The editor and its draft remain untouched.

The receiver verifies HMAC-SHA256 and the installation, repository ID and name. A hash of the signed body deduplicates retries even if delivery headers change. A project lock serializes updates. Per-record revisions reject older snapshots. Merged PRs stay merged. At equal PR timestamps merged wins over closed, open and draft in that order. This is webhook-only ingestion. There is no historical backfill, GitHub API reconciliation or guarantee about events not yet delivered. Monitor failed deliveries and redeliver from GitHub.

For one-way linking, set `"link_only": true` alongside `"repos"` in the target project object in `DEVELOPMENT_PROJECTS` and reload all API instances running this version. This JSON boolean covers all repositories in that project. The receiver still updates links and PR cards but skips work item changes and state creation, including any `open` or `merged` rules. It does not undo previous changes or control independent MCP actions. Older receivers ignore this option. Keep deliveries buffered until all receivers are verified.

With `link_only` absent or false, closed unmerged PRs do not count. Fork PRs block automatic changes. Any open or draft PR prevents a merge transition. Optional `open` maps to an existing nonterminal state. Otherwise every linked merged PR across configured repositories must resolve to the same target state. Unmapped branches and conflicting rules leave state unchanged. The default dev target is 待测试, created in the started group if absent. A dev merge cannot set a completed state. Other target states must exist. Completed, cancelled, archived, draft and triage work items are left alone. Checks and reviews provide context. Use GitHub branch protection to enforce them. Agent completion never completes the work item.

## Claim existing work from an open Agent

Use the existing Lingine MCP connection authenticated as the employee. If the client lists only the four Plane tools, reconnect to the full MCP endpoint and refresh the tool catalog. Check that the engineering tools are visible. Bind the same employee identity in Plane and check workspace and project membership. No Plane runner token is needed. Plane stores work item leases, progress and links. MCP keeps its engineering operation journal.

1. Call `query_work_items` with `{"workspace":"example","project":"EX","scope":"mine"}`. Follow `next_page` and check `incomplete`. For details make a separate call with `workspace`, `project` and `item` only. Read the returned UUID, parent, assignees and acceptance criteria. Never infer a new assignment from a comment or webhook.
2. Call `prepare_development` with the original `requirement`, project, normalized `goal`, and relevant branch, paths and contracts. Review active leases, overlapping work and missing evidence. Preparation is read-only. An incomplete search does not establish that no one else is working on the goal.
3. After the employee selects an existing item, call `claim_work` with `action=claim`, `project`, the existing `item` UUID, stable `goal`, `parent` UUID for a child, required repository names, dependencies and scope. **Always include the existing UUID for this workflow.** Omitting it can create a work item. Generate an independent private UUID v4 lease in this session and a fresh UUID v4 operation_id. Use `execute=false` for preview. Actual calls execute by default. Respect `confirmation_required` for shared ownership or actions involving others. A successful claim preserves the human assignees.
4. Keep the same lease, project, goal and parent. Use a fresh operation_id for each new action. Repeat an uncertain request with the original operation_id and arguments. On `reserved` stop and coordinate. Do not change goal to bypass a reservation. Renew before 900 seconds with `renew`, report 0–99 via `progress`, and `release` when handing off. Keep the journal and its locks together on a single MCP host. Independent journals share item leases through Plane. Branch, path, contract and goal coordination requires a shared MCP journal.
5. With separate permission to publish, put the exact Plane URL returned by the claim on its own line in the PR body. Call `claim_work` with `action=link` and `pr` set to the full pull request URL. The panel shows mapped GitHub links as `linked` until a verified event supplies the PR state. A link alone cannot update status. A standard Plane link and a matching webhook card appear once.
6. A trusted relay can submit `action=event` to MCP with the original UTF-8 webhook payload and GitHub signature while the lease is active. Configure its matching secret separately. Never send secrets, signatures or raw private payloads to an untrusted model. The Plane webhook does not forward to MCP. MCP checks the backlink and synchronizes the state group, preserving the current state when already in that group. When several started states exist, configure Plane's `open` rule and deliver to Plane first so MCP can resolve the intended state. Check the returned `plane_state`. If rate limited, respect Retry-After and retry the same operation with a fresh transport signature.
7. Keep merge targets nonterminal for MCP projects. Use `待测试` for dev. Do not map main to Done when acceptance must remain explicit. After testing and resolving dependencies, use the MCP `accept` action with verification, a registered PR and expected and target state UUIDs only after the required human confirmation. A lease does not authorize pushes, merges or deployment.

### Optional legacy delegation

Leave `enable_delegation` absent or false. In that mode the panel hides run data and controls, both delegation writes and runner requests return 404 even if an old digest is present, and no process is launched. Explicitly setting the per-project JSON boolean `enable_delegation` to true **and** providing `runner_sha256` enables the independent legacy queue. Avoid enabling it for MCP projects because the two systems do not share leases. Stop existing workers and resolve outstanding jobs before changing modes.

## Verification and rollback

Run `uv run pytest plane/tests/unit/test_development.py` against an isolated test database. The live server test uses a real HTTP runner and a scripted executor. The Codex protocol test mocks CLI output. No test contacts GitHub, Orca or a model. Run `pnpm --filter web test` and `pnpm --filter web check:types` after building workspace dependencies.

Before rollout, test signed deliveries, repository access, lease conflict and credential revocation in a staging project. To switch off, release MCP leases, remove the project mappings and disable webhook delivery. Keep the migration in place to preserve history.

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

The rehearsal deliberately makes no GitHub writes. For an authorized private test repository, first inspect branch automation and release triggers. Use a unique disposable base branch and a separate feature branch containing the synthetic issue key. Open a draft against the disposable base only. Check the installation-scoped delivery, artifact URLs, review state, retained human owner and absence of queued runs. Claim the existing item from the open Agent, link the PR and check that a merged event alone cannot complete the work item. Close without merging and verify the default branch SHA, workflow runs and deletion of only the two test refs.

A local fallback can read a real PullRequestEvent and fetch its PR and commit by ID from the repository API. Validate both branch names and the head SHA before replay. Construct a local webhook envelope with a synthetic installation ID and use the disposable webhook secret to sign the raw body. Record this as API replay. It does not prove GitHub App delivery, TLS routing or installation credentials. Do not forward private payloads to third-party webhook capture services.
