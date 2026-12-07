#!/bin/bash
# M13-6b root part (repeatable; `undo` supported). Result of the preflight: nothing in M13-6b needs new root privileges --
# the handoff dir was created through agent-exec (sandbox user agent), everything else is user-level (systemd --user, ~/.hermes, agent scripts).
# This script therefore only (re)creates the handoff directory with the right owner/mode/ACL if it is missing, and `check` verifies it.
#   sudo bash root_m13_6b.sh [all|check|undo]
set -u
H=/mnt/c/ai_projects/agent_work/openclaw/handoff
case "${1:-all}" in
  all)
    install -d -o agent -g agent -m 2775 "$H"
    setfacl -m u:justin:rwx "$H"; setfacl -d -m u:justin:rwx "$H"
    echo "handoff dir ready: $(stat -c '%U:%G %a' "$H")";;
  check)
    stat -c 'handoff %U:%G %a' "$H"; getfacl -p "$H" | grep -E 'user:justin|mask';;
  undo)
    # only removes the dir when empty (task inputs are never deleted here; media-tmp-clean moves old ones to the trash)
    rmdir "$H" 2>/dev/null && echo "removed empty $H" || echo "kept $H (not empty or absent)";;
  *) echo "usage: $0 [all|check|undo]"; exit 2;;
esac
