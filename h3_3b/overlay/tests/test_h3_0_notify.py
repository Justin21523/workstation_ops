"""H3-0: Discord notification card fixes (Media from ffprobe, Expected Ending placeholders, Eligible Actions buttons) and the test-run gate."""
from __future__ import annotations

import asyncio
import json
import shutil
import subprocess
import time
import uuid
from pathlib import Path

import pytest

import h3_studio.notification_channels as nc
from h3_studio.core.config import AppSettings
from h3_studio.db.models import NotificationEvent

SECRET = "test-secret"


def _event(**target) -> NotificationEvent:
    return NotificationEvent(id=uuid.uuid4(), event_key="k", event_type="QC_COMPLETE", severity="INFO", title="t", body="b",
                             target_json={"candidate_id": str(uuid.uuid4()), **target})


def _labels(rows) -> list[str]:
    return [b["label"] for row in rows for b in row["components"]]


def test_media_summary_prefers_ffprobe_and_never_prints_none() -> None:
    media = {"duration_sec": None, "output_metadata": {"video_artifact": {"metadata": {"metadata": {"width": 640, "height": 360, "fps": 24.0, "duration": 5.0}}}}}
    probed = {"width": 736, "height": 416, "fps": 24.0, "duration_sec": 5.17, "video_codec": "h264", "audio_codec": "aac", "sample_rate": 48000}
    text = nc._media_summary(media, probed)
    assert text == "736x416 · 24.0 fps · 5.17 s · h264/aac · 48000 Hz"
    fallback = nc._media_summary(media, {})
    assert fallback == "640x360 · 24.0 fps · 5.0 s"
    for value in (text, fallback, nc._media_summary({}, {})):
        assert "None" not in value and "?" not in value
    assert nc._media_summary({}, {}).startswith("—")


@pytest.mark.skipif(shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None, reason="ffmpeg not installed")
def test_probe_media_reads_real_stream_values(tmp_path: Path) -> None:
    clip = tmp_path / "t.mp4"
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc=size=320x176:rate=24:duration=2", "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000:duration=2",
                    "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", str(clip)], check=True)
    info = nc._probe_media(clip.read_bytes())
    assert (info["width"], info["height"]) == (320, 176)
    assert info["fps"] == 24.0 and info["sample_rate"] == 48000 and info["audio_codec"] == "aac" and info["video_codec"] == "h264"
    assert 1.5 < info["duration_sec"] < 2.5
    assert nc._probe_media(b"not a video") == {}


def test_expected_ending_placeholders_show_not_set() -> None:
    for state in ({}, None, {"description": "x"}, {"description": " "}, {"description": "TBD"}, {"description": None}):
        assert nc._ending_text(state) == "—（未設定）"
    assert nc._ending_text({"description": "Luca stands still."}) == "Luca stands still."
    assert nc._ending_text({"summary": "Both walk away."}) == "Both walk away."


def test_rejected_card_offers_eligible_actions_only() -> None:
    card = {"candidate": {"status": "REJECTED"}, "clip": {"clip_index": 1}, "canonical": False,
            "eligibility": {"approve": {"eligible": False}, "reroll": {"eligible": True}, "rewrite": {"eligible": True},
                            "speaker_fix": {"eligible": False}, "infrastructure_retry": {"eligible": False}}}
    rows = nc._discord_components(_event(), SECRET, card=card)
    labels = _labels(rows)
    assert labels == ["✗ Rejected", "Reroll", "Rewrite", "Acknowledge"]
    assert rows[0]["components"][0]["disabled"] is True
    assert all(b["custom_id"].startswith("h3:") for b in rows[0]["components"])
    ids = {b["custom_id"].split(":")[1] for b in rows[0]["components"]}
    assert {"reroll", "rewrite"} <= ids


def test_rejected_without_eligibility_keeps_two_buttons() -> None:
    rows = nc._discord_components(_event(), SECRET, card={"candidate": {"status": "REJECTED"}, "clip": {"clip_index": 1}, "canonical": False})
    assert _labels(rows) == ["✗ Rejected", "Acknowledge"]


def test_failed_card_shows_retry_only_when_eligible() -> None:
    eligible = {"candidate": {"status": "FAILED"}, "clip": {"clip_index": 1}, "eligibility": {"infrastructure_retry": {"eligible": True}}}
    assert _labels(nc._discord_components(_event(), SECRET, card=eligible)) == ["Retry Render", "Acknowledge"]
    blocked = {"candidate": {"status": "FAILED"}, "clip": {"clip_index": 1}, "eligibility": {"infrastructure_retry": {"eligible": False}}}
    assert _labels(nc._discord_components(_event(), SECRET, card=blocked)) == ["Acknowledge"]


def test_active_review_hides_ineligible_buttons() -> None:
    card = {"candidate": {"status": "REVIEW_PENDING"}, "clip": {"clip_index": 2}, "canonical": False,
            "eligibility": {"approve": {"eligible": False}, "reroll": {"eligible": True}, "rewrite": {"eligible": True}, "speaker_fix": {"eligible": False}}}
    labels = _labels(nc._discord_components(_event(), SECRET, card=card))
    assert "Approve & Continue" not in labels and "Speaker Fix" not in labels
    assert "Reroll" in labels and "Rewrite" in labels and "Reject" in labels
    # no eligibility answer: old behaviour (buttons present, disabled where the old defaults said so)
    old = _labels(nc._discord_components(_event(), SECRET, card={"candidate": {"status": "REVIEW_PENDING"}, "clip": {"clip_index": 2}, "canonical": False}))
    assert "Approve & Continue" in old and "Reroll" in old


def test_test_run_flag_env_target_and_expiry(tmp_path: Path, monkeypatch) -> None:
    flag = tmp_path / "test_run.flag"
    monkeypatch.setattr(nc, "TEST_RUN_FLAG", flag)
    monkeypatch.delenv("H3_TEST_RUN", raising=False)
    event = _event()
    assert nc.is_test_run(event) is False
    flag.write_text(json.dumps({"until_epoch": time.time() + 600}))
    assert nc.is_test_run(event) is True
    flag.write_text(json.dumps({"until_epoch": time.time() - 1}))
    assert nc.is_test_run(event) is False
    flag.write_text("garbage")
    assert nc.is_test_run(event) is False
    assert nc.is_test_run(_event(test_run=True)) is True
    monkeypatch.setenv("H3_TEST_RUN", "1")
    assert nc.is_test_run(event) is True


def test_test_run_flag_clip_filter(tmp_path: Path, monkeypatch) -> None:
    flag = tmp_path / "f.flag"
    monkeypatch.setattr(nc, "TEST_RUN_FLAG", flag)
    monkeypatch.delenv("H3_TEST_RUN", raising=False)
    clip = uuid.uuid4()
    flag.write_text(json.dumps({"until_epoch": time.time() + 600, "clip_ids": [str(clip)]}))
    mine, other = _event(), _event()
    mine.clip_id, other.clip_id = clip, uuid.uuid4()
    assert nc.is_test_run(mine) is True and nc.is_test_run(other) is False


def test_send_discord_skips_test_run_without_touching_discord(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(nc, "TEST_RUN_FLAG", tmp_path / "none")
    settings = AppSettings(database_url=f"sqlite:///{(tmp_path / 'x.db').as_posix()}", environment="test", project_root=tmp_path,
                           discord_enabled=True, discord_bot_token="t", discord_channel_id="1", notification_action_secret="s" * 32)

    async def boom(*a, **k):
        raise AssertionError("a test run must not build or send a Discord message")

    monkeypatch.setattr(nc, "build_discord_message", boom)
    assert asyncio.run(nc.send_discord(_event(test_run=True), settings)) is None
