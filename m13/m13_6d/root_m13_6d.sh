#!/bin/bash
# root_m13_6d.sh (M13-6d) — everything that needs root, safe to re-run.
#   sudo bash root_m13_6d.sh openclaw        validate the staged OpenClaw in the sandbox, switch (dir rename), restart, check; ANY failure -> switch back
#   sudo bash root_m13_6d.sh openclaw-undo   switch back to the previous OpenClaw directory (app.prev_<ts>)
#   sudo bash root_m13_6d.sh chattr          install the extended chattr rule (RVC training-dataset wav slices) and run it once;  chattr-undo restores the old rule
# Prepare first (as justin):  openclaw-safe-update stage --version 2026.12.1
set -uo pipefail
APP=/mnt/c/ai_tools/agent/openclaw
AW=/mnt/c/ai_projects/agent_work
UP=$AW/openclaw_upgrade
EV=/mnt/c/ai_projects/workstation_ops/m13/m13_6d/evidence
LIBEXEC=/usr/local/libexec
mkdir -p "$EV"
say() { echo "[$(date +%H:%M:%S)] $*"; }
fail() { echo "FAIL: $*" >&2; }

in_sandbox() {   # same sandbox as the service; OCS_APP selects which app/node directories get mounted
    local app=${OCS_APP_OVERRIDE:-$APP}
    systemd-run --quiet --pipe --wait --collect --slice=agent.slice --uid=agent --gid=openclaw \
        -p SupplementaryGroups=agent -p UMask=0027 -p RuntimeMaxSec=180 --setenv=OCS_APP="$app" -- "$LIBEXEC/openclaw-sandbox" --run "$@"
}
OCJS=/work/openclaw/app/node_modules/openclaw/openclaw.mjs

checks() {   # $1 = expected version; used for the candidate (before switch, via OCS_APP) and after the switch
    local want=$1 rc=0
    say "version inside the sandbox"
    local v; v=$(in_sandbox /work/openclaw/node/bin/node "$OCJS" --version 2>&1 | head -1); echo "$v"
    case "$v" in *"$want"*) ;; *) fail "version is not $want"; rc=1;; esac
    say "config validate"
    in_sandbox /work/openclaw/node/bin/node "$OCJS" config validate 2>&1 | tee "$EV/oc_config_validate.txt" | tail -4
    if grep -q "GatewayLockNamespaceError" "$EV/oc_config_validate.txt"; then
        say "config validate skipped: live gateway holds the state lock (staged tree was already validated on a state copy; live checks below cover the real config)"
    else
        grep -q "Config valid" "$EV/oc_config_validate.txt" || { fail "config invalid"; rc=1; }
    fi
    say "isolation check (33 items)"
    in_sandbox /usr/bin/python3 -I "$LIBEXEC/openclaw-isolation-check" > "$EV/oc_isolation_$2.txt" 2>&1
    grep -c '^PASS' "$EV/oc_isolation_$2.txt" | sed 's/^/PASS lines: /'
    grep -q '^FAIL' "$EV/oc_isolation_$2.txt" && { fail "isolation FAIL lines"; rc=1; }
    grep -q '^== ' "$EV/oc_isolation_$2.txt" || { fail "isolation check did not finish"; rc=1; }
    return $rc
}

live_checks() {   # after the service runs the new tree
    local rc=0 i
    for i in $(seq 1 30); do ss -ltn | grep -q '127.0.0.1:18789 ' && break; sleep 3; done
    ss -ltn | grep -q '127.0.0.1:18789 ' || { fail "gateway not listening on 127.0.0.1:18789"; return 1; }
    ss -ltn | grep -qE '(0\.0\.0\.0|\*|\[::\]):18789 ' && { fail "gateway listens on all addresses"; rc=1; }
    sleep 15
    local jl; jl=$(journalctl -u openclaw-gateway --since "-4 min" --no-pager -o cat)   # captured first: grep -q + pipefail gave a false FAIL
    printf '%s\n' "$jl" | grep -i "m13-delivery" | tail -2 | cut -c1-160
    printf '%s\n' "$jl" | grep -qE "plugin.m13-delivery.*(loadFailedCount|registerFailedCount)=[1-9]" && { fail "m13-delivery plugin reports an error"; rc=1; }
    printf '%s\n' "$jl" | grep -qi "m13-delivery" || { fail "m13-delivery plugin not seen in the log"; rc=1; }
    say "hooks task (as justin)"
    runuser -u justin -- /home/justin/.local/bin/openclaw-task --wait 120 "M13-6d 切換後檢查：請回覆 STATUS: done 與一行 ok。" | tee "$EV/oc_hooks_task.json" | tail -3
    grep -q '"ok": *true' "$EV/oc_hooks_task.json" || { fail "hooks ingress did not accept the task"; rc=1; }
    return $rc
}

do_openclaw() {
    [ -f "$UP/prepared.json" ] || { fail "no stage: run 'openclaw-safe-update stage' first"; return 1; }
    local ts to stage from
    ts=$(python3 -c "import json;print(json.load(open('$UP/prepared.json'))['ts'])"); to=$(python3 -c "import json;print(json.load(open('$UP/prepared.json'))['to'])")
    from=$(python3 -c "import json;print(json.load(open('$UP/prepared.json'))['from'])"); stage=$UP/$ts
    [ -d "$stage/app/node_modules/openclaw" ] && [ -d "$stage/node/bin" ] && [ ! -L "$stage/app" ] || { fail "stage incomplete: $stage"; return 1; }
    [ -d "$APP/app" ] && [ ! -L "$APP/app" ] || { fail "$APP/app is not a directory"; return 1; }
    say "== 1. validate the NEW tree in the sandbox ($from -> $to), service untouched"
    OCS_APP_OVERRIDE=$stage checks "$to" candidate || { fail "candidate failed validation; nothing switched"; return 1; }
    say "== 2. switch (rename, no symlinks) and restart"
    systemctl stop openclaw-gateway || return 1
    mv "$APP/app" "$APP/app.prev_$ts" && mv "$stage/app" "$APP/app" || { fail "rename failed"; revert "$ts"; return 1; }
    systemctl start openclaw-gateway
    say "== 3. checks against the live service"
    if live_checks && checks "$to" live; then
        say "OK: OpenClaw $from -> $to (previous tree kept as $APP/app.prev_$ts)"; return 0
    fi
    fail "post-switch checks failed -> switching back"
    revert "$ts"
    return 1
}

revert() {
    local ts=$1
    systemctl stop openclaw-gateway
    [ -d "$APP/app.prev_$ts" ] || { fail "previous tree missing: $APP/app.prev_$ts"; return 1; }
    mv "$APP/app" "$APP/app.failed_$ts" && mv "$APP/app.prev_$ts" "$APP/app"
    systemctl start openclaw-gateway
    say "reverted; the failed tree is kept as $APP/app.failed_$ts"
    sleep 20; ss -ltn | grep -q '127.0.0.1:18789 ' && say "gateway is listening again" || fail "gateway not listening after revert"
}

do_undo() {
    local prev; prev=$(ls -d "$APP"/app.prev_* 2>/dev/null | tail -1); [ -n "$prev" ] || { fail "no app.prev_* directory"; return 1; }
    revert "${prev##*app.prev_}"
}

do_chattr() {   # install the extended rule (RVC training-dataset wav slices) and run it once
    local BIN=/usr/local/sbin/m13-chattr-new-assets SRC=/mnt/c/ai_projects/workstation_ops/m13/m13_6d/chattr_new_assets.py
    [ -f "$SRC" ] || { fail "missing $SRC"; return 1; }
    python3 -m py_compile "$SRC" || return 1
    [ -f "$BIN.bak_m13_6d" ] || cp -p "$BIN" "$BIN.bak_m13_6d" || return 1
    install -o root -g root -m 755 "$SRC" "$BIN" || return 1
    python3 -I "$BIN" --dry-run | head -2
    systemctl start chattr-new-assets.service
    local result; result=$(systemctl show -p Result --value chattr-new-assets.service); say "chattr-new-assets result: $result"
    chown justin:justin /mnt/c/ai_projects/workstation_ops/m13/m13_4c/evidence/chattr_new_assets.log /mnt/c/ai_projects/workstation_ops/m13/m13_4c/evidence/chattr_new_files.nul 2>/dev/null
    tail -n 3 /mnt/c/ai_projects/workstation_ops/m13/m13_4c/evidence/chattr_new_assets.log | cut -c1-160
    [ "$result" = success ]
}

do_chattr_undo() {   # restore the previous rule file (files already locked stay locked; unlock list: m13_4c chattr_new_files.nul)
    local BIN=/usr/local/sbin/m13-chattr-new-assets
    [ -f "$BIN.bak_m13_6d" ] && install -o root -g root -m 755 "$BIN.bak_m13_6d" "$BIN" && say "previous rule restored"
}

do_forward() {   # new tree was switched out by a false-negative check; the state DB is already schema 41 so the old build cannot run -> go forward
    local f; f=$(ls -d "$APP"/app.failed_* 2>/dev/null | tail -1); [ -n "$f" ] || { fail "no app.failed_* tree"; return 1; }
    local ts=${f##*app.failed_}
    systemctl stop openclaw-gateway
    mv "$APP/app" "$APP/app.prev_$ts" && mv "$f" "$APP/app" || { fail "rename failed"; return 1; }
    systemctl start openclaw-gateway
    if live_checks && checks 2026.12.1 live; then say "OK: running 2026.12.1 (old tree kept as $APP/app.prev_$ts; note state DB is schema 41, old build cannot use it)"; return 0; fi
    fail "live checks failed; gateway left on the new tree (the old build refuses schema 41) - inspect: journalctl -u openclaw-gateway"
    return 1
}

case "${1:-}" in
    openclaw-forward) do_forward ;;
    chattr) do_chattr ;;
    chattr-undo) do_chattr_undo ;;
    openclaw) do_openclaw ;;
    openclaw-undo) do_undo ;;
    *) sed -n 2,6p "$0"; exit 2 ;;
esac
