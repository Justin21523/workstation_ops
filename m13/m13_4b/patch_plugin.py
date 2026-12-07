"""M13-4b edits to agent-job, discord-guard, SOUL.md and two skills (exact-match replacements, once only)."""
import os
HOME = os.path.expanduser("~")


def edit(path, pairs):
    s = open(path).read()
    for a, b in pairs:
        assert s.count(a) == 1, (path, a[:60], s.count(a))
        s = s.replace(a, b)
    open(path, "w").write(s)
    print("edited", path)


edit("/mnt/c/ai_tools/agent/agent-job", [
    ('''  agent-job status <job_id>
''', '''  agent-job status <job_id>
  agent-job cancel <job_id>     stop a waiting or running job (work already queued in ComfyUI may still finish)
'''),
    ('''def main():''', '''def cancel(job_id):
    job_dir = os.path.join(JOBS, job_id)
    if not os.path.isfile(os.path.join(job_dir, "job.json")):
        sys.exit("找不到這個工作")
    result = os.path.join(job_dir, "result.json")
    if os.path.exists(result):
        sys.exit("這個工作已經結束，不需要取消")
    unit = f"agent-job-{job_id}.service"
    if subprocess.run(["systemctl", "--user", "is-active", "--quiet", unit]).returncode:
        sys.exit("這個工作目前沒有在執行（可能異常中斷），沒有東西可取消")
    done = subprocess.run(["systemctl", "--user", "stop", unit], capture_output=True, text=True, timeout=120)
    if done.returncode:
        sys.exit(f"取消失敗: {done.stderr.strip()}")
    job = json.load(open(os.path.join(job_dir, "job.json")))
    with open(result, "w") as f:
        json.dump({**job, "returncode": "cancelled", "finished": time.strftime("%F %T")}, f, ensure_ascii=False, indent=1)
    note = "" if job["argv"][0] == "ai-llm" else "\\n注意：已送進 ComfyUI 佇列的那一段可能仍會跑完。"
    print(f"已取消背景工作 {job_id}{note}")


def main():'''),
    ('''    elif args[0] == "status" and''', '''    elif args[0] == "cancel" and len(args) == 2 and re.fullmatch(r"[A-Za-z0-9_-]+", args[1]):
        cancel(args[1])
    elif args[0] == "status" and'''),
])

edit(f"{HOME}/.hermes/plugins/discord-guard/__init__.py", [
    ('''4. Audit: one JSON line per tool call or decision in /mnt/c/ai_projects/agent_audit/brain_YYYYMMDD.jsonl.
''', '''4. Audit: one JSON line per tool call or decision in /mnt/c/ai_projects/agent_audit/brain_YYYYMMDD.jsonl.
5. M13-4b: attachments from the allow-listed user are copied to agent_work/inbox/; direct messages are sent
   without the "reply" quote (server channels keep it).
'''),
    ('import re\nimport threading\n', 'import re\nimport shutil\nimport threading\n'),
    ('''AUDIT_DIR = "/mnt/c/ai_projects/agent_audit"
''', '''AUDIT_DIR = "/mnt/c/ai_projects/agent_audit"
INBOX = "/mnt/c/ai_projects/agent_work/inbox"
INBOX_TYPES = (".png", ".jpg", ".jpeg", ".webp", ".gif", ".mp4", ".mov", ".webm", ".mkv", ".wav", ".mp3", ".m4a",
               ".ogg", ".pdf", ".txt", ".md", ".csv", ".json")
INBOX_LIMIT = 200 * 1024 * 1024
'''),
    ('''def _gated():
    platform = get_session_env("HERMES_SESSION_PLATFORM", "").lower()
    if platform in LOCAL_PLATFORMS:
''', '''def _gated():
    """Everything except the local CLI is gated. Cron runs carry an empty platform: they are gated by their own flag."""
    if get_session_env("HERMES_CRON_SESSION", "").strip().lower() not in ("", "0", "false", "no", "off"):
        return True
    platform = get_session_env("HERMES_SESSION_PLATFORM", "").lower()
    if platform in LOCAL_PLATFORMS:
'''),
    ('''    data = {"command": redact_approval_display(display), "pattern_key": key, "pattern_keys": [key],
            "description": f"W2 需要你核准：{reason}"[:280], "allow_permanent": False, "allow_session": False}''',
     '''    data = {"command": redact_approval_display(display), "pattern_key": key, "pattern_keys": [key],
            "description": f"W2 需要你核准：{reason}"[:280], "allow_permanent": False, "allow_session": False}'''),
    ('''            decision, approver = _ask(display, reason, tool_call_id or str(id(args)))''',
     '''            explained = f"{policy.describe(tool_name, args)}。\\n（判定：{reason}）"
            decision, approver = _ask(display, explained, tool_call_id or str(id(args)))'''),
    ('''def _patch_native_guards():''', '''def _save_attachments(event):
    """Copy this message's cached attachments into the inbox -> list of new paths."""
    saved = []
    for index, source in enumerate(getattr(event, "media_urls", None) or []):
        source = str(source)
        if not os.path.isabs(source) or not os.path.isfile(source) or policy.is_secret(policy.real(source)):
            continue
        # only files Hermes itself downloaded
        if not policy.real(source).startswith(os.path.join(os.path.realpath(os.path.expanduser("~/.hermes")), "")):
            continue
        name = re.sub(r"[^\\w.-]+", "_", os.path.basename(source))[-80:].lstrip(".")
        if not name.lower().endswith(INBOX_TYPES) or os.path.getsize(source) > INBOX_LIMIT:
            continue
        os.makedirs(INBOX, exist_ok=True)
        target = os.path.join(INBOX, f"{datetime.datetime.now():%Y%m%d_%H%M%S}_{index}_{name}")
        with open(source, "rb") as src, open(target, "xb") as dst:
            shutil.copyfileobj(src, dst)
        saved.append(target)
    return saved


class _NoReply:
    """A channel whose send() drops the reply reference."""

    def __init__(self, channel):
        self._channel = channel

    def __getattr__(self, name):
        return getattr(self._channel, name)

    async def send(self, *args, **kwargs):
        kwargs.pop("reference", None)
        return await self._channel.send(*args, **kwargs)


def _plain_direct_messages(gateway):
    """Hermes only has a global reply_to_mode: drop the quote when the channel has no guild (a direct message)."""
    for adapter in list((getattr(gateway, "adapters", None) or {}).values()):
        if not hasattr(adapter, "_reply_reference_for_send") or getattr(adapter, "_m13_dm_plain", False):
            continue
        reference, overflow = adapter._reply_reference_for_send, adapter._edit_overflow_split

        def reply_reference(reply_to, channel, _original=reference):
            return None if getattr(channel, "guild", None) is None else _original(reply_to, channel)

        async def overflow_split(channel, msg, message_id, content, _original=overflow):
            target = _NoReply(channel) if getattr(channel, "guild", None) is None else channel
            return await _original(target, msg, message_id, content)

        adapter._reply_reference_for_send, adapter._edit_overflow_split = reply_reference, overflow_split
        adapter._m13_dm_plain = True
        logger.warning("discord-guard: direct messages are sent without a reply quote")


def _inbound(event=None, gateway=None, **_kwargs):
    try:
        _plain_direct_messages(gateway)
        source = getattr(event, "source", None)
        if source is None or getattr(source.platform, "value", "") != "discord" or not getattr(event, "media_urls", None):
            return None
        if not gateway._is_user_authorized(source):  # this hook runs before Hermes' own check
            return None
        text = event.text or ""
        if text.lstrip().startswith("/"):
            return None
        saved = _save_attachments(event)
        if not saved:
            return None
        _write({"platform": "discord", "user_id": _mask(source.user_id), "tool": "inbox_copy",
                "args": json.dumps(saved, ensure_ascii=False)[:300], "ok": True, "tier": "auto", "decision": "auto"})
        note = "\\n".join(f"[附件已存到 {p}，可直接當成指令的輸入檔]" for p in saved)
        return {"action": "rewrite", "text": f"{text}\\n\\n{note}".strip()}
    except Exception:  # never block the message because of a convenience feature
        logger.warning("discord-guard inbound hook failed", exc_info=True)
        return None


def _patch_native_guards():'''),
    ('''    ctx.register_hook("transform_llm_output", _strip_secret_media)''', '''    ctx.register_hook("transform_llm_output", _strip_secret_media)
    ctx.register_hook("pre_gateway_dispatch", _inbound)'''),
])

soul = f"{HOME}/.hermes/SOUL.md"
edit(soul, [
    ('- 路徑一律寫絕對路徑；一次一個簡單指令，少用變數、`$(...)`、heredoc。\n',
     '- 路徑一律寫絕對路徑；可以用多行指令、變數、`$(...)`、簡單的 for 迴圈；不要用 heredoc、反引號、while、if。\n'
     '- 計數、加總、比較一律用指令算（`wc`、`awk`、`sqlite3 -readonly`），不准心算；回答數字時附上算法來源（用了什麼指令）。\n'
     '- `agent_work` 與 `/tmp` 裡可以直接新增、覆寫、刪除、搬移；`ltx_previews`、`assets3d`、`motions` 是使用者的作品，新增可直接做，刪除或覆寫會跳按鈕。\n'
     '- 網路唯讀查詢用 `web_search`、`web_extract` 或 `curl -s <網址>`。\n'
     '- Discord 傳來的附件會自動存到 `/mnt/c/ai_projects/agent_work/inbox/`，訊息裡會附路徑，直接拿來當 `--image`、`--clip`。\n'),
    ('- 唯讀查詢（找檔案、數數量、看內容）用 `search_files`、`read_file` 或終端唯讀指令；不要用 `execute_code`（每次都要使用者按按鈕）。\n',
     '- 唯讀查詢（找檔案、數數量、看內容）用 `search_files`、`read_file`、終端唯讀指令或只讀檔與計算的 `execute_code`（只用標準函式庫、不用 subprocess、寫檔只寫字面絕對路徑到 agent_work 時不用按按鈕）。\n'),
])

edit("/mnt/c/ai_projects/agent_skills/trusted/asset3d/SKILL.md", [
    ('完整說明：', '''## 從 Discord 附圖做角色
附件路徑在訊息裡（`agent_work/inbox/...`）。`--prompt` 用英文簡短描述圖中角色，`--image` 用那個路徑，`--name` 用使用者指定的名稱：
```bash
agent-job -- asset3d --prompt "a cartoon girl character, full body" --image /mnt/c/ai_projects/agent_work/inbox/<檔名>.png --name <名稱>
```
取消排隊或執行中的工作：`agent-job cancel <job_id>`。

完整說明：'''),
])
edit("/mnt/c/ai_projects/agent_skills/trusted/ltx-preview/SKILL.md", [
    ('## 常用寫法', '''Discord 附件在 `agent_work/inbox/`，可直接當 `--image` 或 `--clip`。取消工作：`agent-job cancel <job_id>`。

## 常用寫法'''),
])
