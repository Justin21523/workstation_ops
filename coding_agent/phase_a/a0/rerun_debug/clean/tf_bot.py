"""tool-factory button listener (M15-1): answers only custom_id 'tf:*' interactions from Justin; everything else is left to Hermes / H3.
Runs with the Hermes venv python (websockets + httpx).  No LLM involved: buttons call `tool-factory outcome` in the background."""
import asyncio
import json
import os
import subprocess
import sys
import time

import httpx
import websockets

sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
import tf_discord  # noqa: E402

FACTORY = os.path.join(os.path.dirname(os.path.realpath(__file__)), "tool-factory")
AM = "/mnt/c/ai_tools/agent_made"
OWNER = tf_discord.owner_id()
TOKEN = tf_discord.token()


def state(name):
    try:
        return json.load(open(f"{AM}/{name}/factory_state.json"))
    except (OSError, ValueError):
        return None


def spawn(name, kind, text=None):
    args = ["/usr/bin/python3", FACTORY, "outcome", name, "--kind", kind]
    if text is not None:
        p = f"/tmp/tf_fb_{name}_{int(time.time())}.txt"
        open(p, "w").write(text)
        args += ["--text-file", p]
    subprocess.run(["systemd-run", "--user", "--collect", "--quiet", f"--unit=tool-factory-{kind}-{name}-{int(time.time())}", *args], check=False,
                   env=dict(os.environ, XDG_RUNTIME_DIR="/run/user/1000", DBUS_SESSION_BUS_ADDRESS="unix:path=/run/user/1000/bus"))


async def reply(client, data, body):
    await client.post(f"https://discord.com/api/v10/interactions/{data['id']}/{data['token']}/callback", json=body)


async def handle(client, data):
    user = data.get("member", {}).get("user", data.get("user", {}))
    cid = str(data.get("data", {}).get("custom_id", ""))
    if not cid.startswith("tf:"):
        return
    if str(user.get("id")) != OWNER:
        await reply(client, data, {"type": 4, "data": {"content": "只有 Justin 可以操作。", "flags": 64}})
        return
    kind, name = cid.split(":", 2)[1:]
    st = state(name)
    msg_id = str(data.get("message", {}).get("id", ""))
    ap = (st or {}).get("approve") or {}
    stale = (not st) or ap.get("status") != "PENDING" or (msg_id and ap.get("message_id") != msg_id and data.get("type") == 3)
    if stale:
        await reply(client, data, {"type": 7, "data": {"content": f"此卡片已失效（{name} 已處理或已封存）。", "embeds": [], "components": []}})
        return
    if data["type"] == 3 and kind == "ok":
        await reply(client, data, {"type": 7, "data": {"content": f"✅ 已核准 {name}，正在註冊與備份…", "components": []}})
        spawn(name, "ok")
    elif data["type"] == 3 and kind == "del":
        await reply(client, data, {"type": 7, "data": {"content": f"🗄️ 封存刪除 {name}…", "components": []}})
        spawn(name, "del")
    elif data["type"] == 3 and kind == "redo":
        await reply(client, data, {"type": 9, "data": {"custom_id": f"tf:fb:{name}", "title": f"Request changes: {name}"[:45], "components": [
            {"type": 1, "components": [{"type": 4, "custom_id": "feedback", "label": "Feedback (one sentence)", "style": 2, "min_length": 3, "max_length": 500, "required": True}]}]}})
    elif data["type"] == 5 and kind == "fb":
        text = data["data"]["components"][0]["components"][0]["value"].strip()
        await reply(client, data, {"type": 7, "data": {"content": f"↩️ 已退回 {name}。意見：{text}\n本地模型修改後會重新測試並再送卡片。", "components": []}})
        spawn(name, "redo", text)


async def run():
    async with httpx.AsyncClient(timeout=15) as client:
        while True:
            try:
                gw = (await client.get("https://discord.com/api/v10/gateway/bot", headers={"Authorization": f"Bot {TOKEN}"})).json()["url"]
                async with websockets.connect(f"{gw}?v=10&encoding=json") as ws:
                    hello = json.loads(await ws.recv())
                    interval = hello["d"]["heartbeat_interval"] / 1000
                    seq = None

                    async def beat():
                        while True:
                            await asyncio.sleep(interval)
                            await ws.send(json.dumps({"op": 1, "d": seq}))
                    hb = asyncio.create_task(beat())
                    await ws.send(json.dumps({"op": 2, "d": {"token": TOKEN, "intents": 0, "properties": {"os": "linux", "browser": "tool-factory", "device": "tool-factory"}}}))
                    try:
                        async for raw in ws:
                            ev = json.loads(raw)
                            if ev.get("s"):
                                seq = ev["s"]
                            if ev.get("t") == "INTERACTION_CREATE":
                                try:
                                    await handle(client, ev["d"])
                                except Exception as exc:
                                    print("handle error", type(exc).__name__, exc, flush=True)
                    finally:
                        hb.cancel()
            except Exception as exc:
                print("gateway error", type(exc).__name__, exc, flush=True)
            await asyncio.sleep(5)


asyncio.run(run())
