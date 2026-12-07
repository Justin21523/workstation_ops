from __future__ import annotations

import fcntl
import os
from pathlib import Path
from typing import TextIO


class GPULeaseBusyError(RuntimeError):
    """Raised when another process owns the shared GPU lease."""


class GPULease:
    """Cross-process non-blocking lease for large local runtimes."""

    def __init__(self, path: Path, owner: str) -> None:
        self.path = path.expanduser()
        self.owner = owner
        self._handle: TextIO | None = None

    def acquire(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        handle = self.path.open("a+")
        try:
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            handle.close()
            raise GPULeaseBusyError("GPU lease is owned by another runtime") from exc
        handle.seek(0)
        handle.truncate()
        handle.write(f"owner={self.owner}\npid={os.getpid()}\n")
        handle.flush()
        self._handle = handle

    def release(self) -> None:
        handle = self._handle
        self._handle = None
        if handle is None:
            return
        fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
        handle.close()

    def __enter__(self) -> GPULease:
        self.acquire()
        return self

    def __exit__(self, _exc_type: object, _exc: object, _traceback: object) -> None:
        self.release()
