#!/bin/bash
# real-desktop-kill [--clear|--status]: C2 emergency stop for the real-desktop track.
#   (no args) write the STOP flag first (every /mcp/real call is refused from this instant), then kill the real backends
#   (real_gate.py, computer-use-linux, overlay), print elapsed time. Safe to run twice.
#   --clear   remove the STOP flag.   --status   print flag state.
PATH=/usr/bin:/bin
FLAG=/mnt/c/ai_projects/agent_work/real_STOP
LOG=$HOME/.local/state/real-desktop-kill.log; mkdir -p "${LOG%/*}"
case "$1" in
  --clear) rm -f "$FLAG"; echo "real-desktop-kill: STOP cleared"; echo "$(date '+%F %T.%3N') clear" >> "$LOG"; exit 0 ;;
  --status) [ -e "$FLAG" ] && echo "STOP set: $(cat $FLAG)" || echo "STOP clear"; exit 0 ;;
esac
t0=$(date +%s.%N)
echo "$(date +%s.%N) real-desktop-kill" > "$FLAG"
pkill -KILL -f 'real-desktop/real_gate.py' 2>/dev/null
pkill -KILL -f 'computer-use-linux-linux-x64' 2>/dev/null
pkill -KILL -f 'computer-use-linux mcp' 2>/dev/null
pkill -KILL -f 'computer-use-linux-indicator' 2>/dev/null
pkill -KILL -f 'real_overlay.py' 2>/dev/null
for k in $(pgrep -f 'real-desktop/node_modules' 2>/dev/null); do kill -KILL $k 2>/dev/null; done
el=$(echo "$(date +%s.%N) - $t0" | bc)
msg=$(printf 'real-desktop-kill: STOP set, backends killed in %.3f s (clear with --clear)' "$el")
echo "$msg"; echo "$(date '+%F %T.%3N') $msg" >> "$LOG"
[ -t 1 ] || notify-send -a real-desktop-kill -u critical -i process-stop "real-desktop-kill" "$msg" 2>/dev/null
exit 0
