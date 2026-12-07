"""Runs the numpy/jsonschema-based P12 tool tests (benchmarks/p12/tests) with the ComfyUI env interpreter.

The backend venv has neither numpy nor jsonschema, so these tools are tested in the env they actually run in.
A missing interpreter is a FAILURE (not a skip): the tooling must be verifiable on this workstation.
"""
from __future__ import annotations

import subprocess
from pathlib import Path

AI_ENV_PY = Path("/home/justin/miniconda3/envs/ai_env/bin/python")
TESTS = Path(__file__).resolve().parents[2] / "benchmarks" / "p12" / "tests"


def test_p12_tools_pass_under_ai_env():
    assert AI_ENV_PY.is_file(), f"BLOCKED: {AI_ENV_PY} not found"
    r = subprocess.run([str(AI_ENV_PY), "-m", "pytest", str(TESTS), "-q", "-p", "no:cacheprovider"],
                       capture_output=True, text=True, timeout=300)
    assert r.returncode == 0, r.stdout[-3000:] + r.stderr[-1000:]
