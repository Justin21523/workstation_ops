#!/bin/bash
# M13-4c root actions. Safe to run again.
#   sudo bash /mnt/c/ai_projects/workstation_ops/m13/m13_4c/root_m13_4c.sh          install the daily timer and run it once
#   sudo bash .../root_m13_4c.sh undo     remove the timer and unlock the files this timer locked
#        bash .../root_m13_4c.sh plan     no root: list what the first run would lock
set -u -o pipefail
export PATH=/usr/sbin:/usr/bin:/sbin:/bin
M=/mnt/c/ai_projects/workstation_ops/m13/m13_4c
EV=$M/evidence
BIN=/usr/local/sbin/m13-chattr-new-assets
UNIT=/etc/systemd/system/chattr-new-assets
LIST=$EV/chattr_new_files.nul
say() { printf '%s %s\n' "$(date '+%F %T')" "$*"; }

if [ "${1:-}" = plan ]; then exec /usr/bin/python3 -I "$M/chattr_new_assets.py" --dry-run; fi
[ "$(id -u)" = 0 ] || { echo "請用: sudo bash $M/root_m13_4c.sh"; exit 1; }
RUNLOG=$EV/root_run_$(date +%Y%m%d_%H%M%S).log
exec > >(tee -a "$RUNLOG") 2>&1

do_install() {
    say "== install chattr-new-assets (daily 04:45)"
    install -o root -g root -m 755 "$M/chattr_new_assets.py" "$BIN" || return 1
    cat > "$UNIT.service" <<UNITEOF || return 1
[Unit]
Description=M13-4c: lock new LoRA / RVC files (chattr +i)

[Service]
Type=oneshot
ExecStart=/usr/bin/python3 -I $BIN
Nice=10
UNITEOF
    cat > "$UNIT.timer" <<'UNITEOF' || return 1
[Unit]
Description=M13-4c: daily chattr +i on new protected assets

[Timer]
OnCalendar=*-*-* 04:45:00
Persistent=true

[Install]
WantedBy=timers.target
UNITEOF
    chmod 644 "$UNIT.service" "$UNIT.timer"
    systemctl daemon-reload || return 1
    systemctl enable --now chattr-new-assets.timer || return 1
    say "first run"
    systemctl start chattr-new-assets.service
    local result; result=$(systemctl show -p Result --value chattr-new-assets.service)
    chown justin:justin "$EV"/chattr_new_assets.log "$LIST" 2>/dev/null
    tail -n 25 "$EV/chattr_new_assets.log"
    systemctl list-timers chattr-new-assets.timer --no-pager | head -3
    say "result: $result"
    [ "$result" = success ] && [ "$(systemctl is-enabled chattr-new-assets.timer)" = enabled ]
}

do_undo() {
    say "== undo"
    systemctl disable --now chattr-new-assets.timer 2>/dev/null
    rm -f /etc/systemd/system/chattr-new-assets.service /etc/systemd/system/chattr-new-assets.timer /usr/local/sbin/m13-chattr-new-assets
    systemctl daemon-reload
    if [ -s "$LIST" ]; then
        /usr/bin/python3 -I -c 'import os,sys; sys.stdout.buffer.write(b"".join(p+b"\0" for p in open(sys.argv[1],"rb").read().split(b"\0") if p and os.path.isfile(p) and not os.path.islink(p)))' "$LIST" \
            | xargs -0 -r chattr -i -- || return 1
        mv -f "$LIST" "$LIST.undone.$(date +%s)"
        say "files locked by the timer are unlocked (M13-4b files stay locked: use root_m13_4b.sh undo chattr)"
    else
        say "the timer had locked nothing"
    fi
}

case "${1:-install}" in
    install) do_install; rc=$? ;;
    undo)    do_undo; rc=$? ;;
    *)       echo "用法: $0 [install|undo|plan]"; exit 2 ;;
esac
chown justin:justin "$RUNLOG"
printf '\n== 結果: %s\n記錄檔: %s\n' "$([ $rc = 0 ] && echo OK || echo FAIL)" "$RUNLOG"
exit $rc
