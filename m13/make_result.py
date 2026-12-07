#!/usr/bin/env python3
"""Build m13_1_result.json from the recorded run files (values not read from files are noted as observed)."""
import json, re
from pathlib import Path
M = Path("/mnt/c/ai_projects/workstation_ops/m13"); R = M / "runs"
def run(n):
    d = json.loads((R / f"{n}.run.json").read_text())
    u = json.loads((R / f"{n}.usage.json").read_text())
    j = (R / f"{n}.llm_journal.txt").read_text()
    return {"argv": d["argv"], "returncode": d["returncode"], "elapsed_s": d["elapsed_s"],
            "stdout": (R / f"{n}.stdout.txt").read_text(), "stderr": (R / f"{n}.stderr.txt").read_text(),
            "usage": {k: u.get(k) for k in ("model", "provider", "api_calls", "input_tokens", "output_tokens", "completed", "failed", "session_id")},
            "llm_done_lines": [l for l in j.splitlines() if "done:" in l],
            "tok_per_s": [float(x) for x in re.findall(r"done: .*?\(([\d.]+) tok/s\)", j)],
            "client_peak_tree_rss_kib": d["peak_tree_rss_kib"], "mem_available_kib": d["mem_available_kib"],
            "daemon": {k: d["daemon"][k] for k in ("rss_kib_before", "peak_tree_rss_kib", "rss_kib_after", "listening_ports")}}
res = {
 "milestone": "M13-1", "date": "2026-12-01", "status": "verified",
 "status_note": "T1-T3 實測通過；前提是套用經 Owner 在對話中選定的隔離措施",
 "version": {"before": {"version": "v0.13.0 (2026.5.7)", "commit": "5d90386baab5cc6355d7e73e30571466c9223a6d", "python": "3.11.15",
                        "install_dir": "/home/justin/.hermes/hermes-agent", "launcher_target": "venv/bin/hermes"},
             "after": {"version": "v0.23.5 (2026.9.24) stable", "commit": "a428f5344f777ccafe389c79d5b09384abef1437", "python": "3.14.9",
                       "install_dir": "/home/justin/.hermes/hermes-agent", "launcher_target": ".hermes/bin/hermes"}},
 "installer": {"url": "https://hermes-agent.nousresearch.com/install.sh",
               "sha256": "c73dad4dcf7c9ecadb98578e28cc763d23d7be3fa1b513545319038795493214",
               "args": ["--skip-setup", "--skip-browser", "--skip-computer-use", "--verbose"], "wrapper": "setpriv --no-new-privs", "returncode": 0},
 "issue_73739": {"state": "OPEN", "updated": "2026-07-30", "fix_pr": 73818, "fix_pr_state": "OPEN (not merged)",
                 "fix_commit_in_v0.23.5": False, "mitigation": "tools.tool_search.enabled=true", "reproduced_here": "not tested"},
 "config_set": {"model.provider": "custom", "model.base_url": "http://127.0.0.1:8080/v1", "model.default": "qwen-local",
                "model.api_key": "unset", "model.context_length": 131072, "tools.tool_search.enabled": True,
                "tools.connectors.enabled": False, "telemetry.shared_metrics.enabled": False, "telemetry.shared_metrics.send": False},
 "isolation": {"legacy_unit_moved": True, "cron_jobs_paused": 18, "env_files_discord_commented": 26,
               "openclaw_mcp_disabled": 13, "backup_dir": "/home/justin/.hermes.m13_1_isolation_20261201_152748",
               "restore_script": str(M / "restore_isolation.sh"), "restore_script_executed": False},
 "tests": {
   "T1_first_attempt_before_isolation": {"pass": False, "returncode": 1, "elapsed_s": 1.01,
       "stderr_observed": "Error: Gateway inaccessible: service_identity_unverified (the command runs 'gateway run --replace', not gateway run)",
       "note": "原始檔被重跑覆寫；此處抄自當時的工具輸出"},
   "T1": dict(run("T1"), passed=True, accuracy_note="回覆稱後端為 llama-server，實際為 strata 引擎；model id、port、n_ctx 正確"),
   "T2": dict(run("T2"), compare=json.loads((R / "T2.compare.json").read_text()), format_retries=0),
   "T3": {"passed": True, "hermes_local_terminal_only": run("T3_hermes_local"), "hermes_local_default_tools": run("T3_hermes_local_default_tools"),
          "units_active_enter_timestamp_and_pid_unchanged": True, "ai_llm_profile_after": "iq3s", "failed_units_system_user": [0, 0],
          "daemon_port_while_running": "127.0.0.1:45097", "daemon_idle_exit_at": "2026-12-01T15:53:35+08:00", "hermes_ports_after_exit": 0,
          "other_new_port": "127.0.0.1:6463 屬使用者的 Discord 桌面程式（PID 3913812，15:29:32 啟動），非 Hermes",
          "openclaw_tree_changed_entries": 0, "cron_jobs_run_today": 0, "messaging_platforms_enabled": 0,
          "mem_available_kib": {"before_B": 45311740, "daemon_running": 44670676, "after_idle_exit": 44880340},
          "swap_free_kib": {"before_B": 5905776, "daemon_running": 5780564, "after_idle_exit": 3586668, "cause_of_drop": "未判定"}}},
 "ram_rss_summary_kib": {"daemon_tree_idle": 753740, "daemon_tree_peak": 785632, "daemon_main_idle": 494948, "after_idle_exit": 0},
 "h3_integration_points": {"status": "planned", "m13_3_skill": "h3-studio 唯讀 skill", "audit_jsonl_reserved_fields": ["project", "episode_id", "clip_id"]},
}
res["tests"]["T2"]["passed"] = res["tests"]["T2"]["compare"]["pass"]
(M / "m13_1_result.json").write_text(json.dumps(res, ensure_ascii=False, indent=1))
for k in ("T1", "T2"):
    t = res["tests"][k]; print(k, t["passed"], t["elapsed_s"], t["tok_per_s"])
for k in ("hermes_local_terminal_only", "hermes_local_default_tools"):
    t = res["tests"]["T3"][k]; print(k, t["returncode"], t["elapsed_s"], t["tok_per_s"], t["client_peak_tree_rss_kib"], t["usage"]["provider"])
