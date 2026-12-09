eval "$(sed -n '/^export/p' /mnt/c/ai_tools/mcp-desktop/sandbox_inner.sh)"
cat > /tmp/in.sh <<'IN'
KWIN_SCREENSHOT_NO_PERMISSION_CHECKS=1 kwin_wayland --virtual --socket t1 --width 1280 --height 720 --no-lockscreen --no-global-shortcuts >/tmp/kwin.log 2>&1 &
sleep 4
echo "compositingType: $(dbus-send --session --print-reply --dest=org.kde.KWin /Compositor org.freedesktop.DBus.Properties.Get string:org.kde.kwin.Compositing string:compositingType | tail -1)"
dbus-send --session --print-reply --dest=org.kde.KWin /KWin org.kde.KWin.supportInformation | tr '\\' '\n' | grep -iE "OpenGL (renderer|vendor|version)|Compositing Type|Driver|GL_RENDERER|renderer string" | head -8
IN
dbus-run-session bash /tmp/in.sh
