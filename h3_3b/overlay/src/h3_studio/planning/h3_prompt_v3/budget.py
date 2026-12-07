"""Who owns the dialogue time budget for the request being built.

Default False: the legacy fixed-template budget applies unchanged. For Episodes switched to r5-v3.1 the compiler sizes
the Clip from the words (or reports split_required), so the legacy block must not run first.
"""

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar

COMPILER_OWNS_TIMING: ContextVar[bool] = ContextVar("h3_v31_owns_timing", default=False)


@contextmanager
def compiler_owns_timing(active: bool) -> Iterator[None]:
    token = COMPILER_OWNS_TIMING.set(active)
    try:
        yield
    finally:
        COMPILER_OWNS_TIMING.reset(token)
