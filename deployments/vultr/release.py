# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Install outside the checkout. Run only as the Plane key's SSH forced command."""

import fcntl
import hashlib
import json
import os
import re
import subprocess
import sys
import time
import tempfile
from pathlib import Path

REPO = "Lingine-Tech/lingine-plane"
WORKFLOW = ".github/workflows/plane-production.yml"


def parse(command):
    match = re.fullmatch(r"deploy ([0-9a-f]{40}) ([1-9][0-9]{0,19})", command)
    if not match:
        raise ValueError("Expected deploy SHA RUN_ID")
    return match.groups()


def verify(api, sha, run_id):
    path = f"actions/runs/{run_id}"
    run = api(path)
    if not (
        run["repository"]["full_name"] == REPO
        and run["head_repository"]["full_name"] == REPO
        and run["event"] == "push"
        and run["head_branch"] == "production"
        and run["head_sha"] == sha
        and run["path"] == WORKFLOW
        and run["status"] == "in_progress"
    ):
        raise ValueError("Not an active Plane production push")
    jobs = api(f"{path}/jobs")["jobs"]
    if not any(
        job["name"] == "verify" and job["conclusion"] == "success" for job in jobs
    ):
        raise ValueError("Missing successful verification")


def github(token, endpoint):
    response = subprocess.run(
        [
            "curl",
            "-fsS",
            "--max-time",
            "30",
            "--retry",
            "2",
            "-H",
            "@-",
            f"https://api.github.com/repos/{REPO}/{endpoint}",
        ],
        input=f"Authorization: Bearer {token}\n",
        text=True,
        stdout=subprocess.PIPE,
        check=True,
    )
    return json.loads(response.stdout)


def download(sha, directory):
    archive = directory / "source.tar.gz"
    subprocess.run(
        [
            "curl",
            "-fsS",
            "--max-time",
            "300",
            "--retry",
            "2",
            "-o",
            str(archive),
            f"https://codeload.github.com/{REPO}/tar.gz/{sha}",
        ],
        check=True,
    )
    source = directory / "src"
    source.mkdir()
    subprocess.run(
        [
            "tar",
            "-xzf",
            str(archive),
            "-C",
            str(source),
            "--strip-components=1",
            "--no-same-owner",
            "--no-same-permissions",
        ],
        check=True,
    )
    return source


def release(api, sha, run_id, directory, adapter):
    verify(api, sha, run_id)

    def current():
        return api("git/ref/heads/production")["object"]["sha"] == sha

    if not current():
        print("Skipping superseded push", sha)
        return
    source = download(sha, directory)
    adapter("prepare", sha, source)
    if not current():
        print("Skipping superseded build", sha)
        return
    try:
        adapter("activate", sha, source)
        adapter("check", sha, source)
        adapter("commit", sha, source)
    except BaseException:
        print("Activation failed, restoring previous release", file=sys.stderr)
        adapter("rollback", sha, source)
        raise
    print("Healthy Plane release", sha)


def component(path):
    if path.startswith(("apps/proxy/", "deployments/aio/")):
        return "runtime"
    if path.startswith("apps/api/"):
        if "/migrations/" in path or path.endswith("/migrations_lockfile.txt"):
            return "runtime"
        if (
            path.startswith(("apps/api/plane/", "apps/api/templates/"))
            or path == "apps/api/manage.py"
        ):
            return "api"
        if path.startswith("apps/api/bin/") or path.split("/")[-1] in {
            "uv.lock",
            "pyproject.toml",
            "Dockerfile.api",
        }:
            return "runtime"
    if path.startswith("apps/web/"):
        return "web"
    if path.startswith("apps/admin/"):
        return "admin"
    if path.startswith(("packages/", "patches/")) or path in {
        ".npmrc",
        "package.json",
        "pnpm-workspace.yaml",
        "pnpm-lock.yaml",
        "turbo.json",
        ".dockerignore",
    }:
        return "shared"
    return None


def manifest(source):
    hashes = {
        group: hashlib.sha256()
        for group in ("runtime", "api", "shared", "web", "admin")
    }
    for file in sorted(source.rglob("*")):
        name = file.relative_to(source).as_posix()
        group = component(name)
        if not group or file.is_dir() and not file.is_symlink():
            continue
        data = os.readlink(file).encode() if file.is_symlink() else file.read_bytes()
        hashes[group].update(
            f"{name}\0{file.lstat().st_mode & 0o170100}\0".encode()
            + hashlib.sha256(data).digest()
        )
    return {key: value.hexdigest() for key, value in hashes.items()}


def changed(base, new):
    if base["runtime"] != new["runtime"]:
        raise ValueError(
            "Database, dependency or AIO change requires a new operator-reviewed base"
        )
    return [
        name
        for name in ("api", "web", "admin")
        if base[name] != new[name]
        or (name != "api" and base["shared"] != new["shared"])
    ]


def run(*args, timeout=60, **kwargs):
    kwargs.setdefault("stderr", subprocess.PIPE)
    return subprocess.run(
        args, check=True, stdout=subprocess.PIPE, timeout=timeout, **kwargs
    ).stdout.strip()


def atomic(path, data):
    temp = path.with_name(path.name + ".next")
    temp.write_bytes(data)
    if path.exists():
        temp.chmod(path.stat().st_mode & 0o777)
    temp.replace(path)


class Plane:
    def __init__(self, root):
        self.root = root
        self.env = root / ".env"
        self.state = Path("current.json")

    def compose(self, *args, **kwargs):
        return run("docker", "compose", *args, cwd=self.root, **kwargs)

    def container(self):
        cid = self.compose("ps", "-q", "plane").decode()
        if not re.fullmatch("[a-f0-9]{12,64}", cid):
            raise ValueError("Expected exactly one running Plane container")
        return cid

    def build(self, base, source, sha, groups):
        if not groups:
            return base["image"]
        recipe = [f"FROM {base['image']}"]
        if "api" in groups:
            recipe.extend(
                [
                    "RUN rm -rf /app/backend/plane /app/backend/templates",
                    "COPY apps/api/plane /app/backend/plane",
                    "COPY apps/api/templates /app/backend/templates",
                    "COPY apps/api/manage.py /app/backend/manage.py",
                ]
            )
        for app in ("web", "admin"):
            if app in groups:
                tag = f"plane-local/{app}-assets:{sha}"
                run(
                    "docker",
                    "build",
                    "-q",
                    "--target",
                    "installer",
                    "-t",
                    tag,
                    "-f",
                    f"apps/{app}/Dockerfile.{app}",
                    ".",
                    cwd=source,
                    timeout=1200,
                )
                recipe.extend(
                    [
                        f"RUN rm -rf /app/{app}",
                        f"COPY --from={tag} /app/apps/{app}/build/client /app/{app}",
                    ]
                )
        image = f"plane-local/plane-aio:{sha}"
        recipe.append(f"LABEL org.opencontainers.image.revision={sha}")
        run(
            "docker",
            "build",
            "-q",
            "-t",
            image,
            "-f",
            "-",
            ".",
            cwd=source,
            input=("\n".join(recipe) + "\n").encode(),
            timeout=300,
        )
        return image

    def prepare(self, sha, source):
        require_classic()
        base = json.loads(Path("base.json").read_text())
        if (
            run("docker", "image", "inspect", "-f", "{{.Id}}", base["image"]).decode()
            != base["id"]
        ):
            raise ValueError("Baseline image changed")
        previous = json.loads(self.state.read_text()) if self.state.exists() else base
        self.old = self.env.read_bytes()
        self.previous = previous["image"]
        self.before = self.container()
        if self.compose("config", "--images", "plane").decode() != self.previous or (
            run("docker", "inspect", "-f", "{{.Image}}", self.before)
            != run("docker", "image", "inspect", "-f", "{{.Id}}", self.previous)
        ):
            raise ValueError("Running image differs from recorded release")
        if not Path("baseline.json").exists():
            with tempfile.TemporaryDirectory(dir=".") as directory:
                snapshot = download(base["sha"], Path(directory).resolve())
                atomic(
                    Path("baseline.json"),
                    json.dumps(
                        {"sha": base["sha"], "hashes": manifest(snapshot)}
                    ).encode(),
                )
        baseline = json.loads(Path("baseline.json").read_text())
        if baseline["sha"] != base["sha"]:
            raise ValueError("Baseline revision changed, refresh baseline.json")
        hashes = manifest(source)
        groups = changed(baseline["hashes"], hashes)
        if hashes == previous.get("hashes", baseline["hashes"]):
            print("No application changes, checking running release")
            self.image = self.previous
        else:
            self.image = self.build(base, source, sha, groups)
        self.next = {"sha": sha, "image": self.image, "hashes": hashes}
        self.candidate, count = re.subn(
            rb"(?m)^PLANE_IMAGE=[^\r\n]*",
            b"PLANE_IMAGE=" + self.image.encode(),
            self.old,
        )
        if count != 1:
            raise ValueError("Expected a single PLANE_IMAGE setting")
        self.switched = False

    def up(self):
        self.compose(
            "up",
            "-d",
            "--pull",
            "never",
            "--no-build",
            "--no-deps",
            "plane",
            timeout=180,
        )

    def activate(self):
        if self.old != self.env.read_bytes() or self.before != self.container():
            raise ValueError("Configuration changed during build")
        if self.image != self.previous:
            atomic(Path("previous.env"), self.old)
            self.switched = True
            atomic(self.env, self.candidate)
            self.up()

    def health(self, image):
        cid = self.container()
        if (
            run(
                "docker", "inspect", "-f", "{{.Config.Image}} {{.RestartCount}}", cid
            ).decode()
            != image + " 0"
        ):
            raise ValueError("Unexpected image or restart")
        for attempt in range(45):
            try:
                for path in ("/api/instances/", "/", "/god-mode/"):
                    body = run(
                        "curl",
                        "-fsS",
                        "--max-time",
                        "4",
                        "-H",
                        "Host: plane.amagine.ai",
                        "http://127.0.0.1:8300" + path,
                    )
                    if not (
                        json.loads(body)
                        if path.startswith("/api")
                        else b"<html" in body.lower()
                    ):
                        raise ValueError("Invalid response")
                break
            except (subprocess.CalledProcessError, ValueError):
                if attempt == 44:
                    raise
                time.sleep(2)
        logs = run("docker", "logs", "--tail", "2000", cid, stderr=subprocess.STDOUT)
        if b"exited: migrator (exit status 0; expected)" not in logs:
            logs = self.compose("exec", "-T", "plane", "cat", "/app/supervisord.log")
        if (
            b"exited: migrator (exit status 0; expected)" not in logs
            or b"entered FATAL state" in logs
        ):
            raise ValueError("Check supervisor and migration status")
        execute = ("exec", "-T", "-w", "/app/backend", "plane")
        self.compose(*execute, "python", "manage.py", "migrate", "--check", "--noinput")
        for operation, expected in [
            ("ping", b"pong"),
            (
                "registered",
                b"plane.bgtasks.cycle_schedule_task.process_cycle_schedules",
            ),
        ]:
            if expected not in self.compose(
                *execute,
                "celery",
                "-A",
                "plane",
                "inspect",
                operation,
                "--timeout",
                "8",
            ):
                raise ValueError("Celery health check failed")
        if run("docker", "inspect", "-f", "{{.RestartCount}}", cid) != b"0":
            raise ValueError("Restart during verification")
        if self.container() != cid:
            raise ValueError("Container changed during verification")

    def check(self):
        self.health(self.image)

    def commit(self):
        if self.switched and self.state.exists():
            atomic(Path("previous.json"), self.state.read_bytes())
        atomic(self.state, json.dumps(self.next).encode())

    def rollback(self):
        if self.switched:
            atomic(self.env, self.old)
            self.up()
            self.health(self.previous)

    def __call__(self, action, sha, source):
        if action == "prepare":
            self.prepare(sha, source)
        else:
            getattr(self, action)()


def require_classic():
    if os.path.lexists("web-first.json"):
        raise ValueError("Web-first baseline requires manual handoff")


def main():
    os.umask(0o077)
    sha, run_id = parse(os.environ.get("SSH_ORIGINAL_COMMAND", ""))
    token = sys.stdin.readline(1024).strip()
    if not re.fullmatch(r"[A-Za-z0-9_.-]+", token):
        raise ValueError("Missing or invalid Actions token")
    os.chdir(Path(__file__).resolve().parent)
    plane = Plane(Path("/root/docker/plane"))
    with (plane.root / ".deploy.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        require_classic()
        with tempfile.TemporaryDirectory(dir=".") as directory:
            release(
                lambda endpoint: github(token, endpoint),
                sha,
                run_id,
                Path(directory).resolve(),
                plane,
            )


if __name__ == "__main__":
    main()
