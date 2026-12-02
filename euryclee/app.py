"""Point d'entrée d'Euryclée : une seule instance, une seule fenêtre.

Arrière-plan (fonctionnalité « background », pour Mentor et les alertes) : icône dans la barre du haut (`tray.py`,
repris de Sirène), fermer la fenêtre la CACHE (`hold()` : connexions, alertes, aspirateur continuent), `--background`
démarre avec la fenêtre cachée (lancement à l'ouverture de session, `autostart.py`). Commandes D-Bus pour Mentor :
`control.py`."""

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
        super().__init__(application_id=APP_ID, flags=Gio.ApplicationFlags.HANDLES_COMMAND_LINE)
        GLib.set_application_name(APP_NAME)
        self.add_main_option("background", ord("b"), GLib.OptionFlags.NONE, GLib.OptionArg.NONE,
                             tr("Démarrer sans fenêtre, dans la barre du haut"), None)
        self.window = None
        self.tray = None
        self.control = None
        self._held = False
        self._quitting = False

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
        from .settings import settings
        settings.connect(self._on_setting)
        self._sync_tray()
        conn = self.get_dbus_connection()
        if conn is not None:
            from .control import Control
            self.control = Control(self)
            self.control.register(conn)

    def do_command_line(self, cmd):
        from . import features
        if cmd.get_options_dict().contains("background") and self.window is None \
                and features.enabled("background"):
            self.ensure_window()                 # ouverture de session : connexions ouvertes, fenêtre cachée
            self._hold()
        else:
            self.activate()
        return 0

    def do_activate(self):
        self.show_window()

    def ensure_window(self):
        """La fenêtre porte les connexions (Home), l'aspirateur et les alertes : elle existe, même cachée."""
        if self.window is None:
            from .ui.window import MainWindow
            self.window = MainWindow(self)
            self.window.connect("destroy", lambda *_: setattr(self, "window", None))
        return self.window

    def show_window(self):
        self.ensure_window().present()
        self._release()

    def window_closing(self) -> bool:
        """Fenêtre fermée : True = cachée, Euryclée reste en arrière-plan (s'il y a une barre pour l'icône)."""
        from . import features
        from .tray import bar_present
        if self._quitting or not features.enabled("background"):
            return False
        if not (self.tray is not None and self.tray.registered or bar_present()):
            return False
        self.window.set_visible(False)
        self._hold()
        return True

    def _hold(self):
        if not self._held:
            self.hold()
            self._held = True

    def _release(self):
        if self._held:
            self.release()
            self._held = False

    def _quit(self):
        self._quitting = True
        if self.window is not None:
            self.window.close()
        self._release()
        self.quit()

    def do_shutdown(self):
        if self.tray is not None:
            self.tray.hide()
        if self.control is not None:
            self.control.unregister()
        Adw.Application.do_shutdown(self)

    # ------------------------------------------------ icône de la barre
    TRAY_STATE, TRAY_LIGHTS_OFF, TRAY_SHOW, TRAY_QUIT = 1, 2, 3, 4

    def _on_setting(self, key, _value):
        if key == "features":
            self._sync_tray()

    def _sync_tray(self):
        from . import features
        if features.enabled("background"):
            if self.tray is None:
                from .tray import Tray
                self.tray = Tray(self)
            self.tray.show()
        elif self.tray is not None:
            self.tray.hide()
            self.tray = None
            if self.window is None or not self.window.get_visible():
                self._quitting = True           # plus d'icône : rien ne retient Euryclée cachée
                self._release()

    def tray_changed(self):
        if self.tray is not None:
            self.tray.update()

    def tray_text(self) -> str:
        win = self.window
        if win is None or win.home is None:
            return tr("Aucun appareil")
        return win.summary_text()

    def tray_items(self):
        from .tray import SEPARATOR, item
        win = self.window
        lights = win is not None and win.home is not None and "lights" in win.pages
        out = [(self.TRAY_STATE, item(self.tray_text(), enabled=False)), (10, SEPARATOR)]
        if lights:
            out.append((self.TRAY_LIGHTS_OFF, item(tr("Éteindre toutes les lumières"))))
        out += [(self.TRAY_SHOW, item(tr("Afficher Euryclée"))), (11, SEPARATOR),
                (self.TRAY_QUIT, item(tr("Quitter")))]
        return out

    def tray_activate(self, i):
        if i == self.TRAY_SHOW:
            self.show_window()
        elif i == self.TRAY_QUIT:
            self._quit()
        elif i == self.TRAY_LIGHTS_OFF and self.window is not None and self.window.home is not None:
            self.window.home.set_tab_power("lights", False)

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
