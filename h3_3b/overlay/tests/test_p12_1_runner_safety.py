"""P12.1: safety patches of the A/B runner. CPU only; no ComfyUI, no GPU, no NVML hardware."""
from __future__ import annotations

import argparse
import importlib.util
import json
import os
import re
import sys
import types
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
ROOT = REPO / "benchmarks" / "p12"
GIB = 1024 ** 3


@pytest.fixture(scope="module")
def bench():
    sys.modules.setdefault("pynvml", types.ModuleType("pynvml"))
    spec = importlib.util.spec_from_file_location("p12_bench_safety", ROOT / "p12_bench.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def row(t, **kw):
    base = dict(t=t, temp_c=60, power_w=100, vram_used=GIB, util=10, clk_gfx=3000, clk_mem=1, reasons=0,
                fan0=40, fan1=40, mem_avail=40 * GIB, mem_free=1, cached=1, swap_used=0, psi_mem_some=0,
                psi_mem_full=0, psi_io_full=0, oom_kill=0, pswpin=0, pswpout=0)
    base.update(kw)
    return base


# ------------------------------------------------------------------ policies
def test_attended_policy_values_and_hard_constraint(bench):
    p = bench.load_policy("attended_v1")
    assert (p["temp_stop_c"], p["avail_stop_gib"], p["swap_delta_stop_gib"]) == (83, 8.0, 1.5)
    assert p["psi_mem_full_stop"] > 0 and p["psi_mem_full_window_s"] > 0 and p["oom_stop"] is True
    data = json.loads((ROOT / "policies.json").read_text())
    assert data["hard_constraint"] == {"host_ram_gib": 64, "upgrade_allowed": False}
    assert json.loads((ROOT / "variants.json").read_text())["hard_constraint"]["upgrade_allowed"] is False
    assert len(p["sha256"]) == 64


def test_golden_baseline_would_be_stopped_by_attended_policy(bench):
    stops = []
    g = bench.PolicyGuard(bench.load_policy("attended_v1"), lambda: stops.append(1))
    first = row(0)
    g(row(1, mem_avail=4.827 * GIB, swap_used=2.5 * GIB, temp_c=75), first)
    assert stops == [1] and g.fired


@pytest.mark.parametrize("kw", [dict(temp_c=83), dict(mem_avail=8 * GIB), dict(swap_used=1.5 * GIB),
                                dict(oom_kill=1), dict(cg_ev_oom_kill=1), dict(cg_ev_oom=1)])
def test_guard_immediate_conditions(bench, kw):
    stops = []
    g = bench.PolicyGuard(bench.load_policy("attended_v1"), lambda: stops.append(1))
    g(row(1, **kw), row(0, cg_ev_oom_kill=0, cg_ev_oom=0))
    g(row(2, **kw), row(0, cg_ev_oom_kill=0, cg_ev_oom=0))
    assert stops == [1]  # fired once only


def test_guard_sustained_psi_needs_the_full_window(bench):
    stops = []
    g = bench.PolicyGuard(bench.load_policy("attended_v1"), lambda: stops.append(1))
    first = row(0)
    for t in range(1, 7):
        g(row(t, psi_mem_full=9.0), first)
    assert stops == []  # 5 s elapsed < 6 s window
    g(row(7, psi_mem_full=9.0), first)
    assert stops == [1]
    # a dip resets the window
    stops.clear()
    g2 = bench.PolicyGuard(bench.load_policy("attended_v1"), lambda: stops.append(1))
    for t in (1, 2, 3):
        g2(row(t, psi_mem_full=9.0), first)
    g2(row(4, psi_mem_full=0.0), first)
    for t in (5, 6, 7):
        g2(row(t, psi_mem_full=9.0), first)
    assert stops == []


def test_guard_sustained_swapin_rate(bench):
    stops = []
    g = bench.PolicyGuard(bench.load_policy("attended_v1"), lambda: stops.append(1))
    first = row(0)
    pages_per_s = int(80 * 1024 ** 2 / 4096)  # 80 MiB/s > 50
    for t in range(0, 12):
        g(row(t, pswpin=t * pages_per_s), first)
    assert stops == [1]


def test_guard_never_kills_only_interrupts(bench):
    src = (ROOT / "p12_bench.py").read_text()
    guard_src = src[src.index("class PolicyGuard"):src.index("def make_guard")]
    assert "os.kill" not in guard_src and "subprocess" not in guard_src and "signal" not in guard_src
    assert "pgrep" not in src.replace("(no pgrep|kill anywhere)", "").replace("pkill/pgrep patterns", "")


# ------------------------------------------------------------------ run classification
@pytest.mark.parametrize(("fired", "confirmed", "sensors_ok", "status", "expect"), [
    (True, True, True, "success", "GUARD_STOPPED"),
    (True, False, True, "success", "RECOVERY_REQUIRED"),
    (False, None, False, "success", "SENSOR_FAILURE"),
    (False, None, True, "error", "COMFY_ERROR"),
    (False, None, True, "success", "OK"),
])
def test_run_classification(bench, fired, confirmed, sensors_ok, status, expect):
    g = types.SimpleNamespace(fired=fired)
    inter = None if confirmed is None else {"confirmed": confirmed}
    assert bench.classify({}, g, inter, {"ok": sensors_ok}, status) == expect


def test_guard_fired_run_is_never_valid_for_speed_in_source(bench):
    src = (ROOT / "p12_bench.py").read_text()
    assert 'safe = run_status == "OK"' in src
    assert '"valid_for_speed": bool(safe and not ph["sampler_cached"])' in src


def test_confirm_interrupt_requires_idle_queue_and_stopped_job(bench):
    states = iter([
        ({"queue_running": [1], "queue_pending": []}, None),
        ({"queue_running": [], "queue_pending": []}, {"status": {"completed": False, "status_str": "error", "messages": []}}),
    ])
    cur = {}

    def q():
        cur["s"] = next(states)
        return cur["s"][0]

    r = bench.confirm_interrupt(q, lambda pid: cur["s"][1], "pid", timeout_s=5, sleep=lambda s: None)
    assert r["confirmed"] is True and r["queue_idle"] and r["history_stopped"]


def test_confirm_interrupt_reports_unconfirmed_when_queue_never_converges(bench):
    r = bench.confirm_interrupt(lambda: {"queue_running": [1], "queue_pending": []}, lambda pid: None, "pid",
                                timeout_s=0.05, sleep=lambda s: None)
    assert r["confirmed"] is False


# ------------------------------------------------------------------ run argument validation
def ns(**kw):
    base = dict(variant="A1", runid="t", label="cold", seed_offset=0, policy="attended_v1", guard_json=None,
                no_guard=False, extra_flags=None, min_avail_gib=30.0, timeout_s=10, out_root="/tmp/x")
    base.update(kw)
    return argparse.Namespace(**base)


def test_warm_without_seed_offset_is_refused(bench, capsys):
    assert bench.cmd_run(ns(label="warm", seed_offset=0)) == 2
    assert "non-zero --seed-offset" in capsys.readouterr().out


def test_cold_with_seed_offset_is_refused(bench, capsys):
    assert bench.cmd_run(ns(label="cold", seed_offset=7)) == 2
    assert "cold runs must use --seed-offset 0" in capsys.readouterr().out


# ------------------------------------------------------------------ GPU binding by PCI bus id
class FakeNvml:
    def __init__(self, name="NVIDIA GeForce RTX 5080"):
        self.calls, self.name = [], name

    def nvmlInit(self): pass
    def nvmlDeviceGetHandleByPciBusId(self, bdf): self.calls.append(bdf); return f"h-{bdf}"
    def nvmlDeviceGetHandleByIndex(self, i): raise AssertionError("must not bind by index")
    def nvmlDeviceGetName(self, h): return self.name
    def nvmlDeviceGetUUID(self, h): return "GPU-test-uuid"


def test_gpu_is_bound_by_bus_id_and_identity_checked(bench):
    nv = FakeNvml()
    h, uuid_, name = bench.bind_gpu(nv, "00000000:01:00.0", "RTX 5080")
    assert nv.calls == ["00000000:01:00.0"] and h == "h-00000000:01:00.0" and uuid_ == "GPU-test-uuid"
    with pytest.raises(RuntimeError, match="expected"):
        bench.bind_gpu(FakeNvml("AMD R9700"), "00000000:01:00.0", "RTX 5080")
    assert json.loads((ROOT / "variants.json").read_text())["nvidia_bdf"] == "00000000:01:00.0"
    assert "nvmlDeviceGetHandleByIndex" not in (ROOT / "p12_bench.py").read_text()


# ------------------------------------------------------------------ sensor failure
def make_sampler(bench):
    return bench.Sampler(None, Path("/dev/null"), nvml=FakeNvml())


def test_sensor_errors_make_the_run_unsafe(bench):
    s = make_sampler(bench)
    s.rows = [row(i) for i in range(10)]
    assert s.sensor_report(5.0)["ok"] is True
    s.errors.append("OSError: smaps unreadable")
    rep = s.sensor_report(5.0)
    assert rep["ok"] is False and rep["errors"] == 1


def test_sampling_gap_or_too_few_samples_is_unsafe(bench):
    s = make_sampler(bench)
    s.rows = [row(0), row(1), row(2), row(3), row(20)]
    assert s.sensor_report(5.0)["ok"] is False  # 17 s gap
    s.rows = [row(0), row(1)]
    assert s.sensor_report(5.0)["ok"] is False


def test_sampler_thread_records_exceptions_instead_of_hiding_them(bench):
    s = make_sampler(bench)
    s.tick = 0.01

    def boom():
        raise OSError("psi unreadable")

    s.sample = boom
    s.start()
    import time
    time.sleep(0.1)
    s.stop_evt.set(); s.join(timeout=2)
    assert s.errors and "psi unreadable" in s.errors[0]


# ------------------------------------------------------------------ stop-plan is read-only
def test_stop_plan_never_kills(bench, monkeypatch, capsys):
    killed = []
    monkeypatch.setattr(os, "kill", lambda *a, **k: killed.append(a))
    monkeypatch.setattr(bench, "comfy_pid", lambda: 4242)
    monkeypatch.setattr(bench, "cmdline_flags", lambda pid: ["--port", "8188"])
    monkeypatch.setattr(os.path, "realpath", lambda p: "/mnt/c/ai_tools/comfyui")
    monkeypatch.setattr(bench, "http_json", lambda path, data=None, timeout=30: {"queue_running": [], "queue_pending": []})
    assert bench.cmd_stop_plan(argparse.Namespace()) == 0
    out = capsys.readouterr().out
    assert "kill -TERM 4242" in out and "will NOT run it" in out and killed == []


def test_stop_plan_refuses_when_queue_busy(bench, monkeypatch, capsys):
    monkeypatch.setattr(bench, "comfy_pid", lambda: 4242)
    monkeypatch.setattr(bench, "cmdline_flags", lambda pid: [])
    monkeypatch.setattr(os.path, "realpath", lambda p: "/mnt/c/ai_tools/comfyui")
    monkeypatch.setattr(bench, "http_json", lambda path, data=None, timeout=30: {"queue_running": [1], "queue_pending": []})
    assert bench.cmd_stop_plan(argparse.Namespace()) == 2
    assert "NOT SAFE" in capsys.readouterr().out


def test_generated_launchers_have_no_pgrep_or_kill(bench):
    for v in ("A0", "A1", "A2", "A3"):
        text = bench.launcher_text(bench.load_variants(), v, [])
        assert "pgrep" not in text and "pkill" not in text and "kill -" not in text
        assert "--listen 127.0.0.1" in text


# ------------------------------------------------------------------ new summary fields
def test_summary_contains_swapin_nvme_peak_and_mlock(bench):
    rows = [row(0, mlocked=0, unevictable=0, anon_pages=GIB, nvme_nvme0n1=0, nvme_nvme1n1=0),
            row(1, pswpin=20000, mlocked=2 * GIB, unevictable=2 * GIB, anon_pages=5 * GIB,
                nvme_nvme0n1=3 * GIB, nvme_nvme1n1=0),
            row(2, pswpin=20000, mlocked=2 * GIB, unevictable=2 * GIB, anon_pages=5 * GIB,
                nvme_nvme0n1=4 * GIB, nvme_nvme1n1=0)]
    s = bench.summarize_rows(rows, 0, 2)
    assert s["mlocked_peak_gib"] == 2 and s["anon_pages_peak_gib"] == 5
    assert s["nvme_read_peak_mib_s_nvme0n1"] == pytest.approx(3 * 1024)
    assert s["swapin_peak_mib_s"] == pytest.approx(20000 * 4096 / 1024 ** 2)


# ------------------------------------------------------------------ 64 GB hard constraint in documents/tools
UPGRADE = re.compile(r"(?<![0-9.])(96|128)\s*GB|2\s*[x×]\s*48|升級\s*(RAM|記憶體)|(buy|add|upgrade)\s+(more\s+)?RAM", re.I)


def test_no_ram_upgrade_recommendation_anywhere():
    files = list(ROOT.glob("*.py")) + list(ROOT.glob("*.json")) + list(ROOT.glob("*.sh")) \
        + list(ROOT.rglob("coexist/*.json")) + list((REPO / "docs").glob("P12*.md"))
    offenders = [str(f) for f in files if UPGRADE.search(f.read_text(encoding="utf-8"))]
    assert offenders == []
