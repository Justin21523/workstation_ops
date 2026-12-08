"""Tiny Discord REST helper for the workstation tools (Hermes bot, Justin's DM only).  Never prints or logs the token."""
import json
import re
import urllib.error
import urllib.request

ENV = "/home/justin/.hermes/.env"
API = "https://discord.com/api/v10"
_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def _env(key):
    val = None
    for line in open(ENV, encoding="utf-8"):
        m = re.match(rf"^\s*(?:export\s+)?{key}=(.*)$", line.rstrip("\n"))
        if m:
            val = m.group(1).strip().strip('"').strip("'")
    return val


def token():
    t = _env("DISCORD_BOT_TOKEN")
    if not t:
        raise RuntimeError("no DISCORD_BOT_TOKEN")
    return t


def owner_id():
    ids = [x.strip() for x in (_env("DISCORD_ALLOWED_USERS") or "").split(",") if x.strip()]
    if len(ids) != 1:
        raise RuntimeError(f"expected exactly one DISCORD_ALLOWED_USERS entry, found {len(ids)}")
    return ids[0]


def call(method, path, body=None, tok=None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(API + path, data=data, method=method, headers={
        "Authorization": f"Bot {tok or token()}", "Content-Type": "application/json", "User-Agent": "DiscordBot (workstation-tools, 1.0)"})
    try:
        with _OPENER.open(req, timeout=20) as r:
            raw = r.read()
            return r.status, (json.loads(raw) if raw else None)
    except urllib.error.HTTPError as e:
        raw = e.read().decode("utf-8", "replace")
        try:
            return e.code, json.loads(raw)
        except ValueError:
            return e.code, raw[:300]


def dm_channel():
    st, ch = call("POST", "/users/@me/channels", {"recipient_id": owner_id()})
    if st != 200 or ch.get("type") != 1:
        raise RuntimeError(f"cannot open DM channel: http {st}")
    return ch["id"]


def send_dm(content=None, embeds=None, components=None):
    """-> (http status, message dict).  Always Justin's DM channel (type 1), never a guild channel."""
    chan = dm_channel()
    body = {k: v for k, v in (("content", content), ("embeds", embeds), ("components", components)) if v}
    st, msg = call("POST", f"/channels/{chan}/messages", body)
    return st, msg
