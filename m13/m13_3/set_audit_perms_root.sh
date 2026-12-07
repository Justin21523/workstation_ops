#!/usr/bin/env bash
# M13-3: agent_audit -> justin:agent 775 (justin is not in group "agent", so this needs root). Changes only the directory itself.
set -euo pipefail
D=/mnt/c/ai_projects/agent_audit
[ "$(id -u)" -eq 0 ] || { echo "請用: sudo bash $0" >&2; exit 1; }
[ -d "$D" ] && [ ! -L "$D" ] || { echo "$D 不是目錄" >&2; exit 1; }
echo "before: $(stat -c '%U:%G %a' "$D")"
chown justin:agent "$D"
chmod 775 "$D"
echo "after:  $(stat -c '%U:%G %a' "$D")"
