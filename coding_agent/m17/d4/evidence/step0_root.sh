#!/usr/bin/env bash
# M17 D4 step 0 (a: OpenClaw plugins.allow, b: whoopsie).  Run as root:   sudo bash <this file>
# Safe by design: backs up first, touches ONLY openclaw-gateway.service and whoopsie.path;
# never touches hermes-gateway (user unit), :8080, ai-llm, H3.  Rolls the OpenClaw config back if the gateway does not come back.
set -uo pipefail
TS=$(date +%Y%m%d_%H%M%S); ST=/mnt/c/ai_projects/agent_work/openclaw/state; CFG=$ST/openclaw.json; BK=$CFG.before_m17d4_$TS
echo "== before: hermes-gateway(user) / :8080 / openclaw-gateway"
sudo -u justin XDG_RUNTIME_DIR=/run/user/1000 systemctl --user is-active hermes-gateway.service || true
curl -s -m 3 -o /dev/null -w ':8080 http=%{http_code}\n' http://127.0.0.1:8080/v1/models || true
systemctl is-active openclaw-gateway.service || true
echo "== 0a: OpenClaw plugins"
cp -a "$CFG" "$BK" && echo "backup: $BK"
python3 - "$CFG" "$ST" <<'PY'
import json, os, re, sys
cfg_path, st = sys.argv[1:3]
cfg = json.load(open(cfg_path))
def red(o, k=""):
    if isinstance(o, dict): return {a: red(b, a) for a, b in o.items()}
    if isinstance(o, list): return [red(x, k) for x in o]
    return "<redacted>" if re.search(r"token|secret|key|pass|auth", k, re.I) and isinstance(o, str) else o
print("plugins =", json.dumps(red(cfg.get("plugins")), indent=1))
print("channels(enabled) =", {k: (v.get("enabled", True) if isinstance(v, dict) else v) for k, v in (cfg.get("channels") or {}).items()})
ext = sorted(d for d in os.listdir(os.path.join(st, "extensions")) if os.path.isdir(os.path.join(st, "extensions", d)))
print("extensions dir =", ext)
used = set(ext)
for k, v in (cfg.get("channels") or {}).items():
    if not isinstance(v, dict) or v.get("enabled", True): used.add(k)
ent = (cfg.get("plugins") or {}).get("entries") or {}
for k, v in ent.items():
    if not isinstance(v, dict) or v.get("enabled", True): used.add(k)
allow = sorted(used | set((cfg.get("plugins") or {}).get("allow") or []))
cfg.setdefault("plugins", {})["allow"] = allow
st_ = os.stat(cfg_path); tmp = cfg_path + ".new"
json.dump(cfg, open(tmp, "w"), indent=2, ensure_ascii=False); os.chmod(tmp, st_.st_mode & 0o7777); os.chown(tmp, st_.st_uid, st_.st_gid); os.replace(tmp, cfg_path)
print("plugins.allow set to:", allow)
PY
getfacl -p "$BK" 2>/dev/null | grep -E '^(user|group|mask):' | head -5 >/dev/null; setfacl --set-file=<(getfacl -p "$BK") "$CFG" 2>/dev/null || true
systemctl restart openclaw-gateway.service; sleep 20
if systemctl is-active --quiet openclaw-gateway.service; then echo "openclaw-gateway: active after restart"; else
  echo "!! gateway not active -> ROLLBACK"; cp -a "$BK" "$CFG"; systemctl restart openclaw-gateway.service; sleep 10; systemctl is-active openclaw-gateway.service; fi
journalctl -u openclaw-gateway.service -n 25 --no-pager | grep -i -E 'discord|plugin|error|ready|connected' | tail -12 | cut -c1-200
echo ">> Please confirm in Discord that the OpenClaw bot still answers (send it one message)."
echo "== 0b: whoopsie"
journalctl -u whoopsie.service --no-pager | tail -3 | cut -c1-160
systemctl disable --now whoopsie.path 2>&1 | tail -2
systemctl mask whoopsie.path whoopsie.service 2>&1 | tail -2
systemctl reset-failed whoopsie.path whoopsie.service 2>&1 || true
systemctl list-units --all 'whoopsie*' --no-pager | head -6
echo "== after: hermes-gateway(user) / :8080"
sudo -u justin XDG_RUNTIME_DIR=/run/user/1000 systemctl --user is-active hermes-gateway.service || true
curl -s -m 3 -o /dev/null -w ':8080 http=%{http_code}\n' http://127.0.0.1:8080/v1/models || true
echo "DONE (backup: $BK)"
