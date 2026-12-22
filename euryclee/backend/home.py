"""La maison vue par l'interface : appareils, dernières valeurs, en ligne ou non, alertes. Vit dans la boucle
GLib (les événements des fils de `hub` y sont repassés par `post`), sans GTK : testé tel quel.

Écouteurs : `cb(type, dev_id)` avec type = state, online, link, event (bouton pressé), alert.
Alertes : `cb("alert", dev_id, nature, valeur)` — smoke, sos, siren, open, battery."""

from __future__ import annotations

import time
from typing import Callable, Optional

from . import catalog, groups, store
from .hub import Hub


class Home:
    def __init__(self, devices: list[catalog.Device], cache: Optional[store.StateCache] = None,
                 post: Callable[[Callable], None] = lambda fn: fn(), battery_low: Callable[[], int] = lambda: 15):
        self.devices = devices
        self.by_id = {d.id: d for d in devices}
        self.cache = cache or store.StateCache()
        self.post = post
        self.battery_low = battery_low
        self.state: dict[str, dict] = {d.id: self.cache.dps(d.id) for d in devices}
        self.seen: dict[str, float] = {d.id: self.cache.seen(d.id) for d in devices}
        self.online: dict[str, Optional[bool]] = {}
        self.links: dict[str, tuple[str, str]] = {}
        self.events: dict[str, tuple[str, str, float]] = {}       # id → (code, valeur, instant)
        self._heard: set = set()                                  # (id, dp) reçus depuis la connexion
        self._low: set = set()                                    # piles déjà signalées faibles
        self.listeners: list[Callable] = []
        self.hub: Optional[Hub] = None

    # ------------------------------------------------ connexions
    def start(self, port: int = 6668, discover: bool = True, discovery_ports=None):
        kw = {"discovery_ports": discovery_ports} if discovery_ports else {}
        self.hub = Hub(self.devices, lambda *a: self.post(lambda: self.handle(*a)), port=port,
                       discover=discover, **kw)
        for root_id in self.hub.links:
            self.links[root_id] = ("connecting", "")
        self.hub.start()

    def stop(self):
        if self.hub is not None:
            self.hub.stop()
            self.hub = None
        self.listeners.clear()                  # événements encore en route : pour personne
        self.cache.save(force=True)

    def refresh(self, dev_id: Optional[str] = None):
        if self.hub is not None:
            self.hub.refresh(dev_id)

    # ------------------------------------------------ commandes
    def set(self, dev_id: str, dps: dict) -> bool:
        """Valeurs envoyées ; affichées tout de suite (l'appareil confirme ensuite par son annonce)."""
        if self.is_online(dev_id) is False or self.hub is None or not self.hub.send(dev_id, dps):
            return False
        self.state.setdefault(dev_id, {}).update({str(k): v for k, v in dps.items()})
        self._notify("state", dev_id)
        return True

    def set_power(self, dev_id: str, on: bool, dp: Optional[str] = None) -> bool:
        d = self.by_id[dev_id]
        dps = [x for x in d.power_dps() if dp is None or x.id == dp]
        # télérupteur : « éteindre » n'envoie rien chez lui, seule l'impulsion d'« allumer » fait changer la lampe
        return bool(dps) and self.set(dev_id, {x.id: True if d.is_impulse(x.id) else bool(on) for x in dps})

    def set_brightness(self, dev_id: str, f: float) -> Optional[bool]:
        """Luminosité (0..1) ; allume aussi. En mode couleur : le « v » de la couleur. None : ne se règle pas."""
        d = self.by_id.get(dev_id)
        if d is None:
            return None
        st = self.dps(dev_id)
        b, colour, mode, outs = d.bright_dp(), d.colour_dp(), d.mode_dp(), d.power_dps()
        f = max(0.01, min(1.0, f))
        dps = {outs[0].id: True} if outs else {}
        if colour is not None and mode is not None and st.get(mode.id) == "colour":
            h, s, _v = catalog.parse_hsv(st.get(colour.id)) or (0, 1000, 1000)
            dps[colour.id] = catalog.hsv_value(h, s, max(10, int(f * 1000)))
        elif b is not None:
            dps[b.id] = b.raw_of_fraction(f)
        else:
            return None
        return self.set(dev_id, dps)

    # ------------------------------------------------ groupes (backend/groups.py)
    def group_members(self, g) -> list[tuple[catalog.Device, Optional[str]]]:
        """(appareil, touche ou None) des membres encore connus."""
        out = []
        for m in g.members:
            dev_id, dp = groups.split_member(m)
            d = self.by_id.get(dev_id)
            if d is not None and d.power_dps() and (dp is None or any(x.id == dp for x in d.power_dps())):
                out.append((d, dp))
        return out

    def member_on(self, d: catalog.Device, dp: Optional[str]) -> Optional[bool]:
        st = self.dps(d.id)
        if dp is None:
            return d.is_on(st)
        if d.is_impulse(dp):
            return None
        v = st.get(dp)
        return v if isinstance(v, bool) else None

    def group_state(self, g) -> tuple[int, int, Optional[float]]:
        """(allumés, membres, luminosité moyenne des lampes allumées réglables ou None)."""
        members = self.group_members(g)
        on = [(d, dp) for d, dp in members if self.member_on(d, dp)]
        levels = [d.brightness(self.dps(d.id)) for d, dp in on if dp is None]
        levels = [x for x in levels if x is not None]
        return len(on), len(members), (sum(levels) / len(levels) if levels else None)

    def group_dimmable(self, g) -> bool:
        return any(dp is None and (d.bright_dp() is not None or d.colour_dp() is not None)
                   for d, dp in self.group_members(g))

    def set_group_power(self, g, on: bool) -> tuple[int, int]:
        """(membres commandés, membres) — ceux hors ligne sont sautés."""
        members = self.group_members(g)
        n = sum(1 for d, dp in members if self.set_power(d.id, on, dp))
        return n, len(members)

    def set_group_brightness(self, g, f: float) -> tuple[int, int]:
        """Lampes réglables à `f`, les autres membres simplement allumés."""
        members = self.group_members(g)
        n = 0
        for d, dp in members:
            ok = self.set_brightness(d.id, f) if dp is None else None
            if ok is None:
                ok = self.set_power(d.id, True, dp)
            n += bool(ok)
        return n, len(members)

    def set_tab_power(self, tab: str, on: bool, ids: Optional[list] = None) -> int:
        """Tout allumer / éteindre dans un onglet ; renvoie le nombre d'appareils visés."""
        n = 0
        for d in self.devices:
            # touches derrière un télérupteur exclues (comme Smart Life) : elles inverseraient la lampe au hasard
            outs = d.toggle_dps()
            if d.tab == tab and (ids is None or d.id in ids) and outs and self.online.get(d.id) is not False:
                if self.set(d.id, {x.id: bool(on) for x in outs}):
                    n += 1
        return n

    # ------------------------------------------------ événements des fils
    def handle(self, kind: str, *args):
        if kind == "state":
            dev_id, dps = args[0], args[1]
            pushed = args[2] if len(args) > 2 else False
            self._state(dev_id, dps, pushed)
        elif kind == "online":
            dev_id, value = args
            if self.online.get(dev_id) != value:
                self.online[dev_id] = value
                if value is False:
                    self._heard = {k for k in self._heard if k[0] != dev_id}
                self._notify("online", dev_id)
        elif kind == "link":
            root_id, status, detail = args
            self.links[root_id] = (status, detail)
            self._notify("link", root_id)
        elif kind == "address":
            dev_id, ip, version = args
            d = self.by_id.get(dev_id)
            if d is not None:
                d.ip, d.version = ip, version or d.version
                try:
                    store.remember_addresses({dev_id: (ip, d.version)})
                except OSError:                 # disque plein : elle sera redemandée au réseau
                    pass
            self._notify("link", dev_id)

    def _state(self, dev_id: str, dps: dict, pushed: bool):
        d = self.by_id.get(dev_id)
        if d is None:
            return
        # valeurs reçues depuis la connexion seulement : fumée relue du cache d'hier (fin d'alerte manquée, PC éteint),
        # la vraie alerte suivante passait pour « déjà en alerte » et n'était pas signalée
        before = {k: v for k, v in self.state.get(dev_id, {}).items() if (dev_id, k) in self._heard}
        self._heard.update((dev_id, k) for k in dps)
        self.state.setdefault(dev_id, {}).update(dps)
        now = time.time()
        self.seen[dev_id] = now
        self.cache.update(dev_id, dps, now)
        self.cache.save()
        after = self.state[dev_id]
        for ev in d.event_dps():
            if ev.id in dps and pushed:
                self.events[dev_id] = (ev.code, str(dps[ev.id]), now)
                self._notify("event", dev_id)
                if ev.code == "sos":
                    self._alert(dev_id, "sos", dps[ev.id])
        self._alerts(d, before, {**before, **dps}, pushed)
        self._notify("state", dev_id)

    def _alerts(self, d: catalog.Device, before: dict, after: dict, pushed: bool):
        kind = d.kind
        if kind == "smoke" and d.smoke_alarm(after) and not d.smoke_alarm(before):
            self._alert(d.id, "smoke", True)
        if kind == "siren":
            sw = d.dp_of("alarm_switch")
            if sw is not None and after.get(sw.id) is True and before.get(sw.id) is not True:
                self._alert(d.id, "siren", True)
        if kind == "contact" and pushed and d.is_open(after) and d.is_open(before) is not True:
            self._alert(d.id, "open", True)
        pct = d.battery(after)
        if pct is not None:
            low = self.battery_low()
            if pct <= low and d.id not in self._low:
                self._low.add(d.id)
                self._alert(d.id, "battery", pct)
            elif pct > low + 10:
                self._low.discard(d.id)

    def _alert(self, dev_id: str, nature: str, value):
        for cb in list(self.listeners):
            cb("alert", dev_id, nature, value)

    def _notify(self, kind: str, dev_id: str):
        for cb in list(self.listeners):
            cb(kind, dev_id)

    # ------------------------------------------------ lecture
    def dps(self, dev_id: str) -> dict:
        return self.state.get(dev_id, {})

    def is_online(self, dev_id: str) -> Optional[bool]:
        d = self.by_id.get(dev_id)
        if d is None:
            return None
        root = d.parent if d.is_sub else d.id
        if self.links.get(root, ("",))[0] not in ("online", ""):
            return False
        return self.online.get(dev_id)

    def root_of(self, dev_id: str) -> Optional[catalog.Device]:
        d = self.by_id.get(dev_id)
        if d is None:
            return None
        return self.by_id.get(d.parent) if d.is_sub else d

    def roots(self) -> list[catalog.Device]:
        return [d for d in self.devices if not d.is_sub and d.key]
