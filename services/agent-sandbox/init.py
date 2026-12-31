#!/usr/local/bin/python3
"""Guest PID 1. No network devices, no host mounts, no credentials."""

import base64
import ctypes
import json
import os
import resource
import signal
import stat
import subprocess
from pathlib import Path

if os.getpid() != 1 or not Path("/job.json").is_file():
    raise SystemExit("Guest init only")

LIBC = ctypes.CDLL(None, use_errno=True)
LIMIT = 1024 * 1024


def mount(kind, target, options=None):
    if LIBC.mount(kind, target, kind, 0, options) != 0:
        raise OSError(ctypes.get_errno(), "guest mount")


def restrict():
    resource.setrlimit(resource.RLIMIT_NPROC, (128, 128))
    resource.setrlimit(resource.RLIMIT_NOFILE, (256, 256))
    resource.setrlimit(resource.RLIMIT_FSIZE, (LIMIT, LIMIT))
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    os.setgroups([])
    os.setgid(1000)
    os.setuid(1000)


def run():
    mount(b"proc", b"/proc")
    mount(b"sysfs", b"/sys")
    mount(b"devtmpfs", b"/dev")
    mount(b"tmpfs", b"/tmp", b"mode=1777,size=64m,nr_inodes=4096")
    mount(b"tmpfs", b"/work", b"uid=1000,gid=1000,size=512m,nr_inodes=8192")
    job = json.loads(Path("/job.json").read_bytes())
    os.chdir("/work")
    for name, data in job["files"].items():
        path = Path(name)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(data)
    for path in Path(".").rglob("*"):
        os.chown(path, 1000, 1000)
    command = {"python": ["/usr/local/bin/python3", "-B", "-u"], "node": ["/usr/local/bin/node"]}[
        job["language"]
    ]
    env = {"PATH": "/usr/local/bin:/usr/bin", "LANG": "C.UTF-8", "HOME": "/work", "TMPDIR": "/tmp"}
    with (
        open("/tmp/input", "w+b") as src,
        open("/tmp/stdout", "w+b") as out,
        open("/tmp/stderr", "w+b") as err,
    ):
        src.write(job["stdin"].encode())
        src.seek(0)
        proc = subprocess.Popen(
            command + [job["entrypoint"], *job["args"]],
            env=env,
            stdin=src,
            stdout=out,
            stderr=err,
            preexec_fn=restrict,
            start_new_session=True,
        )
        try:
            code = proc.wait(timeout=job["timeout"])
            state = "succeeded" if code == 0 else "failed"
        except subprocess.TimeoutExpired:
            state = "timed_out"
            code = None
        # PID 1 terminates all remaining processes in this guest, including detached children.
        os.kill(-1, signal.SIGKILL)
        out.seek(0)
        err.seek(0)
        stdout = out.read(LIMIT)
        stderr = err.read(LIMIT)
    artifacts = {}
    for name in job["collect"]:
        try:
            path = Path(name)
            if any(p.is_symlink() for p in [path, *path.parents]):
                continue
            info = path.stat()
            if stat.S_ISREG(info.st_mode) and info.st_uid == 1000 and info.st_size <= 262144:
                artifacts[name] = base64.b64encode(path.read_bytes()).decode()
        except OSError:
            continue
    return dict(
        status=state,
        exit_code=code,
        stdout=stdout.decode(errors="replace"),
        stderr=stderr.decode(errors="replace"),
        artifacts=artifacts,
        output_limited=max(len(stdout), len(stderr)) >= LIMIT,
    )


try:
    result = run()
except BaseException as exc:
    result = {"status": "error", "error": "GUEST_ERROR", "reason": type(exc).__name__}
payload = json.dumps(result, ensure_ascii=False, separators=(",", ":")).encode()
os.write(1, b"\nAGENT_RESULT " + base64.b64encode(payload) + b"\n")
os.sync()
LIBC.reboot(0x4321FEDC)
