#!/bin/bash
# M13-6 root actions. Safe to run again.
#   sudo bash /mnt/c/ai_projects/workstation_ops/m13/m13_6/root_m13_6.sh          install / update everything, then check
#   sudo bash .../root_m13_6.sh check                                             only the checks
#   sudo bash .../root_m13_6.sh undo                                              remove what this script added
# Parts: hooks (OpenClaw send-only task ingress + outbox), swap (ws-swap-recycle + sudoers), netguard (IPv6 prefix refresh)
set -u -o pipefail
export PATH=/usr/sbin:/usr/bin:/sbin:/bin
M=/mnt/c/ai_projects/workstation_ops/m13/m13_6
F=$M/files
EV=$M/evidence
WORK=/mnt/c/ai_projects/agent_work
SECRETS=/mnt/c/ai_tools/agent/secrets/openclaw.env
HOOKENV=/home/justin/.config/ai-secrets/openclaw-hooks.env
LIBEXEC=/usr/local/libexec
BAK=/var/backups/m13_6
say() { printf '%s %s\n' "$(date '+%F %T')" "$*"; }
fail() { say "FAIL: $*"; return 1; }
[ "$(id -u)" = 0 ] || { echo "請用: sudo bash $M/root_m13_6.sh"; exit 1; }
RUNLOG=$EV/root_run_$(date +%Y%m%d_%H%M%S).log
exec > >(tee -a "$RUNLOG") 2>&1
install -d -m 700 "$BAK"

in_sandbox() {
    systemd-run --quiet --pipe --wait --collect --slice=agent.slice --uid=agent --gid=openclaw \
        -p SupplementaryGroups=agent -p UMask=0027 -p RuntimeMaxSec=180 -- "$LIBEXEC/openclaw-sandbox" --run "$@"
}

do_hooks() {
    say "== hooks: send-only token, outbox, gateway config"
    [ -s "$HOOKENV" ] || { fail "missing $HOOKENV"; return 1; }
    local tok; tok=$(sed -n 's/^OPENCLAW_HOOKS_TOKEN=//p' "$HOOKENV")
    [ ${#tok} -ge 32 ] || { fail "hooks token too short"; return 1; }
    cp -p "$SECRETS" "$BAK/openclaw.env.$(date +%s)" || return 1
    if ! grep -q '^OPENCLAW_HOOKS_TOKEN=' "$SECRETS"; then
        printf 'OPENCLAW_HOOKS_TOKEN=%s\n' "$tok" >> "$SECRETS" || return 1
    else
        sed -i "s|^OPENCLAW_HOOKS_TOKEN=.*|OPENCLAW_HOOKS_TOKEN=$tok|" "$SECRETS" || return 1
    fi
    chown agent:agent "$SECRETS"; chmod 600 "$SECRETS"
    install -d -o agent -g agent -m 2770 "$WORK/openclaw/outbox" || return 1
    setfacl -m u:justin:rwx "$WORK/openclaw/outbox" && setfacl -d -m u:justin:rwx -m g::rwx "$WORK/openclaw/outbox" || return 1
    in_sandbox /usr/bin/python3 - <<'PY' || return 1
import json, shutil
p = "/work/openclaw/state/openclaw.json"; shutil.copy2(p, p + ".bak.m13_6")
c = json.load(open(p))
c["hooks"] = {"enabled": True, "path": "/hooks", "allowedAgentIds": ["main"], "allowRequestSessionKey": False,
              "token": "${OPENCLAW_HOOKS_TOKEN}"}
json.dump(c, open(p, "w"), indent=2); print("hooks section written")
PY
    systemctl restart openclaw-gateway.service || return 1
    local i; for i in $(seq 1 30); do ss -ltn 2>/dev/null | grep -q '127.0.0.1:18789' && break; sleep 2; done
    ss -ltn | grep -q '127.0.0.1:18789' || { fail "gateway not listening after restart"; return 1; }
    say "gateway restarted, listening"
}
undo_hooks() {
    say "== undo hooks"
    in_sandbox /usr/bin/python3 - <<'PY'
import json
p = "/work/openclaw/state/openclaw.json"; c = json.load(open(p)); c.pop("hooks", None); json.dump(c, open(p, "w"), indent=2)
PY
    sed -i '/^OPENCLAW_HOOKS_TOKEN=/d' "$SECRETS"
    systemctl restart openclaw-gateway.service
}

do_swap() {
    say "== swap recycle helper"
    install -o root -g root -m 755 "$F/ws-swap-recycle" /usr/local/sbin/ws-swap-recycle || return 1
    install -o root -g root -m 440 "$F/sudoers-ws-swap-recycle" /etc/sudoers.d/ws-swap-recycle.new || return 1
    visudo -cf /etc/sudoers.d/ws-swap-recycle.new >/dev/null || { rm -f /etc/sudoers.d/ws-swap-recycle.new; fail "sudoers syntax"; return 1; }
    mv -f /etc/sudoers.d/ws-swap-recycle.new /etc/sudoers.d/ws-swap-recycle
    /usr/local/sbin/ws-swap-recycle --dry-run
}
undo_swap() { say "== undo swap"; rm -f /usr/local/sbin/ws-swap-recycle /etc/sudoers.d/ws-swap-recycle; }

do_netguard() {
    say "== netguard IPv6 prefix refresh"
    [ -f "$LIBEXEC/agent-netguard-lan6" ] && cp -p "$LIBEXEC/agent-netguard-lan6" "$BAK/agent-netguard-lan6.m13_5"
    install -o root -g root -m 755 "$F/agent-netguard-lan6" "$LIBEXEC/agent-netguard-lan6" || return 1
    install -o root -g root -m 644 "$F/agent-netguard-lan6.service" "$F/agent-netguard-lan6.timer" /etc/systemd/system/ || return 1
    if [ -d /etc/NetworkManager/dispatcher.d ]; then install -o root -g root -m 755 "$F/90-agent-netguard" /etc/NetworkManager/dispatcher.d/90-agent-netguard; fi
    systemctl daemon-reload && systemctl enable --now agent-netguard-lan6.timer || return 1
    systemctl start agent-netguard-lan6.service && journalctl -u agent-netguard-lan6 --since "-1 min" --no-pager -o cat | tail -2
}
undo_netguard() {
    say "== undo netguard"
    systemctl disable --now agent-netguard-lan6.timer 2>/dev/null
    rm -f /etc/systemd/system/agent-netguard-lan6.{service,timer} /etc/NetworkManager/dispatcher.d/90-agent-netguard
    [ -f "$BAK/agent-netguard-lan6.m13_5" ] && install -o root -g root -m 755 "$BAK/agent-netguard-lan6.m13_5" "$LIBEXEC/agent-netguard-lan6"
    systemctl daemon-reload
}

do_chattr() {
    say "== chattr-new-assets timer (M13-4c) present?"
    if systemctl is-enabled chattr-new-assets.timer >/dev/null 2>&1; then say "already installed"; return 0; fi
    say "timer missing: reinstalling with the M13-4c script"
    bash /mnt/c/ai_projects/workstation_ops/m13/m13_4c/root_m13_4c.sh install
}

do_check() {
    say "== check"
    local bad=0
    ss -ltn | grep -q '127.0.0.1:18789' && say "ok: gateway listening" || { say "BAD: gateway"; bad=1; }
    ss -ltn | grep -E ':18789' | grep -vqE '127.0.0.1|\[::1\]' && { say "BAD: gateway not loopback only"; bad=1; }
    grep -q '^OPENCLAW_HOOKS_TOKEN=' "$SECRETS" && say "ok: hooks token in secrets file" || { say "BAD: hooks token missing"; bad=1; }
    [ "$(stat -c %a:%U "$SECRETS")" = "600:agent" ] && say "ok: secrets 600 agent" || { say "BAD: secrets perms"; bad=1; }
    getfacl -p "$WORK/openclaw/outbox" 2>/dev/null | grep -q 'user:justin:rwx' && say "ok: outbox ACL for justin" || { say "BAD: outbox ACL"; bad=1; }
    [ "$(stat -c %U:%a /usr/local/sbin/ws-swap-recycle 2>/dev/null)" = "root:755" ] && say "ok: ws-swap-recycle root 755" || { say "BAD: ws-swap-recycle"; bad=1; }
    visudo -c >/dev/null 2>&1 && say "ok: sudoers syntax" || { say "BAD: sudoers"; bad=1; }
    sudo -u justin sudo -n /usr/local/sbin/ws-swap-recycle --dry-run >/dev/null 2>&1 && say "ok: justin can run the dry-run without a password" || { say "BAD: sudoers rule"; bad=1; }
    sudo -u justin sudo -n /bin/true >/dev/null 2>&1 && say "NOTE: justin has general NOPASSWD (existing policy)"
    systemctl is-active agent-netguard-lan6.timer >/dev/null && say "ok: lan6 timer active" || { say "BAD: lan6 timer"; bad=1; }
    nft list set inet agent_guard onlink6 | tr -s ' \n' ' ' | cut -c1-200; echo
    systemctl is-enabled chattr-new-assets.timer >/dev/null 2>&1 && say "ok: chattr-new-assets.timer enabled" || { say "BAD: chattr-new-assets.timer"; bad=1; }
    [ $bad = 0 ] && say "ALL OK" || say "SOME CHECKS FAILED"
    return $bad
}

case "${1:-all}" in
    all) do_hooks; do_swap; do_netguard; do_chattr; do_check ;;
    chattr) do_chattr ;; hooks) do_hooks ;; swap) do_swap ;; netguard) do_netguard ;;
    check) do_check ;;
    undo) undo_hooks; undo_swap; undo_netguard ;;
    *) echo "用法: $0 [all|hooks|swap|netguard|chattr|check|undo]"; exit 2 ;;
esac
chown justin:justin "$RUNLOG" 2>/dev/null
