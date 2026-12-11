#!/bin/bash
# C1: shim in front of /usr/bin/dbus-run-session (kwin-mcp calls it by name). Inside agent-exec the bus daemon cannot query AppArmor
# (read-only /sys), so use a private session config with apparmor mediation disabled. Only used inside the sandbox.
# M17 D2: before the session starts, copy the physical desktop's appearance snapshot into the (tmpfs) XDG_CONFIG_HOME kwin-mcp just created.
[ -n "${XDG_CONFIG_HOME:-}" ] && /usr/bin/python3 /mnt/c/ai_tools/mcp-desktop/sandbox_init.py apply "$XDG_CONFIG_HOME" || true
exec /usr/bin/dbus-run-session --config-file=/mnt/c/ai_tools/mcp-desktop/session.conf "$@"
