"""List (and with --clear-openclaw, remove) Discord application commands. Tokens stay in memory; nothing prints them.
Usage: discord_commands.py list <outfile> | clear-openclaw <outfile>"""
import json, re, sys, time, urllib.request
H = "/home/justin"; API = "https://discord.com/api/v10"
def call(token, method, path, body=None):
    for attempt in range(5):
        r = urllib.request.Request(API + path, method=method, data=None if body is None else json.dumps(body).encode(),
                                   headers={"Authorization": "Bot " + token, "User-Agent": "DiscordBot (local, 1.0)", "Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(r, timeout=30) as resp:
                data = resp.read(); return resp.status, (json.loads(data) if data else None)
        except urllib.error.HTTPError as e:
            if e.code == 429: time.sleep(float(e.headers.get("Retry-After", 3)) + 1); continue
            return e.code, None
    return 429, None
def hermes_token():
    return re.findall(r"^DISCORD_BOT_TOKEN=(.*)$", open(f"{H}/.hermes/.env").read(), re.M)[-1].strip().strip("\"'")
def openclaw_tokens():
    found = []
    def walk(node, path):
        if isinstance(node, dict):
            for k, v in node.items(): walk(v, path + [k])
        elif isinstance(node, list):
            for i, v in enumerate(node): walk(v, path + [str(i)])
        elif isinstance(node, str) and "discord" in ".".join(path).lower() and re.fullmatch(r"[\w-]{23,}\.[\w-]{6}\.[\w-]{27,}", node):
            found.append((".".join(path[:-1]), node))
    walk(json.load(open(f"{H}/.openclaw/openclaw.json")), [])
    return found
mode, out = sys.argv[1], sys.argv[2]
bots, seen = [("hermes", hermes_token())] + openclaw_tokens(), set()
report = []
for label, token in bots:
    status, me = call(token, "GET", "/oauth2/applications/@me")
    if status != 200: report.append({"source": label, "token_status": status}); continue
    app = me["id"]
    if app in seen: continue
    seen.add(app)
    entry = {"source": label, "application_id": app, "name": me.get("name")}
    s, cmds = call(token, "GET", f"/applications/{app}/commands"); entry["global_status"] = s; entry["global"] = cmds
    s, guilds = call(token, "GET", "/users/@me/guilds"); entry["guild_commands"] = []
    for g in guilds or []:
        s, gc = call(token, "GET", f"/applications/{app}/guilds/{g['id']}/commands")
        entry["guild_commands"].append({"guild_id": g["id"], "guild": g["name"], "status": s, "commands": gc})
    if mode == "clear-openclaw" and app != "1503731349914390639":
        entry["cleared"] = []
        if entry["global"]:
            s, left = call(token, "PUT", f"/applications/{app}/commands", []); s2, after = call(token, "GET", f"/applications/{app}/commands")
            entry["cleared"].append({"scope": "global", "put_status": s, "remaining": len(after or [])})
    report.append(entry)
with open(out, "x") as f: json.dump(report, f, ensure_ascii=False, indent=1)
for e in report:
    if "application_id" not in e: print(e); continue
    print(e["source"], "app…" + e["application_id"][-6:], e["name"], "| global", len(e["global"] or []), [c["name"] for c in e["global"] or []][:60])
    for g in e["guild_commands"]:
        if g["commands"]: print("   guild", g["guild"], [c["name"] for c in g["commands"]])
    if "cleared" in e: print("   cleared:", e["cleared"])
