#!/bin/bash
# install_p14.sh (M17 P1-4) - run by Justin:  sudo bash <this file>        undo:  sudo bash <this file> --uninstall
# Installs the W2 approval daemon (user agw2), the new real_gate.py, and stores the two Discord bot tokens (typed with read -s, never echoed,
# never put on a command line, never logged).  Touches ONLY: /usr/local/lib/agent-guard (+w2/), /etc/agent-guard, agent-guard-w2* units,
# the audit w2_ file, the c3 lock list, and Kimaki's env file.  It never touches the M13-4b LoRA/RVC asset locks.
set -euo pipefail
umask 022
[ "$(id -u)" = 0 ] || { echo "run with sudo: sudo bash $0" >&2; exit 1; }
HERE="$(cd "$(dirname "$(readlink -f "$0")")" && pwd)"
P="$HERE/payload"
JUSER="${SUDO_USER:-justin}"
JHOME="$(getent passwd "$JUSER" | cut -d: -f6)"
LIB=/usr/local/lib/agent-guard
W2=$LIB/w2
ETC=/etc/agent-guard
ENVF=$ETC/w2_bot.env
KENV="$JHOME/.config/kimaki/kimaki.env"
AUDIT=/mnt/c/ai_projects/agent_audit
LOCKLIST=/var/lib/agent-guard/c3_locked.list
SHOTS=/var/lib/agent-guard-w2/shots
BAK="$LIB/real_gate.py.before_p14"

say(){ printf '\n== %s\n' "$*"; }
# chattr is allowed ONLY on these paths; anything else (ai_models, downloads_mirror, LoRA/RVC) is refused
safe_path(){ case "$1" in
  "$LIB"|"$LIB"/real_gate.py|"$LIB"/coordmap.py|"$LIB"/w2|"$ETC"|"$ETC"/w2_bot.env|"$LOCKLIST"|/etc/systemd/system/agent-guard-w2*) return 0;; esac
  echo "REFUSED chattr on $1" >&2; return 1; }
unlock(){ safe_path "$1"; [ -e "$1" ] && chattr -i "$1" 2>/dev/null || true; }
lock(){ safe_path "$1"; [ -e "$1" ] && chattr +i "$1" 2>/dev/null || true; }
lock_list_add(){ unlock "$LOCKLIST"; grep -qxF "$1" "$LOCKLIST" 2>/dev/null || echo "$1" >> "$LOCKLIST"; }
lock_list_del(){ unlock "$LOCKLIST"; [ -f "$LOCKLIST" ] && sed -i "\#^$1\$#d" "$LOCKLIST" || true; }
etckeeper_commit(){ if command -v etckeeper >/dev/null; then
    touch /etc/.gitignore; grep -qxF 'agent-guard/w2_bot.env' /etc/.gitignore || echo 'agent-guard/w2_bot.env' >> /etc/.gitignore
    (cd /etc && git rm -q --cached agent-guard/w2_bot.env 2>/dev/null || true)
    etckeeper commit "$1" >/dev/null 2>&1 && echo "etckeeper committed (w2_bot.env is git-ignored)" || echo "etckeeper: nothing to commit / skipped"; fi; }

if [ "${1:-}" = "--uninstall" ]; then
  say "UNINSTALL"
  systemctl disable --now agent-guard-w2-stop.path agent-guard-w2.service 2>/dev/null || true
  systemctl stop agent-guard-w2-stop.service 2>/dev/null || true
  for u in agent-guard-w2.service agent-guard-w2-stop.path agent-guard-w2-stop.service; do rm -f "/etc/systemd/system/$u"; done
  systemctl daemon-reload
  if [ -f "$BAK" ]; then unlock "$LIB"; unlock "$LIB/real_gate.py"; cp -p "$BAK" "$LIB/real_gate.py"; lock "$LIB/real_gate.py"; rm -f "$BAK"; echo "real_gate.py restored"; fi
  unlock "$LIB"; unlock "$LIB/coordmap.py"; rm -f "$LIB/coordmap.py"; unlock "$W2"; rm -rf "$W2"; lock "$LIB"
  lock_list_del "$LIB/coordmap.py"; lock_list_del "$ETC/w2_bot.env"; lock_list_del "$LIB/w2"
  unlock "$ETC"; unlock "$ENVF"; rm -f "$ENVF"; lock "$ETC"
  rm -f "$KENV"; rm -rf /var/lib/agent-guard-w2 /run/agent-guard
  etckeeper_commit "agent-guard W2 uninstall (M17 P1-4)"
  userdel agw2 2>/dev/null || true; groupdel agw2-clients 2>/dev/null || true
  echo "uninstalled (audit files w2_*.jsonl stay: they are append-only on purpose)"; exit 0
fi

say "0. preflight"
[ -d "$P" ] && [ -f "$P/w2d.py" ] && [ -f "$P/w2_client.py" ] && [ -f "$P/real_gate_new.py" ] && [ -f "$P/coordmap.py" ] || { echo "payload incomplete in $P" >&2; exit 1; }
PY=/usr/bin/python3
"$PY" -c 'import sys; assert sys.version_info[:2]==(3,14), sys.version' || { echo "need /usr/bin/python3 = 3.14 (requirements-w2.lock is cp314)" >&2; exit 1; }
"$PY" -m py_compile "$P/w2d.py" "$P/w2_client.py" "$P/real_gate_new.py" "$P/coordmap.py"
[ -f "$LIB/real_gate.py" ] || { echo "no $LIB/real_gate.py" >&2; exit 1; }
getent passwd "$JUSER" >/dev/null || { echo "user $JUSER missing" >&2; exit 1; }

say "1. tokens (typed by you; not shown, not stored in history)"
if [ -f "$ENVF" ] && grep -q '^W2_BOT_TOKEN=.' "$ENVF" 2>/dev/null; then echo "W2 token file already present: keeping it"; W2TOK=""; else
  read -r -s -p "W2 bot token (hidden): " W2TOK </dev/tty; echo
  [ "${#W2TOK}" -ge 50 ] || { echo "W2 token looks too short; aborted (nothing changed)" >&2; exit 1; }
fi
if [ -s "$KENV" ]; then echo "Kimaki token file already present: keeping it"; KTOK=""; else
  read -r -s -p "Kimaki bot token (hidden): " KTOK </dev/tty; echo
  [ "${#KTOK}" -ge 50 ] || { echo "Kimaki token looks too short; aborted (nothing changed)" >&2; exit 1; }
fi
[ -z "$W2TOK" ] || [ -z "$KTOK" ] || [ "$W2TOK" != "$KTOK" ] || { echo "the two tokens are identical: use two different bots" >&2; exit 1; }

say "2. account and groups"
getent group agw2-clients >/dev/null || groupadd --system agw2-clients
getent passwd agw2 >/dev/null || useradd --system --no-create-home --home-dir /nonexistent --shell /usr/sbin/nologin -g agw2-clients agw2
getent group agent >/dev/null && usermod -aG agent agw2     # group of the audit directory (drwxrwxr-t justin:agent)
usermod -aG agw2-clients "$JUSER"                           # real_gate runs as $JUSER (mcp-gateway user service)
echo "NOTE: $JUSER's already-running services get the new group only after the user manager restarts (re-login or reboot)."

say "3. code + venv (root-owned: the agent cannot modify it)"
unlock "$LIB"
mkdir -p "$W2"; unlock "$W2"; chmod 755 "$W2"
install -m 644 -o root -g root "$P/w2d.py" "$P/w2_client.py" "$W2/"
[ -x "$W2/venv/bin/python" ] || "$PY" -m venv "$W2/venv"
"$W2/venv/bin/python" -m pip install -q --no-cache-dir --disable-pip-version-check --require-hashes --only-binary=:all: --no-deps -r "$P/requirements-w2.lock"
"$W2/venv/bin/python" -I -c 'import discord; print("discord.py", discord.__version__)'
chown -R root:root "$W2"
install -d -m 2770 -o "$JUSER" -g agw2-clients /var/lib/agent-guard-w2 "$SHOTS"   # window thumbnails: gate writes, daemon reads (PNG/JPEG only)

say "4. token files"
unlock "$ETC"; unlock "$ENVF"      # idempotent re-run: both are chattr +i after a previous run
if [ -n "$W2TOK" ]; then
  unlock "$ETC"; unlock "$ENVF"
  ( umask 077; printf 'W2_BOT_TOKEN=%s\n' "$W2TOK" > "$ENVF" )
  chown root:root "$ENVF"; chmod 0600 "$ENVF"; lock "$ENVF"; lock "$ETC"; lock_list_add "$ENVF"   # root reads EnvironmentFile; no group may read the token
else
  chown root:root "$ENVF"; chmod 0600 "$ENVF"; lock "$ENVF"; lock "$ETC"; lock_list_add "$ENVF"   # re-run: existing token file is kept, just re-secure and re-lock
fi
if [ -n "$KTOK" ]; then
  runuser -u "$JUSER" -- install -d -m 700 "$(dirname "$KENV")"
  ( umask 077; printf 'KIMAKI_BOT_TOKEN=%s\n' "$KTOK" | runuser -u "$JUSER" -- tee "$KENV" >/dev/null ); chmod 600 "$KENV"; chown "$JUSER": "$KENV"
fi
unset W2TOK KTOK

say "5. audit file for the w2_ prefix (agw2 can append; the existing audit-lock timer makes it chattr +a)"
install -m 664 -o agw2 -g agent /dev/null "$AUDIT/w2_$(date +%Y%m%d).jsonl" 2>/dev/null || [ -e "$AUDIT/w2_$(date +%Y%m%d).jsonl" ]
[ -x /usr/local/sbin/agent-guard-audit-lock ] && /usr/local/sbin/agent-guard-audit-lock || true

say "6. real_gate.py (old one kept as real_gate.py.before_p14) + coordmap.py"
[ -f "$BAK" ] || { unlock "$LIB/real_gate.py"; cp -p "$LIB/real_gate.py" "$BAK"; }
unlock "$LIB/real_gate.py"; unlock "$LIB/coordmap.py"
install -m 644 -o root -g root "$P/real_gate_new.py" "$LIB/real_gate.py"
install -m 644 -o root -g root "$P/coordmap.py" "$LIB/coordmap.py"
lock "$LIB/real_gate.py"; lock "$LIB/coordmap.py"; lock "$W2"; lock "$LIB"; lock_list_add "$LIB/coordmap.py"
sha256sum "$LIB/real_gate.py" "$P/real_gate_new.py"

say "7. systemd units"
install -m 644 "$P/agent-guard-w2.service" "$P/agent-guard-w2-stop.path" "$P/agent-guard-w2-stop.service" /etc/systemd/system/
systemctl daemon-reload
systemctl enable --now agent-guard-w2-stop.path agent-guard-w2.service
sleep 4
systemctl --no-pager --lines=8 status agent-guard-w2.service | sed 's/[A-Za-z0-9_.-]\{40,\}/<redacted>/g' || true
ls -l /run/agent-guard/w2.sock || echo "w2.sock not there yet: check  journalctl -u agent-guard-w2 -n 30"
etckeeper_commit "agent-guard W2 approval bot (M17 P1-4)"
say "DONE. If this shell user's gateway has not been restarted yet, log out/in (or reboot) so the new group takes effect."
