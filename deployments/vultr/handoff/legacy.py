# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Inside the legacy PID namespace only. Read README before using under the release lock."""

import argparse
import os
from pathlib import Path
import signal
import time


def require(condition):
    if not condition:
        raise SystemExit(
            "Unexpected process tree or state. Hold ownership and inspect before proceeding."
        )


def stat(pid):
    return Path(f"/proc/{pid}/stat").read_text().rsplit(") ", 1)[1].split()


def args(pid):
    return [
        Path(x).name
        for x in Path(f"/proc/{pid}/cmdline").read_bytes().decode().split("\0")
        if x
    ]


def children(pid):
    return [
        int(x) for x in Path(f"/proc/{pid}/task/{pid}/children").read_text().split()
    ]


def wait(check, timeout):
    end = time.monotonic() + timeout
    while not check():
        require(time.monotonic() < end)
        time.sleep(0.05)


def pending(pid):
    return any(
        int(line.split()[1], 16) & (1 << (signal.SIGTERM - 1))
        for line in Path(f"/proc/{pid}/status").read_text().splitlines()
        if line.startswith(("SigPnd:", "ShdPnd:"))
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("phase", choices=["check", "beat", "worker", "retire"])
    parser.add_argument("--drained", action="store_true")
    opts = parser.parse_args()
    require(opts.phase == "check" or opts.drained)
    require(args(1)[0] == "bash")
    (supervisor,) = [p for p in children(1) if "supervisord" in args(p)[:2]]
    supervisor_fd = os.pidfd_open(supervisor)
    processes = children(supervisor)
    require(len(processes) == 4)
    for name in ("gunicorn", "caddy"):
        require(sum(name in args(p)[:2] for p in processes) == 1)
    wrappers = []
    for role in ("beat", "worker"):
        (wrapper,) = [
            p
            for p in processes
            if args(p)[:2] == ["bash", f"docker-entrypoint-{role}.sh"]
        ]
        (child,) = children(wrapper)
        require(os.getpgid(wrapper) == os.getpgid(child) == wrapper)
        wrappers.append(wrapper)
        if stat(wrapper)[0] == "T":
            require(stat(child)[0] == "Z" and int(stat(child)[49]) == 0)
            print(role, "parked with clean exit", flush=True)
            continue
        require(opts.phase != "retire" and (role != "beat" or opts.phase != "worker"))
        require("celery" in args(child)[:2] and role in args(child))
        print(role, "running", wrapper, child, flush=True)
        if opts.phase == role:
            # Keep the idle Bash parent from exiting and triggering autorestart.
            # Never signal its process group or the Celery pool.
            fd = os.pidfd_open(child)
            parent_fd = os.pidfd_open(wrapper)
            require(children(wrapper) == [child] and wrapper in children(supervisor))
            # Before TERM, a failed park is reversible. After TERM, leave the
            # wrapper parked even on interruption to avoid a second consumer.
            signal.pidfd_send_signal(parent_fd, signal.SIGSTOP)
            try:
                wait(lambda: stat(wrapper)[0] == "T", 2)
                require(children(wrapper) == [child] and stat(child)[0] != "Z")
            except (SystemExit, KeyboardInterrupt, OSError):
                if stat(child)[0] != "Z":
                    signal.pidfd_send_signal(parent_fd, signal.SIGCONT)
                raise
            signal.pidfd_send_signal(fd, signal.SIGTERM)
            wait(lambda: stat(child)[0] == "Z", 600)
            require(int(stat(child)[49]) == 0)
            print(role, "clean exit", flush=True)
    if opts.phase == "retire":
        handles = {pid: os.pidfd_open(pid) for pid in wrappers}
        require(set(children(supervisor)) == set(processes))
        signal.pidfd_send_signal(supervisor_fd, signal.SIGTERM)
        # Only release a wrapper after Supervisor has actually requested its stop.
        for _ in range(3000):
            for pid in wrappers.copy():
                if pending(pid):
                    signal.pidfd_send_signal(handles[pid], signal.SIGCONT)
                    wrappers.remove(pid)
            if not wrappers:
                print("Supervisor owns shutdown", flush=True)
                return
            time.sleep(0.01)
        require(False)


if __name__ == "__main__":
    main()
