#!/usr/bin/env python3
"""w2d (M17 P1-4): W2 approval daemon.  Runs as user agw2 (systemd: agent-guard-w2.service).  Opens NO TCP/HTTP port: it talks to Discord
through the gateway (outbound only) and to real_gate through the Unix socket /run/agent-guard/w2.sock (0660 agw2:agw2-clients).

Core (W2Core) is Discord-free and unit-tested; DiscordFront is the thin discord.py layer.  Only JUSTIN_DISCORD_ID's clicks count.
Secrets: the bot token comes from the environment (EnvironmentFile=/etc/agent-guard/w2_bot.env) and is never logged or written anywhere."""
import asyncio
import grp
import hashlib
import json
import logging
import os
import re
import struct
import socket
import sys
import time

JUSTIN_ID = int(os.environ.get("W2_OWNER_ID", "1398257678689763499"))
GUILD_ID = int(os.environ.get("W2_GUILD_ID", "1419056518388519054"))
CHANNEL_ID = int(os.environ.get("W2_APPROVALS_CHANNEL_ID", "1581185114606534666"))
SOCK = os.environ.get("W2_SOCK", "/run/agent-guard/w2.sock")
AUDIT_DIR = os.environ.get("W2_AUDIT_DIR", "/mnt/c/ai_projects/agent_audit")
STOP_REQ = os.environ.get("W2_STOP_REQ", "/run/agent-guard/stop.req")
STOP_FLAG = "/var/lib/agent-guard/STOP"
TTL = int(os.environ.get("W2_TTL_S", "300"))
SHOT_DIR = os.environ.get("W2_SHOT_DIR", "/var/lib/agent-guard-w2/shots")
NONCE_RE = re.compile(r"[0-9a-f]{32}")
log = logging.getLogger("w2d")


def audit(rec):
    """journald (stdout) + append-only audit file w2_YYYYMMDD.jsonl (O_APPEND; the audit-lock timer sets chattr +a)."""
    rec = {"ts": round(time.time(), 3), **rec}
    line = json.dumps(rec, ensure_ascii=False)
    log.info("AUDIT %s", line)
    try:
        fd = os.open(os.path.join(AUDIT_DIR, "w2_" + time.strftime("%Y%m%d") + ".jsonl"), os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o664)
        try:
            os.write(fd, (line + "\n").encode())
        finally:
            os.close(fd)
    except OSError as e:
        log.error("audit file write failed: %s", e)


def clean_str(v, n):
    return v[:n] if isinstance(v, str) else ""


class Pending:
    def __init__(self, nonce, req, ahash, ttl=TTL):
        self.nonce, self.req, self.ahash = nonce, req, ahash
        self.fut = asyncio.get_event_loop().create_future()
        self.handle = None          # front-end message handle
        self.delivered = False
        self.expires = time.time() + ttl


class W2Core:
    def __init__(self, front, ttl=None):
        self.front, self.ttl, self.pending = front, ttl or TTL, {}

    @staticmethod
    def action_hash(req):
        return hashlib.sha256(json.dumps([req["action"], req["target"], req["detail"]], ensure_ascii=False).encode()).hexdigest()

    def validate(self, req):
        if not isinstance(req, dict) or not NONCE_RE.fullmatch(str(req.get("nonce", ""))):
            return None
        out = {"action": clean_str(req.get("action"), 100), "target": clean_str(req.get("target"), 300), "detail": clean_str(req.get("detail"), 1400),
               "nonce": req["nonce"]}
        sp = req.get("screenshot_path")
        if isinstance(sp, str):
            out["screenshot_path"] = sp
        return out if out["action"] else None

    async def request(self, raw, peer_uid=None):
        req = self.validate(raw)
        if req is None:
            audit({"event": "w2_bad_request", "peer_uid": peer_uid})
            return {"nonce": str(raw.get("nonce", ""))[:40] if isinstance(raw, dict) else "", "verdict": "deny", "ts": time.time(), "reason": "malformed request"}
        n, ah = req["nonce"], self.action_hash(req)
        p = self.pending.get(n)
        if p is not None and p.ahash != ah:
            audit({"event": "w2_nonce_reuse_different_action", "nonce": n, "peer_uid": peer_uid})
            return {"nonce": n, "verdict": "deny", "ts": time.time(), "reason": "nonce already used for a different action"}
        if p is None:
            p = Pending(n, req, ah, self.ttl)
            self.pending[n] = p
            audit({"event": "w2_request", "nonce": n, "action": req["action"], "target": req["target"], "detail": req["detail"][:300], "peer_uid": peer_uid})
            try:
                p.handle = await self.front.post_card(p)
            except Exception as e:
                audit({"event": "w2_card_post_failed", "nonce": n, "error": type(e).__name__})
                self._decide(p, "deny", "could not post the approval card", None)
            asyncio.ensure_future(self._expire(p))
        verdict, reason = await asyncio.shield(p.fut)
        if verdict == "approve":
            if p.delivered:
                audit({"event": "w2_replay_refused", "nonce": n})
                return {"nonce": n, "verdict": "deny", "ts": time.time(), "reason": "approval already delivered once (replay refused)"}
            p.delivered = True
        audit({"event": "w2_verdict_delivered", "nonce": n, "verdict": verdict})
        return {"nonce": n, "verdict": verdict, "ts": time.time(), "reason": reason}

    def _decide(self, p, verdict, reason, user):
        if p.fut.done():
            return False
        p.fut.set_result((verdict, reason))
        audit({"event": "w2_decision", "nonce": p.nonce, "verdict": verdict, "reason": reason, "by": user})
        return True

    async def _expire(self, p):
        await asyncio.sleep(max(0, p.expires - time.time()))
        if self._decide(p, "deny", "timed out (no answer in 5 minutes)", None):
            try:
                await self.front.finalize(p, "deny", "Timed out → Denied")
            except Exception:
                pass
        await asyncio.sleep(600)              # keep the decision a while so a late retry sees the same answer, then forget the nonce
        self.pending.pop(p.nonce, None)

    async def click(self, nonce, user_id, verdict, message_id=None, channel_id=None):
        """Called by the front-end for a button press.  Returns a short status string."""
        p = self.pending.get(nonce)
        if p is None:
            audit({"event": "w2_click_unknown_nonce", "nonce": nonce[:40], "user": user_id})
            return "unknown"
        if user_id != JUSTIN_ID:
            audit({"event": "w2_click_ignored_not_owner", "nonce": nonce, "user": user_id})
            return "ignored"
        if self.front.expected_message(p) not in (None, message_id) or (channel_id is not None and channel_id != CHANNEL_ID):
            audit({"event": "w2_click_ignored_wrong_message", "nonce": nonce, "user": user_id})
            return "ignored"
        ok = self._decide(p, verdict, "owner pressed " + ("Approve" if verdict == "approve" else "Deny"), user_id)
        if not ok:
            return "already_decided"
        await self.front.finalize(p, verdict, ("Approved by owner" if verdict == "approve" else "Denied by owner"))
        return "ok"


# ------------------------------------------------------------------ unix socket server
async def serve_socket(core, path=SOCK, group="agw2-clients", mode=0o660):
    if os.path.exists(path):
        os.unlink(path)
    srv = await asyncio.start_unix_server(lambda r, w: handle_conn(core, r, w), path=path)
    try:
        os.chmod(path, mode)
        os.chown(path, -1, grp.getgrnam(group).gr_gid)
    except (KeyError, PermissionError) as e:
        log.warning("socket group/mode not applied: %s", e)
    return srv


async def handle_conn(core, r, w):
    try:
        s = w.get_extra_info("socket")
        peer_uid = struct.unpack("3i", s.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize("3i")))[1]
        line = await asyncio.wait_for(r.readline(), 10)
        try:
            raw = json.loads(line)
        except ValueError:
            raw = None
        task = asyncio.ensure_future(core.request(raw, peer_uid))
        eof = asyncio.ensure_future(r.read(1))          # client went away (real_gate polls with timeouts): stop waiting for it, the card stays pending
        done, _ = await asyncio.wait({task, eof}, return_when=asyncio.FIRST_COMPLETED)
        if task not in done:
            task.cancel()
            return
        eof.cancel()
        rep = task.result()
        w.write((json.dumps(rep, ensure_ascii=False) + "\n").encode())
        await w.drain()
    except (asyncio.TimeoutError, ConnectionError, OSError, asyncio.CancelledError):
        pass
    finally:
        try:
            w.close()
        except Exception:
            pass


# ------------------------------------------------------------------ Discord front
class DiscordFront:
    def __init__(self, token):
        import discord
        from discord import app_commands
        self.d, self.token = discord, token
        intents = discord.Intents.default()
        self.client = discord.Client(intents=intents)
        self.tree = app_commands.CommandTree(self.client)
        self.core = None
        self.msgs = {}      # nonce -> discord.Message
        d = discord

        @self.client.event
        async def on_ready():
            await self.tree.sync(guild=d.Object(id=GUILD_ID))
            audit({"event": "w2_ready", "guilds": len(self.client.guilds)})

        @self.client.event
        async def on_interaction(it):
            if it.type != d.InteractionType.component:
                return
            cid = (it.data or {}).get("custom_id", "")
            m = re.fullmatch(r"w2:([0-9a-f]{32}):(a|d)", cid)
            if not m:
                return
            st = await self.core.click(m.group(1), it.user.id, "approve" if m.group(2) == "a" else "deny", it.message.id if it.message else None, it.channel_id)
            if st in ("ignored", "unknown", "already_decided") and not it.response.is_done():
                try:
                    await it.response.defer()         # no visible reaction for anybody else
                except Exception:
                    pass

        @self.tree.command(name="stop", description="Emergency stop: set the agent-guard STOP flag (owner only)", guild=d.Object(id=GUILD_ID))
        async def stop_cmd(it: d.Interaction):
            if it.user.id != JUSTIN_ID:
                audit({"event": "w2_stop_ignored_not_owner", "user": it.user.id})
                await it.response.send_message("Not allowed.", ephemeral=True)
                return
            await it.response.defer(ephemeral=False)
            res = await self.do_stop(it.user.id)
            await it.followup.send(res)

    async def do_stop(self, uid):
        """No sudo here (NoNewPrivileges): drop a request file; a root path unit (agent-guard-w2-stop.path) runs agent-guard-stop.  Clearing stays password-only."""
        existed = os.path.exists(STOP_FLAG)
        try:
            fd = os.open(STOP_REQ, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o640)
            os.write(fd, json.dumps({"ts": time.time(), "by_discord_id": uid}).encode()); os.close(fd)
        except OSError as e:
            audit({"event": "w2_stop_request_failed", "error": str(e)[:100]})
            return f"STOP request could not be filed ({e.strerror}). Run agent-guard-stop on the computer."
        for _ in range(20):
            await asyncio.sleep(0.5)
            if os.path.exists(STOP_FLAG) and not os.path.exists(STOP_REQ):
                audit({"event": "w2_stop_set", "by": uid})
                return "STOP flag is set. All agent tools now refuse. Clear it at the computer with `agent-guard-clear` (needs your password)."
        audit({"event": "w2_stop_not_confirmed", "by": uid, "flag_already_present": existed})
        return "STOP was requested but the flag is not confirmed yet. Check the computer." if not existed else "A STOP flag was already present."

    def expected_message(self, p):
        m = self.msgs.get(p.nonce)
        return m.id if m else None

    def _shot(self, path):
        """Only PNG/JPEG files inside SHOT_DIR, <= 4 MB: the daemon must never be talked into uploading some other file it can read."""
        try:
            rp = os.path.realpath(path)
            if not rp.startswith(os.path.realpath(SHOT_DIR) + os.sep) or os.path.getsize(rp) > 4 * 1024 * 1024:
                return None
            head = open(rp, "rb").read(8)
            return rp if head.startswith(b"\x89PNG") or head[:3] == b"\xff\xd8\xff" else None
        except OSError:
            return None

    async def post_card(self, p):
        d = self.d
        ch = self.client.get_channel(CHANNEL_ID) or await self.client.fetch_channel(CHANNEL_ID)
        exp = int(p.expires)
        e = d.Embed(title="Approval request", colour=0xF0B64A, description=f"**{p.req['action']}**\n{p.req['target']}\n\n{p.req['detail']}"[:3900])
        e.add_field(name="Expires", value=f"<t:{exp}:R> (auto-deny)", inline=True)
        e.add_field(name="Nonce", value=f"`{p.nonce}`", inline=False)
        e.set_footer(text="Only the owner's click counts. Anything else is ignored.")
        view = d.ui.View(timeout=None)
        view.add_item(d.ui.Button(label="Approve", style=d.ButtonStyle.success, custom_id=f"w2:{p.nonce}:a"))
        view.add_item(d.ui.Button(label="Deny", style=d.ButtonStyle.danger, custom_id=f"w2:{p.nonce}:d"))
        files = []
        sp = p.req.get("screenshot_path")
        if sp:
            rp = self._shot(sp)
            if rp:
                files = [d.File(rp, filename="window.png")]
                e.set_image(url="attachment://window.png")
        msg = await ch.send(embed=e, view=view, files=files)
        self.msgs[p.nonce] = msg
        audit({"event": "w2_card_posted", "nonce": p.nonce, "message_id": msg.id})
        return msg.id

    async def finalize(self, p, verdict, text):
        d = self.d
        msg = self.msgs.get(p.nonce)
        if msg is None:
            return
        e = msg.embeds[0] if msg.embeds else d.Embed(title="Approval request")
        e.colour = 0x5FD38D if verdict == "approve" else 0xFF6B6B
        e.title = ("✅ " if verdict == "approve" else "⛔ ") + text
        e.set_footer(text=f"Final: {verdict.upper()} · nonce {p.nonce[:8]}… · {time.strftime('%F %T')}")
        await msg.edit(embed=e, view=None)

    async def run(self):
        await self.client.start(self.token)


async def amain():
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    tok = os.environ.get("W2_BOT_TOKEN", "").strip()
    if not tok:
        print("w2d: W2_BOT_TOKEN missing (EnvironmentFile=/etc/agent-guard/w2_bot.env)", file=sys.stderr)
        sys.exit(78)
    front = DiscordFront(tok)
    core = W2Core(front)
    front.core = core
    await serve_socket(core)
    audit({"event": "w2_start", "sock": SOCK})
    await front.run()


if __name__ == "__main__":
    asyncio.run(amain())
