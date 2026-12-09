export XDG_RUNTIME_DIR=$(mktemp -d /tmp/xdg.XXXXXX); export XDG_DATA_DIRS=/mnt/c/ai_tools/mcp-desktop/share:/usr/share; export PATH=/mnt/c/ai_tools/mcp-desktop/bin:$PATH; export HOME=/tmp/home; mkdir -p $HOME
export LIBGL_ALWAYS_SOFTWARE=1 $KC
cat > /tmp/inner.sh <<'IN'
kwin_wayland --virtual --socket t1 --width 800 --height 600 --no-lockscreen --no-global-shortcuts --no-kactivities > /work/tool_out/desktop-probe-main/kwin.log 2>&1 &
sleep 4
dbus-send --session --print-reply --dest=org.kde.KWin /Compositor org.freedesktop.DBus.Properties.Get string:org.kde.kwin.Compositing string:compositingType 2>&1 | tail -2
grep -iE "egl|render|composit|opengl|qpainter|fail|error|cannot|unable" /work/tool_out/desktop-probe-main/kwin.log | head -20
IN
dbus-run-session bash /tmp/inner.sh
