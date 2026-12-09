export XDG_RUNTIME_DIR=$(mktemp -d /tmp/xdg.XXXXXX); export XDG_DATA_DIRS=/mnt/c/ai_tools/mcp-desktop/share:/usr/share; export PATH=/mnt/c/ai_tools/mcp-desktop/bin:$PATH; export HOME=/tmp/home; mkdir -p $HOME
export LIBGL_ALWAYS_SOFTWARE=1 KWIN_COMPOSE=O2 KWIN_OPENGL_INTERFACE=egl EGL_PLATFORM=surfaceless LIBGL_ALWAYS_SOFTWARE=1 MESA_LOADER_DRIVER_OVERRIDE=swrast
cat > /tmp/inner.sh <<'IN'
KWIN_SCREENSHOT_NO_PERMISSION_CHECKS=1 kwin_wayland --virtual --socket t1 --width 800 --height 600 --no-lockscreen --no-global-shortcuts > /work/tool_out/desktop-probe-main/kwin.log 2>&1 &
sleep 3
WAYLAND_DISPLAY=t1 kwrite >/dev/null 2>&1 &
sleep 4
export WAYLAND_DISPLAY=t1; R=/work/tool_out/desktop-probe-main/res.txt; (wayland-info 2>&1 | grep -E "interface:" | grep -iE "capture|screencopy|screencast|image" | cut -c1-120; grim /work/tool_out/desktop-probe-main/grim.png 2>&1 | head -3; ls -la /work/tool_out/desktop-probe-main/grim.png) > $R 2>&1
/mnt/c/ai_tools/agent/kwin-mcp/venv/bin/python - <<'PY'
import dbus, os
bus=dbus.SessionBus(); o=bus.get_object("org.kde.KWin","/org/kde/KWin/ScreenShot2"); i=dbus.Interface(o,"org.kde.KWin.ScreenShot2")
print("version", o.Get("org.kde.KWin.ScreenShot2","Version",dbus_interface="org.freedesktop.DBus.Properties"))
for name,args in (("CaptureWorkspace",()),("CaptureScreen",("Virtual-0",)),("CaptureActiveScreen",())):
    r,w=os.pipe()
    try:
        res=getattr(i,name)(*args,{"native-resolution":dbus.Boolean(False)},dbus.types.UnixFd(w)); os.close(w); d=os.read(r,100); print(name,"OK",dict(res).get("width"),len(d))
    except Exception as e: print(name,"ERR",str(e)[:150])
PY
IN
dbus-run-session bash /tmp/inner.sh
