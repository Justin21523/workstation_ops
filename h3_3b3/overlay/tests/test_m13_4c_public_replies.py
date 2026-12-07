"""M13-4c: h3- slash command replies are visible to the channel; the audit history (actor ids) stays private."""
from __future__ import annotations

import asyncio
import json
from pathlib import Path

import h3_studio.notification_bots as bots
from h3_studio.core.config import AppSettings


def test_command_replies_are_public_except_audit(tmp_path: Path, monkeypatch) -> None:
    settings = AppSettings(
        environment="test", project_root=tmp_path, notification_action_secret="test-secret-m13-4c-32bytes-padding!!",
        discord_enabled=True, discord_bot_token="t", discord_application_id="1", discord_channel_id="2",
        discord_guild_id="3", discord_allowed_user_ids=("42",),
    )
    stop = asyncio.Event()
    names = ("h3-review", "h3-status", "h3-runtime", "h3-recovery", "h3-queue", "h3-audit")
    incoming = [{"op": 10, "d": {"heartbeat_interval": 60000}}, {"op": 0, "t": "READY", "d": {}}] + [
        {"op": 0, "t": "INTERACTION_CREATE", "d": {"id": name, "token": "tok-" + name, "type": 2, "guild_id": "3",
         "member": {"user": {"id": "42"}, "roles": []}, "data": {"name": name}}} for name in names]

    class Socket:
        async def recv(self):
            if incoming:
                return json.dumps(incoming.pop(0))
            stop.set()
            await asyncio.sleep(3600)

        async def send(self, _payload):
            return None

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_exc):
            return False

    posts: dict[str, dict] = {}

    class Response:
        is_success = True

        def json(self):
            return {"url": "wss://example.invalid"}

        def raise_for_status(self):
            return None

    class Client:
        def __init__(self, *_a, **_k):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_exc):
            return False

        async def get(self, *_a, **_k):
            return Response()

        async def put(self, *_a, **_k):
            return Response()

        async def post(self, url, json=None, **_k):
            posts[url] = json
            return Response()

    import websockets

    monkeypatch.setattr(websockets, "connect", lambda *_a, **_k: Socket())
    monkeypatch.setattr(bots.httpx, "AsyncClient", Client)

    async def payload(*_args):
        return {"content": "ok", "flags": 64}

    for function in ("_discord_review_payload", "_discord_status_payload", "_discord_runtime_payload",
                     "_discord_recovery_payload", "_discord_queue_payload", "_discord_audit_payload"):
        monkeypatch.setattr(bots, function, payload)
    asyncio.run(asyncio.wait_for(bots._run_discord_session(settings, stop), timeout=30))

    for name in names:
        defer = next(v for u, v in posts.items() if f"/interactions/{name}/" in u)
        reply = next(v for u, v in posts.items() if u.endswith(f"/tok-{name}"))
        private = name == "h3-audit"
        assert bool(defer.get("data", {}).get("flags")) is private, name
        assert bool(reply.get("flags")) is private, name
