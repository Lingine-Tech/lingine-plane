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
