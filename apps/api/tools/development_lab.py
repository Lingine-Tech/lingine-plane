# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Run a private, disposable receiver for local integration tests."""

import argparse
import json
import os
from pathlib import Path
import re
import signal
import subprocess
import sys
from contextlib import ExitStack
from tempfile import NamedTemporaryFile

from rehearse_upgrade import API, SEED, infrastructure, server


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", action="append", required=True, metavar="ID=OWNER/NAME")
    parser.add_argument("--ready", type=Path, required=True)
    parser.add_argument("--organization-id", type=int)
    args = parser.parse_args()
    if args.organization_id is not None and args.organization_id < 1:
        parser.error("Expected a positive organization ID")
    if (API / ".env").exists() or args.ready.exists() or not args.ready.parent.is_dir():
        parser.error("Use a clean API checkout without .env and a new ready path in an existing directory")
    repos = {}
    secrets = {}
    for spec in args.repo:
        repo, _, name = spec.partition("=")
        if (
            not re.fullmatch("[1-9][0-9]{0,17}", repo)
            or repo in repos
            or not re.fullmatch("[a-zA-Z0-9-]+/[a-zA-Z0-9_.-]+", name)
        ):
            parser.error("Expected distinct ID=OWNER/NAME mappings")
        key = f"DEVELOPMENT_REPO_SECRET_{repo}"
        value = os.getenv(key, "")
        if len(value) < 32 or value in secrets.values():
            parser.error(f"Set a unique secret of at least 32 characters for {key}")
        secrets[key] = value
        repos[repo] = dict(name=name, webhook="repository")
        if args.organization_id is not None:
            repos[repo]["organization_id"] = args.organization_id

    def stop(*_):
        raise KeyboardInterrupt

    signal.signal(signal.SIGTERM, stop)
    with ExitStack() as stack:
        container, env = infrastructure(stack)
        command = [sys.executable, "manage.py"]
        subprocess.run([*command, "migrate", "--noinput"], cwd=API, env=env, check=True)
        output = subprocess.check_output([*command, "shell"], cwd=API, env=env, text=True, input=SEED)
        ids = json.loads(output.splitlines()[-1])
        env.update(secrets)
        env["DEVELOPMENT_PROJECTS"] = json.dumps({ids["project"]: dict(repos=repos, open="Review")})
        with server(API, env):
            ready = dict(**ids, origin=env["WEB_URL"], key="LAB-1", db_container=container)
            with NamedTemporaryFile(mode="w", dir=args.ready.parent) as tmp:
                json.dump(ready, tmp)
                tmp.flush()
                os.link(tmp.name, args.ready)
                stack.callback(args.ready.unlink, missing_ok=True)
            print("Receiver ready", args.ready, flush=True)
            while True:
                signal.pause()


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass
