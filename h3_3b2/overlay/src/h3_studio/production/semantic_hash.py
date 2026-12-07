"""LF2-R4T-F15-B: the one shared canonical-semantic-fingerprint convention.

Originally introduced in ``checkpoint_compatibility.py`` (F15-A) as a private
helper; promoted here so every module needing "same semantic content -> same
hash, always" (checkpoint compatibility stamps, production-feasibility
preflight evidence, and any future caller) uses exactly one algorithm rather
than each inventing its own. Never uses dict/set iteration order, process
state, or wall-clock time -- only the caller-supplied, already-named
identifier values, serialized via ``sort_keys=True`` canonical JSON.
"""

from __future__ import annotations

import hashlib
import json
from typing import Any


def canonical_fingerprint(identifiers: dict[str, Any]) -> str:
    payload = json.dumps(identifiers, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


__all__ = ["canonical_fingerprint"]
