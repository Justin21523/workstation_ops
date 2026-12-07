#!/bin/bash
# M13-4b root actions. Safe to run again.
#   sudo bash /mnt/c/ai_projects/workstation_ops/m13/m13_4b/root_m13_4b.sh            all three sections
#   sudo bash .../root_m13_4b.sh chattr | swap | h3                                  one section
#   sudo bash .../root_m13_4b.sh undo [chattr|h3]                                    revert (swap has nothing to revert)
#        bash .../root_m13_4b.sh plan                                                no root: list what chattr would lock
# B  chattr +i on protected files   D4  move swap back into RAM   E1  H3 Discord notifications (token + old queue)
set -u -o pipefail
export PATH=/usr/sbin:/usr/bin:/sbin:/bin

M=/mnt/c/ai_projects/workstation_ops/m13/m13_4b
EV=$M/evidence
LIST=$EV/chattr_files.nul
ENV=/etc/h3-studio/h3-studio.env
SECURE=/root/m13_4b_backup
DB=/mnt/c/ai_projects/minimax-h3-comfyui/backend/var/dev-project/project.db
DBBAK=/mnt/backup6tb/m13_4b_h3db/project_before_skip.db
IDS=$EV/h3_skipped_deliveries.csv
LOG=/var/log/h3-studio/backend.log
HERMES_ENV=/home/justin/.hermes/.env
APP_ID=1503731349914390639
API=http://127.0.0.1:8000/api/v1

say() { printf '%s %s\n' "$(date '+%F %T')" "$*"; }
as_justin() { runuser -u justin -- "$@"; }

# ------------------------------------------------------------------ B: immutable files
find_protected() {   # NUL-separated regular files only (symlinks are skipped, directories stay writable)
    local d
    for d in /mnt/c/ai_models/diffusion/lora /mnt/c/ai_models/diffusion/intrinsic_loras /mnt/c/ai_models/audio/elio/rvc \
             /mnt/c/ai_projects/minimax-h3-comfyui/benchmarks/p12; do
        if [ -d "$d" ]; then find "$d" -type f -print0; else echo "skip (does not exist): $d" >&2; fi
    done
    for d in /mnt/c/ai_tools/RVC/assets /mnt/c/ai_tools/RVC/logs; do
        if [ -d "$d" ]; then
            find "$d" -type f \( -name '*.pth' -o -name '*.pt' -o -name '*.index' -o -name '*.onnx' \) -print0
        else echo "skip (does not exist): $d" >&2; fi
    done
}

summarise() {   # per-tree count and size of the NUL list in $1
    /usr/bin/python3 -I - "$1" <<'PY'
import os, sys
roots = ["/mnt/c/ai_models/diffusion/lora", "/mnt/c/ai_models/diffusion/intrinsic_loras", "/mnt/c/ai_models/audio/elio/rvc",
         "/mnt/c/ai_tools/RVC/assets", "/mnt/c/ai_tools/RVC/logs", "/mnt/c/ai_projects/minimax-h3-comfyui/benchmarks/p12"]
paths = [p for p in open(sys.argv[1], "rb").read().split(b"\0") if p]
total = 0
for r in roots:
    mine = [p for p in paths if os.fsdecode(p).startswith(r + "/")]
    size = sum(os.lstat(p).st_size for p in mine); total += size
    print(f"  {r}: {len(mine)} files, {size / 1e9:.2f} GB" + ("" if os.path.isdir(r) else "  (不存在，已跳過)"))
print(f"  total: {len(paths)} files, {total / 1e9:.2f} GB")
PY
}

count_immutable() {
    xargs -0 -r lsattr -d -- < "$LIST" 2>/dev/null | awk '$1 ~ /i/ {n++} END {print n+0}'
}

do_chattr() {
    say "== B chattr +i"
    local new=$EV/chattr_files.new.nul
    find_protected > "$new" || return 1
    # keep every path ever locked so that undo covers files from earlier runs too
    cat "$new" "$LIST" 2>/dev/null | sort -zu > "$new.merged"
    mv -f "$new.merged" "$LIST"; rm -f "$new"
    /usr/bin/python3 -I -c 'import os,sys; d=[p for p in open(sys.argv[1],"rb").read().split(b"\0") if p and os.path.isfile(p) and not os.path.islink(p)]; open(sys.argv[1],"wb").write(b"".join(p+b"\0" for p in d))' "$LIST" || return 1
    chown justin:justin "$LIST"
    summarise "$LIST"
    xargs -0 -r chattr +i -- < "$LIST" || return 1
    local want have
    want=$(tr -cd '\0' < "$LIST" | wc -c); have=$(count_immutable)
    say "immutable: $have / $want"
    [ "$want" -gt 0 ] && [ "$want" = "$have" ]
}

undo_chattr() {
    say "== undo B"
    [ -s "$LIST" ] || { say "no file list ($LIST), nothing to undo"; return 0; }
    /usr/bin/python3 -I -c 'import os,sys; sys.stdout.buffer.write(b"".join(p+b"\0" for p in open(sys.argv[1],"rb").read().split(b"\0") if p and os.path.isfile(p) and not os.path.islink(p)))' "$LIST" \
        | xargs -0 -r chattr -i -- || return 1
    say "immutable left: $(count_immutable)"
}

# ------------------------------------------------------------------ D4: swap back into RAM
meminfo() { awk -v k="$1:" '$1 == k {print $2}' /proc/meminfo; }
swaps_ok() {
    swapon --show=NAME,PRIO --noheadings | awk '$1 == "/dev/zram0" && $2 == 100 {z=1} $1 == "/swap.img" {s=1} END {exit !(z && s)}'
}
restore_swaps() {
    swapon -a 2>/dev/null
    if ! swapon --show=NAME --noheadings | grep -qx /dev/zram0; then
        systemctl restart systemd-zram-setup@zram0.service
        systemctl start dev-zram0.swap 2>/dev/null
        sleep 2
        swapon --show=NAME --noheadings | grep -qx /dev/zram0 || swapon -p 100 /dev/zram0
    fi
}
oom_counts() { find /sys/fs/cgroup -name memory.events -exec awk '$1 == "oom_kill" {s+=$2} END {print s+0}' {} + | awk '{s+=$1} END {print s+0}'; }

do_swap() {
    say "== D4 swap"
    local avail used queue
    avail=$(meminfo MemAvailable); used=$(( $(meminfo SwapTotal) - $(meminfo SwapFree) ))
    free -g; swapon --show
    if [ "$avail" -le 31457280 ]; then say "skip: MemAvailable $((avail / 1048576)) GiB <= 30 GiB"; return 0; fi
    if [ "$avail" -le $((used + 8388608)) ]; then say "skip: not enough room for $((used / 1048576)) GiB of swap plus 8 GiB margin"; return 0; fi
    queue=$(curl -s -m 5 http://127.0.0.1:8188/queue | tr -d ' ')
    case "$queue" in
        *'"queue_running":[]'*|"") ;;
        *) say "skip: ComfyUI is rendering, run '... root_m13_4b.sh swap' later"; return 0 ;;
    esac
    local oom_before; oom_before=$(oom_counts)
    trap 'restore_swaps' EXIT INT TERM
    say "swapoff -a (may take a few minutes)"
    if ! swapoff -a; then say "swapoff failed, restoring"; restore_swaps; trap - EXIT INT TERM; return 1; fi
    swapon -a
    systemctl restart systemd-zram-setup@zram0.service
    systemctl start dev-zram0.swap 2>/dev/null
    sleep 2
    swapon --show=NAME --noheadings | grep -qx /dev/zram0 || swapon -p 100 /dev/zram0
    trap - EXIT INT TERM
    free -g; swapon --show
    say "oom_kill total before $oom_before, after $(oom_counts)"
    if swaps_ok; then say "zram0 (prio 100) and /swap.img are both active"; else say "FAIL: swap layout wrong"; restore_swaps; swapon --show; return 1; fi
}

# ------------------------------------------------------------------ E1: H3 Discord notifications
h3_busy() {
    curl -s -m 8 "$API/pipeline/queue" | grep -qE '"render_status": ?"(RUNNING|SUBMITTED)"'
}
h3_wait() {
    local i
    for i in $(seq 1 60); do curl -s -m 3 -f "$API/health" >/dev/null && return 0; sleep 2; done
    return 1
}
env_tool() {   # env_tool check|write : the token goes from file to file, never to the screen or the argument list
    /usr/bin/python3 -I - "$1" "$HERMES_ENV" "$ENV" "$APP_ID" <<'PY'
import json, re, sys, urllib.request
mode, source, target, app_id = sys.argv[1:5]
values = re.findall(r"^DISCORD_BOT_TOKEN=(.*)$", open(source).read(), re.M)
token = values[-1].strip().strip("\"'") if values else ""
if not token:
    sys.exit("Hermes .env 沒有 DISCORD_BOT_TOKEN")
request = urllib.request.Request("https://discord.com/api/v10/users/@me",
                                 headers={"Authorization": "Bot " + token, "User-Agent": "DiscordBot (local, 1.0)"})
try:
    me = json.load(urllib.request.urlopen(request, timeout=20))
except Exception as exc:
    sys.exit(f"Hermes bot token 驗證失敗: {type(exc).__name__} {getattr(exc, 'code', '')}")
if me.get("id") != app_id:
    sys.exit("token 對應的 bot 不是預期的 Hermes bot")
wanted = {"H3_STUDIO_DISCORD_BOT_TOKEN": token, "H3_STUDIO_DISCORD_APPLICATION_ID": app_id}
text = open(target).read()
new = text
for key, value in wanted.items():
    pattern = re.compile(rf"^{key}=.*$", re.M)
    if pattern.search(new):
        new = pattern.sub(lambda _m, k=key, v=value: f"{k}={v}", new)
    else:
        new = new.rstrip("\n") + f"\n{key}={value}\n"
if mode == "check":
    print("same" if new == text else "change")
else:
    open(target, "w").write(new)   # in place: owner and mode stay as they are
    print("env updated")
PY
}

do_h3() {
    say "== E1 H3 Discord notifications"
    local state skip_needed=0 lines
    state=$(env_tool check) || return 1
    [ -f "$IDS" ] || skip_needed=1
    if [ "$state" = same ] && [ "$skip_needed" = 0 ]; then
        say "token already in place and old queue already skipped: no restart"
    else
        if h3_busy; then say "skip: H3 is rendering, run '... root_m13_4b.sh h3' later"; return 1; fi
        install -d -m 700 "$SECURE" || return 1
        [ -f "$SECURE/h3-studio.env.before" ] || install -m 600 "$ENV" "$SECURE/h3-studio.env.before" || return 1
        systemctl stop h3-studio || return 1
        if [ "$skip_needed" = 1 ]; then
            if [ ! -f "$DBBAK" ]; then
                install -d -o justin -g justin -m 700 "${DBBAK%/*}" \
                    && as_justin sqlite3 "$DB" ".backup '$DBBAK.part'" \
                    && [ "$(as_justin sqlite3 "$DBBAK.part" 'PRAGMA integrity_check;')" = ok ] \
                    && mv -f "$DBBAK.part" "$DBBAK" \
                    || { say "FAIL: database backup"; systemctl start h3-studio; return 1; }
                say "database backup: $DBBAK (integrity ok)"
            fi
            as_justin sqlite3 -csv "$DB" "SELECT id, status FROM notification_deliveries WHERE status IN ('PENDING','FAILED','SENDING') ORDER BY id;" > "$IDS.tmp" \
                || { systemctl start h3-studio; return 1; }
            tr -d '\r' < "$IDS.tmp" > "$IDS"; rm -f "$IDS.tmp"; chown justin:justin "$IDS"
            say "rows to mark SKIPPED: $(wc -l < "$IDS")"
            if ! awk -F, 'BEGIN {print "BEGIN IMMEDIATE;"} /^[0-9a-f-]+,[A-Z]+$/ {printf "UPDATE notification_deliveries SET status=\047SKIPPED\047 WHERE id=\047%s\047;\n", $1} END {print "COMMIT;"}' "$IDS" \
                    | as_justin sqlite3 -bail "$DB"; then
                say "FAIL: update"; mv -f "$IDS" "$IDS.failed"; systemctl start h3-studio; return 1
            fi
            as_justin sqlite3 -readonly "$DB" "SELECT channel, status, count(*) FROM notification_deliveries GROUP BY 1,2;"
        fi
        env_tool write || { systemctl start h3-studio; return 1; }
        lines=$(wc -l < "$LOG")
        echo "$lines" > "$EV/h3_log_offset.txt"; chown justin:justin "$EV/h3_log_offset.txt"
        systemctl start h3-studio || return 1
    fi
    h3_wait || { say "FAIL: H3 API did not come back"; return 1; }
    say "h3-studio: $(systemctl is-active h3-studio)"
    if [ ! -f "$EV/h3_test_notification.json" ]; then
        say "sending H3's own test notification"
        curl -s -m 90 -X POST -H 'Content-Type: application/json' -d '{}' "$API/operations/test-notification" | tee "$EV/h3_test_notification.json"; echo
        chown justin:justin "$EV/h3_test_notification.json"
    fi
    sleep 45
    lines=$(cat "$EV/h3_log_offset.txt" 2>/dev/null || echo 0)
    local bad; bad=$(tail -n +"$((lines + 1))" "$LOG" | grep -c '401 Unauthorized')
    say "new '401 Unauthorized' lines since restart: $bad"
    [ "$bad" = 0 ]
}

undo_h3() {
    say "== undo E1"
    [ -f "$SECURE/h3-studio.env.before" ] || [ -f "$IDS" ] || { say "nothing to undo"; return 0; }
    systemctl stop h3-studio || return 1
    if [ -f "$SECURE/h3-studio.env.before" ]; then cat "$SECURE/h3-studio.env.before" > "$ENV" && say "env restored"; fi
    if [ -f "$IDS" ]; then
        # only rows that are still SKIPPED go back to their saved status
        awk -F, 'BEGIN {print "BEGIN IMMEDIATE;"} /^[0-9a-f-]+,[A-Z]+$/ {printf "UPDATE notification_deliveries SET status=\047%s\047 WHERE id=\047%s\047 AND status=\047SKIPPED\047;\n", $2, $1} END {print "COMMIT;"}' "$IDS" \
            | as_justin sqlite3 -bail "$DB" && { say "delivery statuses restored"; mv -f "$IDS" "$IDS.undone.$(date +%s)"; }
    fi
    rm -f "$EV/h3_test_notification.json"
    systemctl start h3-studio && h3_wait; say "h3-studio: $(systemctl is-active h3-studio)"
}

# ------------------------------------------------------------------ main
if [ "${1:-}" = plan ]; then
    tmp=$(mktemp) && find_protected > "$tmp" && summarise "$tmp"; rm -f -- "$tmp"; exit 0
fi
[ "$(id -u)" = 0 ] || { echo "請用: sudo bash $M/root_m13_4b.sh"; exit 1; }
RUNLOG=$EV/root_run_$(date +%Y%m%d_%H%M%S).log
exec > >(tee -a "$RUNLOG") 2>&1
RESULT=""
run() { if "$2"; then RESULT="$RESULT  $1: OK\n"; else RESULT="$RESULT  $1: FAIL\n"; fi; }
case "${1:-all}" in
    all)    run "B chattr" do_chattr; run "D4 swap" do_swap; run "E1 h3" do_h3 ;;
    chattr) run "B chattr" do_chattr ;;
    swap)   run "D4 swap" do_swap ;;
    h3)     run "E1 h3" do_h3 ;;
    undo)
        case "${2:-all}" in
            all)    run "undo chattr" undo_chattr; run "undo h3" undo_h3 ;;
            chattr) run "undo chattr" undo_chattr ;;
            h3)     run "undo h3" undo_h3 ;;
            *)      echo "undo [chattr|h3]"; exit 2 ;;
        esac ;;
    *) echo "用法: $0 [all|chattr|swap|h3|undo [chattr|h3]|plan]"; exit 2 ;;
esac
chown justin:justin "$RUNLOG"
printf '\n== 結果\n%b記錄檔: %s\n' "$RESULT" "$RUNLOG"
case "$RESULT" in *FAIL*) exit 1 ;; esac
