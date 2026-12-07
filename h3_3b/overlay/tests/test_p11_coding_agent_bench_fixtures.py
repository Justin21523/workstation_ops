from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).parent / "fixtures" / "coding_agent_bench"


def _spec() -> dict:
    return json.loads((ROOT / "tasks.json").read_text(encoding="utf-8"))


def test_every_required_category_and_metric_is_present() -> None:
    spec = _spec()
    cats = {t["category"] for t in spec["tasks"]}
    assert cats == {"tool_calling", "json_schema", "python_edit", "fastapi", "react", "threejs_game"}
    for metric in ("first_pass_complete", "tests_passed", "wall_clock_s", "llm_calls",
                   "repairs", "empty_answers", "context_truncations"):
        assert metric in spec["metrics"]


def test_e8_context_token_budget_regression_is_recorded() -> None:
    reg = {r["id"]: r for r in _spec()["regressions"]}["E8_CONTEXT_TOKEN_BUDGET"]
    assert (reg["baseline_failures"], reg["baseline_requests"]) == (34, 96)
    assert "CONTEXT_TOKEN_BUDGET" in _spec()["failure_classes"]


def test_python_fixture_fails_before_fix_so_the_bench_is_meaningful() -> None:
    result = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", str(ROOT / "python_fix_slugify" / "slugify_spec.py")],
        capture_output=True, text=True, cwd=ROOT / "python_fix_slugify",
    )
    assert result.returncode != 0
