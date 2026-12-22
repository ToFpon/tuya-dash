"""Interface d'Euryclée contre une fausse passerelle Zigbee 3.5 (tests/demo.py). Doit finir par « Aucune erreur. »

    xvfb-run -a python3.12 tests/ui_smoke.py
    LANGUAGE=en xvfb-run -a python3.12 tests/ui_smoke.py
"""

import json
import os
import shutil
import sys
import time
import traceback

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import demo  # noqa: E402

TMP, GW = demo.make()

import gi  # noqa: E402

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, GLib, Gtk  # noqa: E402

import sample  # noqa: E402
from euryclee import features  # noqa: E402
from euryclee.app import EurycleeApp  # noqa: E402
from euryclee.backend import store  # noqa: E402
from euryclee.settings import settings  # noqa: E402
from euryclee.ui import common, texts  # noqa: E402
from euryclee.ui import window as uiw  # noqa: E402

errors: list = []
app = EurycleeApp()
steps = []
CRITICALS: list = []
notes: list = []          # notifications envoyées


def step(fn):
    steps.append(fn)
    return fn


class Wait:
    def __init__(self, seconds, until=None):
        self.seconds = seconds
        self.until = until


def check(cond, msg):
    if cond:
        print("✓", msg)
    else:
        errors.append("ÉCHEC : " + msg)
        print("✗", msg)


def _tee():
    """Avertissements critiques de GTK / GLib : comptés comme des erreurs."""
    import threading
    r, w = os.pipe()
    old = os.dup(2)
    os.dup2(w, 2)

    def pump():
        with os.fdopen(r, "rb") as fh:
            for line in fh:
                os.write(old, line)
                text = line.decode(errors="replace")
                if "CRITICAL" in text or "Gtk-WARNING" in text and "accessibility bus" not in text:
                    CRITICALS.append(text.strip())
    threading.Thread(target=pump, daemon=True).start()


_tee()
toasts: list = []
_orig_toast = common.toast


def _spy_toast(widget, text, *a, **kw):
    toasts.append(text)
    return _orig_toast(widget, text, *a, **kw)


for mod in (uiw, common):
    mod.toast = _spy_toast


def tile(win, cid):
    dev_id = sample.dev_id_of(cid) if not cid.startswith("wifi") else cid
    for page in win.pages.values():
        if dev_id in page.tiles:
            return page.tiles[dev_id]
    return None


def received(cid, dps):
    return (cid, dps) in GW.received or (cid, dps) in getattr(GW.wifi, "received", []) and cid is None


@step
def demarrage(win):
    yield Wait(8, until=lambda: win.home and win.home.links.get(sample.GW, ("",))[0] == "online")
    check(win.home.links[sample.GW][0] == "online", "passerelle 3.5 connectée")
    check(list(win.pages) == ["lights", "switches", "plugs", "groups", "sensors", "security", "buttons"],
          f"onglets par catégorie : {list(win.pages)}")
    yield Wait(5, until=lambda: tile(win, "c-light-1").switch.get_active())
    check(tile(win, "c-light-1").switch.get_active(), "état lu sur le réseau (plafonnier allumé)")
    yield Wait(3, until=lambda: win.pages["lights"].summary.get_label().startswith("3"))
    check(win.pages["lights"].summary.get_label().startswith("3"),
          f"résumé de l'onglet : {win.pages['lights'].summary.get_label()}")
    yield Wait(8, until=lambda: win.home.links.get("wifiplug000000000001", ("",))[0] == "online")
    check(win.home.dps("wifiplug000000000001").get("1") is True, "prise Wi-Fi 3.3 lue")
    check(win.link_label.get_label() == texts.link_text("online") or win.link_label.get_label() in (
        uiw.tr("Connecté"),), f"en-tête : {win.link_label.get_label()}")


@step
def commandes(win):
    t = tile(win, "c-light-2")
    t.switch.set_active(True)
    yield Wait(4, until=lambda: received("c-light-2", {"1": True}))
    check(received("c-light-2", {"1": True}), "interrupteur de la tuile → commande à la passerelle (bon cid)")
    check("on" in t.card.get_css_classes(), "tuile allumée colorée")
    sw = tile(win, "c-sw-1")
    sw.outlets[1].set_active(True)
    yield Wait(4, until=lambda: received("c-sw-1", {"2": True}))
    check(received("c-sw-1", {"2": True}), "touche 2 d'un interrupteur double")
    plug = tile(win, "wifiplug000000000001")
    plug.switch.set_active(False)
    yield Wait(4, until=lambda: (None, {"1": False}) in GW.wifi.received)
    check((None, {"1": False}) in GW.wifi.received, "prise Wi-Fi éteinte")
    # tout éteindre
    win.tab_power("lights", False)
    yield Wait(4, until=lambda: received("c-light-1", {"1": False}) and received("c-strip-1", {"1": False}))
    check(received("c-light-1", {"1": False}) and received("c-strip-1", {"1": False}),
          f"« Tout éteindre » : {[r for r in GW.received if r[0] in ('c-light-1', 'c-strip-1')]}")
    yield Wait(1)
    check(win.pages["lights"].summary.get_label().startswith("0"), "résumé : 0 allumée")


@step
def commandes_mentor(win):
    """Commandes D-Bus de Mentor (control.py) : appareils par nom (casse et accents ignorés) ou identifiant."""
    import unicodedata
    ctl = app.control
    check(ctl is not None, "commandes D-Bus enregistrées")
    desc = ctl.describe()
    names = {d["id"]: d["name"] for d in desc["devices"]}
    L2, SW1 = sample.dev_id_of("c-light-2"), sample.dev_id_of("c-sw-1")
    check(L2 in names and "outlets" in next(d for d in desc["devices"] if d["id"] == SW1),
          "Describe : appareils, touches des interrupteurs multiples")
    bedside = names[L2]
    shout = "".join(c for c in unicodedata.normalize("NFKD", bedside.upper()) if not unicodedata.combining(c))
    ok, msg = ctl.set_power(shout, True)
    yield Wait(4, until=lambda: received("c-light-2", {"1": True}))
    check(ok and received("c-light-2", {"1": True}), f"allumer par le nom, sans casse ni accents ({msg})")
    ok, msg = ctl.set_brightness(L2, 50)
    yield Wait(4, until=lambda: any(r[0] == "c-light-2" and r[1].get("3") == 505 for r in GW.received))
    check(ok and any(r[0] == "c-light-2" and r[1].get("3") == 505 for r in GW.received),
          f"luminosité à 50 % ({msg})")
    ok, msg = ctl.set_power(SW1, True, 1)
    yield Wait(4, until=lambda: received("c-sw-1", {"2": True}))
    want = uiw.tr("« {0} » allumé").format(texts.outlet_name(win.home.by_id[SW1], 1))
    check(ok and received("c-sw-1", {"2": True}) and msg == want,
          f"une touche d'un interrupteur double, réponse avec le nom de la touche (vu chez Tof : {msg})")
    check(ctl.set_power("Grille-pain", True) == (False, uiw.tr("Appareil inconnu : « {0} »").format("Grille-pain")),
          "appareil inconnu : message clair")
    check(ctl.vacuum("", "start")[0] is False, "aspirateur : renvoyé vers Éole")
    conn = app.get_dbus_connection()
    if conn is None:
        print("(pas de bus de session : appel D-Bus réel sauté)")
        return
    from euryclee import control
    got = []
    conn.call(app.get_application_id(), control.PATH, control.IFACE, "SetPower",
              GLib.Variant("(sb)", (L2, False)), GLib.VariantType("(bs)"), 0, 3000, None,
              lambda c, res: got.append(c.call_finish(res).unpack()))
    yield Wait(4, until=lambda: got and received("c-light-2", {"1": False}))
    check(got and got[0][0] and received("c-light-2", {"1": False}), f"appel D-Bus réel : SetPower ({got})")
    got.clear()
    conn.call(app.get_application_id(), control.PATH, control.IFACE, "Describe", None, GLib.VariantType("(s)"),
              0, 3000, None, lambda c, res: got.append(json.loads(c.call_finish(res).unpack()[0])))
    yield Wait(4, until=lambda: got)
    check(got and len(got[0]["devices"]) == len(desc["devices"]), "appel D-Bus réel : Describe (JSON)")
    # questions de Mentor : valeurs des capteurs dans Describe
    by = {d["id"]: d for d in desc["devices"]}
    clim, door = by.get(sample.dev_id_of("c-clim-1"), {}), by.get(sample.dev_id_of("c-door-2"), {})
    check(clim.get("temperature") == 21.4 and clim.get("humidity") == 63 and door.get("open") is True,
          f"Describe : température, humidité, porte ouverte ({clim.get('temperature')}, {door.get('open')})")


@step
def groupes(win):
    """Groupes de lumières d'Euryclée : création, tuile en tête de Lumières, fenêtre du groupe, Mentor (D-Bus)."""
    from euryclee.ui import groups as ug
    settings["groups"] = []
    yield Wait(0.3)
    gp = win.pages.get("groups")
    check(gp is not None and gp.no_group.get_visible(), "onglet Groupes toujours là, « Aucun groupe » + bouton")
    check(not win.pages["lights"].group_tiles, "l'onglet Lumières n'a plus de groupes")
    win.views.set_visible_child_name("groups")
    yield Wait(0.2)
    win.new_group()
    yield Wait(0.4)
    ed = next((w for w in Gtk.Window.list_toplevels() if isinstance(w, ug.GroupEditor)), None)
    check(ed is not None and not ed.save.get_sensitive(), "« Nouveau groupe » : enregistrer grisé sans nom")
    name = "Séjour" if not sample.EN else "Lounge"
    ed.name.set_text(name)
    L1, L2, SW1 = sample.dev_id_of("c-light-1"), sample.dev_id_of("c-light-2"), sample.dev_id_of("c-sw-1")
    keys = {key for _c, key in ed.checks}
    check(L1 in keys and not any(k == SW1 for k in keys) and any(k.startswith(SW1 + ":") for k in keys),
          "lampes cochables, interrupteur double touche par touche")
    for c, key in ed.checks:
        c.set_active(key in (L1, L2) or key == f"{SW1}:2")
    check(ed.save.get_sensitive(), "nom + membres : enregistrer possible")
    ed.save.emit("clicked")
    yield Wait(0.5)
    page = win.pages["groups"]
    gts = list(page.group_tiles.values())
    check(len(gts) == 1 and gts[0].group.name == name and not page.no_group.get_visible()
          and gts[0].icon.get_icon_name() == "euryclee-group" and win.views.get_visible_child_name() == "groups",
          "tuile du groupe dans l'onglet Groupes, icône du mélange (lampes + touche), onglet gardé")
    from euryclee.backend import groups as bg
    lamps = bg.Group("x", "x", [L1, L2])
    sws = bg.Group("y", "y", [f"{SW1}:1", sample.dev_id_of("c-sw-3")])
    check(ug.group_icon(win.home, lamps) == "euryclee-group-lights"
          and ug.group_icon(win.home, sws) == "euryclee-group-switches", "lampes seules / interrupteurs seuls : leur icône")
    gt = gts[0]
    GW.received.clear()
    gt.switch.set_active(False)
    yield Wait(4, until=lambda: received("c-light-1", {"1": False}) and received("c-sw-1", {"2": False}))
    check(received("c-light-1", {"1": False}) and received("c-light-2", {"1": False})
          and received("c-sw-1", {"2": False}) and not received("c-sw-1", {"1": False}),
          "interrupteur du groupe : chaque membre, la seule touche choisie")
    check(gt.mood == "off", f"tuile : {gt.state.get_label()}")
    win.open_group(gt.group)
    yield Wait(0.4)
    gw = win.details.get(gt.group.key)
    check(gw is not None and gw.bright is not None and len(gw.rows) == 3, "fenêtre du groupe : luminosité, membres")
    gw._bright(0.5)
    yield Wait(4, until=lambda: any(r[0] == "c-light-2" and r[1].get("3") == 505 for r in GW.received))
    check(any(r[0] == "c-light-2" and r[1].get("3") == 505 for r in GW.received), "luminosité du groupe")
    gw.close()
    # Mentor : le groupe est un « appareil » de Describe, commandé par son nom
    ctl = app.control
    entry = next((d for d in ctl.describe()["devices"] if d.get("kind") == "group"), None)
    check(entry is not None and entry["name"] == name and entry["tab"] == "lights" and "brightness" in entry,
          f"Describe : le groupe ({entry})")
    GW.received.clear()
    ok, msg = ctl.set_power(name.upper(), True)
    yield Wait(4, until=lambda: received("c-light-1", {"1": True}) and received("c-sw-1", {"2": True}))
    check(ok and received("c-light-1", {"1": True}) and received("c-sw-1", {"2": True}), f"Mentor : {msg}")
    ok, msg = ctl.set_brightness(entry["id"], 30)
    check(ok, f"Mentor, luminosité du groupe : {msg}")
    ctl.set_power(entry["id"], False)                    # lampes éteintes, comme avant l'étape
    yield Wait(4, until=lambda: win.home.group_state(gt.group)[0] == 0)
    # recherche, suppression avec « Annuler »
    win.search_bar.set_search_mode(True)
    win.search.set_text(name[:3])
    yield Wait(0.3)
    check(gt.get_child_visible(), "recherche : le groupe trouvé par son nom")
    win.search.set_text("")
    win.search_bar.set_search_mode(False)
    toasts.clear()
    win.delete_group(gt.group)
    yield Wait(0.3)
    check(not win.pages["groups"].group_tiles and win.pages["groups"].no_group.get_visible(), "groupe supprimé")
    settings["groups"] = [gt.group.to_dict()]
    yield Wait(0.3)
    check(len(win.pages["groups"].group_tiles) == 1, "« Annuler » : le groupe revient")
    settings["groups"] = []
    yield Wait(0.3)


@step
def touche_inutilisee(win):
    """Retour de Tof : interrupteur Aqara à un bouton déclaré avec deux touches — Mentor actionnait les deux (ses
    télérupteurs changeaient deux fois d'état). Touche coupée dans les détails : plus jamais commandée."""
    bath = win.home.by_id[sample.dev_id_of("c-sw-2")]
    check(len(tile(win, "c-sw-2").outlets) == 2, "deux touches déclarées : deux boutons sur la tuile")
    win.open_detail(bath)
    yield Wait(0.4)
    dw = win.details[bath.id]
    used = dw.used_rows
    check(set(used) == {"1", "2"} and all(r.get_active() for r in used.values()), "« Touches utilisées » : les deux")
    used["2"].set_active(False)
    yield Wait(0.4)
    check(settings["unused_outlets"] == {bath.id: ["2"]}, f"réglage retenu ({settings['unused_outlets']})")
    check(not dw.switch_rows["2"].get_visible() and dw.switch_rows["1"].get_visible()
          and dw.switch_rows["1"].get_title() == uiw.tr("Allumé"), "détails : une seule commande")
    check(not used["1"].get_sensitive(), "la dernière touche ne peut pas être coupée")
    t = tile(win, "c-sw-2")
    check(t.switch is not None and not t.outlets, "tuile : un seul interrupteur")
    ctl = app.control
    entry = next(d for d in ctl.describe()["devices"] if d["id"] == bath.id)
    check("outlets" not in entry, f"Mentor (Describe) : plus de touches ({entry})")
    GW.received.clear()
    ok, msg = ctl.set_power(bath.id, True)
    yield Wait(4, until=lambda: received("c-sw-2", {"1": True}))
    check(ok and received("c-sw-2", {"1": True}) and not any(c == "c-sw-2" and "2" in d for c, d in GW.received),
          f"Mentor : la seule touche utilisée ({msg})")
    ctl.set_power(bath.id, False)
    yield Wait(4, until=lambda: received("c-sw-2", {"1": False}))
    # derrière un télérupteur (retour de Tof) : « éteins » envoie « allumer », exclu de « Tout éteindre »
    imp = dw.impulse_rows
    check(set(imp) == {"1", "2"} and imp["1"].get_visible() and not imp["2"].get_visible(),
          "« Derrière un télérupteur » : la touche utilisée seulement")
    imp["1"].set_active(True)
    yield Wait(0.4)
    check(settings["impulse_outlets"] == {bath.id: ["1"]}, "réglage retenu")
    e = next(x for x in app.control.describe()["devices"] if x["id"] == bath.id)
    check(e.get("impulse") is True, f"Describe : télérupteur signalé à Mentor ({e})")
    check(dw.pulse_rows["1"].get_visible() and not dw.switch_rows["1"].get_visible(), "détails : bouton « Basculer »")
    t = tile(win, "c-sw-2")
    check(t.pulse is not None and t.switch is None and t.state.get_label() == uiw.tr("Télérupteur"),
          f"tuile : bouton d'impulsion, pas d'état ({t.state.get_label()})")
    GW.received.clear()
    ok, msg = ctl.set_power(bath.id, False)
    yield Wait(4, until=lambda: received("c-sw-2", {"1": True}))
    check(ok and received("c-sw-2", {"1": True}) and not received("c-sw-2", {"1": False}),
          f"Mentor « éteins » : impulsion (« allumer ») ({msg})")
    GW.received.clear()
    t.pulse.emit("clicked")
    yield Wait(4, until=lambda: received("c-sw-2", {"1": True}))
    check(received("c-sw-2", {"1": True}), "bouton de la tuile : impulsion")
    GW.received.clear()
    n = win.home.set_tab_power("switches", False)
    yield Wait(1.5)
    check(n > 0 and not any(c == "c-sw-2" for c, _d in GW.received), "« Tout éteindre » : télérupteur exclu")
    imp["1"].set_active(False)
    yield Wait(0.4)
    check(settings["impulse_outlets"] == {} and tile(win, "c-sw-2").switch is not None, "télérupteur retiré")
    used["2"].set_active(True)
    yield Wait(0.4)
    check(settings["unused_outlets"] == {} and len(tile(win, "c-sw-2").outlets) == 2 and used["1"].get_sensitive(),
          "touche remise : deux boutons de nouveau")
    dw.close()


@step
def tuiles_meme_taille(win):
    """Demande de Tof : la tuile du capteur de température (grand « 23,6 °C ») était plus large et plus haute que
    les tuiles des portes, sa section comptant moins de colonnes ; puis : même taille sur TOUS les onglets."""
    win.views.set_visible_child_name("sensors")
    w0, h0 = win.get_default_size()
    gs = Gtk.Settings.get_default()
    dpi0 = gs.props.gtk_xft_dpi
    bad = []
    for dpi in (96, 120, 144):                         # texte agrandi (police, mise à l'échelle) : vu chez Tof
        gs.props.gtk_xft_dpi = dpi * 1024
        for width in range(760, 1500, 60):
            win.set_default_size(width, 720)
            yield Wait(0.25)
            page = win.pages["sensors"]
            sizes = [(t.get_width(), t.get_height()) for t in page.tiles.values() if t.get_mapped()]
            # et d'un onglet à l'autre (demande de Tof) : la taille demandée est la même partout
            sw = next(iter(win.pages["switches"].tiles.values()))
            mw, mh = sw.get_preferred_size()[0].width, sw.get_preferred_size()[0].height
            cw, ch = (lambda t: (t.get_preferred_size()[0].width, t.get_preferred_size()[0].height))(
                next(iter(page.tiles.values())))
            if (mw, mh) != (cw, ch):
                bad.append((dpi, width, "interrupteurs", (mw, mh), "capteurs", (cw, ch)))
            ws, hs = [w for w, _h in sizes], [h for _w, h in sizes]
            if sizes and (max(ws) - min(ws) > 2 or max(hs) - min(hs) > 2):   # 1 px d'arrondi de la grille
                bad.append((dpi, width, sorted(set(sizes))))
    gs.props.gtk_xft_dpi = dpi0
    win.set_default_size(w0, h0)
    yield Wait(0.3)
    check(not bad, f"toutes les tuiles à la même taille, dans un onglet et d'un onglet à l'autre ({bad[:2]})")


@step
def capteur_climat(win):
    """Demande de Tof : « 21,4 °C » en grand, l'humidité dessous, la batterie seule sur la ligne d'état."""
    t = tile(win, "c-clim-1")
    check(t.big.get_label().endswith("°C") and t.big_sub.get_visible() and t.big_sub.get_label().endswith("63 %")
          and "63" not in t.state.get_label(), f"capteur : {t.big.get_label()} / {t.big_sub.get_label()} / "
                                               f"{t.state.get_label()}")
    yield Wait(0.1)


@step
def evenements(win):
    GW.push("c-light-3", {"1": True, "3": 250})          # allumée à l'interrupteur mural
    yield Wait(4, until=lambda: tile(win, "c-light-3").switch.get_active())
    check("24 %" in tile(win, "c-light-3").state.get_label(),
          f"annonce de la passerelle → tuile : {tile(win, 'c-light-3').state.get_label()}")
    GW.push("c-door-1", {"101": True})
    yield Wait(4, until=lambda: "warn" in tile(win, "c-door-1").card.get_css_classes())
    check("warn" in tile(win, "c-door-1").card.get_css_classes(), "porte ouverte : tuile orangée")
    GW.push("c-btn-1", {"1": "double_click"})
    yield Wait(4, until=lambda: uiw.tr("Double appui") in tile(win, "c-btn-1").state.get_label())
    check(uiw.tr("Double appui") in tile(win, "c-btn-1").state.get_label(), "bouton pressé : dernier appui")
    # le vrai chemin de win._notify (import de ui/notify.py compris : il plantait chez Tof), envoi intercepté
    from euryclee.ui import notify as nt
    nt.Notifier.send = lambda self, nid, title, body, icon, transient=False, urgent=False: notes.append(
        (nid, title, urgent))
    GW.push("c-smoke", {"101": "1"})
    yield Wait(4, until=lambda: any(n[0].startswith("alert-") for n in notes))
    check(any(n[0].startswith("alert-") and n[2] for n in notes), "fumée : notification urgente")
    sp = win.views.get_page(win.pages["security"])
    check(sp.get_needs_attention(), "onglet Sécurité signalé")
    GW.push("c-smoke", {"101": "2"})
    yield Wait(3, until=lambda: not sp.get_needs_attention())
    check(not sp.get_needs_attention(), "fumée retombée : signal retiré")


@step
def details(win):
    strip = win.home.by_id[sample.dev_id_of("c-strip-1")]
    win.open_detail(strip)
    yield Wait(0.5)
    dw = win.details[strip.id]
    check(dw.get_visible(), "fenêtre de détails")
    sliders = [w for w in _walk(dw) if isinstance(w, Gtk.Scale)]
    check(len(sliders) >= 3, f"curseurs luminosité / teinte / saturation ({len(sliders)})")
    # mode couleur : teinte visible
    GW.received.clear()
    swatches = [w for w in _walk(dw) if isinstance(w, Gtk.Button) and "eu-swatch" in w.get_css_classes()]
    check(len(swatches) == 8, "pastilles de couleur")
    swatches[3].emit("clicked")
    yield Wait(4, until=lambda: any(c == "c-strip-1" and "5" in d for c, d in GW.received))
    sent = [d for c, d in GW.received if c == "c-strip-1" and "5" in d]
    check(sent and '"h":120' in sent[-1]["5"] and sent[-1].get("2") == "colour", f"couleur envoyée : {sent[-1:]}")
    bright = sliders[0]
    bright.set_value(30)
    yield Wait(4, until=lambda: any(c == "c-strip-1" and "5" in d and '"v":300' in d["5"] for c, d in GW.received))
    check(any(c == "c-strip-1" and "5" in d and '"v":300' in d["5"] for c, d in GW.received),
          "luminosité en mode couleur = valeur de la couleur (250 ms après)")
    dw.close()
    yield Wait(0.3)
    lamp = win.home.by_id[sample.dev_id_of("c-light-1")]
    win.open_detail(lamp)
    yield Wait(0.4)
    dw = win.details[lamp.id]
    sc = [w for w in _walk(dw) if isinstance(w, Gtk.Scale)]
    GW.received.clear()
    sc[0].set_value(50)
    yield Wait(4, until=lambda: any(c == "c-light-1" and "3" in d for c, d in GW.received))
    val = [d["3"] for c, d in GW.received if c == "c-light-1" and "3" in d]
    check(val and 495 <= val[-1] <= 515, f"luminosité d'une ampoule blanche (10-1000) : {val}")
    entries = [w for w in _walk(dw) if isinstance(w, Adw.EntryRow)]
    entries[0].set_text("Lustre")
    entries[0].emit("apply")
    yield Wait(0.4)
    check(tile(win, "c-light-1").name.get_label() == "Lustre", "renommée dans Euryclée")
    check(settings["names"].get(lamp.id) == "Lustre", "nom retenu")
    dw.close()
    sw = win.home.by_id[sample.dev_id_of("c-sw-1")]
    win.open_detail(sw)
    yield Wait(0.4)
    dw = win.details[sw.id]
    names = [w for w in _walk(dw) if isinstance(w, Adw.EntryRow) and w.get_title() == uiw.tr("Touche {n}").format(n=1)]
    names[0].set_text("Plafonnier")
    yield Wait(0.3)
    check(tile(win, "c-sw-1").outlets[0].get_label() == "Plafonnier", "touche nommée")
    combos = {w.get_title(): w for w in _walk(dw) if isinstance(w, Adw.ComboRow)}
    voyant = combos.get(uiw.tr("Voyant"))
    check(voyant is not None and voyant.get_selected() == 1, "voyant : valeur lue (suit la lumière)")
    GW.received.clear()
    voyant.set_selected(2)
    yield Wait(4, until=lambda: any(c == "c-sw-1" and d.get("15") == "pos" for c, d in GW.received))
    check(any(c == "c-sw-1" and d.get("15") == "pos" for c, d in GW.received), "voyant : « repère dans le noir » envoyé")
    dw.close()
    sw1 = next(x for x in win.home.by_id.values() if x.dp_of("relay_status") and x.kind == "switch")
    win.open_detail(sw1)
    yield Wait(0.4)
    titles = [w.get_title() for w in _walk(win.details[sw1.id]) if isinstance(w, Adw.ComboRow)]
    check(uiw.tr("Après une coupure de courant") in titles and uiw.tr("Voyant") not in titles,
          "réglages de l'appareil : seulement ceux qu'il déclare")
    win.details[sw1.id].close()
    plug = win.home.by_id[sample.dev_id_of("c-plug-1")]
    win.open_detail(plug)
    yield Wait(0.4)
    dw = win.details[plug.id]
    labels = [w.get_label() for w in _walk(dw) if isinstance(w, Gtk.Label)]
    check(any("38,2 W" in x or "38.2 W" in x for x in labels) and any("kWh" in x for x in labels),
          "prise : puissance et consommation")
    dw.close()
    yield Wait(0.3)


def _walk(w):
    yield w
    c = w.get_first_child()
    while c is not None:
        yield from _walk(c)
        c = c.get_next_sibling()


@step
def recherche_et_masquer(win):
    win.views.set_visible_child_name("sensors")
    win.search_button.set_active(True)
    win.search.set_text("fenetre")
    yield Wait(0.6)
    page = win.pages["sensors"]
    visible = [t for t in page.tiles.values() if t.get_child_visible() and t.get_mapped()]
    check([texts.name_of(t.device) for t in visible] == ["Fenêtre chambre"]
          or [t.device.name for t in visible] == ["Bedroom window"], "recherche sans accents")
    win.search.set_text("")
    win.search_button.set_active(False)
    cellier = win.home.by_id[sample.dev_id_of("c-door-3")]
    win.set_hidden(cellier, True)
    yield Wait(0.4)
    check(cellier.id not in win.pages["sensors"].tiles, "tuile masquée")
    settings["show_hidden"] = True
    yield Wait(0.3)
    check(cellier.id in win.pages["sensors"].tiles, "tuiles masquées réaffichées")
    settings["show_hidden"] = False
    win.set_hidden(cellier, False)
    yield Wait(0.3)
    check(cellier.id in win.pages["sensors"].tiles, "tuile revenue")
    # par l'interrupteur de la fenêtre de détails (retour de Tof : la tuile restait), sur un bouton
    btn = win.home.by_id[sample.dev_id_of("c-btn-1")]
    win.open_detail(btn)
    yield Wait(0.4)
    dw = win.details[btn.id]
    row = next(w for w in _walk(dw) if isinstance(w, Adw.SwitchRow) and w.get_title() == uiw.tr("Masquer la tuile"))
    row.set_active(True)
    yield Wait(0.4)
    check(all(btn.id not in p.tiles for p in win.pages.values()), "masquée depuis les détails")
    row.set_active(False)
    yield Wait(0.4)
    check(any(btn.id in p.tiles for p in win.pages.values()), "réaffichée depuis les détails")
    dw.close()


@step
def coupure(win):
    lamp = tile(win, "c-light-1")
    GW.drop_clients()
    yield Wait(6, until=lambda: win.home.links[sample.GW][0] == "online" and GW.connections > 1)
    check(win.home.links[sample.GW][0] == "online", "reconnexion après coupure")
    lamp.switch.set_active(True)
    yield Wait(4, until=lambda: received("c-light-1", {"1": True}))
    check(received("c-light-1", {"1": True}), "commande après reconnexion")


@step
def scenes_cloud(win):
    cloud = GW.cloud
    check("scenes" not in [p.get_name() for p in win.views.get_pages()] if hasattr(win.views, "get_pages") else
          win.scenes_page is None, "Scènes (cloud) : coupé par défaut")
    features.set_enabled("cloud_scenes", True)
    yield Wait(6, until=lambda: win.scenes_page is not None and win.scenes_page.stack.get_visible_child_name() == "list")
    page = win.scenes_page
    check(page is not None and page.stack.get_visible_child_name() == "list"
          and [s.name for s in page.scenes] == ["Soirée cinéma", "Tout éteindre"], "onglet Scènes : scènes lues")
    win.views.set_visible_child_name("scenes")
    run = [w for w in _walk(page) if isinstance(w, Gtk.Button) and w.get_label() == uiw.tr("Lancer")]
    run[0].emit("clicked")
    yield Wait(4, until=lambda: cloud.triggered)
    check(cloud.triggered == ["s1"], "« Lancer » : scène déclenchée sur le cloud")
    rows = [w for w in _walk(page) if isinstance(w, Adw.SwitchRow)]
    sunset = [r for r in rows if r.get_title() == "Coucher du soleil"][0]
    sunset.set_active(True)
    yield Wait(4, until=lambda: [a for a in cloud.automations if a["automation_id"] == "a2"][0]["enabled"])
    check([a for a in cloud.automations if a["automation_id"] == "a2"][0]["enabled"], "automatisation activée")
    # fenêtre de détails : scènes et automatisations qui citent l'appareil
    lamp = win.home.by_id[sample.dev_id_of("c-light-1")]
    win.open_detail(lamp)
    yield Wait(0.5)
    dw = win.details[lamp.id]
    rows = {r.get_title(): r for r in _walk(dw.cloud_group) if isinstance(r, Adw.ActionRow)}
    cinema, sun = rows.get("Soirée cinéma"), rows.get("Coucher du soleil")
    check(cinema is not None and uiw.tr("Allumée") in cinema.get_subtitle() and "50 %" in cinema.get_subtitle(),
          f"détails : scène qui agit sur la lampe ({cinema.get_subtitle() if cinema else None})")
    check(isinstance(sun, Adw.SwitchRow) and sun.get_active(), "détails : automatisation liée, activée, avec son interrupteur")
    sun.set_active(False)
    yield Wait(4, until=lambda: not [a for a in cloud.automations if a["automation_id"] == "a2"][0]["enabled"])
    check(not [a for a in cloud.automations if a["automation_id"] == "a2"][0]["enabled"],
          "automatisation coupée depuis les détails")
    yield Wait(0.3)
    tab_sun = [r for r in _walk(page) if isinstance(r, Adw.SwitchRow) and r.get_title() == "Coucher du soleil"]
    check(tab_sun and not tab_sun[0].get_active(), "onglet Scènes à jour après un changement dans les détails")
    dw.close()
    door = win.home.by_id[sample.dev_id_of("c-door-1")]
    win.open_detail(door)
    yield Wait(0.5)
    dw = win.details[door.id]
    subs = [r.get_subtitle() for r in _walk(dw.cloud_group) if isinstance(r, Adw.ActionRow)]
    check(subs == [uiw.tr("Quand : {what}").format(what=uiw.tr("Ouverte"))], f"détails : déclencheur en clair ({subs})")
    dw.close()
    plain = win.home.by_id[sample.dev_id_of("c-light-3")]
    win.open_detail(plain)
    yield Wait(0.4)
    check(not win.details[plain.id].cloud_group.get_visible(), "appareil cité nulle part : pas de section")
    win.details[plain.id].close()
    yield Wait(0.2)
    cloud.expired = True
    page.load()
    yield Wait(4, until=lambda: page.stack.get_visible_child_name() == "status")
    check(page.stack.get_visible_child_name() == "status"
          and "iot.tuya.com" in page.status_button.get_label(), "essai expiré : page avec le lien de renouvellement")
    cloud.expired = False
    cloud.denied = True                         # vu chez Tof : essai en service, API des scènes non autorisée
    page.load()
    yield Wait(4, until=lambda: page.status.get_title() != uiw.tr("L'essai de l'API cloud a expiré"))
    check(page.status.get_title() == uiw.tr("Les scènes ne sont pas autorisées pour votre projet")
          and "28841004" in page.status.get_description(), "API non autorisée : pas prise pour un essai expiré")
    check(page.retry_button.get_visible(), "page d'erreur : bouton « Réessayer »")
    cloud.denied = False
    settings["trial_end"] = "2000-01-01"
    yield Wait(0.2)
    check("error" in page.trial.get_css_classes(), "fin d'essai passée : signalée")
    from euryclee.ui.scenes import parse_date
    check(str(parse_date("25/02/2027")) == "2027-02-25" and str(parse_date("25.02.2027")) == "2027-02-25"
          and parse_date("31/02/2027") is None, "date tapée à la française acceptée (vu chez Tof)")
    settings["trial_end"] = ""
    features.set_enabled("cloud_scenes", False)
    yield Wait(0.3)
    check(win.scenes_page is None, "fonctionnalité coupée : onglet retiré")


@step
def mise_a_jour_cloud(win):
    """Liste des appareils redemandée au cloud (demande de Tof : sans relancer le wizard) — nouvel appareil, clé
    changée, appareil retiré ; réglages d'Euryclée gardés (par identifiant) ; « Annuler » remet l'ancien fichier."""
    from euryclee.ui.preferences import PreferencesWindow
    p = PreferencesWindow(win)
    check(p.cloud_refresh_button.get_sensitive(), "Préférences → Appareils : « Mettre à jour depuis le cloud »")
    p.close()
    siren = sample.dev_id_of("c-siren")
    settings["names"] = dict(settings["names"], **{sample.dev_id_of("c-light-1"): "Lustre du salon"})
    got = []
    win.refresh_from_cloud(done=got.append)
    yield Wait(10, until=lambda: got)
    msg = got[0] if got else None
    check(msg is not None and "Prise bureau" in msg and "1" in msg, f"résumé : {msg}")
    check("newplug000000000000001" in win.home.by_id and siren not in win.home.by_id,
          "nouvel appareil ajouté, appareil retiré du compte enlevé")
    check(texts.name_of(win.home.by_id[sample.dev_id_of("c-light-1")]) == "Lustre du salon",
          "les réglages d'Euryclée (nom choisi) sont gardés")
    check("newplug000000000000001" in win.pages["plugs"].tiles, "sa tuile dans l'onglet Prises")
    got.clear()
    win.refresh_from_cloud(done=got.append)
    yield Wait(10, until=lambda: got)
    check(got == [uiw.tr("Liste des appareils déjà à jour")], f"deuxième fois : rien de nouveau ({got})")
    win.refresh_undo()
    yield Wait(1, until=lambda: siren in win.home.by_id)
    check(siren in win.home.by_id and "newplug000000000000001" not in win.home.by_id, "« Annuler » : l'ancienne liste")
    names = dict(settings["names"])
    names.pop(sample.dev_id_of("c-light-1"), None)
    settings["names"] = names
    yield Wait(3, until=lambda: win.home.is_online(sample.dev_id_of("c-light-1")) is True)


@step
def preferences_et_fenetres(win):
    from euryclee.ui.preferences import PreferencesWindow
    p = PreferencesWindow(win)
    p.present()
    yield Wait(0.4)
    check(set(p.feature_rows) == {f.id for f in features.FEATURES}, "préférences : fonctionnalités")
    p.close()
    win.activate_action("win.show-help-overlay", None)
    yield Wait(0.5)
    shown_w = [w for w in Gtk.Window.list_toplevels() if isinstance(w, Gtk.ShortcutsWindow) and w.get_visible()]
    check(bool(shown_w), "F1 : raccourcis clavier")
    for w in shown_w:
        w.close()
    app.activate_action("about", None)
    yield Wait(0.5)
    about = [w for w in Gtk.Window.list_toplevels() if isinstance(w, Adw.AboutWindow) and w.get_visible()]
    check(bool(about), "À propos")
    for w in about:
        w.close()
    yield Wait(0.2)


@step
def arriere_plan(win):
    from euryclee import tray
    check(features.enabled("background") and app.tray is not None, "arrière-plan : icône préparée")
    items = dict(app.tray_items())
    check(items[app.TRAY_STATE]["label"].unpack() == app.tray_text() and app.TRAY_LIGHTS_OFF in items,
          f"menu de l'icône : « {app.tray_text()} », Éteindre les lumières, Afficher, Quitter")
    old = tray.bar_present
    tray.bar_present = lambda: True                       # pas de barre AppIndicator sous Xvfb
    try:
        win.close()
        yield Wait(0.3)
        check(app.window is win and not win.get_visible() and win.home is not None,
              "fermer = cacher : fenêtre gardée, connexions ouvertes")
        app.tray_activate(app.TRAY_LIGHTS_OFF)
        yield Wait(4, until=lambda: received("c-light-1", {"1": False}))
        check(received("c-light-1", {"1": False}), "icône : « Éteindre toutes les lumières » fenêtre cachée")
        app.show_window()
        yield Wait(0.3)
        check(win.get_visible(), "« Afficher Euryclée » : la fenêtre revient")
        features.set_enabled("background", False)
        yield Wait(0.1)
        check(app.tray is None and not app.window_closing(), "fonctionnalité coupée : fermer = quitter")
        features.set_enabled("background", True)
        app._quitting = False
    finally:
        tray.bar_present = old
    from euryclee import autostart
    autostart.set_enabled(True)
    text = open(autostart.path(), encoding="utf-8").read()
    check("--background" in text and "Exec=" in text, "lancement à l'ouverture de session : --background")
    autostart.set_enabled(False)
    check(not os.path.exists(autostart.path()), "lancement à l'ouverture de session retiré")


@step
def import_et_accueil(win):
    store.forget_devices()
    win.load()
    yield Wait(0.4)
    check(win.stack.get_visible_child_name() == "welcome", "sans fichier : page d'accueil")
    bad = os.path.join(TMP, "bad.json")
    with open(bad, "w") as fh:
        fh.write('{"x": 1}')
    win.import_file(bad)
    yield Wait(0.5)
    dlg = [w for w in Gtk.Window.list_toplevels() if isinstance(w, Adw.MessageDialog) and w.get_visible()]
    check(bool(dlg), "fichier refusé : message")
    for w in dlg:
        w.close()
    win.import_file(os.path.join(TMP, "import", "devices.json"))
    yield Wait(8, until=lambda: win.home and win.home.links.get(sample.GW, ("",))[0] == "online")
    check(win.stack.get_visible_child_name() == "dash" and win.home.links[sample.GW][0] == "online",
          "import : tableau de bord et connexion")
    check(os.stat(store.devices_path()).st_mode & 0o077 == 0, "copie privée (0600)")


def run_all(win):
    def driver():
        for fn in steps:
            gen = fn(win)
            if gen is not None and hasattr(gen, "__next__"):
                yield from gen
            yield Wait(0.1)

    it = driver()

    def tick():
        try:
            w = next(it)
        except StopIteration:
            app.quit()                      # comme une fin de session (SIGTERM) : fenêtre pas fermée d'abord
            return False
        except Exception:
            errors.append(traceback.format_exc())
            app.quit()
            return False
        end = time.time() + w.seconds

        def waiting():
            if w.until is None and time.time() < end or w.until is not None and not w.until() \
                    and time.time() < end:
                return True
            GLib.idle_add(tick)
            return False
        GLib.timeout_add(20, waiting)
        return False

    GLib.idle_add(tick)
    return False


started = []


def on_window(_a, w):
    if not started and isinstance(w, uiw.MainWindow):
        started.append(w)
        GLib.timeout_add(300, run_all, w)


@step
def audit_decembre(win):
    """Chasse de décembre 2026 : « & » dans un nom, membre masqué, lampe sans points de données, import, cache."""
    from euryclee.backend import catalog as cat, groups as bg
    from euryclee.ui import groups as ug
    from euryclee.ui.detail import DetailWindow
    L1, L2 = sample.dev_id_of("c-light-1"), sample.dev_id_of("c-light-2")
    settings["names"] = {L1: "Tom & Léa"}
    settings["hidden"] = [L2]
    yield Wait(0.4)
    ed = ug.GroupEditor(win, bg.Group("m", "Mixte", [L1, L2]), lambda g: None)
    ed.present(win)
    yield Wait(0.3)
    labels = [w.get_text() for w in _walk(ed) if isinstance(w, Gtk.Label)]
    check("Tom & Léa" in labels, "nom avec « & » affiché dans le groupe")
    check(set(ed.members()) == {L1, L2}, "modifier un groupe : le membre masqué y reste")
    ed.close()
    settings["hidden"] = []
    settings["names"] = {}
    yield Wait(0.3)
    try:
        bare = DetailWindow(win, cat.Device("nu", "Lampe neuve", "k" * 16, "dj"))
        bare.close()
        check(True, "lampe sans points de données : la fenêtre s'ouvre")
    except IndexError as e:
        check(False, f"lampe sans points de données : {e}")
    win.open_detail(win.home.by_id[L1])
    yield Wait(0.3)
    win.load()                                          # liste réimportée
    yield Wait(0.5)
    check(not win.details, "liste relue : les fenêtres de l'ancienne liste sont fermées")
    win.home.handle("state", L1, {"cache-test": 1}, False)
    win.home.cache.save(force=True)
    win.home.handle("state", L1, {"cache-test": 2}, False)
    kept.append(L1)


kept = []
app.connect("window-added", on_window)
app.run([sys.argv[0]])
from euryclee.backend import store as _store  # noqa: E402
if not kept or _store.StateCache().dps(kept[0]).get("cache-test") != 2:
    errors.append("ÉCHEC : fin de session : dernières valeurs des capteurs pas gardées")
GW.close()
GW.wifi.close()
GW.cloud.close()
shutil.rmtree(TMP, ignore_errors=True)
sys.stderr.flush()
time.sleep(0.2)
for line in CRITICALS:
    errors.append("ÉCHEC : avertissement critique de GTK / GLib : " + line)
if not started:
    errors.append("ÉCHEC : la fenêtre ne s'est jamais ouverte (exception au démarrage ?)")
print("\n".join(errors) if errors else "\nAucune erreur.")
sys.exit(1 if errors else 0)
