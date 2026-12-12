#!/usr/bin/env bash
# Remove the non-plugin entry ".openclaw-install-backups" from plugins.allow. Run as root: sudo bash <this file>
set -uo pipefail
CFG=/mnt/c/ai_projects/agent_work/openclaw/state/openclaw.json; BK=$CFG.before_phantomfix_$(date +%Y%m%d_%H%M%S)
cp -a "$CFG" "$BK" && echo "backup: $BK"
python3 - "$CFG" <<'PY'
import json, os, sys
p = sys.argv[1]; c = json.load(open(p)); a = c["plugins"]["allow"]
c["plugins"]["allow"] = [x for x in a if x != ".openclaw-install-backups"]
st = os.stat(p); json.dump(c, open(p + ".new", "w"), indent=2, ensure_ascii=False); os.chmod(p + ".new", st.st_mode & 0o7777); os.chown(p + ".new", st.st_uid, st.st_gid); os.replace(p + ".new", p)
print("plugins.allow =", c["plugins"]["allow"])
PY
setfacl --set-file=<(getfacl -p "$BK") "$CFG" 2>/dev/null || true
systemctl restart openclaw-gateway.service; echo "restarted (startup takes ~90-100 s before Discord answers)"
