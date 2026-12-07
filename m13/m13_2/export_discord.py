"""Read-only: dump the Discord DM sessions started after the service start (messages, tool calls, tool list)."""
import json, os, sqlite3, sys, datetime
c = sqlite3.connect(f"file:{os.path.expanduser('~/.hermes/state.db')}?mode=ro", uri=True); c.row_factory = sqlite3.Row
since = datetime.datetime.fromisoformat(sys.argv[1]).timestamp()
mc = [r[1] for r in c.execute("pragma table_info(messages)")]
out = []
for s in c.execute("select * from sessions where source='discord' and id in (select distinct session_id from messages where timestamp>=?)", (since,)):
    msgs = [dict(m) for m in c.execute("select * from messages where session_id=? order by id", (s["id"],))]
    keep = ("role", "content", "tool_calls", "tool_name", "timestamp", "active")
    out.append({"session": s["id"][:12], "started_at": s["started_at"], "tool_call_count": s["tool_call_count"], "message_count": s["message_count"],
                "system_prompt_has_hint": "這個 Discord 入口只有" in (s["system_prompt"] or ""),
                "messages": [{k: m.get(k) for k in keep if k in m} for m in msgs]})
json.dump(out, sys.stdout, ensure_ascii=False, indent=1)
