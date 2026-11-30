"""Acquire local binary sources and split logical lines with bounded buffers."""

import gzip
import os
import re
import stat
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import BinaryIO, Protocol

_CHUNK = 64 * 1024
_NEWLINE = re.compile(rb"\r\n|[\r\n]")


class ByteStream(Protocol):
    def read(self, size: int, /) -> bytes: ...


@contextmanager
def open_source(source: str, stdin: BinaryIO) -> Iterator[ByteStream]:
    if source == "-":
        yield stdin
        return

    path = Path(source)
    if not stat.S_ISREG(path.stat().st_mode):
        raise OSError("input is not a regular file")
    # Nonblocking open avoids hanging on a FIFO swapped in after the stat on POSIX.
    descriptor = os.open(
        path, os.O_RDONLY | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_BINARY", 0)
    )
    with os.fdopen(descriptor, "rb") as stream:
        if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
            raise OSError("input is not a regular file")
        if path.suffix.lower() == ".gz":
            if not stream.peek(1):
                raise gzip.BadGzipFile("empty file has no gzip member")
            with gzip.GzipFile(fileobj=stream, mode="rb") as compressed:
                yield compressed
        else:
            yield stream


def iter_lines(stream: ByteStream, limit: int) -> Iterator[bytes | None]:
    """Yield logical lines without terminators, using None for oversized lines."""
    # read1 allows gzip and pipes to yield available data without filling a chunk.
    read: Callable[[int], bytes] = getattr(stream, "read1", stream.read)
    pending = bytearray()
    oversized = False
    after_cr = False
    while chunk := read(_CHUNK):
        start = int(after_cr and chunk.startswith(b"\n"))
        after_cr = chunk.endswith(b"\r")
        for separator in _NEWLINE.finditer(chunk, start):
            end = separator.start()
            if oversized or len(pending) + end - start > limit:
                yield None
            else:
                pending.extend(chunk[start:end])
                yield bytes(pending)
            pending.clear()
            oversized = False
            start = separator.end()
        if not oversized and start < len(chunk):
            if len(pending) + len(chunk) - start > limit:
                pending.clear()
                oversized = True
            else:
                pending.extend(chunk[start:])

    if oversized:
        yield None
    elif pending:
        yield bytes(pending)
