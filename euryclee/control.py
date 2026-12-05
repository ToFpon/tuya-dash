"""Commandes D-Bus d'Euryclée, pour Mentor (l'assistant vocal, appli à part) et tout script.

Nom sur le bus : celui de l'application (io.github.euryclee.Euryclee, tenu par GApplication), objet
`/io/github/euryclee/Euryclee/Control`, interface `io.github.euryclee.Control`. Euryclée tient SEULE les
connexions aux appareils (beaucoup d'appareils Tuya en Wi-Fi n'acceptent qu'une connexion locale à la fois) :
les autres programmes passent par elle.

Appareils, aspirateurs et scènes se désignent par leur identifiant OU leur nom (casse et accents ignorés).
Tout arrive dans la boucle GLib (connexion de l'application) ; une scène (cloud) répond une fois lancée.

  Describe() → s                         JSON : devices, vacuums (avec pièces de la carte), scenes
  SetPower(s device, b on) → (b, s)      tout l'appareil (toutes les touches d'un interrupteur multiple)
  SetOutlet(s device, i index, b on) → (b, s)    une touche (0, 1…)
  SetBrightness(s device, i percent) → (b, s)    allume aussi la lampe
Les groupes de lumières d'Euryclée (backend/groups.py) sont des « appareils » de Describe, d'identifiant
« group:… » et de type « group » : SetPower et SetBrightness les acceptent (par identifiant ou nom).
  TabPower(s tab, b on) → (i)            lights, switches, plugs : nombre d'appareils visés
  Vacuum(s vacuum, s action) → (b, s)    start, stop (pause), dock, locate ; « » = le premier aspirateur
  VacuumRooms(s vacuum, as rooms) → (b, s)    nettoyer ces pièces (noms ou numéros de la carte)
  RunScene(s scene) → (b, s)             scène Smart Life (onglet Scènes activé)
  ShowWindow()
Le texte (s) est un message en clair pour l'utilisateur, dans la langue d'Euryclée.
"""

from __future__ import annotations

import json
import unicodedata
from typing import Optional

from gi.repository import Gio, GLib

from .i18n import tr

PATH = "/io/github/euryclee/Euryclee/Control"
IFACE = "io.github.euryclee.Control"
XML = f"""<node><interface name="{IFACE}">
  <method name="Describe"><arg type="s" direction="out"/></method>
  <method name="SetPower"><arg type="s" name="device" direction="in"/><arg type="b" name="on" direction="in"/>
    <arg type="b" direction="out"/><arg type="s" direction="out"/></method>
  <method name="SetOutlet"><arg type="s" name="device" direction="in"/><arg type="i" name="index" direction="in"/>
    <arg type="b" name="on" direction="in"/><arg type="b" direction="out"/><arg type="s" direction="out"/></method>
  <method name="SetBrightness"><arg type="s" name="device" direction="in"/><arg type="i" name="percent" direction="in"/>
    <arg type="b" direction="out"/><arg type="s" direction="out"/></method>
  <method name="TabPower"><arg type="s" name="tab" direction="in"/><arg type="b" name="on" direction="in"/>
    <arg type="i" direction="out"/></method>
  <method name="Vacuum"><arg type="s" name="vacuum" direction="in"/><arg type="s" name="action" direction="in"/>
    <arg type="b" direction="out"/><arg type="s" direction="out"/></method>
  <method name="VacuumRooms"><arg type="s" name="vacuum" direction="in"/><arg type="as" name="rooms" direction="in"/>
    <arg type="b" direction="out"/><arg type="s" direction="out"/></method>
  <method name="RunScene"><arg type="s" name="scene" direction="in"/>
    <arg type="b" direction="out"/><arg type="s" direction="out"/></method>
  <method name="ShowWindow"/>
</interface></node>"""
VACUUM_ACTIONS = ("start", "stop", "dock", "locate")


def folded(text: str) -> str:
    """Comparaison des noms : casse, accents et espaces en trop ignorés."""
    text = unicodedata.normalize("NFKD", text or "")
    return " ".join("".join(c for c in text if not unicodedata.combining(c)).casefold().split())


def find(items, key: str, name_of, id_of):
    """Élément d'identifiant `key`, sinon de nom `key` (replié)."""
    for it in items:
        if id_of(it) == key:
            return it
    want = folded(key)
    for it in items:
        if folded(name_of(it)) == want:
            return it
    return None


class Control:
    def __init__(self, app):
        self.app = app
        self.conn = None
        self.reg = 0

    def register(self, conn: Gio.DBusConnection):
        info = Gio.DBusNodeInfo.new_for_xml(XML).interfaces[0]
        try:
            self.reg = conn.register_object(PATH, info, self._call, None, None)
            self.conn = conn
        except GLib.Error:
            self.reg = 0

    def unregister(self):
        if self.conn is not None and self.reg:
            self.conn.unregister_object(self.reg)
        self.conn, self.reg = None, 0

    # ------------------------------------------------ accès à la fenêtre (même cachée, elle tient tout)
    @property
    def win(self):
        return self.app.ensure_window()

    def _home(self):
        return self.win.home

    def _devices(self) -> list:
        return self.win.visible_devices() if self._home() is not None else []

    def _device(self, key: str):
        from .ui import texts
        return find(self._devices(), key, texts.name_of, lambda d: d.id)

    def _groups(self) -> list:
        from .backend import groups
        from .settings import settings
        return groups.load(settings["groups"])

    def _group(self, key: str):
        """Groupe d'identifiant « group:… », sinon de ce nom — un appareil du même nom passe avant."""
        from .backend import groups
        gs = self._groups()
        if key.startswith(groups.PREFIX):
            return groups.by_key(gs, key)
        if self._device(key) is not None:
            return None
        return find(gs, key, lambda g: g.name, lambda g: g.key)

    def _vacuum_cards(self) -> list:
        page = self.win.vacuum_page
        return list(page.cards.values()) if page is not None else []

    def _vacuum(self, key: str):
        cards = self._vacuum_cards()
        if not key:
            return cards[0] if cards else None
        return find(cards, key, lambda c: c.config.name, lambda c: c.config.id)

    # ------------------------------------------------ méthodes
    def describe(self) -> dict:
        from .ui import texts
        home = self._home()
        devices = []
        for d in self._devices():
            st = home.dps(d.id)
            entry = {"id": d.id, "name": texts.name_of(d), "tab": d.tab, "kind": d.kind,
                     "online": home.is_online(d.id), "on": d.is_on(st)}
            outs = d.power_dps()
            if len(outs) > 1:
                entry["outlets"] = [texts.outlet_name(d, i) for i in range(len(outs))]
            if d.bright_dp() is not None or d.colour_dp() is not None:
                b = d.brightness(st)
                entry["brightness"] = None if b is None else round(b * 100)
            # questions de Mentor (« quelle température dans la salle de bain ? », « la porte est fermée ? »)
            if d.kind == "climate":
                entry["temperature"] = d.number(st, "va_temperature", "temp_current")
                entry["humidity"] = d.number(st, "va_humidity", "humidity_value")
            elif d.kind == "contact":
                entry["open"] = d.is_open(st)
            if outs and all(d.is_impulse(x.id) for x in outs):
                entry["impulse"] = True                  # télérupteur : pas d'état connu
            pulses = [i for i, x in enumerate(outs) if d.is_impulse(x.id)]
            if len(outs) > 1 and pulses:
                entry["impulse_outlets"] = pulses        # touches derrière un télérupteur (phrases de Mentor)
            devices.append(entry)
        for g in self._groups():
            on, total, level = home.group_state(g)
            if not total:
                continue
            entry = {"id": g.key, "name": g.name, "tab": "lights", "kind": "group", "online": True, "on": on > 0,
                     "members": total}
            if home.group_dimmable(g):
                entry["brightness"] = None if level is None else round(level * 100)
            devices.append(entry)
        vacuums = []
        for card in self._vacuum_cards():
            from .ui.vacuum_map import room_label
            ms = getattr(card, "map_section", None)
            m = ms.map if ms is not None else None
            rooms = [{"id": rid, "name": room_label(r)} for rid, r in sorted(m.rooms.items())] if m else []
            vacuums.append({"id": card.config.id, "name": card.config.name,
                            "status": card.state.values.get("status") if card.state else None, "rooms": rooms})
        sp = self.win.scenes_page
        scenes = [{"id": s.id, "name": s.name} for s in (sp.scenes if sp is not None else [])]
        return {"devices": devices, "vacuums": vacuums, "scenes": scenes}

    def set_power(self, key: str, on: bool, index: Optional[int] = None) -> tuple:
        from .ui import texts
        g = self._group(key) if index is None else None
        if g is not None:
            n, total = self._home().set_group_power(g, on)
            if not n:
                return False, tr("« {0} » ne répond pas").format(g.name)
            return True, (tr("« {0} » allumé") if on else tr("« {0} » éteint")).format(g.name)
        d = self._device(key)
        if d is None:
            return False, tr("Appareil inconnu : « {0} »").format(key)
        outs = d.power_dps()
        if not outs:
            return False, tr("« {0} » ne s'allume pas").format(texts.name_of(d))
        dp = None
        if index is not None:
            if not 0 <= index < len(outs):
                return False, tr("« {0} » n'a pas de touche {1}").format(texts.name_of(d), index + 1)
            dp = outs[index].id
        if not self._home().set_power(d.id, on, dp):
            return False, tr("« {0} » ne répond pas").format(texts.name_of(d))
        targets = [x for x in outs if dp is None or x.id == dp]
        # une touche d'un interrupteur double : son nom (vu chez Tof : « allume la cuisine » répondait « Inter E/C »)
        label = texts.outlet_name(d, index) if index is not None and len(outs) > 1 else texts.name_of(d)
        if all(d.is_impulse(x.id) for x in targets):
            return True, tr("« {0} » : télérupteur actionné").format(label)
        return True, (tr("« {0} » allumé") if on else tr("« {0} » éteint")).format(label)

    def set_brightness(self, key: str, percent: int) -> tuple:
        from .ui import texts
        f = max(1, min(100, int(percent))) / 100
        g = self._group(key)
        if g is not None:
            if not self._home().group_dimmable(g):
                return False, tr("« {0} » ne règle pas sa luminosité").format(g.name)
            n, _total = self._home().set_group_brightness(g, f)
            if not n:
                return False, tr("« {0} » ne répond pas").format(g.name)
            return True, tr("« {0} » à {1} %").format(g.name, round(f * 100))
        d = self._device(key)
        if d is None:
            return False, tr("Appareil inconnu : « {0} »").format(key)
        ok = self._home().set_brightness(d.id, f)
        if ok is None:
            return False, tr("« {0} » ne règle pas sa luminosité").format(texts.name_of(d))
        if not ok:
            return False, tr("« {0} » ne répond pas").format(texts.name_of(d))
        return True, tr("« {0} » à {1} %").format(texts.name_of(d), round(f * 100))

    def tab_power(self, tab: str, on: bool) -> int:
        home = self._home()
        if home is None:
            return 0
        ids = [d.id for d in self._devices()]
        return home.set_tab_power(tab, on, ids)

    def vacuum(self, key: str, action: str) -> tuple:
        card = self._vacuum(key)
        if card is None:
            return False, tr("Aucun aspirateur") if not key else tr("Aspirateur inconnu : « {0} »").format(key)
        if action not in VACUUM_ACTIONS:
            return False, tr("Action inconnue : « {0} »").format(action)
        card.page.command(card, "action", action)
        return True, {"start": tr("« {0} » : nettoyage lancé"), "stop": tr("« {0} » : en pause"),
                      "dock": tr("« {0} » : retour à la base"), "locate": tr("« {0} » : où es-tu ?")
                      }[action].format(card.config.name)

    def vacuum_rooms(self, key: str, rooms: list) -> tuple:
        from .ui.vacuum_map import room_label
        card = self._vacuum(key)
        if card is None:
            return False, tr("Aucun aspirateur") if not key else tr("Aspirateur inconnu : « {0} »").format(key)
        ms = getattr(card, "map_section", None)
        m = ms.map if ms is not None else None
        if m is None or not m.rooms:
            return False, tr("Pas encore de carte : ouvrez l'onglet Aspirateur et actualisez la carte")
        ids, unknown = [], []
        items = [(rid, room_label(r)) for rid, r in m.rooms.items()]
        for want in rooms:
            hit = find(items, want, lambda x: x[1], lambda x: str(x[0]))
            (ids.append(hit[0]) if hit else unknown.append(want))
        if unknown or not ids:
            return False, tr("Pièce inconnue : {0}").format(", ".join(f"« {u} »" for u in unknown) or "—")
        if ms.mode != "rooms":
            ms.set_mode("rooms")
        ms.selected = set(ids)
        ms._sync()
        ms.clean()
        names = ", ".join(n for rid, n in items if rid in ids)
        return True, tr("« {0} » : nettoyage de {1}").format(card.config.name, names)

    def run_scene(self, key: str, inv) -> Optional[tuple]:
        """Lancée dans un fil : la réponse D-Bus part à la fin (None ici)."""
        sp = self.win.scenes_page
        if sp is None:
            return False, tr("L'onglet Scènes n'est pas activé")
        s = find(sp.scenes, key, lambda x: x.name, lambda x: x.id)
        if s is None:
            return False, tr("Scène inconnue : « {0} »").format(key)
        api = sp._client()
        if api is None:
            return False, tr("Clés de l'API cloud manquantes")
        from .ui.scenes import run_bg

        def done(_res, err):
            ok = err is None
            msg = tr("« {0} » lancée").format(s.name) if ok else tr("« {0} » : échec ({1})").format(s.name, err)
            inv.return_value(GLib.Variant("(bs)", (ok, msg)))
        run_bg(lambda: api.run_scene(s.id, s.home), done)
        return None

    # ------------------------------------------------ D-Bus
    def _call(self, _conn, _sender, _path, _iface, method, params, inv):
        try:
            args = params.unpack()
            if method == "Describe":
                inv.return_value(GLib.Variant("(s)", (json.dumps(self.describe(), ensure_ascii=False),)))
            elif method == "SetPower":
                inv.return_value(GLib.Variant("(bs)", self.set_power(args[0], args[1])))
            elif method == "SetOutlet":
                inv.return_value(GLib.Variant("(bs)", self.set_power(args[0], args[2], args[1])))
            elif method == "SetBrightness":
                inv.return_value(GLib.Variant("(bs)", self.set_brightness(*args)))
            elif method == "TabPower":
                inv.return_value(GLib.Variant("(i)", (self.tab_power(*args),)))
            elif method == "Vacuum":
                inv.return_value(GLib.Variant("(bs)", self.vacuum(*args)))
            elif method == "VacuumRooms":
                inv.return_value(GLib.Variant("(bs)", self.vacuum_rooms(args[0], list(args[1]))))
            elif method == "RunScene":
                res = self.run_scene(args[0], inv)
                if res is not None:
                    inv.return_value(GLib.Variant("(bs)", res))
            elif method == "ShowWindow":
                self.app.show_window()
                inv.return_value(None)
            else:
                inv.return_dbus_error("org.freedesktop.DBus.Error.UnknownMethod", method)
        except Exception as e:                           # noqa: BLE001 — jamais d'appelant laissé sans réponse
            inv.return_dbus_error("io.github.euryclee.Error", str(e))
