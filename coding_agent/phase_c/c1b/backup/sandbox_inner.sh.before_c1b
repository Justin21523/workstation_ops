#!/bin/bash
# Runs INSIDE agent-exec (bwrap): kwin-mcp server + private dbus-run-session + kwin_wayland --virtual + a11y bus + the apps it launches.
# No network, / read-only, only /work/tool_out/desktop-<client>-<job> writable, /tmp is a private tmpfs, /run/user and /run/dbus are empty tmpfs
# (host session bus, wayland-0, pipewire, at-spi sockets do not exist here).  No GPU nodes: KWin = QPainter, apps = software rendering.
export XDG_RUNTIME_DIR=$(mktemp -d /tmp/xdg.XXXXXX)
export XDG_DATA_DIRS=/mnt/c/ai_tools/mcp-desktop/share:/usr/local/share:/usr/share
export PATH=/mnt/c/ai_tools/mcp-desktop/bin:/usr/local/bin:/usr/bin:/bin
export HOME=/tmp/home; mkdir -p "$HOME"
export LANG=C.UTF-8 LC_ALL=C.UTF-8
export LIBGL_ALWAYS_SOFTWARE=1 GALLIUM_DRIVER=llvmpipe MESA_SHADER_CACHE_DISABLE=true
export XDG_CONFIG_DIRS=/mnt/c/ai_tools/mcp-desktop/xdg:/etc/xdg
export GTK_USE_PORTAL=0 QT_NO_XDG_DESKTOP_PORTAL=1
exec /mnt/c/ai_tools/agent/kwin-mcp/venv/bin/kwin-mcp
