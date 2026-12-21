# Locked Web-first acceptance

Only for application `b4fa29ba382a80bd8592f2b211ab0df88640a873` and legacy
`e54fc192b9b51763b80f9ca7a03848c34fc0e28d`. Pin a **separate**, independently
reviewed full tool SHA. No application, overlay or dependency changes are
needed for this tool. Reuse the two rehearsed overlay images only if their
full IDs, input provenance, command, files and collected assets match.
Prefix matches, a tag alone or hashing the running container as its own
reference do not qualify. Rebuilding changes the inventory and requires
repeating image, migration, route, identity, worker and rollback rehearsals.

## Before the host window

In a clean full tool checkout, using pinned API dependencies and local Docker,
run the following without production env or access to real integrations.

```bash
python3 -m unittest discover -s deployments/vultr
apps/api/.venv/bin/python apps/api/tools/rehearse_handoff.py
apps/api/.venv/bin/python deployments/vultr/handoff/rehearse.py
```

Also exercise all six stages below on isolated infrastructure, including the
real proxy, old Supervisor drain and reverse ownership. Archive redacted results
and a separately tested restore report. Review the contents and compute their
SHA-256 digests independently. The tool pins these reports, it cannot judge
their contents. Require authenticated item and permission parity, Admin,
both MCP clients, pre-existing session, OAuth callback and replay rejection,
nonce TTL decay, cache hit/miss and native invalidation in both directions,
asset union and streaming continuity as in [the handoff](README.md).
Before retirement and before accepting either owner, apply the
[functional evidence matrix](EVIDENCE.md). Keep all executable gates.
A missing safety property blocks advancement. Record unavailable personal
or provider journeys separately from the evidence for server compatibility.

Build per README.md from the pinned application archive. For fallback start
from the reviewed legacy AIO with intact legacy Web and Admin, overlay only
the four backend files listed in Dockerfile plus the common startup and
Supervisor changes. Both images must include collected static. If absent,
append this build step to an isolated copy of the overlay recipe and rebuild
with no network and dummy settings. Never collect against live settings.

```dockerfile
RUN cd /app/backend && SECRET_KEY=build-only DATABASE_URL=postgres://lab:lab@127.0.0.1/lab REDIS_URL=redis://127.0.0.1/0 AWS_EC2_METADATA_DISABLED=true python manage.py collectstatic --noinput
```

From the tool checkout, record the independently reviewed reference assets
and IDs for each image. Compare with build records and the real container
inspection. Check the attached networks, aliases, mounts and proxy service
separately. The plan uses explicit containers, no discovery by name.

```bash
for image in "$GREEN" "$FALLBACK"; do
  docker image inspect -f '{{.Id}}' "$image"
  docker run --rm -i --network none -w /app/backend --entrypoint python "$image" - assets < deployments/vultr/handoff/runtime.py
done
```

## Installation and inventory

Disable the production job and forced key outside the host lock. Exclude
other administrators, orchestrators and restarters. Wait for every old
launcher and Python deployment process to finish, including processes
waiting for input or the lock. Verify with process inventory and job history.
An already loaded launcher can outlive a file replacement. Keep a separate
root-only recovery copy of the entire launcher directory. In one durable
root Bash shell on Linux with Python 3.12, define REPO as the absolute
trusted full Git checkout and TOOL as the approved full tool SHA. Use
an interactive shell, stop on every error and keep FD 9 open across the
entire operation. Do not use a shell that exits on a failed check.

```bash
umask 077
exec 9>>/root/docker/plane/.deploy.lock
flock -n 9 || exit 1
export HANDOFF_LOCK_FD=9
cd /root/plane-deploy
git -C "$REPO" rev-parse --verify "$TOOL^{commit}"
install -d -m 700 handoff
for f in github-deploy release.py accept.py handoff/{runtime,schema,legacy}.py; do
  git -C "$REPO" show "$TOOL:deployments/vultr/$f" > "$f.new" &&
    chmod 700 "$f.new" && mv -f "$f.new" "$f" || break
done
python3 -I accept.py --help
```

Check all files against TOOL before executing them. Prepare the proxy
pointing to old and start the two fenced Web-only overlays per README.md,
each with its own logs and writable env. No private delivery traffic. Use
`docker inspect -f '{{.Id}} {{.Config.Image}} {{.Image}} {{.State.StartedAt}} {{json .NetworkSettings.Ports}}' "$container"`
for each. Confirm the recorded old tag and immutable baseline. Configure
the proxy to overwrite the route response header per actual upstream on
API, Web and Admin, including through the tunnel. Preserve query strings,
disable caching of probes, enforce edge denial before forwarding. Each
random API query must appear exactly once in the expected fresh
`plane.api.request` lines in /app/logs/error/api.err.log. Headers alone fail.

Create /root/plane-deploy/plan.json mode 0600, replacing every placeholder.
Use full 64-hex container and image digests, exact tags as created, actual
queue names and the Mono repository number. Use absolute paths to the
private CA and root-only repository secret file. The certificate needs an
IP SAN. The secret is never part of the plan. Copy each assets object
verbatim from the reference run above.

```json
{
  "repo_path": "/root/reviewed-repo",
  "tool_sha": "<40 hex>",
  "host": "plane.example.org",
  "proxy": 8301,
  "route_header": "X-Plane-Origin",
  "old": { "image": "<old tag>", "id": "sha256:<hex>", "container": "<hex>", "port": 8300, "route": "old" },
  "green": {
    "image": "<green tag>",
    "id": "sha256:<hex>",
    "container": "<hex>",
    "port": 8302,
    "route": "green",
    "assets": { "/app/web": "<digest>", "/app/admin": "<digest>", "plane/static-assets/collected-static": "<digest>" }
  },
  "fallback": {
    "image": "<compat tag>",
    "id": "sha256:<hex>",
    "container": "<hex>",
    "port": 8303,
    "route": "compat",
    "assets": { "/app/web": "<digest>", "/app/admin": "<digest>", "plane/static-assets/collected-static": "<digest>" }
  },
  "rabbit": "<broker container ID>",
  "vhost": "plane",
  "queues": ["celery"],
  "repo": 123,
  "secret": "/root/mono.secret",
  "private_ip": "10.0.0.1",
  "private_port": 18443,
  "ca": "/root/private-ca.pem",
  "backup": { "file": "/root/restore.report", "sha256": "<digest>" },
  "rehearsal": { "file": "/root/rehearsal.report", "sha256": "<digest>" }
}
```

## Run one gate at a time

```bash
gate() { python3 -I /root/plane-deploy/accept.py /root/plane-deploy/plan.json "$1"; }
gate prepare
```

Prepare archives the classic records, installs web-first.json and removes
base.json before verifying. The marker and missing base independently block
classic deployments. Preserve all archives and the immutable plan. Require
the old owner on both old and proxy, both new Webs healthy with no migrator
or background, compatible auth and shared cache, exactly db.0131 pending.
Save the old restart policy. With OLD set to the full verified ID, run
`docker update --restart=no "$OLD"` and then **only** `gate migrate`.

The independent Python process uses green's Supervisor environment in
/app/backend, a PostgreSQL advisory transaction lock, 2s lock and 30s
statement timeouts. It applies only db.0131, checks migration plans, tables,
deferred constraints and transaction ID against the actual recorder row.
A separate Valkey receipt written before commit must match its timestamp and
xmin. Both overlays run Django migrate --check via call_command. The old ORM
continues to serve only while development writes are blocked. No second
migrate command, fake migration or fabricated Supervisor exit is permitted.

1. Move the tunnel seamlessly to proxy-to-old following README.md. Run
   `gate web`. Public and local development paths must return edge 404.
2. Hot-route proxy to green while old owns both roles. Run `gate routed`.
   Verify streams and direct callers drained and flight-test compatibility.
   Restore proxy-to-old on regression before parking. Do not write new links.
3. Follow README.md's exact scheduler, consumer, park and retire sequence.
   Preserve the exited old container and its logs. Validate clean shutdown
   and zero owners before starting green worker then beat. Enable only the
   trusted private probe route to green with relay paused. Run `gate active`.
   Require private wrong-repo denial, bad signature 403 and signed unknown
   event 204, along with public denial. Allow real relay only after success.
4. To roll back after retirement, pause and fence relay, route to compatibility,
   drain green, stop beat then drained worker, prove zero ownership and start
   fallback worker then beat per README.md. Keep both Webs up. Run
   `gate fallback`. Keep private delivery disabled. To return, reverse that
   drain and routing sequence and run `gate active` again. Never restart old.

Each successful final gate atomically replaces handoff-state.json containing
current, baseline, history and migration_evidence under one fsynced rename.
Read it with `python3 -m json.tool handoff-state.json` in the protected shell.
Classic current.json and baseline.json are frozen historical inputs only.
After reconciling logs, task ledger and actual ownership, close the lock with
`unset HANDOFF_LOCK_FD; exec 9>&-`. Never re-enable classic deployment or
Compose recreation. Future releases need a separately reviewed adapter and
baseline for the actual proxy, schema and explicit owner lifecycle.

## Failure and reentry

Keep the lock and last healthy route. Reacquire the same lock after shell
loss, verify all fences, inventory and real ownership before repeating a gate.
A failed gate never certifies the attempted route. Before migration, retain
old and correct the underlying problem. If abandoning before intent, prove
0131 absent, no migrator running, old fully healthy and sole owner, restore
original routing and policies and the verified pre-window directory under
lock. Never restore that directory after migration intent without independent
proof of rollback. Never delete the fence to fix a failing check.

On an intent timeout, docker exec can still be running. Wait for its exit
and inspect PostgreSQL locks. Repeat `gate migrate` with the same plan.
It retries only with an empty pre-schema and no recorded success, or verifies
the matching committed transaction without applying again. Any partial,
foreign or missing proof blocks. Finish the first acceptance within the
24-hour marker lifetime. A lost marker before acceptance, unexpected restart,
changed plan, corrupt archive or missing container requires independent
incident reconciliation and a newly reviewed recovery plan. After acceptance
the durable receipt is checked against the database with a fresh shared-cache
probe. Never reverse 0131, clear the cache, overwrite newer writes, force a
drain or start a second owner to recover.

## Private AppleDouble inventory for a reviewed legacy pair

For clean copies omit `apple_double`. All roles then require the original
complete source hashes without metadata. Green always requires that clean
inventory. Never edit a frozen plan or remove a fence to change tool revisions.
Use a fresh isolated rehearsal for a new plan before any host window.

Only if both legacy and compatibility images were independently verified,
prepare the following private JSON outside the checkout. Use the trusted
build records and a separate offline inspection of both immutable images
with no mounts or network. Export and review layers, prove inheritance of the
legacy layers, identify the source layer and exclude subsequent replacements,
whiteouts and links. Compare each regular file with the independently approved
bytes and record both full image IDs and all eight full lowercase file SHA-256s.
Keep the review and origin records private. Never generate approval from the
containers being accepted. An AppleDouble record does not identify the packager
or authenticate source authorship.

```json
{
  "images": { "old": "sha256:<64 hex>", "fallback": "sha256:<64 hex>" },
  "files": {
    "._api": "<64 hex>",
    "._authentication": "<64 hex>",
    "._settings": "<64 hex>",
    "api/._middleware": "<64 hex>",
    "api/middleware/._api_authentication.py": "<64 hex>",
    "authentication/._feishu.py": "<64 hex>",
    "authentication/._urls.py": "<64 hex>",
    "settings/._common.py": "<64 hex>"
  }
}
```

Paths are relative to /app/backend/plane. Both images must have the same
complete group, with identical approved content at every path. The supported
163-byte AppleDouble v2 record has empty FinderInfo, one 11-byte
`com.apple.provenance` extended attribute and an empty resource fork.
The full digest covers opaque attribute bytes too. Missing, extra, mixed,
malformed or linked entries fail. Inspect all entries recursively, including
hidden names without a Python suffix. The first four are regular companion
files for real directories api, authentication, settings and api/middleware.
No path component under plane may be a symlink. The remaining four must
correspond to real single-link Python source files.

Every gate checks each live role using the same scanner. The protected
source record retains all eight individual hashes in apple_double, plus
inventory by role for the union of Python files and the eight companions.
The original per-role Python digest includes only paths ending in .py,
including the four Python companions. Both digests must match. Legacy
collectstatic may run on startup. Only green and fallback require the
prebuilt collected-static asset inventory.

A four-entry approval cannot be reused. In a fresh isolated launcher
directory, repeat offline whole-layer review for all eight entries and
their targets, regenerate the independently pinned private manifest and
plan, then repeat prepare under FD 9. Check migrate, web, routed, active
and fallback in order with their respective ownership and routing gates.
Keep any earlier failed rehearsal and frozen state separate.

Install that independently reviewed file inside a root-only directory as
a root-owned regular file mode 0600. Compare `sha256sum /root/approved.json`
with the independently pinned digest of the complete JSON bytes. Add this
top-level field to the private plan before prepare, using that digest.

```json
{ "apple_double": { "file": "/root/approved.json", "sha256": "<64 hex>" } }
```

Install the new tool files together and set `tool_sha` to the reviewed tool
commit. The application revision and all six gate commands remain unchanged.
Repeat the isolated acceptance and rollback with the reviewed inventory.
