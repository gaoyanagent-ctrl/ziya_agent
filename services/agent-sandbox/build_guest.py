"""Build a tiny read-only-in-practice root for the ephemeral guest."""

import os
import stat
from pathlib import Path

from archive import entry, finish

with open("/guest.cpio", "wb") as out:
    for folder in ["dev", "proc", "sys", "tmp", "work", "etc", "usr", "usr/local"]:
        entry(out, folder, mode=stat.S_IFDIR | 0o755)
    entry(out, "dev/console", mode=stat.S_IFCHR | 0o600, device=(5, 1))
    for link in ("bin", "lib", "lib64"):
        entry(out, link, ("usr/" + link).encode(), stat.S_IFLNK | 0o777)
    for name in ["usr/lib", "usr/lib64", "usr/bin", "usr/local/bin", "usr/local/lib"]:
        root = Path("/") / name
        for p in [root, *sorted(root.rglob("*"))]:
            if {"site-packages", "__pycache__", "apt", "dpkg"} & set(p.parts):
                continue
            if (
                name == "usr/bin"
                and p != root
                and p.name not in {"dash", "sh", "cat", "ls", "env", "id"}
            ):
                continue
            mode = p.lstat().st_mode & ~0o6000
            data = (
                os.readlink(p).encode()
                if p.is_symlink()
                else p.read_bytes()
                if p.is_file()
                else b""
            )
            entry(out, str(p.relative_to("/")), data, mode)
    entry(out, "etc/ld.so.cache", Path("/etc/ld.so.cache").read_bytes(), 0o100644)
    entry(out, "etc/passwd", b"runner:x:1000:1000:runner:/work:/bin/sh\n", 0o100644)
    entry(out, "init", Path("/build/init.py").read_bytes(), 0o100755)
    finish(out)
