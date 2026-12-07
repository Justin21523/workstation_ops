#!/usr/bin/python3
"""Delete ONLY the messages listed in evidence/leaked_discord_139.json (author-bot token; never printed)."""
import hashlib, json, re, sys, time, urllib.request, urllib.error
from pathlib import Path
EV = Path("/mnt/c/ai_projects/workstation_ops/h3_3c_closure/evidence")
lst = json.load(open(EV / "leaked_discord_139.json"))
def env_val(path, key):
    val = None
    for line in open(path):
        m = re.match(rf"^\s*(?:export\s+)?{key}=(.*)$", line.rstrip("\n"))
        if m: val = m.group(1).strip().strip('"').strip("'")
    return val
tok = env_val("/etc/h3-studio/h3-studio.env", "H3_STUDIO_DISCORD_BOT_TOKEN")
hermes = env_val("/home/justin/.hermes/.env", "DISCORD_BOT_TOKEN")
same = bool(tok) and tok == hermes
print("H3 effective token == Hermes bot token:", same, flush=True)
H = {"Authorization": f"Bot {tok}", "User-Agent": "DiscordBot (local-cleanup, 1.0)"}
opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
res = {"deleted": [], "already_gone": [], "failed": []}
def delete(cid, mid):
    for attempt in range(8):
        req = urllib.request.Request(f"https://discord.com/api/v10/channels/{cid}/messages/{mid}", method="DELETE", headers=H)
        try:
            with opener.open(req, timeout=20) as r:
                return r.status, None
        except urllib.error.HTTPError as e:
            body = e.read().decode("utf-8", "replace")
            if e.code == 429:
                try: wait = float(json.loads(body).get("retry_after", 1.5))
                except Exception: wait = 2.0
                time.sleep(wait + 0.3); continue
            return e.code, body[:200]
        except Exception as e:
            time.sleep(2 ** attempt * 0.5); last = str(e)
    return -1, "retries exhausted"
for i, it in enumerate(lst["items"], 1):
    st, body = delete(it["channel_id"], it["message_id"])
    rec = {"delivery_id": it["delivery_id"], "message_id": it["message_id"], "http": st}
    if st in (200, 204): res["deleted"].append(rec)
    elif st == 404: res["already_gone"].append(rec)
    else:
        rec["error"] = body; res["failed"].append(rec)
        if st in (401, 403) and i == 1:
            print("auth/permission failure on first message, abort", st, body); break
    time.sleep(0.35)
    if i % 20 == 0: print(f"  {i}/{len(lst['items'])} deleted={len(res['deleted'])} gone={len(res['already_gone'])} failed={len(res['failed'])}", flush=True)
out = {"ts": time.strftime("%Y-%m-%d %H:%M:%S"), "list_count": len(lst["items"]), "token_same_as_hermes": same, **{k: len(v) for k, v in res.items()}, "detail": res}
json.dump(out, open(EV / "leaked_discord_delete_result.json", "w"), indent=1)
print({k: out[k] for k in ("list_count", "deleted", "already_gone", "failed")})
