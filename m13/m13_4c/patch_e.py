def edit(p, pairs):
    s = open(p).read()
    for a, b in pairs:
        assert s.count(a) == 1, (p, a[:70], s.count(a))
        s = s.replace(a, b)
    open(p, "w").write(s)
    print("edited", p)
H = "/home/justin/.hermes"
# 1. restart H3 without sudo: the service runs as justin with Restart=always
p = "/mnt/c/ai_tools/agent/h3-apply-patch"
s = open(p).read()
a = s.index("def restart():"); b = s.index("def idle():")
new = '''def healthy():
    try:
        return bool(api("/health", timeout=3).get("status"))
    except Exception:
        return False


def main_pid():
    return int(run(["systemctl", "show", "-p", "MainPID", "--value", "h3-studio"], timeout=20)[1] or 0)


def restart():
    """No sudo needed: h3-studio runs as this user with Restart=always, so stopping its process restarts it."""
    old = main_pid()
    if old:
        try:
            with open(f"/proc/{old}/cmdline", "rb") as f:
                if b"h3_studio.main:app" not in f.read():
                    print(f"pid {old} 不是 H3，拒絕停止")
                    return False
            os.kill(old, signal.SIGINT)
            for _ in range(40):
                if not os.path.exists(f"/proc/{old}"):
                    break
                time.sleep(1)
            else:
                os.kill(old, signal.SIGKILL)
        except ProcessLookupError:
            pass
        except OSError as exc:
            print(f"無法停止 H3 程序: {exc}")
            return False
    for _ in range(60):
        if main_pid() not in (0, old) and healthy():
            return True
        time.sleep(2)
    return False


'''
s = s[:a] + new + s[b:]
open(p, "w").write(s)
edit(p, [
    ("import shutil\nimport sqlite3\n", "import shutil\nimport signal\nimport sqlite3\n"),
    ('''        healthy = restart()
        die(f"{why}；已還原原本的檔案，h3-studio {'正常' if healthy else '沒有恢復，請查 journalctl -u h3-studio'}")''',
     '''        ok = restart() or healthy()
        die(f"{why}；已還原原本的檔案，h3-studio {'正常' if ok else '沒有回應，請查 /var/log/h3-studio/backend.log'}")'''),
])
d = "/mnt/c/ai_tools/agent/h3-patches/m13_4c/SUMMARY.txt"
edit(d, [("套用後重啟 h3-studio（約 10 秒中斷）；失敗會自動還原。", "套用後重啟 h3-studio（停止它的程序，由 systemd 自動拉起，約 10 秒中斷，不用 sudo）；失敗會自動還原。")])
# 2. a model reply must not contain a job completion report that no job produced
edit(f"{H}/plugins/discord-guard/__init__.py", [
    ('''def _strip_secret_media(response_text="", **_kwargs):''', '''JOBS = "/mnt/c/ai_projects/agent_work/jobs"
REPORT = re.compile(r"(✅\\s*成功|❌\\s*失敗)\\s*[：:]")


def _drop_invented_reports(text):
    """The job system's notices end up in the chat history and the model sometimes writes one itself.
    A report naming a job that has no result file is cut off, with everything after it."""
    for found in REPORT.finditer(text):
        job = re.search(r"工作\\s*`?(\\d{8}_\\d{6}_[A-Za-z0-9_-]+)", text[found.start():found.start() + 600])
        if job and not os.path.exists(os.path.join(JOBS, job.group(1), "result.json")):
            logger.warning("discord-guard removed an invented job report (job %s)", job.group(1))
            return (text[:found.start()].rstrip() + "\\n\\n（已移除一段模型自己編寫的完成通知；該工作沒有結果紀錄。實際結果以系統通知為準。）").strip()
    return text


def _strip_secret_media(response_text="", **_kwargs):'''),
    ('''    new = re.sub(r"MEDIA:''', '''    response_text = _drop_invented_reports(response_text)
    new = re.sub(r"MEDIA:'''),
])
edit(f"{H}/SOUL.md", [("- 要開網頁、點擊、截圖時看", "- 送出背景工作後只回報 job id；完成通知（✅／❌、耗時、產出路徑）由系統發送，你絕對不可以自己寫，也不可猜結果。\n- 要開網頁、點擊、截圖時看")])
