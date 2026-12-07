"""P12.2: evidence integrity of the benchmark runner (warm/cold by process identity, planned vs effective seed, reclassify)."""
from __future__ import annotations

import argparse
import importlib.util
import json
import sys
import types
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2] / "benchmarks" / "p12"


@pytest.fixture(scope="module")
def bench():
    sys.modules.setdefault("pynvml", types.ModuleType("pynvml"))
    spec = importlib.util.spec_from_file_location("p12_bench_evidence", ROOT / "p12_bench.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def ident(history=0, prior=0, pid=11601):
    return {"pid": pid, "start_time": 1.0, "age_s": 5.0, "history_jobs": history, "prior_successful_jobs": prior, "prior_prompt_ids": []}


# --------------------------------------------------------------- cold / warm come from the process, not from --label
def test_cold_requires_a_process_that_has_run_nothing(bench):
    assert bench.effective_label("cold", ident(0, 0)) == ("cold", None)
    label, why = bench.effective_label("cold", ident(2, 2))
    assert label is None and "already run 2 job(s)" in why and "restart ComfyUI" in why


def test_first_job_of_a_fresh_process_can_never_be_called_warm(bench):
    label, why = bench.effective_label("warm", ident(0, 0))
    assert label is None and "first job of a fresh process is a COLD run" in why


def test_warm_needs_a_prior_successful_job_in_this_process(bench):
    assert bench.effective_label("warm", ident(1, 1)) == ("warm", None)
    label, why = bench.effective_label("warm", ident(1, 0))      # the only prior job failed / was interrupted
    assert label is None and "no prior successful job" in why


def test_unknown_label_is_rejected(bench):
    assert bench.effective_label("hot", ident(0, 0))[0] is None


def test_run_refuses_a_warm_label_on_a_fresh_process_before_submitting(bench, monkeypatch, capsys):
    submitted = []
    monkeypatch.setattr(bench, "comfy_pid", lambda: 4242)
    monkeypatch.setattr(bench, "cmdline_flags", lambda pid: bench.variant_flags(bench.load_variants(), "A1"))
    monkeypatch.setattr(bench, "process_identity", lambda pid: ident(0, 0, pid))
    monkeypatch.setattr(bench, "http_json", lambda *a, **k: submitted.append(a) or {"queue_running": [], "queue_pending": []})
    ns = argparse.Namespace(variant="A1", runid="t", label="warm", seed_offset=1000, policy="attended_v1", guard_json=None, no_guard=False,
                            extra_flags=None, min_avail_gib=0.0, timeout_s=5, out_root="/tmp/none")
    assert bench.cmd_run(ns) == 2
    assert "first job of a fresh process" in capsys.readouterr().out
    assert not any("/prompt" in str(a) for a in submitted)


# --------------------------------------------------------------- planned vs effective seed
def prompt(seed, prefix="a/b"):
    return {"129": {"class_type": "RandomNoise", "inputs": {"noise_seed": seed}},
            "92": {"class_type": "SaveVideo", "inputs": {"filename_prefix": prefix}}}


def test_diff_vs_golden_ignores_prefix_but_reports_a_seed_change(bench):
    same = bench.diff_vs_golden(prompt(20260901, "x"), prompt(20260901, "y"))
    assert same == {"identical_except_prefix": True, "differing_nodes": {}}
    off = bench.diff_vs_golden(prompt(20261901), prompt(20260901))
    assert off["identical_except_prefix"] is False and off["differing_nodes"] == {"129": ["noise_seed"]}


def test_plan_output_is_labelled_as_plan_stage_and_names_the_planned_seed(bench, monkeypatch, capsys, tmp_path):
    p = tmp_path / "p.json"; p.write_text(json.dumps(prompt(20260901)))
    monkeypatch.setattr(bench, "clipspec_plan", lambda ep: p)
    monkeypatch.setattr(bench, "P10", tmp_path)
    g = tmp_path / "p10_episodes" / "ep_c0_chain" / "prompts"; g.mkdir(parents=True)
    (g / "clip_001_a1.api.json").write_text(json.dumps(prompt(20260901, "golden")))
    assert bench.cmd_plan(argparse.Namespace(variant="A1", runid="x")) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["stage"].startswith("PLAN") and out["planned_seed"] == 20260901 and "seed" not in out
    assert out["plan_identical_to_golden_except_prefix"] is True and "effective_seed" in out["note"]


def test_run_source_reports_effective_seed_and_comparability():
    src = (ROOT / "p12_bench.py").read_text()
    for needle in ('"effective_seed": effective_seed', '"planned_seed": planned_seed', '"comparable_to_golden": seed_matches_golden',
                   '"submitted_vs_golden": submitted_vs_golden', '"stage": "SUBMIT"'):
        assert needle in src


# --------------------------------------------------------------- reclassify keeps evidence immutable
def test_reclassify_writes_notes_and_never_edits_summary(bench, tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(bench, "P10", tmp_path)
    g = tmp_path / "p10_episodes" / "ep_c0_chain" / "prompts"; g.mkdir(parents=True)
    (g / "clip_001_a1.api.json").write_text(json.dumps(prompt(20260901, "golden")))
    run = tmp_path / "p12_runs" / "A1_r2_x"; run.mkdir(parents=True)
    (run / "summary.json").write_text(json.dumps({"label": "warm", "safe_pass": True}))
    (run / "api_prompt.json").write_text(json.dumps(prompt(20261901)))
    before = (run / "summary.json").read_bytes()
    rc = bench.cmd_reclassify(argparse.Namespace(run_dir=str(run), corrected_label="cold-unpaired", reason="first job of a fresh process"))
    assert rc == 0 and (run / "summary.json").read_bytes() == before
    note = json.loads((run / "evidence_notes.json").read_text())["notes"][-1]
    assert note["originally_labelled"] == "warm" and note["corrected_label"] == "cold-unpaired"
    assert note["effective_seed"] == 20261901 and note["comparable_to_golden_output"] is False
    assert note["valid_as_resource_observation"] is True and note["valid_as_paired_warm_benchmark"] is False
