"""Inbox copy + DM reply patch, exercised on the real plugin module and the real Discord adapter methods."""
import asyncio, os, types
os.environ["HERMES_HOME"] = os.path.expanduser("~/.hermes")
from hermes_cli.plugins import discover_plugins
discover_plugins()
import hermes_plugins.discord_guard as g
from plugins.platforms.discord.adapter import DiscordAdapter
adapter = object.__new__(DiscordAdapter); adapter._reply_to_mode = "first"
gateway = types.SimpleNamespace(adapters={"discord": adapter}, _is_user_authorized=lambda s: s.user_id == "ok")
dm = types.SimpleNamespace(id=1)
guild = types.SimpleNamespace(id=2, guild=types.SimpleNamespace(id=3))
src_dir = os.path.expanduser("~/.hermes/cache/images"); os.makedirs(src_dir, exist_ok=True)
probe = os.path.join(src_dir, "m13_4b_probe.png"); open(probe, "wb").write(b"\x89PNG probe")
def event(user, media, text="hi"):
    return types.SimpleNamespace(text=text, media_urls=media, source=types.SimpleNamespace(platform=types.SimpleNamespace(value="discord"), user_id=user))
out = g._inbound(event=event("ok", [probe]), gateway=gateway); print("allowed user:", out)
saved = out["text"].split("附件已存到 ")[1].split("，")[0]; print("copied identical:", open(saved, "rb").read() == open(probe, "rb").read()); os.remove(saved)
print("other user:", g._inbound(event=event("no", [probe]), gateway=gateway))
print("outside hermes cache:", g._inbound(event=event("ok", ["/etc/hostname"]), gateway=gateway))
print("slash command:", g._inbound(event=event("ok", [probe], "/new"), gateway=gateway))
print("DM reference:", adapter._reply_reference_for_send("123", dm))
print("guild reference:", adapter._reply_reference_for_send("123", guild))
sent = []
class Channel:
    guild = None
    async def send(self, **kw): sent.append(kw)
asyncio.run(g._NoReply(Channel()).send(content="x", reference="r")); print("proxy send kwargs:", sent)
os.remove(probe)
