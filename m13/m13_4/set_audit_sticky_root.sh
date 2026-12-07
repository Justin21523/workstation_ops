#!/usr/bin/env bash
# M13-4: sticky bit on agent_audit so only a file's owner can delete or rename it. Changes only the directory itself.
set -euo pipefail
D=/mnt/c/ai_projects/agent_audit
[ "$(id -u)" -eq 0 ] || { echo "請用: sudo bash $0" >&2; exit 1; }
[ -d "$D" ] && [ ! -L "$D" ] || { echo "$D 不是目錄" >&2; exit 1; }
echo "before: $(stat -c '%U:%G %a' "$D")"
chmod 1775 "$D"
echo "after:  $(stat -c '%U:%G %a' "$D")"
