#!/usr/bin/python3
"""C1: stand-in for at-spi-bus-launcher inside the agent-exec sandbox.
The real launcher starts its a11y dbus-daemon with a fixed config that has AppArmor mediation on; inside the sandbox that needs a write to the
read-only securityfs and every client connection fails.  This script owns org.a11y.Bus on the (private) session bus, runs a private a11y
dbus-daemon from accessibility.conf (apparmor disabled, same policy otherwise) and answers GetAddress.  Registry daemon is started by the
a11y bus through its normal service dir.  Exits when the session bus goes away; the a11y daemon dies with it (PDEATHSIG)."""
import ctypes, os, signal, subprocess, sys
import dbus, dbus.service
from dbus.mainloop.glib import DBusGMainLoop
from gi.repository import GLib

DBusGMainLoop(set_as_default=True)
libc = ctypes.CDLL("libc.so.6")
daemon = subprocess.Popen(["/usr/bin/dbus-daemon", "--config-file=/mnt/c/ai_tools/mcp-desktop/accessibility.conf", "--nofork", "--print-address=1"],
                          stdout=subprocess.PIPE, text=True, preexec_fn=lambda: libc.prctl(1, signal.SIGTERM))
ADDR = daemon.stdout.readline().strip()
if not ADDR: sys.exit("a11y_bus: private a11y daemon did not start")
PROPS = {"IsEnabled": True, "ScreenReaderEnabled": False}
IFS = "org.a11y.Status"


class A11y(dbus.service.Object):
    @dbus.service.method("org.a11y.Bus", out_signature="s")
    def GetAddress(self): return ADDR

    @dbus.service.method("org.freedesktop.DBus.Properties", in_signature="ss", out_signature="v")
    def Get(self, i, n):
        if i != IFS or n not in PROPS: raise dbus.exceptions.DBusException("unknown property")
        return dbus.Boolean(PROPS[n])

    @dbus.service.method("org.freedesktop.DBus.Properties", in_signature="s", out_signature="a{sv}")
    def GetAll(self, i): return {k: dbus.Boolean(v) for k, v in PROPS.items()} if i == IFS else {}

    @dbus.service.method("org.freedesktop.DBus.Properties", in_signature="ssv")
    def Set(self, i, n, v):
        if i != IFS or n not in PROPS: raise dbus.exceptions.DBusException("unknown property")
        PROPS[n] = bool(v)
        self.PropertiesChanged(IFS, {n: dbus.Boolean(PROPS[n])}, [])

    @dbus.service.signal("org.freedesktop.DBus.Properties", signature="sa{sv}as")
    def PropertiesChanged(self, i, ch, inv): pass


bus = dbus.SessionBus()
name = dbus.service.BusName("org.a11y.Bus", bus)
A11y(bus, "/org/a11y/bus")
loop = GLib.MainLoop()
GLib.timeout_add_seconds(1, lambda: (loop.quit() if (not bus.get_is_connected() or daemon.poll() is not None) else None) or True)
loop.run()
daemon.terminate()
