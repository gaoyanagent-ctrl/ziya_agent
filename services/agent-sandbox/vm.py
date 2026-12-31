"""One KVM guest per invocation. Only the serialized job crosses the VM boundary."""

import asyncio
import base64
import fcntl
import json
import os
import shutil
import tempfile
from pathlib import Path

from archive import entry, finish

KERNEL = "/kernel"
BASE = "/app/guest.cpio"


def available():
    try:
        with open("/dev/kvm", "rb+") as kvm:
            if fcntl.ioctl(kvm, 0xAE00) != 12:
                return False
            os.close(fcntl.ioctl(kvm, 0xAE01, 0))
        return all(Path(p).is_file() for p in (KERNEL, BASE))
    except OSError:
        return False


def prepare(path, job):
    with open(BASE, "rb") as base, open(path, "wb") as initrd:
        shutil.copyfileobj(base, initrd, 1024 * 1024)
        entry(initrd, "job.json", json.dumps(job, ensure_ascii=False).encode())
        finish(initrd)


async def launch(job):
    with tempfile.TemporaryDirectory() as tmp:
        path = tmp + "/job.cpio"
        await asyncio.to_thread(prepare, path, job)
        cmd = [
            "qemu-system-x86_64",
            "-machine",
            "microvm,accel=kvm,pit=on,pic=on,rtc=on",
            "-cpu",
            "host",
            "-smp",
            "1",
            "-m",
            "1024",
            "-no-reboot",
            "-nodefaults",
            "-no-user-config",
            "-display",
            "none",
            "-nic",
            "none",
            "-monitor",
            "none",
            "-sandbox",
            "on,obsolete=deny,elevateprivileges=deny,spawn=deny,resourcecontrol=deny",
            "-serial",
            "stdio",
            "-kernel",
            KERNEL,
            "-initrd",
            path,
            "-append",
            "console=ttyS0,115200 quiet loglevel=3 panic=-1 rdinit=/init",
        ]
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
            limit=16384,
        )
        try:
            async with asyncio.timeout(job["timeout"] + 20):
                output = bytearray()
                while chunk := await proc.stdout.read(65536):
                    output.extend(chunk)
                    if len(output) > 16 * 1024 * 1024:
                        raise ValueError("guest result size limit")
                await proc.wait()
                line = output.rsplit(b"AGENT_RESULT ", 1)
                if len(line) != 2:
                    raise ValueError("missing guest response")
                data = json.loads(base64.b64decode(line[1].splitlines()[0], validate=True))
                if data.get("status") not in {"succeeded", "failed", "timed_out", "error"}:
                    raise ValueError("invalid guest response")
                return data
        finally:
            if proc.returncode is None:
                proc.kill()
                await proc.communicate()


async def self_test():
    # PID 1 is Python. Run Node as the unprivileged guest to exercise both runtimes.
    probe = {
        "language": "node",
        "files": {"main.js": "console.log(process.getuid())"},
        "entrypoint": "main.js",
        "stdin": "",
        "args": [],
        "collect": [],
        "timeout": 5,
    }
    result = await launch(probe)
    if result.get("status") != "succeeded" or result.get("stdout") != "1000\n":
        raise RuntimeError("Guest self-test failed")
