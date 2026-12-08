"""Capture de la fenêtre sur la session de démonstration (tests/demo.py : fausse passerelle locale), sous Xvfb :

    xvfb-run -a -s "-screen 0 1400x1000x24" python3.12 tools/screenshot.py SORTIE.png [--dark] [--size=LxH]
        [--tab=lights|switches|plugs|sensors|security|buttons] [--detail=NOM] [--welcome] [--search=TEXTE]
        [--prefs=general|devices|features] [--links] [--delay=MS] [--scenes [--trial=AAAA-MM-JJ]]
        [--group [--group-detail]] (groupe de démonstration « Séjour » en tête des Lumières, sa fenêtre)
        [--vacuum [--map [--live]] [--rooms=1,2 | --zones | --edit | --restrict] [--mapzoom=2] [--scroll=PX]] (faux X20+ en local, onglet Aspirateur, carte de démonstration)
"""

import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tests"))

if os.environ.get("LANGUAGE", "").startswith("en"):
    os.environ["EURYCLEE_DEMO_EN"] = "1"

import demo  # noqa: E402

opts = dict(a[2:].split("=", 1) if "=" in a else (a[2:], "1") for a in sys.argv[2:] if a.startswith("--"))
tmp, gw = demo.make()
if "welcome" in opts:
    from euryclee.backend import store
    store.forget_devices()
if "vacuum" in opts:                     # faux X20+ (vrai protocole miIO), faux token
    from fake_miio import TOKEN, FakeVacuum
    from euryclee.backend import vacuum as _vb
    _fake_vac = FakeVacuum()
    _fake_vac.props[(2, 1)] = 1
    os.environ["EURYCLEE_MIIO_PORT"] = str(_fake_vac.port)
    _vb.save_configs([_vb.VacuumConfig("Xiaomi X20+", "127.0.0.1", TOKEN, "xiaomi.vacuum.c102gl")])
    if "map" in opts:                    # carte de démonstration (faux appartement) déjà sauvegardée
        import demo_map
        from euryclee.backend import vacuum_maps as _vm
        _vm.save_backup("xiaomi.vacuum.c102gl", "demo", "demo",
                        demo_map.map_text(english=os.environ.get("LANGUAGE", "").startswith("en"),
                                          live="live" in opts))
    opts.setdefault("tab", "vacuum")
_size = opts.get("size", "1000x720").split("x")
os.makedirs(os.path.join(os.environ["XDG_CONFIG_HOME"], "euryclee"), exist_ok=True)
_settings = {"window_width": int(_size[0]), "window_height": int(_size[1]),
             "tab": opts.get("tab", "groups" if "group" in opts else "lights"),
             "features": {"cloud_scenes": "scenes" in opts}, "trial_end": opts.get("trial", "")}
if "group" in opts or "group-detail" in opts:
    import sample
    _settings["groups"] = [
        {"id": "demo", "name": "Lounge" if sample.EN else "Séjour",
         "members": [sample.dev_id_of("c-light-1"), sample.dev_id_of("c-strip-1"), sample.dev_id_of("c-strip-2"),
                     sample.dev_id_of("c-sw-1") + ":1"]},
        {"id": "demo2", "name": "Bedroom" if sample.EN else "Chambre",
         "members": [sample.dev_id_of("c-light-2"), sample.dev_id_of("c-light-3")]},
        {"id": "demo3", "name": "Outside" if sample.EN else "Extérieur",
         "members": [sample.dev_id_of("c-sw-1") + ":2", sample.dev_id_of("c-sw-3")]},
        {"id": "demo4", "name": "Desk" if sample.EN else "Bureau",
         "members": [sample.dev_id_of("c-plug-1"), "wifiplug000000000001"]}]
if "impulse" in opts:                    # « Salle de bain » : touche 2 inutilisée, touche 1 derrière un télérupteur
    import sample
    _settings["unused_outlets"] = {sample.dev_id_of("c-sw-2"): ["2"]}
    _settings["impulse_outlets"] = {sample.dev_id_of("c-sw-2"): ["1"]}
with open(os.path.join(os.environ["XDG_CONFIG_HOME"], "euryclee", "settings.json"), "w") as _fh:
    json.dump(_settings, _fh)

import gi  # noqa: E402

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, GLib, Gtk  # noqa: E402

from euryclee.app import EurycleeApp  # noqa: E402
from euryclee.ui import texts  # noqa: E402

out = sys.argv[1]
app = EurycleeApp()


def shoot(win):
    target = getattr(app, "_shot_target", None) or win
    snap = Gtk.WidgetPaintable.new(target)
    width, height = target.get_width(), target.get_height()
    s = Gtk.Snapshot()
    snap.snapshot(s, width, height)
    tex = target.get_native().get_renderer().render_texture(s.to_node(), None)
    tex.save_to_png(out)
    print(out, width, "x", height)
    app.quit()
    return False


def ready(win):
    if "search" in opts:
        win.search_button.set_active(True)
        win.search.set_text(opts["search"])
    if "links" in opts:
        win.link_button.popup()
    if "detail" in opts and win.home is not None:
        for d in win.home.devices:
            if opts["detail"] in (texts.name_of(d), d.id):
                win.open_detail(d)
                app._shot_target = win.details[d.id]
                app._shot_target.set_default_size(480, int(opts.get("height", "720")))
    if "group-detail" in opts and win.home is not None:
        from euryclee.backend import groups as _groups
        from euryclee.settings import settings as _st
        g = _groups.load(_st["groups"])[0]
        win.open_group(g)
        app._shot_target = win.details[g.key]
        app._shot_target.set_default_size(460, int(opts.get("height", "640")))
    if "prefs" in opts:
        from euryclee.ui.preferences import PreferencesWindow
        p = PreferencesWindow(win)
        p.set_default_size(int(_size[0]), int(_size[1]))
        p.set_visible_page_name(opts["prefs"])
        p.present()
        app._shot_target = p
    if "zones" in opts:                  # mode Zones avec deux rectangles (carte de démonstration)
        def zones():
            page = win.vacuum_page
            if page is not None:
                for card in page.cards.values():
                    card.map_section.zones_mode.set_active(True)
                    card.map_section.add_zone((8, 8, 40, 30))
                    card.map_section.add_zone((66, 6, 92, 26))
            return False
        GLib.timeout_add(1500, zones)
    if "edit" in opts or "restrict" in opts:     # mode Modifier (pièce choisie, ligne de division) / Interdits
        def edit():
            page = win.vacuum_page
            if page is not None:
                for card in page.cards.values():
                    sec = card.map_section
                    if "edit" in opts:
                        sec.edit_mode.set_active(True)
                        sec.add_shape("split", (80, 8, 80, 48))
                    else:
                        sec.restrict_mode.set_active(True)
                        sec.add_shape("wall", (34, 30, 34, 56))
                        sec.add_shape("no_go", (66, 56, 82, 72))
                        sec.add_shape("no_mop", (40, 6, 58, 22))
            return False
        GLib.timeout_add(1500, edit)
    if "mapzoom" in opts:               # carte zoomée (×N autour du milieu)
        def mapzoom():
            page = win.vacuum_page
            if page is not None:
                for card in page.cards.values():
                    sec = card.map_section
                    sec.view.zoom_at(sec._center(), float(opts["mapzoom"]))
            return False
        GLib.timeout_add(int(opts.get("delay", "1800")) - 500, mapzoom)
    if "rooms" in opts:
        def pick():
            page = win.vacuum_page
            if page is not None:
                for card in page.cards.values():
                    for rid in opts["rooms"].split(","):
                        card.map_section.toggle(int(rid), True)
            return False
        GLib.timeout_add(1500, pick)
    if "scroll" in opts:
        def scroll():
            if win.vacuum_page is not None:
                win.vacuum_page.get_vadjustment().set_value(float(opts["scroll"]))
            return False
        GLib.timeout_add(int(opts.get("delay", "1800")) - 300, scroll)
    GLib.timeout_add(int(opts.get("delay", "1800")), shoot, win)
    return False


def start(_a, win):
    if "dark" in opts:
        Adw.StyleManager.get_default().set_color_scheme(Adw.ColorScheme.FORCE_DARK)
    if getattr(app, "_started", False):
        return
    app._started = True
    GLib.timeout_add(600, ready, win)


app.connect("window-added", start)
app.run([sys.argv[0]])
gw.close()
