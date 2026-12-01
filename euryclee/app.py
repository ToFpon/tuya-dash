"""Point d'entrée d'Euryclée : une seule instance, une seule fenêtre."""

from __future__ import annotations

import os
import signal
import sys

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gdk, Gio, GLib, Gtk  # noqa: E402

from . import APP_ID, APP_NAME, VERSION  # noqa: E402
from .i18n import tr  # noqa: E402

DATA_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data")


class EurycleeApp(Adw.Application):
    def __init__(self):
        super().__init__(application_id=APP_ID, flags=Gio.ApplicationFlags.DEFAULT_FLAGS)
        GLib.set_application_name(APP_NAME)
        self.window = None

    def do_startup(self):
        Adw.Application.do_startup(self)
        display = Gdk.Display.get_default()
        if display is not None:
            css = Gtk.CssProvider()
            css.load_from_path(os.path.join(DATA_DIR, "base.css"))
            Gtk.StyleContext.add_provider_for_display(display, css, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
            Gtk.IconTheme.get_for_display(display).add_search_path(os.path.join(DATA_DIR, "icons"))
            Gtk.Window.set_default_icon_name(APP_ID)
        from .ui.preferences import apply_theme
        apply_theme()
        for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
            GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, sig, lambda: (self.quit(), False)[1])
        for name, cb, accels in (("preferences", self._prefs, ["<Control>comma"]),
                                 ("about", self._about, []),
                                 ("quit", self._quit, ["<Control>q"])):
            a = Gio.SimpleAction.new(name, None)
            a.connect("activate", lambda _a, _p, cb=cb: cb())
            self.add_action(a)
            if accels:
                self.set_accels_for_action(f"app.{name}", accels)

    def do_activate(self):
        if self.window is None:
            from .ui.window import MainWindow
            self.window = MainWindow(self)
            self.window.connect("destroy", lambda *_: setattr(self, "window", None))
        self.window.present()

    def _quit(self):
        if self.window is not None:
            self.window.close()
        self.quit()

    def _prefs(self):
        from .ui.preferences import PreferencesWindow
        PreferencesWindow(self.window).present()

    def _about(self):
        about = Adw.AboutWindow(
            transient_for=self.window, application_name=APP_NAME, application_icon=APP_ID, version=VERSION,
            developer_name="Tof", license_type=Gtk.License.GPL_3_0,
            comments=tr("Vos appareils Tuya et Smart Life, pilotés en local"),
            website="https://github.com/ToFpon/tuya-dash", issue_url="https://github.com/ToFpon/tuya-dash/issues")
        about.add_credit_section(tr("Protocole local"), [
            "tinytuya (Jason A. Cox, MIT) https://github.com/jasonacox/tinytuya",
            "dreame-vacuum (Tasshack, MIT) https://github.com/Tasshack/dreame-vacuum"])
        about.add_legal_section("tinytuya", "Copyright (c) 2024 Jason Cox", Gtk.License.MIT_X11, None)
        about.add_legal_section("dreame-vacuum", "Copyright (c) 2022 Tasshack", Gtk.License.MIT_X11, None)
        about.add_credit_section(tr("Icônes"), [
            "Smart Home Icons — Darkwing https://ui8.net/darkwing"])
        about.add_credit_section(tr("Remerciements"), ["Ponce De Leon https://forum.zorin.com/u/Ponce-De-Leon"])
        about.present()


def _process_name(name: str):
    """Nom du processus pour le noyau : « euryclee » dans le Moniteur système, ps, killall, au lieu de « python3 »
    (le lanceur est `python3 -c …`). Repris d'Odysseus."""
    try:
        import ctypes
        libc = ctypes.CDLL(None, use_errno=True)
        libc.prctl(15, ctypes.c_char_p(name.encode()[:15]), 0, 0, 0)     # 15 = PR_SET_NAME
    except (OSError, AttributeError):
        pass


def main(argv=None) -> int:
    if "--version" in (argv or sys.argv[1:]):
        print(f"{APP_NAME} {VERSION}")
        return 0
    _process_name("euryclee")
    GLib.set_prgname(APP_ID)
    return EurycleeApp().run(argv if argv is not None else sys.argv)
