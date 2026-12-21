# Plane production releases

Open development PRs against `main`. Release by merging a PR from `main` into
`production`. The Plane production workflow runs the release tests and isolated
Feishu API tests on both branches and their PRs. Only a push to `production`
can run the deployment job. Keep that branch protected against direct pushes
and restrict the GitHub environment named `production` to that branch.

## Host setup

The host runs a single AIO Compose service named `plane`. Its private Compose
directory, network, volumes, login mapping and environment stay on the host.
The only setting changed during a switch is `PLANE_IMAGE`. A container
replacement can briefly interrupt the API.

1. Install `github-deploy` and `release.py` from a reviewed commit into
   `/root/plane-deploy`, owned by root with directory and launcher mode 0700.
   Use Linux with Python 3.12, curl, GNU tar, Docker BuildKit and Compose v2.
   Updates to these two files require separate host installation.
2. Add a dedicated Ed25519 public key to authorized_keys with
   `restrict,command="/root/plane-deploy/github-deploy"`. Pin the verified
   host key. Set environment secrets `DEPLOY_KEY`, `DEPLOY_KNOWN_HOSTS`
   and `DEPLOY_TARGET` (user@host). Keep credentials out of the checkout.
3. Store a root-only `base.json` beside the launcher with fields `sha`
   (full reviewed source revision), `image` (fixed local AIO tag), and `id`
   (full Docker image ID including the sha256 prefix). Verify that backend,
   Web and Admin sources correspond to the baseline. Preserve this image.
4. Run `python3 -m unittest discover -s deployments/vultr`. Before enabling a
   new baseline, run Plane.prepare and Plane.check against that source under
   the deployment lock without activating a replacement.

## Release behavior

The forced command checks the active GitHub run and its verification job, then
downloads the exact public source archive. The Actions token is used only
for GitHub API reads. The host holds the Compose deployment lock and checks
the branch tip again after building. Superseded pushes skip activation.

The host compares application files against its pinned baseline. Backend code
and templates replace the corresponding AIO directories. Web and Admin use the
installer stages of their Dockerfiles. Shared package changes rebuild both.
Unchanged application content gets a health check without a restart. The
standalone Live and Spaces apps are outside this AIO deployment.

Database migrations, backend dependency or startup changes, proxy changes and
AIO packaging changes stop the release before activation. Review the changes,
back up the database, deploy the new baseline under the same lock, verify it,
archive the previous baseline and state, then update base.json and regenerate
baseline.json and current.json. Never use image rollback to undo schema changes.

## Verification and recovery

The host checks the running image, restart count, Web, Admin and instance
endpoints, migrator exit, Django migration state, Celery ping and task
registration. A failed switch restores the previous environment, starts the
previous image and repeats health checks. A successful run records the verified
commit and image in current.json. The commit can advance without changing the
image for documentation or workflow updates.

For an interrupted switch, inspect the running image and compare it with
current.json and previous.env under the deployment lock. Keep environment
files private. Restore the saved image setting and corresponding state if
needed, run `docker compose up -d --pull never --no-build --no-deps plane`
from the Compose directory and repeat health checks. Retain the baseline,
active and previous images. To retry a failed run, rerun all jobs for the
current production head so verification and deployment share an attempt.

## Manual exception for the first Web-first release

Use [the locked acceptance procedure](handoff/ACCEPT.md) together with the
[drain runbook](handoff/README.md) for the reviewed db.0131 transition only.
It implements the prepare and check gates for three origins and a standalone
proxy. Classic Plane.prepare/check, Compose replacement, base.json refresh
and the interrupted-switch instructions above apply only to classic installs.
Keep Actions deployment disabled throughout and after this handoff.
