# First AIO handoff with a legacy Supervisor

Operator procedure for the reviewed e54fc192 application and additive db.0131 only.
Rehearse against disposable, network-isolated replicas first. Keep all delivery,
mail, external notification and real worker destinations disconnected in the lab.
A maintenance outage is not assumed. If a gate fails, keep the healthy Web serving.
Do not run the usual single-container replacement or bypass its baseline checks.

## Build two Web-first images

From the reviewed repository root, pin the existing AIO image by local immutable
tag and inspect its ID and source, including the startup environment logic. Verify
the old models package initializer matches e54fc192. Build the forward AIO from
that base with candidate backend, templates, manage.py and rebuilt Web and Admin
assets. Include collected static files at build time with isolated settings.
Keep production secrets out of layers. The following overlay **does not build
the application**. Apply it separately to each input.

```sh
dir=deployments/vultr/handoff
docker build --network=none --pull=false -f "$dir/Dockerfile" --build-arg BASE="$OLD_AIO" -t "$FALLBACK" .
docker build --network=none --pull=false -f "$dir/Dockerfile" --build-arg BASE="$NEW_AIO" -t "$GREEN" .
```

Fallback retains the old API, auth, Celery, frontend, proxy and dependencies.
The Dockerfile adds only the 0131 models and imports, migration and lockfile,
plus the exec startup and private Supervisor configuration shared by both images.
Preserve the exact environment, including the noninteractive TERM setting needed
by the legacy startup banner. Verify effective image IDs, CMD, mounts, secret
sources and that no bind hides the overlay. Use isolated logs, scratch and
writable env files per container. Never share local database files or log volumes.

Run `cd apps/api && .venv/bin/python tools/rehearse_handoff.py` from a clean
checkout with pinned dependencies, Docker and no .env. This restores the old
source via git archive, migrates a disposable PostgreSQL database, seeds both
new relations and checks soft deletion and ORM hard deletion inside rolled-back
transactions. The unmodified legacy ORM fails at deferred constraint checks.
Fallback and candidate must agree. Soft-deleting the issue or project retains
both new records. Hard-deleting the issue, requester or project cascades to the
associated AgentRun. Only hard-deleting its project removes DevelopmentLink.
Even if delegation is off and there are no runs, the link alone requires the
compatible ORM on every process performing deletes. Keep the same Web-first
entrypoint on rollback. Never drop constraints, reverse 0131, manually
delete relations or restore a snapshot over newer writes.

## Rehearsal gates and ownership

1. Hold the same exclusive host release lock as the existing launcher across
   migration, routing, worker ownership and rollback. Fence other hosts, CI,
   automatic healing, Compose recreation and unattended restarts. Record owner,
   phase, immutable container IDs, image IDs, previous policy, route config and
   scheduler watermarks in a durable operator journal. Reconcile actual state
   after interruption. A local lock alone cannot fence another host.
2. Follow [locked acceptance](ACCEPT.md) for the executable order. Back up
   and independently verify restoration. Start the Web-only pair in step 3
   before the independent migration process. The tool runs one Python exec
   in green at /app/backend with its verified runtime environment. Require
   only db.0131 pending, short PostgreSQL lock and statement timeouts and
   migrate --check on both overlays afterwards. No startup side effects,
   registration, instance reconfiguration, bucket creation or cache flush.
3. Run both overlay containers with unique names, private loopback ports and
   restart disabled. Check PID 1 is supervisord, only api and proxy are RUNNING,
   beat and worker STOPPED and migrator absent. Run the following in a locked
   operator shell. Use immutable IDs captured by inspection.

```sh
ctl() { docker exec "$1" supervisorctl -c /etc/supervisor/conf.d/supervisor.conf "${@:2}"; }
legacy() { docker exec -i "$OLD" python - "$@" < "$dir/legacy.py"; }
legacy check
ctl "$GREEN_ID" status
ctl "$FALLBACK_ID" status
```

Supervisor status may return nonzero for intentionally stopped programs.
Verify every row. Confirm Linux pidfd support and permissions, the legacy
Supervisor has no RPC, its only direct children are Gunicorn, Caddy and two
Bash wrappers each waiting for one Celery main in its process group. Require
completed migrator, default TERM and no group stop. Any mismatch blocks this
procedure. Test the exact stop on a replica including signal and exit logs.

4. Apply the [evidence matrix](EVIDENCE.md) across isolated and live routes.
   Preserve DB sessions, signing keys, URL, issuer, Redis database and key
   prefix. Validate a pre-existing authenticated session, OAuth state callback
   and rejection of used state and signed nonce across both directions. Check
   remaining TTL decreases and atomic add still fails using disposable markers.
   No expiry wait, global key prefix rotation, FLUSH or clear_cache. This change
   has no response-cache format change. If instance settings actually change,
   stop and review a separate authorized change after drain. No live cache
   deletion or configuration write is part of this acceptance. Verify cold
   and warm reads and native write invalidation on both versions in the lab.
5. Keep the relay paused with durable buffering and restrict ingress to the
   trusted relay. No development writes or delegation until legacy ORM exits.
   Verify active app, API instance, authenticated item, permissions, Admin,
   OAuth and both MCP clients. Compare workers, queues and scheduled entries
   with the old version. No new task formats may be published during overlap.

## First route and drain

Introduce a separate persistent front proxy on a spare loopback port with an
independent private network alias. Initially send it to the unchanged old origin.
Keep the old loopback mapping live. Bind proxy administration locally only.
Preserve public Host, trusted forwarding headers, cookie and TLS semantics.
Serve both immutable asset sets from a verified union, rejecting same-path
different-content collisions. Route HTML and non-versioned requests to the
selected origin. Keep old assets while old clients can request lazy chunks.

Validate config, then test the exact candidate route on a shadow listener,
including expected content, Host, API, upgrade and streaming. A syntactically
valid wrong site can pass validation. First change only the tunnel origin to
the proxy using a proven seamless provider operation. Require an open request
and WebSocket across the change, continuous probes and independent recovery
without disconnecting existing streams. If unproven, leave the original route
and background intact. Inventory public DNS callers and direct Docker aliases.
Move direct callers separately and observe old-origin connections and logs.
Do not disconnect the old network or steal its alias.

After confirming proxy-to-old parity, hot reload the proxy to green. Preserve
existing streams (e.g. Caddy stream_close_delay beyond the verified drain
window, with no forced close of longer-lived clients). Validate both client
paths continuously. Restore the saved working route on any regression.
Wait for zero old requests, keep-alive reuse, uploads, WebSockets, SSE and
direct callers. Never force expiry. If streams cannot drain, defer retirement.
Flight-test rollback to the prewarmed compatibility origin before proceeding.

## Legacy drain under the same lock

Recheck the exact old ID, disable automatic restart with
`docker update --restart=no "$OLD"`, verify the effective policy and exclude
external restarters. The old Supervisor still auto-restarts its own children.
A legacy API restart could flush cache. Watch PIDs continuously and minimize
overlap. Do not use docker stop, restart, pause, kill-all, group signals or HUP.

1. Snapshot enabled DatabaseScheduler rows, last_run_at, run counts, task IDs
   and next deadlines. Choose a gap with sufficient margin. Prove no publish
   in progress and no due entry will be skipped. Run `legacy beat --drained`.
   Verify clean exit, scheduler persistence and absence of a live publisher.
2. Cancel consumption for each work queue on the exact old worker using
   targeted Celery control. Require replies. Verify no task consumers, no
   unacknowledged deliveries and empty active, reserved and scheduled lists
   repeatedly. Missing replies mean unknown. Keep ready messages durable and
   reconcile IDs. No purge, revoke or replay. Run `legacy worker --drained`.
   Check `legacy check`, all pool descendants gone and both parked children
   clean. Never infer idle from broker counts alone.
3. Run `legacy retire --drained` from a durable shell. The helper stops only
   the waiting Bash wrapper, sends TERM to the actual Celery main and checks
   its unreaped exit status. Parking prevents Supervisor autorestart. It waits
   two seconds for park and up to 600 seconds for warm shutdown. Retirement
   sends TERM to supervisord and polls each wrapper for pending TERM every
   10 ms for up to 30 seconds. Only then does it send CONT to that wrapper.
   Legacy Supervisor itself can escalate after ten seconds per program.
   Require drained HTTP and a rehearsed stop well below this bound. Verify
   `docker wait "$OLD"` returns zero, no OOM, KILL, respawn, live descendants
   or lingering consumers. Inspect child logs even on container exit zero.
4. Only after proof of zero ownership, run `ctl "$GREEN_ID" start worker`.
   Verify unique node, targeted ping and exactly one expected consumer per
   work queue. Then `ctl "$GREEN_ID" start beat`. Confirm one scheduler,
   matching persisted schedule and expected next runs. Monitor task IDs,
   duplicates, lag, failures and notifications. Run the active acceptance
   gate before enabling real deliveries. Verify duplicate delivery produces
   one link and no dispatch before unlocking. Retain fallback.

## Interrupted handoff and rollback

- Before parking, a failed preflight leaves the old owner intact. Restore the
  last verified route. If consumption alone was cancelled, restore only the
  cancelled queues on the verified existing owner. After parking, never start
  another owner on uncertainty. Inspect parent, child, process group and broker.
  A stopped wrapper with a live child before TERM can be continued only when
  that child is confirmed healthy and TERM was never sent. After TERM keep
  it parked, let active work finish and check clean exit. Resume at the first
  incomplete phase. A nonzero exit requires ledger reconciliation.
- If the retirement client dies, an independent operator observing Supervisor
  shutdown must release each stopped wrapper only when its own pending TERM
  bit is set in /proc/PID/status (SigPnd or ShdPnd mask 0x4000), verifying
  process identity first. Never resume a parked wrapper with a dead child
  while Supervisor is still RUNNING. It would restart the program. Never
  restart the original container. Keep the healthy Web and queued tasks.
- If a new role fails, prove the failed owner is gone before starting the
  corresponding fallback role. For full rollback pause the relay, keep its
  ledger, hot-route to the compatibility Web, drain green connections, stop
  green beat via ctl, cancel and drain worker queues as above, then stop worker
  via ctl. Verify zero owners before starting fallback worker and then beat.
  The control socket is root-only. No role auto-starts after a container reboot.
  Alert on missing roles and require locked owner recovery. Keep the same
  database, session state, nonce keys and queues. Check scheduled occurrences
  and business side effects individually after any uncertain publish or ack.
  No generic exactly-once or uninterrupted scheduler guarantee is implied.
