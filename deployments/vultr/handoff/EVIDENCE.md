# Evidence for a Web-first handoff

This supplement applies to the unchanged application and compatible overlay
specified in [ACCEPT.md](ACCEPT.md). The classic Vultr release procedure
checks Web, Admin HTML, instance health, migration, background and deployment
integrity. The handoff adds identity, replay, cache, client and uninterrupted
routing safeguards. The later manual acceptance guide added repetition of
every journey on live accounts. Preserve the safeguards using the evidence
below. No permission to act as an employee, obtain credentials, change
privileges or perform a live configuration write follows from a release.

## Conditions and evidence matrix

Keep the original tool, plan, lock, gate order, restore report, rehearsal,
route probes, migration receipt, single-owner and drain requirements.
Require independent review of all rows before retirement and again before
accepting either owner. Use unchanged immutable images in a separate lab
with private disposable DB, cache, broker and fixture identities. Disable
egress, notifications and external deliveries. Check the same app revision,
runtime packages, auth and cache code, issuer semantics, key prefix, session
engine, proxy paths and client versions. Compare secret configuration locally
for equality only. Preserve the result as a boolean. Check the login map
contents as well as its path. Never copy live data or keys to the lab.

| Property       | Required live observation                                                                                                                                                                                                                                              | Complementary isolated evidence                                                                                                                                                                                                                                                                  |
| -------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| Web and access | Confirm public route to the intended origin, Web and instance health, existing authorized session continuity, a fresh authorized password login, expected workspace and work item permissions. Retain earlier observations only for the same unchanged route and role. | Verify allowed and denied reads across versions and continued DB session access in both directions.                                                                                                                                                                                              |
| Admin          | Require HTML 200 for /god-mode/ and anonymous 401 or 403 for /api/instances/configurations/. Record only status.                                                                                                                                                       | Use a synthetic instance administrator and ordinary member. Require permitted and forbidden reads even with a warm response cache. This does not certify a particular administrator's login.                                                                                                     |
| OAuth          | Check enabled state, callback URL, issuer, redirect and cookie handling against the reviewed deployment. Keep prior authorized sessions. No QR or callback with a real code.                                                                                           | Start on one version and finish on the other using a synthetic binding and stubbed provider. Check successful callback and replay rejection even with restored pending session state. Exercise both directions. External provider availability remains untested.                                 |
| Signed nonce   | Require unchanged signer configuration, shared cache identity, gate marker visibility and failed atomic re-add. Observe TTL decay of the disposable handoff marker only.                                                                                               | With fresh lab keys, accept a scoped signed read once, reject duplicate and wrong target, and verify replay marker TTL decreases for both 60-second nonce and 310-second state without resetting them.                                                                                           |
| MCP clients    | For each client separately verify deployed version, actual auth mode, target, route and scopes. Use only existing authorized read results on the same path.                                                                                                            | For a missing personal journey require an isolated read and denial using the corresponding client version and mode, plus live route and configuration parity. A different client returning 200 alone is insufficient. A server-only test covers only the server contract.                        |
| Native cache   | Require unchanged instance settings, cache format and DB, working instance reads and shared marker checks. No real configuration PATCH or cache deletion.                                                                                                              | Prime /api/instances/ and /api/instances/configurations/ via the views, verify warm reads, change a synthetic setting through the real configuration PATCH decorators, verify both exact keys disappear and the peer sees the updated value cold and warm. Reverse direction and cover fallback. |

Use anonymous requests without cookies, authorization or redirects. For example,
from an authorized observation point with the verified public host in HOST,
run the following for status only. Treat any unexpected response as failure.

```bash
for path in /god-mode/ /api/instances/configurations/; do
  curl -q -sS --max-time 6 -o /dev/null -w '%{http_code}\n' "https://$HOST$path"
done
```

For the existing pre-retirement disposable marker, use the trusted runtime
environment and Django cache alias already verified by the gate. Read
`cache.ttl(marker)` twice at least two seconds apart and require
`0 < second < first <= 86400`. Obtain marker privately from the protected
state. Record only the comparison outcome. Never enumerate keys, read a
user nonce, refresh expiry, replay a real token, clear caches or send a
notification. Subsequent active and fallback rechecks use fresh probes.
A password login covers the requested login journey only. Enumerate each
unavailable personal login, provider exchange, live nonce or client journey
as **unobserved** even when the corresponding safety property is established.

## Separate evidence for a frozen plan

A reviewed documentation supplement can be used independently. Do not
install a different tool, change tool_sha or plan, rewrite the original
evidence, modify marker or state, manufacture a gate receipt or invalidate
the freeze. Under the same exclusive lock verify the deployed tool files
against the frozen tool SHA and compare the following canonical binding with
both web-first.json and handoff-state.json. Recheck the original reports.

```bash
python3 -I - <<'PY'
import hashlib, json
from pathlib import Path
def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()
plan = json.loads(Path("plan.json").read_bytes())
binding = hashlib.sha256(json.dumps(plan, sort_keys=True).encode()).hexdigest()
for name in ("web-first.json", "handoff-state.json"):
    if json.loads(Path(name).read_bytes())["binding"] != binding:
        raise SystemExit("binding mismatch")
for name in ("backup", "rehearsal"):
    if digest(plan[name]["file"]) != plan[name]["sha256"]:
        raise SystemExit("original evidence changed")
print("binding", binding)
for name in ("plan.json", "web-first.json", "handoff-state.json"):
    print(name, digest(name))
PY
```

In a separate protected audit directory outside the installation (root 0700),
exclusively create a new root 0600 record per review. Include UTC start and
finish, actual stage and proposed next step, frozen tool SHA, supplement
commit, app and image IDs, binding, exact file hashes above, original and
supplementary redacted report SHA-256s, previous record hash, reviewer and
decision. For each row identify live observations, isolated results, limits
and unobserved journeys. Fsync the record and directory and anchor its hash
in the independent controlled audit log. Recompute and compare before use.
Append a new linked record on stage or evidence changes. Only the original
gate may advance its own state. Keep private identifiers off public systems.

Before parking, reject drift, missing evidence, conflicting results, unsafe
drain or an expired decision window. Restore the last verified proxy-to-old
route while the old owner remains healthy and sole owner. Keep development
writes and relay fenced and preserve 0131. After parking follow the
[interruption procedure](README.md) and reconcile ownership before any
start. After retirement route to the compatible overlay and drain the current
owner before transferring roles. Require the applicable original gate,
fresh route, access and ownership evidence and authorized review before
resuming delivery. Never restart the retired legacy image.

## Disposable server contract test

In a clean development checkout of this supplement with the pinned API
environment, local Docker and no API .env, run the following on an isolated
lab host. No production endpoints, tokens or user input are accepted.

```bash
apps/api/.venv/bin/python deployments/vultr/handoff/functional.py
```

The test uses Git archives of the reviewed application and legacy revisions,
reconstructs the four-file compatibility backend and creates a disposable
stack. It exercises legacy to green, green to legacy, green to compatibility
and compatibility to green. It uses generated signing keys, synthetic
members, an in-memory mail backend and stubbed external Feishu responses.
The callback, session store, signed API authentication and replay checks
run in the application. The Admin permission tests inject synthetic principals
at the view boundary. Only disposable instance settings are patched through
the real view. Both cache entries must disappear before the peer reads them.

This is supplemental source-level evidence. Cross-check against the
independently verified immutable image inventories, installed packages and
same-image rehearsal. It does not exercise an external identity provider,
an Admin browser login, actual MCP client software, a live nonce or a public
route. Never run the individual fixture or write operations against an
existing deployment. Preserve only direction, outcome, versions and review
metadata. A failed direction or incompatible image invalidates that evidence.

## Private link-only receiver on an accepted green baseline

Keep the frozen installation, plan, state, Web, worker and beat unchanged.
The original active check still expects green when used on its own. For the
private receiver delta use a separate trusted full checkout of the reviewed
checker commit. Its check_receiver.py reuses the active checks with only the
private upstream expectation changed. It writes no baseline or audit files.
As with active, the cache probe adds a disposable expiring marker.

Under the same lock with relay delivery buffered, derive the private image
from the exact green image and retain its layer prefix. From application
`e6fb0cf67815e56a09dabb5a805cafba76c1e886` copy only the three changed
Python files under apps/api/plane to the corresponding paths under
/app/backend/plane (app/github.py, settings/development_integration.py
and tests/unit/test_development.py). Keep the accepted DB, 0131, signing,
broker and cache settings and the same repository and organization binding.
Set the target project's JSON boolean `link_only` to true beside repos.
Keep delegation disabled. Use only exec Gunicorn as PID 1 with the verified
environment, no code mounts, no external port publication and independent
/app/logs/error/api.err.log containing plane.api.request with query strings.
For an existing loopback proxy, specify port as the identical numeric
host and container TCP port. Only a single 127.0.0.1 binding is accepted.
Omit port for an unpublished receiver. An exec wrapper may redirect
stderr, for example from /app/backend with the log directory prepared.

```sh
umask 077
exec /usr/local/bin/gunicorn -w 1 -k uvicorn.workers.UvicornWorker plane.asgi:application --bind 0.0.0.0:8304 --access-logfile - 2>>/app/logs/error/api.err.log
```

No startup migration, data rewrite or cache flush.

Pin this private root-only file separately, using the project UUID and exact
receiver tag and IDs. Check the cold-start configuration and the effective
private proxy configuration for exactly one upstream, no retries to the
old writer and no public route changes. Keep the same address and TLS.

```json
{
  "project": "<project UUID>",
  "image": "<receiver tag>",
  "port": 8304,
  "id": "sha256:<64 hex>",
  "container": "<64 hex>",
  "tool_sha": "<full checker commit>"
}
```

In the existing locked shell with HANDOFF_LOCK_FD inherited, use the absolute
checkout path in CHECKOUT. Use the original frozen plan path.

```bash
python3 -I "$CHECKOUT/deployments/vultr/check_receiver.py" /root/plane-deploy/plan.json /root/receiver.json
```

In the isolated rehearsal also block only proxy access to the running
receiver and repeat with `--unavailable`. Require 502, 503 or 504 for both
signed and invalid-signature target probes with zero hits anywhere. Restore
connectivity and repeat without the flag. Only the normal run verifies the
new private route (403 and 204, exactly one receiver hit per probe and zero
green or compatibility hits). Other repositories remain denied. Archive
the successful output and hashes of the private spec, proxy and cold-start
configuration and failure rehearsal in the separate evidence record above.
On any discrepancy keep deliveries buffered and the private route closed.
Never send buffered events to an earlier state-writing receiver. Repeat
normal verification on restart with independently reviewed new IDs.

## Organization receiver delta

Keep the same locked shell, frozen plan, archived evidence, separate reviewed
checkout and private receiver constraints above. Leave the installed tools
untouched. Pin the derived receiver's complete Python inventory to application
`6158552961aa4365827c41e6cdf6a28346d5a4b5`. Compare against the accepted
green application, including tests and URLs. This checker does not build,
reload, migrate, edit routes or control the relay.

Keep forwarding paused. Fence the previous private receiver. Independently
export the full effective proxy JSON and the configuration generated from
the persisted cold-start inputs under the actual startup environment. Include
both private and panel routes. Review for a single receiver upstream and no
fallback, retry or cache. Do not copy one export to the other. The gate
compares JSON and records its digest. It cannot attest the exports' provenance.
Retain the original receiver spec fields with the new image, container and
full checker commit. Add the following fields in a separate root-only spec.
All referenced files must also be private, regular root-owned files.

```json
{
  "organization": { "id": 9, "login": "example" },
  "workspace": "example",
  "issue": "<existing active issue UUID in project>",
  "org_secret": "/root/organization.secret",
  "hot": "/root/proxy-effective.json",
  "cold": "/root/proxy-startup.json",
  "cookie": "/root/existing-member.cookie"
}
```

Use the raw Cookie header value from an existing authorized session only
with permission. It goes only to the frozen public HTTPS host. Omitting
`cookie` performs the anonymous rejection check only and reports
`authorized_get: false`. Require a separate verified member read before
acceptance in that case. No session is created by the checker.

```bash
python3 -I "$CHECKOUT/deployments/vultr/check_receiver.py" /root/plane-deploy/plan.json /root/receiver-org.json
```

Require the expected organization, one configured project with the previous
repository binding, explicit link_only false, no delegation, three started
states and matching active issue. Expect anonymous GET 401/403 and member GET
200 on the exact project development route, one receiver log hit per request,
zero green and compatibility hits. An adjacent project and panel POST stay
on green. Public hooks remain denied at the edge. The private endpoint accepts
only the scoped organization POST. Non-writing handoff_probe requests signed
with the old and new keys must produce 403 and 204 respectively.

In isolation only, block proxy access to the running receiver and append
`--unavailable`. Require 502/503/504 with zero upstream hits for both private
probes and the scoped panel read. Verify relay buffering independently.
Restore access, repeat the normal run and retain evidence of both runs.
Repeat with refreshed exports after restart. Any failure keeps delivery
paused. Never redirect an outage to an earlier writer.
