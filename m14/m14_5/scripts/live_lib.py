"""M14-5 live acceptance helpers (QC gate).  Stop rule: Discord rows with external_message_id must stay at BASELINE."""
import json, sqlite3, sys, time, os
sys.path.insert(0, "/mnt/c/ai_projects/workstation_ops/h3_3c2/scripts"); sys.path.insert(0, "/mnt/c/ai_tools/ops/acceptance")
sys.path.insert(0, "/mnt/c/ai_projects/workstation_ops/h3_3c_closure/scripts")
import h3_test_flag
EV = "/mnt/c/ai_projects/workstation_ops/m14/m14_5/evidence/live"
DB = "/mnt/c/ai_projects/minimax-h3-comfyui/backend/var/dev-project/project.db"
BASELINE = 672
STATE = f"{EV}/live_state.json"

def discord_count():
    db = sqlite3.connect(f"file:{DB}?mode=ro", uri=True)
    try: return db.execute("select count(*) from notification_deliveries where channel='discord' and external_message_id is not null").fetchone()[0]
    finally: db.close()

def guard(step):
    n = discord_count()
    log(f"[discord-check after {step}] msgid_count={n} baseline={BASELINE}")
    if n > BASELINE:
        log("!!! STOP CONDITION: Discord message-id count increased"); raise SystemExit(99)

def log(msg):
    line = f"{time.strftime('%H:%M:%S')} {msg}"; print(line, flush=True)
    open(f"{EV}/live.log", "a").write(line + "\n")

def load(): return json.load(open(STATE)) if os.path.exists(STATE) else {}
def save(d): json.dump(d, open(STATE, "w"), indent=1, ensure_ascii=False)
