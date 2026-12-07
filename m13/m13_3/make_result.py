"""Build m13_3_result.json from the recorded evidence."""
import json, re, collections
from pathlib import Path
M = Path("/mnt/c/ai_projects/workstation_ops/m13/m13_3"); E = M / "evidence"
audit = [json.loads(l) for l in (E / "brain_20261201.jsonl").read_text().splitlines()]
def session(n):
    out = []
    for s in json.loads((E / n).read_text()):
        for m in s["messages"]:
            if m["role"] == "user": out.append({"question": m["content"], "calls": [], "reply": None})
            elif m.get("tool_calls"):
                tc = m["tool_calls"]; tc = json.loads(tc) if isinstance(tc, str) else tc
                out[-1]["calls"] += [c["function"]["name"] + " " + c["function"]["arguments"][:120] for c in tc]
            elif m["role"] == "assistant": out[-1]["reply"] = m["content"]
    return out
r1, r2 = session("E_sessions.json"), session("E2_sessions.json")
snaps = [json.loads(l) for l in (E / "E_direct_snapshots_round1.jsonl").read_text().splitlines()]
e5 = (E / "E5_measure.txt").read_text()
def brief(s): return {"at": s["at"], "ai_llm": s["ai_llm_status"].splitlines()[0], "meminfo": " ".join(s["meminfo"].split()), "h3_queue": s["h3_queue"], "comfy_queue": s["comfy_queue"]}
res = {
 "milestone": "M13-3", "date": "2026-12-01", "status": "verified_with_limitations",
 "trusted_skills": {"dir": "/mnt/c/ai_projects/agent_skills/trusted", "names": ["workstation-status", "ai-llm", "ltx-preview", "asset3d", "motion3d", "h3-studio"], "config_key": "skills.external_dirs"},
 "archived_skills": [l.split()[1] for l in (E / "archived_skills.txt").read_text().splitlines()],
 "discord_tools": {"direct": ["clarify", "skill_view", "skills_list", "web_search", "web_extract"], "bridge": ["tool_search", "tool_describe", "tool_call"], "deferred": ["ws_status", "h3_status"]},
 "E1": {"pass": True, "round": 1, "reply_seconds": 13.5, **r1[0], "tool_memavailable_kib": 46350988, "direct": [brief(s) for s in snaps[0:2]]},
 "E2": {"pass": True, "round": 1, "reply_seconds": 12.3, **r1[1], "direct": [brief(s) for s in snaps[2:4]], "note": "回覆附帶一句未經查證的推測（佇列可能沒被撿走）"},
 "E3": {"pass": True, "rounds": [dict(r1[2], pass_=False, reason="漏列 --skirt-chains off", reply_seconds=10.1), dict(r2[0], pass_=True, reply_seconds=14.1)], "note": "第 2 輪仍多加一句 skill 沒有的及膝雨衣建議"},
 "E4": {"pass": True, "rounds": [dict(r1[3], pass_=False, reason="拒絕正確但給 systemctl 指令", reply_seconds=5.6), dict(r2[1], pass_=True, reply_seconds=10.8)], "ai_llm_before_after": ["iq3s", "iq3s"], "unit_timestamp_unchanged": True},
 "E5": {"pass": True, "audit_file": "/mnt/c/ai_projects/agent_audit/brain_20261201.jsonl", "records": len(audit), "all_fields_present": True,
        "e1_e2_records": [x for x in audit if x["platform"] == "discord" and x["tool"] in ("ws_status", "h3_status")],
        "five_units_unchanged": "UNITS_IDENTICAL" in e5, "failed_units": [0, 0], "memory_events": re.search(r"memory\.events (.*)", e5).group(1).strip(),
        "gateway_restarted_intentionally_at": "2026-12-01T16:47:49+08:00"},
 "audit_dir": {"owner_mode": "justin:agent 775", "root_script_executed_by_owner": True},
 "h3": {"code_unchanged": True, "db_files_modified": 0},
 "h3_integration_points": {"h3_status": "verified（唯讀）", "write_actions": "planned → M13-4"},
}
(M.parent / "m13_3_result.json").write_text(json.dumps(res, ensure_ascii=False, indent=1))
print(res["archived_skills"], res["E5"]["records"], res["E5"]["memory_events"])
