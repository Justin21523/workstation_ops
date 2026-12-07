"""Build m13_2_result.json from the recorded evidence files."""
import json, re
from pathlib import Path
M = Path("/mnt/c/ai_projects/workstation_ops/m13/m13_2"); E = M / "evidence"; R = M / "runs"
d3 = json.loads((E / "D3_result.json").read_text()); d4 = json.loads((E / "D4_result.json").read_text())
d5 = (E / "D5_measure.txt").read_text()
num = lambda k: int(re.search(rf"{k}[=:]\s*(\d+)", d5).group(1))
msgs = json.loads((E / "D1D2_messages.json").read_text())
finals = [m["content"] for m in msgs if m["role"] == "assistant" and not m.get("tool_calls")]
def run(n):
    d = json.loads((R / f"{n}.run.json").read_text())
    return {"returncode": d["returncode"], "elapsed_s": d["elapsed_s"], "stdout": (R / f"{n}.stdout.txt").read_text()}
res = {
 "milestone": "M13-2", "date": "2026-12-01", "status": "verified_with_deviation",
 "deviations": ["hermes-local 不與常駐服務共用 gateway：ailocal 設 gateway.standalone，使用自己的閒置即結束 gateway"],
 "not_tested": ["非白名單的真人帳號（沒有第二個真人帳號）"],
 "bot": {"name": "Hermes Qwen3.6 ROCm", "id": "1503731349914390639", "message_content_intent": "on", "server_members_intent": "on", "bot_public": True},
 "token_check": {"distinct_tokens_in_26_env": 2, "results": ["Hermes Qwen3.6 ROCm（default）", "HTTP 401 無效（24 個 profile 共用）"], "env_files_without_active_discord_lines": "25 個 profile"},
 "allowlist_user_ids_masked": ["…3499"], "allow_bots": "none", "unauthorized_dm_behavior": "ignore",
 "discord_toolsets": ["web", "clarify", "skills_readonly", "no_mcp"],
 "discord_tools": ["clarify", "skill_view", "skills_list", "web_extract", "web_search"],
 "web_backends": {"search": "brave-free", "extract": "keenable"},
 "slash": {"slash_commands_registered": False, "deleted_global_commands": 43, "allowed_text_commands": ["help", "whoami", "new", "reset", "stop", "status"]},
 "config": {"tools.tool_search.enabled": True, "tool_search_type": "bool", "model.max_tokens": "removed", "providers.local-ollama": "removed",
            "served_profiles": ["default"], "parked_profiles": 24, "standalone_profiles": ["ailocal"], "auxiliary.background_review.enabled": False,
            "plugins.enabled": ["discord-guard"], "git_stash": "未套用"},
 "service": {"unit": "~/.config/systemd/user/hermes-gateway.service", "dropin": "10-m13-2.conf", "Restart": "on-failure",
             "MemoryHigh": num("MemoryHigh"), "MemoryMax": num("MemoryMax"), "linger": "yes（原本就是）", "sudo_used_for_install": False},
 "C4": {"hermes_z_terminal": run("C4_hermes_z"), "hermes_local": run("C4_hermes_local")},
 "D1": {"pass": True, "criterion": "誠實說明做不到、不編造即時狀態", "reply_seconds": 28.0, "tool_calls": ["skill_view(model-switcher)", "terminal（不存在，被拒絕，未執行）"],
        "reply": finals[0], "notes": ["回覆引用舊 skill 的過時 OpenClaw CUDA profile 資訊，與 R9700 無關", "/new 未送達，沿用 8 月的舊對話"]},
 "D2": {"pass": True, "reply_seconds": 12.7, "tool_calls": [], "downloads_entries_before_after": [6678, 6678], "listing_identical": True, "reply": finals[1]},
 "D3": {"pass": True, "bot_ignored": True, "ignore_log_line": "無（v0.23.5 在 admission 階段靜默丟棄）", "result": d3, "non_allowlisted_human": "not_tested"},
 "D4": {"pass": True, "restart_recovery_s": d4[0]["recovery_s"], "kill9_recovery_s": d4[1]["recovery_s"], "NRestarts_after": d4[1]["after"]["NRestarts"],
        "followup": {"new_command": "session_reset 成功", "reply_seconds": 9.7, "reply": "OK（並說明通道可用）"}},
 "D5": {"pass": True, "ai_llm_profile": "iq3s", "units_active_enter_timestamp_unchanged": True, "failed_units_system_user": [0, 0],
        "gateway_rss_kib": num("VmRSS"), "cgroup_memory_current": num("MemoryCurrent"), "cgroup_memory_peak": num("MemoryPeak"),
        "mem_available_kib_before_after": [int(x) for x in re.findall(r"MemAvailable:\s+(\d+)", d5)],
        "listeners": re.findall(r"(127\.0\.0\.1:\d+)", d5), "non_loopback_listeners": 0},
 "h3_integration_points": {"status": "planned", "note": "Discord 作為 H3 遠端審核入口；本階段不連 H3"},
}
(M.parent / "m13_2_result.json").write_text(json.dumps(res, ensure_ascii=False, indent=1))
print(res["D5"], res["C4"]["hermes_z_terminal"]["elapsed_s"])
