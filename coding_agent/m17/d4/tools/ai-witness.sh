#!/usr/bin/env bash
# ai-witness start <name> | stop | status   (M17 D4) - read-only asciinema recording of the current ai-<cli> tmux session + witness sheet.
set -uo pipefail
SES=${AI_SESSION:-$(tmux display-message -p '#S' 2>/dev/null || true)}
W=/mnt/c/ai_projects/workstation_ops/coding_agent/m17/witness; mkdir -p "$W"; ST=/tmp/ai-witness.$(id -u)/${SES:-none}; mkdir -p "$(dirname "$ST")"
case "${1:-status}" in
  start)
    name=${2:-session}; [ -n "$SES" ] || { echo "ai-witness: not inside an ai tmux session"; exit 2; }
    [ -f "$ST.pid" ] && kill -0 "$(cat "$ST.pid")" 2>/dev/null && { echo "ai-witness: already recording ($(cat "$ST.cast"))"; exit 1; }
    cast="$W/witness_${name//[^A-Za-z0-9_-]/_}_$(date +%Y%m%d_%H%M%S).cast"
    nohup asciinema rec --overwrite -q -c "tmux attach -r -t $SES" "$cast" >/dev/null 2>&1 &
    echo $! > "$ST.pid"; echo "$cast" > "$ST.cast"; echo "$name" > "$ST.name"; date +%s > "$ST.t0"
    echo "recording started: $cast" ;;
  stop)
    [ -f "$ST.pid" ] || { echo "ai-witness: no recording"; exit 1; }
    pid=$(cat "$ST.pid"); kill -INT "$pid" 2>/dev/null; sleep 2; kill -0 "$pid" 2>/dev/null && kill -TERM "$pid" 2>/dev/null; sleep 1
    cast=$(cat "$ST.cast"); name=$(cat "$ST.name"); dur=$(( $(date +%s) - $(cat "$ST.t0") ))
    [ -s "$cast" ] || { echo "ai-witness: cast file is empty: $cast"; rm -f "$ST".*; exit 1; }
    sum=$(sha256sum "$cast" | cut -d' ' -f1); sheet="${cast%.cast}.md"
    { echo "# Witness sheet: $name"; echo; echo "- session: $SES"; echo "- cast: $cast"; echo "- sha256: $sum"; echo "- duration_s: ~$dur"; echo "- engine: $(engine-switch status)";
      echo "- project: $(pwd)"; echo "- git: $(git -C . rev-parse --short HEAD 2>/dev/null) $(git -C . status --short 2>/dev/null | wc -l) changed file(s)"; echo "- Justin sign-off: "; } > "$sheet"
    rm -f "$ST".*; echo "recording stopped; sheet: $sheet (sha256 ${sum:0:16}...)" ;;
  status) if [ -f "$ST.pid" ] && kill -0 "$(cat "$ST.pid")" 2>/dev/null; then echo "recording: $(cat "$ST.cast")"; else echo "not recording"; fi ;;
  *) echo "usage: ai-witness start <name> | stop | status"; exit 2;;
esac
