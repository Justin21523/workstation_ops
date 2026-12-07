"""H3-0 A4: dry-run preview of the Discord notification card (embed JSON + buttons); nothing is sent.
usage: h3_0_preview.py <candidate_id> [<candidate_id> ...]   (run with the H3 venv python)"""
import asyncio, json, sys, uuid
from h3_studio.core.config import AppSettings
from h3_studio.db.models import NotificationEvent
import h3_studio.notification_channels as nc

settings = AppSettings(environment="test", discord_enabled=True, discord_bot_token="preview", discord_channel_id="1", notification_action_secret="preview-secret-0123456789abcdef-pad")
out = []
for cid in sys.argv[1:]:
    ev = NotificationEvent(id=uuid.uuid4(), event_key=f"preview-{cid}", event_type="QC_COMPLETE", severity="INFO", title="Automatic QC", body="preview", target_json={"candidate_id": cid})
    payload, media, filename = asyncio.run(nc.build_discord_message(ev, settings))
    for row in payload.get("components", []):
        for b in row["components"]:
            b["custom_id"] = b["custom_id"].split(":")[0] + ":" + b["custom_id"].split(":")[1] + ":<token>"
    out.append({"candidate_id": cid, "video_attached": media is not None, "video_bytes": len(media or b""), "payload": payload})
print(json.dumps(out, ensure_ascii=False, indent=1))
