from __future__ import annotations

import subprocess
from pathlib import Path

PRODUCT_VERSION_FALLBACK = "0.1.30"
BACKEND_BUILD = "LF2-R4T-F7"
API_CONTRACT_VERSION = "h3-production-api-v1"


def repository_root() -> Path:
    return Path(__file__).resolve().parents[3]


def product_version() -> str:
    version_file = repository_root() / "VERSION"
    try:
        value = version_file.read_text(encoding="utf-8").strip()
    except OSError:
        return PRODUCT_VERSION_FALLBACK
    return value or PRODUCT_VERSION_FALLBACK


def git_revision() -> str:
    try:
        return subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"],
            cwd=repository_root(),
            check=True,
            capture_output=True,
            text=True,
            timeout=2,
        ).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return "unknown"
