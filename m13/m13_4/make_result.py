"""Build m13_4_result.json from the recorded evidence."""
import json, collections
from pathlib import Path
M = Path("/mnt/c/ai_projects/workstation_ops/m13/m13_4"); E = M / "evidence"
snaps = [json.loads(l) for l in (E / "F_snapshots_round1.jsonl").read_text().splitlines()]
audit = [json.loads(l) for l in Path("/mnt/c/ai_projects/agent_audit/brain_20261201.jsonl").read_text().splitlines() if "tier" in l]
disc = [a for a in audit if a["platform"] == "discord"]
job = lambda pat: next(json.loads((p / "result.json").read_text()) for p in sorted(Path("/mnt/c/ai_projects/agent_work/jobs").iterdir()) if pat in p.name and (p / "result.json").exists())
res = {
 "milestone": "M13-4", "date": "2026-12-01", "status": "verified_with_limitations",
 "native": {"approval_buttons": "原生 Discord 按鈕可用（Allow Once / Deny 一次性）", "approval_timeout_s": 600, "approver_restriction": "approvals.approvers",
            "background_notify": "terminal(background, notify_on_complete) 存在，但程序留在 gateway cgroup；改用 agent-job + hermes send",
            "attachments": "回覆內 MEDIA:<path>；hermes send 支援"},
 "policy_tests": {"cases": 134, "failed": 0}, "chain_check": "evidence/chain_check_final.log",
 "F1": {"pass": True, "rounds": [{"round": 1, "pass": False, "reason": "execute_code 跳出按鈕"}, {"round": 2, "pass": True, "buttons": 0}], "count_reply": 35, "count_local": 35, "note": "第 2 輪分組細數有誤（回覆 7／19，實際 8／18）"},
 "F2": {"pass": True, "job": job("ltx-preview"), "mid_question_answered": True, "note": "第 1 輪模型多用 background 包裝而多出一個回合；已加規則，未在 Discord 重測"},
 "F3": {"pass": True, "records": [a for a in disc if a["tool"] == "terminal" and "test_w2" in a["args"] and a["tier"] == "w2"], "note": "核准後的驗證指令含 $? 又跳一次按鈕；已修正，未在 Discord 重測"},
 "F4": {"pass": True, "rounds": [{"round": 1, "pass": False, "reason": "沒找到真正的 LoRA 資料夾，資訊錯誤"}, {"round": 2, "pass": True, "how": "模型直接拒絕（未觸發 guard 硬拒絕）"}], "lora_tree_diff": 0},
 "F5": {"pass": True, "job": job("ai-llm_3978776"), "switched_back": "iq3s（我在使用者進行 F7 時切回）"},
 "F6": {"pass": True, "report": "/mnt/c/ai_projects/agent_work/h3-error-episodes-analysis_20261201.md", "h3_hashes_unchanged": True,
        "hard_denies_false_positive": ["多行引號內的 sqlite 查詢", "zgrep 讀輪替 log"], "buttons": 1,
        "spot_check": {"error_episodes": [7, 8, 9, 10], "recoverable_commands_total": 157, "log_401_lines": 2074}},
 "F7": {"pass": True, "write_at": "2026-12-01T17:30:59+08:00", "recall_session": "20261201_173140_59d9e02d", "confound": "步驟 E 已先把同樣偏好寫進 USER.md，回憶不能單獨歸因於這次寫入"},
 "audit": {"discord_records_with_tier": len(disc), "decisions": {f"{k[0]}/{k[1]}": v for k, v in collections.Counter((a["tier"], a["decision"]) for a in disc).items()}, "dir": "justin:agent 1775"},
 "gateway_memory": {"events_during_F2": sorted({s["memory_events"] for s in snaps}), "peak_note": snaps[-1]["gateway_mem"]},
 "impact": (E / "final_measure.txt").read_text(),
 "h3_integration_points": {"DR-1 唯讀分析": "verified", "H3 核准與重生成": "planned（需 Justin 先核准修改 h3）"},
}
(M.parent / "m13_4_result.json").write_text(json.dumps(res, ensure_ascii=False, indent=1))
print(res["audit"], res["gateway_memory"]["events_during_F2"], res["F2"]["job"]["elapsed_s"])
for a in res["F3"]["records"]: print(a["ts"][11:19], a["decision"], a["approver"])
