#!/bin/bash
# Runs INSIDE agent-exec (bwrap): kwin-mcp server + private dbus-run-session + kwin_wayland --virtual + a11y bus + the apps it launches.
# No network, / read-only, only /work/tool_out/desktop-<client>-<job> writable, /tmp is a private tmpfs, /run/user and /run/dbus are empty tmpfs
# (host session bus, wayland-0, pipewire, at-spi sockets do not exist here).  No GPU nodes: KWin = QPainter, apps = software rendering.
export XDG_RUNTIME_DIR=$(mktemp -d /tmp/xdg.XXXXXX)
export XDG_DATA_DIRS=/mnt/c/ai_tools/mcp-desktop/share:/usr/local/share:/usr/share
export PATH=/mnt/c/ai_tools/mcp-desktop/bin:/usr/local/bin:/usr/bin:/bin
export HOME=/tmp/home; mkdir -p "$HOME"
export LANG=C.UTF-8 LC_ALL=C.UTF-8
# C1b: --dri-igpu gives the iGPU render node only -> KWin composites with OpenGL (radeonsi); Chromium stays on SwiftShader (its own flags)
export MESA_SHADER_CACHE_DISABLE=true
export XDG_CONFIG_DIRS=/mnt/c/ai_tools/mcp-desktop/xdg:/etc/xdg
export GTK_USE_PORTAL=0 QT_NO_XDG_DESKTOP_PORTAL=1
# M17 D2: appearance parity with the physical desktop (KDE Breeze Dark; the look itself comes from appearance/ via sandbox_init.py)
export SHELL=/bin/bash XDG_CURRENT_DESKTOP=KDE KDE_SESSION_VERSION=6 QT_QPA_PLATFORMTHEME=kde KWIN_DISABLE_VULKAN=1
export XCURSOR_THEME=DMZ-White XCURSOR_SIZE=32
export XDG_CONFIG_DIRS=/mnt/c/ai_tools/mcp-desktop/appearance:$XDG_CONFIG_DIRS
exec /mnt/c/ai_tools/agent/kwin-mcp/venv/bin/kwin-mcp --screenshot-images
