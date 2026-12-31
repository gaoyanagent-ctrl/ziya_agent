"""Minimal Linux initramfs newc writer; names supplied only by the service."""

import itertools
import stat

inodes = itertools.count(1)


def entry(stream, name, data=b"", mode=stat.S_IFREG | 0o600, device=(0, 0)):
    path = name.encode() + b"\0"
    fields = (next(inodes), mode, 0, 0, 1, 0, len(data), 0, 0, *device, len(path), 0)
    stream.write(b"070701" + b"".join(b"%08x" % i for i in fields))
    stream.write(path)
    stream.write(b"\0" * (-stream.tell() % 4))
    stream.write(data)
    stream.write(b"\0" * (-stream.tell() % 4))


def finish(stream):
    entry(stream, "TRAILER!!!", mode=0)
    stream.write(b"\0" * (-stream.tell() % 512))
