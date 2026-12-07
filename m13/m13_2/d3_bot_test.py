"""D3: post one message as the OpenClaw bot mentioning Hermes; tokens stay in memory only."""
import json, os, time, urllib.request, urllib.error, datetime
def htok():
    return [l for l in open(os.path.expanduser("~/.hermes/.env")) if l.startswith("DISCORD_BOT_TOKEN=")][0].split("=", 1)[1].strip().strip("\"'")
def otok():
    return json.load(open(os.path.expanduser("~/.openclaw/openclaw.json")))["channels"]["discord"]["token"]
def api(tok, method, path, body=None):
    r = urllib.request.Request("https://discord.com/api/v10" + path, method=method, data=json.dumps(body).encode() if body else None,
        headers={"Authorization": "Bot " + tok, "User-Agent": "DiscordBot (local-check, 1.0)", "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(r, timeout=20) as x:
            return x.status, json.load(x)
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read() or b"{}")
H, O = htok(), otok()
hid = api(H, "GET", "/users/@me")[1]["id"]; oid = api(O, "GET", "/users/@me")[1]["id"]
res = {"hermes_bot_id": hid, "openclaw_bot_id": oid}
# direct message attempt (Discord normally refuses bot-to-bot DMs)
s, ch = api(O, "POST", "/users/@me/channels", {"recipient_id": hid})
if s == 200:
    s2, m = api(O, "POST", f"/channels/{ch['id']}/messages", {"content": "M13-2 D3 測試（DM），請忽略。"})
    res["dm_attempt"] = {"status": s2, "code": m.get("code"), "message": m.get("message")}
else:
    res["dm_attempt"] = {"status": s, "code": ch.get("code"), "message": ch.get("message")}
# guild channel with an explicit mention
target = None
for g in api(H, "GET", "/users/@me/guilds")[1]:
    for c in api(H, "GET", f"/guilds/{g['id']}/channels")[1]:
        if c.get("type") == 0 and c.get("name") == "test-channel":
            st, m = api(O, "POST", f"/channels/{c['id']}/messages",
                        {"content": f"<@{hid}> M13-2 D3 測試訊息（bot 應被忽略），請回覆 OK。", "allowed_mentions": {"users": [hid]}})
            res.setdefault("post_attempts", []).append({"guild": g["name"], "status": st, "code": m.get("code")})
            if st == 200:
                target = (g["name"], c["id"], m); break
    if target:
        break
if target:
    g, cid, m = target
    res["posted"] = {"guild": g, "channel": "test-channel", "message_id": m["id"], "at": datetime.datetime.now().astimezone().isoformat(),
                     "mentions_hermes": any(u["id"] == hid for u in m.get("mentions", []))}
    st, seen = api(H, "GET", f"/channels/{cid}/messages/{m['id']}")
    res["hermes_can_read_channel"] = st == 200
    time.sleep(120)
    after = api(H, "GET", f"/channels/{cid}/messages?after={m['id']}&limit=50")[1]
    res["messages_after_120s"] = [{"author": x["author"]["username"], "is_hermes": x["author"]["id"] == hid} for x in after]
    res["hermes_replies"] = sum(x["author"]["id"] == hid for x in after)
    res["hermes_reactions_on_test_message"] = (api(H, "GET", f"/channels/{cid}/messages/{m['id']}")[1].get("reactions") or [])
    st, threads = api(H, "GET", f"/channels/{cid}/messages/{m['id']}")
    res["thread_created"] = "thread" in threads
print(json.dumps(res, ensure_ascii=False, indent=1))
