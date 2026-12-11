import gi
gi.require_version("Gtk", "4.0")
from gi.repository import Gtk
class A(Gtk.Application):
    def do_activate(self):
        w = Gtk.ApplicationWindow(application=self, title="d2-gtk4"); b = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        for t in ("GTK4 label", "Another label"): b.append(Gtk.Label(label=t))
        b.append(Gtk.Entry()); b.append(Gtk.Button(label="Button")); w.set_child(b); w.set_default_size(1200, 800); w.present()
A(application_id="d2.gtk4test").run()
