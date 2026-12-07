#!/bin/bash
# M13-6e root steps (re-runnable). Run:  sudo bash /mnt/c/ai_projects/workstation_ops/m13/m13_6e/root_m13_6e.sh all
#   isolation   rerun openclaw-isolation-check on the LIVE 2026.12.1 sandbox; must be 33/33 (stops on anything else)
#   rehearse    openclaw-safe-update --rehearse: snapshot -> same-version candidate -> injected failed check -> automatic restore (program dir + state)
#               -> gateway / hooks end to end / isolation 33/33.  The gateway is down for ~1 min twice.
#   cleanup     archive the pre-upgrade snapshot to /mnt/backup6tb (zstd -t), then delete the leftover OpenClaw upgrade directories (literal paths)
#   all         isolation -> rehearse -> cleanup (stops at the first failure)
#   undo        nothing destructive to undo except cleanup: the archive can be extracted (printed at the end of `cleanup`); a restore of the live state is
#               `openclaw-safe-update restore <ts>` (only from a snapshot taken by switch/--rehearse)
set -uo pipefail
[ "$(id -u)" = 0 ] || { echo "run with sudo"; exit 2; }
EV=/mnt/c/ai_projects/workstation_ops/m13/m13_6e/evidence
APP=/mnt/c/ai_tools/agent/openclaw
UP=/mnt/c/ai_projects/agent_work/openclaw_upgrade
OSU=/mnt/c/ai_tools/agent/openclaw-safe-update
ARCH=/mnt/backup6tb/archive_m13_6e_openclaw_pre_20261202.tar.zst
mkdir -p "$EV"
say() { echo "[$(date +%H:%M:%S)] $*"; }
fail() { echo "FAIL: $*" >&2; }

do_isolation() {
    say "== A1 isolation check on the live OpenClaw"
    local v out
    v=$(systemd-run --quiet --pipe --wait --collect --slice=agent.slice --uid=agent --gid=openclaw -p SupplementaryGroups=agent -p UMask=0027 -p RuntimeMaxSec=180 \
        --setenv=OCS_APP="$APP" -- /usr/local/libexec/openclaw-sandbox --run /work/openclaw/node/bin/node /work/openclaw/app/node_modules/openclaw/openclaw.mjs --version 2>&1 | head -1)
    echo "$v"; case "$v" in *2026.12.1*) ;; *) fail "live version is not 2026.12.1"; return 1;; esac
    out=$(systemd-run --quiet --pipe --wait --collect --slice=agent.slice --uid=agent --gid=openclaw -p SupplementaryGroups=agent -p UMask=0027 -p RuntimeMaxSec=180 \
        --setenv=OCS_APP="$APP" -- /usr/local/libexec/openclaw-sandbox --run /usr/bin/python3 -I /usr/local/libexec/openclaw-isolation-check 2>&1)
    printf '%s\n' "$out" > "$EV/oc_isolation_live_20261202.txt"
    local p f; p=$(printf '%s\n' "$out" | grep -c '^PASS'); f=$(printf '%s\n' "$out" | grep -c '^FAIL')
    say "isolation: PASS $p, FAIL $f"
    [ "$p" = 33 ] && [ "$f" = 0 ] || { printf '%s\n' "$out" | grep -v '^PASS' | tail -15; fail "isolation is not 33/33 - stopping (not skipped)"; return 1; }
    chown justin:justin "$EV/oc_isolation_live_20261202.txt"
}

do_rehearse() {
    say "== A2 rehearsal (full drill with injected failure)"
    python3 -I "$OSU" --rehearse
}

in_use() {   # $1 = literal directory; returns 0 if any process has it in cwd/mounts/cmdline
    local d=$1 p
    for p in /proc/[0-9]*; do
        { readlink "$p/cwd" 2>/dev/null | grep -qF "$d"; } && return 0
        { grep -qF "$d" "$p/mountinfo" 2>/dev/null; } && return 0
        { tr '\0' ' ' < "$p/cmdline" 2>/dev/null | grep -qF "$d"; } && return 0
    done
    return 1
}

do_cleanup() {
    say "== A3 archive the pre-upgrade snapshot, then delete the leftover upgrade directories"
    local snap=$UP/20261202_171201/snapshot
    [ -d "$snap" ] || [ -f "$ARCH" ] || { fail "no snapshot dir and no archive"; return 1; }
    if [ ! -f "$ARCH" ]; then
        tar cf - -C "$UP/20261202_171201" snapshot | zstd -T4 -19 -q -o "$ARCH.tmp" || { fail "archive failed"; rm -f "$ARCH.tmp"; return 1; }
        mv "$ARCH.tmp" "$ARCH"
    fi
    zstd -t "$ARCH" || { fail "zstd -t failed; nothing deleted"; return 1; }
    chown justin:justin "$ARCH"; chmod 600 "$ARCH"
    say "archive ok: $ARCH ($(du -h "$ARCH" | cut -f1)); contents:"; zstd -dc "$ARCH" | tar tf - | head -5
    in_use /mnt/c/ai_projects/agent_work/openclaw_upgrade && { fail "a process uses openclaw_upgrade; nothing deleted"; return 1; }
    in_use /mnt/c/ai_tools/agent/openclaw/app.prev_ && { fail "a process uses app.prev_*; nothing deleted"; return 1; }
    in_use /mnt/c/ai_tools/agent/openclaw/app.failed_ && { fail "a process uses app.failed_*; nothing deleted"; return 1; }
    for t in 20261202_160934 20261202_171146 20261202_171151 20261202_171156 20261202_171201; do
        [ -d "/mnt/c/ai_projects/agent_work/openclaw_upgrade/$t" ] && [ ! -L "/mnt/c/ai_projects/agent_work/openclaw_upgrade/$t" ] && say "deleting openclaw_upgrade/$t"
    done
    rm -rf /mnt/c/ai_projects/agent_work/openclaw_upgrade/20261202_160934 /mnt/c/ai_projects/agent_work/openclaw_upgrade/20261202_171146 \
           /mnt/c/ai_projects/agent_work/openclaw_upgrade/20261202_171151 /mnt/c/ai_projects/agent_work/openclaw_upgrade/20261202_171156 \
           /mnt/c/ai_projects/agent_work/openclaw_upgrade/20261202_171201
    rm -f /mnt/c/ai_projects/agent_work/openclaw_upgrade/prepared.json
    rm -rf /mnt/c/ai_tools/agent/openclaw/app.prev_20261202_171201
    ls -d /mnt/c/ai_tools/agent/openclaw/app.failed_* 2>/dev/null | while read -r x; do say "leftover (not deleted): $x"; done
    say "remaining: $(ls /mnt/c/ai_projects/agent_work/openclaw_upgrade/ 2>/dev/null | tr '\n' ' ') | $(ls /mnt/c/ai_tools/agent/openclaw/ | tr '\n' ' ')"
    say "undo: zstd -dc $ARCH | tar xf - -C <dir>   (snapshot = openclaw.json + state_copy, pre-upgrade schema 40)"
}

case "${1:-}" in
    isolation) do_isolation ;;
    rehearse) do_rehearse ;;
    cleanup) do_cleanup ;;
    all) do_isolation && do_rehearse && do_cleanup ;;
    undo) sed -n 2,12p "$0" ;;
    *) sed -n 2,12p "$0"; exit 2 ;;
esac
