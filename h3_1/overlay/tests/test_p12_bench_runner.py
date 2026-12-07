"""P12: CPU-only checks of the A/B benchmark runner (no ComfyUI, no GPU)."""
from __future__ import annotations

import importlib.util
import sys
import types
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2] / "benchmarks" / "p12"


@pytest.fixture(scope="module")
def bench():
    # pynvml/psutil are only needed by the live Sampler; stub pynvml so import works anywhere.
    sys.modules.setdefault("pynvml", types.ModuleType("pynvml"))
    spec = importlib.util.spec_from_file_location("p12_bench", ROOT / "p12_bench.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_each_variant_changes_exactly_one_thing_vs_baseline(bench):
    spec = bench.load_variants()
    base = bench.flag_set(bench.variant_flags(spec, "A0"))
    for name in ("A1", "A2", "A3"):
        cur = bench.flag_set(bench.variant_flags(spec, name))
        assert len(cur ^ base) in (1, 2), name  # add one flag, or swap one value (remove+add)
    assert ("--fast-disk", None) in bench.flag_set(bench.variant_flags(spec, "A1"))
    assert ("--disable-pinned-memory", None) in bench.flag_set(bench.variant_flags(spec, "A2"))
    assert ("--reserve-vram", "1.5") in bench.flag_set(bench.variant_flags(spec, "A3"))


def test_baseline_flags_equal_the_golden_running_process_flags(bench):
    spec = bench.load_variants()
    golden_cmdline = ["--listen", "127.0.0.1", "--port", "8188", "--extra-model-paths-config",
                      "/mnt/c/ai_tools/comfyui/extra_model_paths.yaml", "--use-sage-attention",
                      "--disable-xformers", "--disable-api-nodes", "--preview-method", "auto",
                      "--enable-assets", "--reserve-vram", "2", "--output-directory", "/x/out",
                      "--input-directory", "/x/in", "--temp-directory", "/x/tmp"]
    missing, unexpected = bench.diff_flags(golden_cmdline, bench.variant_flags(spec, "A0"))
    assert not missing and not unexpected


def test_flag_mismatch_is_detected(bench):
    spec = bench.load_variants()
    running = bench.variant_flags(spec, "A0")
    missing, unexpected = bench.diff_flags(running, bench.variant_flags(spec, "A1"))
    assert ("--fast-disk", None) in missing and not unexpected
    missing, unexpected = bench.diff_flags(bench.variant_flags(spec, "A2"), bench.variant_flags(spec, "A0"))
    assert ("--disable-pinned-memory", None) in unexpected


def test_contradictory_combinations_are_documented_not_tested(bench):
    spec = bench.load_variants()
    assert any("fast-disk + --disable-pinned-memory" in x for x in spec["not_tested"])
    assert not any(set(v["add"]) >= {"--fast-disk", "--disable-pinned-memory"} for v in spec["variants"].values())








def test_summarize_rows_peaks_and_throttle_time(bench):
    G = bench.GIB
    def row(t, **kw):
        base = dict(t=t, temp_c=60, power_w=100, vram_used=G, util=50, clk_gfx=3000, clk_mem=1, reasons=0,
                    fan0=40, fan1=40, mem_avail=40 * G, mem_free=1, cached=1, swap_used=0, psi_mem_some=0,
                    psi_mem_full=0, psi_io_full=0, oom_kill=0, pswpin=0, pswpout=0, nvme_nvme0n1=0, nvme_nvme1n1=0,
                    comfy_pss=G, comfy_pss_anon=G, comfy_pss_file=0, comfy_pss_shmem=0, comfy_locked=0, comfy_swap=0)
        base.update(kw); return base
    rows = [row(0), row(1, vram_used=14 * G, power_w=353, reasons=0x4, temp_c=75, mem_avail=5 * G,
                         swap_used=2 * G, nvme_nvme0n1=20 * G),
            row(2, reasons=0x4, vram_used=13 * G), row(3)]
    s = bench.summarize_rows(rows, 0, 3)
    assert s["vram_peak_gib"] == 14 and s["power_peak_w"] == 353 and s["temp_peak_c"] == 75
    assert s["mem_avail_min_gib"] == 5 and s["swap_delta_peak_gib"] == 2
    assert s["throttle_seconds"] == {"sw_power_cap": 2.0}
    assert s["nvme_read_gib_nvme0n1"] == 0  # delta uses last row (counter reset in this synthetic data)


def test_warm_run_with_cached_sampler_is_flagged_invalid_for_speed(bench):
    prompt = {"1": {"class_type": "SamplerCustomAdvanced"}, "2": {"class_type": "SaveVideo"}}
    ws = bench.WsTimeline("c", prompt)
    ws.events = [(1.0, "execution_cached", {"nodes": ["1"]}), (1.1, "executing", {"node": "2"}),
                 (2.0, "execution_success", {})]
    assert ws.phases(0, 3)["sampler_cached"] is True
    ws.events = [(1.0, "execution_cached", {"nodes": []}), (1.1, "executing", {"node": "1"}),
                 (5.1, "executing", {"node": "2"}), (6.0, "execution_success", {})]
    ph = ws.phases(0, 7)
    assert not ph["sampler_cached"] and abs(ph["per_phase_s"]["sampling"] - 4.0) < 1e-6
