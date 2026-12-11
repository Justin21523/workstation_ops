#!/bin/bash
# bootstrap_c3.sh - Phase C3: move the agent safety core to root.  Run:  sudo bash bootstrap_c3.sh [--drop-bash-nopasswd] [--install-gate DIR]
#                                                                       sudo bash bootstrap_c3.sh --uninstall
# Re-runnable. Only files recorded in /var/lib/agent-guard/c3_locked.list are ever unlocked/locked by this script,
# so the M13-4b locks on LoRA/RVC files are never touched by --uninstall.
set -u
PATH=/usr/sbin:/usr/bin:/sbin:/bin
[ "$(id -u)" = 0 ] || { echo "run with sudo" >&2; exit 2; }
HERE=$(cd "$(dirname "$0")" && pwd); P=$HERE/payload
OWNER=${SUDO_USER:-justin}; OH=$(getent passwd "$OWNER" | cut -d: -f6)
ST=/var/lib/agent-guard; LIST=$ST/c3_locked.list; BK=$ST/backup
DESK=$OH/.local/share/applications/agent-kill.desktop; LINK=$OH/.local/bin/agent-kill; ORIG_KILL=/mnt/c/ai_tools/agent/agent-kill
SBIN_FILES="asudo agent-guard-stop agent-guard-clear agent-guard-askpass agent-guard-note agent-guard-summary agent-kill real-desktop-kill real-desktop-recover"
DROP_BASH=0; GATE_SRC=""; UNINSTALL=0
while [ $# -gt 0 ]; do case $1 in --drop-bash-nopasswd) DROP_BASH=1;; --install-gate) GATE_SRC=$2; shift;; --uninstall) UNINSTALL=1;; *) echo "unknown arg $1"; exit 2;; esac; shift; done
say() { echo "[c3] $*"; }
unlock_listed() { [ -f "$LIST" ] && while IFS= read -r f; do [ -e "$f" ] && chattr -i "$f" 2>/dev/null; done < "$LIST"; true; }
lock_add() { for f in "$@"; do [ -e "$f" ] && [ ! -L "$f" ] && { grep -qxF "$f" "$LIST" 2>/dev/null || echo "$f" >> "$LIST"; chattr +i "$f" 2>/dev/null; }; done; }

if [ $UNINSTALL = 1 ]; then
  say "uninstall: unlocking ONLY files in $LIST (M13-4b asset locks are not touched)"
  unlock_listed
  systemctl disable --now agent-guard-summary.timer 2>/dev/null
  rm -f /etc/systemd/system/agent-guard-summary.service /etc/systemd/system/agent-guard-summary.timer /etc/sudoers.d/agent-guard
  for f in $SBIN_FILES; do rm -f /usr/local/sbin/$f; done
  rm -rf /usr/local/lib/agent-guard /etc/agent-guard
  if [ -d $BK/sudoers.d ]; then for f in $BK/sudoers.d/*; do [ -f "$f" ] && install -m 0440 -o root -g root "$f" /etc/sudoers.d/$(basename "$f"); done; fi
  [ -f $BK/agent-kill.desktop ] && install -m 0644 -o "$OWNER" -g "$OWNER" $BK/agent-kill.desktop "$DESK"
  ln -sfn "$ORIG_KILL" "$LINK"; chown -h "$OWNER": "$LINK"
  rm -f $ST/STOP; mv -f $LIST $LIST.uninstalled 2>/dev/null
  systemctl daemon-reload; visudo -c >/dev/null && say "sudoers valid"
  say "uninstalled. Audit logs kept in $ST/audit"; exit 0
fi

# ---- 0. verify payload
( cd "$P" && sha256sum -c ../PAYLOAD.SHA256 >/dev/null ) || { echo "payload checksum mismatch - abort (compare with the hashes printed in the chat)"; exit 3; }
say "payload checksums OK"
# ---- 1. dirs, unlock previous run
mkdir -p $ST $ST/audit $BK; chmod 755 $ST $ST/audit; touch $LIST; unlock_listed
# ---- 2. etckeeper + root git identity
if ! command -v etckeeper >/dev/null; then say "installing etckeeper"; DEBIAN_FRONTEND=noninteractive apt-get install -y etckeeper git || { echo "etckeeper install failed"; exit 4; }; fi
git config --global user.name "agent-guard"; git config --global user.email "agent-guard@localhost"
[ -d /etc/.git ] || { etckeeper init && say "etckeeper initialised"; }
grep -qxF "agent-guard/discord.env" /etc/.gitignore 2>/dev/null || echo "agent-guard/discord.env" >> /etc/.gitignore   # never put the bot token into the etckeeper history
etckeeper commit "c3: before agent-guard install" >/dev/null 2>&1
# ---- 3. policy + discord credentials (root 600, outside policy.json)
install -d -m 755 -o root -g root /etc/agent-guard
install -m 644 -o root -g root $P/policy.json /etc/agent-guard/policy.json
python3 - "$OH/.hermes/.env" <<'PY'
import sys
keep={"DISCORD_BOT_TOKEN","DISCORD_HOME_CHANNEL","DISCORD_ALLOWED_USERS"}; out=[]
for l in open(sys.argv[1]):
    k,_,v=l.strip().partition("=")
    if k in keep: out.append(f"{k}={v}")
assert any(x.startswith("DISCORD_BOT_TOKEN=") for x in out), "no DISCORD_BOT_TOKEN in Hermes .env"
open("/etc/agent-guard/discord.env","w").write("\n".join(out)+"\n")
PY
chmod 600 /etc/agent-guard/discord.env; chown root:root /etc/agent-guard/discord.env
# ---- 4. tools
for f in $SBIN_FILES; do install -m 755 -o root -g root $P/$f /usr/local/sbin/$f; done
install -m 644 $P/agent-guard-summary.service $P/agent-guard-summary.timer /etc/systemd/system/
systemctl daemon-reload; systemctl enable --now agent-guard-summary.timer >/dev/null 2>&1
# ---- 5. optional: root-owned gate (step 3 of C3 provides it)
if [ -n "$GATE_SRC" ]; then
  [ -f "$GATE_SRC/real_gate.py" ] && python3 -m py_compile "$GATE_SRC/real_gate.py" || { echo "gate source missing/invalid"; exit 5; }
  install -d -m 755 /usr/local/lib/agent-guard; for f in "$GATE_SRC"/*.py; do install -m 644 -o root -g root "$f" /usr/local/lib/agent-guard/; done
  rm -rf /usr/local/lib/agent-guard/__pycache__; say "gate installed from $GATE_SRC"
fi
# ---- 6. sudoers (validated before it goes live)
install -m 440 -o root -g root $P/sudoers.agent-guard /tmp/agent-guard.sudoers.$$
visudo -cf /tmp/agent-guard.sudoers.$$ >/dev/null || { echo "sudoers invalid - abort"; rm -f /tmp/agent-guard.sudoers.$$; exit 6; }
chattr -i /etc/sudoers.d/agent-guard 2>/dev/null; mv -f /tmp/agent-guard.sudoers.$$ /etc/sudoers.d/agent-guard
# ---- 7. optional: remove the blanket NOPASSWD /usr/bin/bash (otherwise any agent running as $OWNER can sudo -n bash and undo everything above)
if [ $DROP_BASH = 1 ]; then
  mkdir -p $BK/sudoers.d
  for f in /etc/sudoers.d/*; do
    [ "$f" = /etc/sudoers.d/agent-guard ] && continue
    grep -q "NOPASSWD:.*/usr/bin/bash" "$f" 2>/dev/null || continue
    [ -f $BK/sudoers.d/$(basename $f) ] || cp -p "$f" $BK/sudoers.d/
    python3 - "$f" <<'PY'
import re,sys
p=sys.argv[1]; out=[]
for l in open(p):
    if "NOPASSWD:" in l and "/usr/bin/bash" in l and not l.lstrip().startswith("#"):
        head,_,cmds=l.partition("NOPASSWD:"); items=[c.strip() for c in cmds.split(",") if c.strip() and c.strip()!="/usr/bin/bash"]
        if items: out.append(head+"NOPASSWD: "+", ".join(items)+"\n")
        out.append("# C3: removed '/usr/bin/bash' from the line above\n"); continue
    out.append(l)
open(p+".new","w").write("".join(out))
PY
    chmod 440 "$f.new"; visudo -cf "$f.new" >/dev/null && mv -f "$f.new" "$f" && say "removed NOPASSWD bash from $f (backup in $BK/sudoers.d)" || { rm -f "$f.new"; echo "could not edit $f safely"; }
  done
else
  say "WARNING: NOPASSWD /usr/bin/bash is still active -> an agent running as $OWNER can bypass asudo and the guard. Re-run with --drop-bash-nopasswd (restore with --uninstall)."
fi
# ---- 8. kill entry points: shortcut (.desktop) and ~/.local/bin all point at the root copy
[ -f $BK/agent-kill.desktop ] || cp -p "$DESK" $BK/agent-kill.desktop 2>/dev/null
chattr -i "$DESK" 2>/dev/null
sed -i 's#^Exec=.*#Exec=/usr/local/sbin/agent-kill#' "$DESK"
ln -sfn /usr/local/sbin/agent-kill "$LINK"; chown -h "$OWNER": "$LINK"
# ---- 9. LoRA/RVC: M13-4b root timer already locks regular files (symlinks skipped); run it once and report
if [ -x /usr/local/sbin/m13-chattr-new-assets ]; then /usr/local/sbin/m13-chattr-new-assets 2>&1 | tail -2; fi
for d in /mnt/c/ai_models/diffusion/lora /mnt/c/ai_models/diffusion/intrinsic_loras /mnt/c/ai_models/audio/elio/rvc; do
  tot=$(find "$d" -type f 2>/dev/null | wc -l); lk=$(find "$d" -type f -print0 2>/dev/null | xargs -0 -r lsattr 2>/dev/null | awk '$1 ~ /i/' | wc -l); say "locked $lk/$tot regular files in $d (new files are locked by the daily M13 timer after 24 h)"
done
# ---- 10. etckeeper commit, then lock the C3 files (files only; symlinks skipped)
etckeeper commit "c3: agent-guard installed" >/dev/null 2>&1
lock_add /etc/agent-guard/policy.json /etc/agent-guard/discord.env /etc/agent-guard /etc/sudoers.d/agent-guard /etc/systemd/system/agent-guard-summary.service /etc/systemd/system/agent-guard-summary.timer "$DESK"
for f in $SBIN_FILES; do lock_add /usr/local/sbin/$f; done
[ -d /usr/local/lib/agent-guard ] && { for f in /usr/local/lib/agent-guard/*.py; do lock_add "$f"; done; lock_add /usr/local/lib/agent-guard; }
# ---- 11. self tests
echo; say "self test"
ASUDO_POLICY=/etc/agent-guard/policy.json /usr/local/sbin/asudo --check -- dd if=/dev/zero of=/dev/nvme0n1 | sed 's/^/    /'
visudo -c >/dev/null && say "sudoers valid"; sudo -u "$OWNER" sudo -n -l 2>/dev/null | grep -E "agent-guard|asudo|bash" | sed 's/^/    /'
lsattr /etc/agent-guard/policy.json /usr/local/sbin/asudo | sed 's/^/    /'
say "done. Reply \"已執行\" in the chat."
