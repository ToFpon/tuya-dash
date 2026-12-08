"""Aspirateurs robots Xiaomi en LOCAL (miIO, backend/miio.py) — demande de Tof pour son X20+.

Modèles connus : leur spécification MIoT (miot-spec.org, numéros de service / propriété / action). Un fil par
aspirateur relit l'état (toutes les 5 s pendant un nettoyage, 20 s sinon) et passe les commandes une à une ;
les résultats repartent par `post` (la boucle GLib dans l'application, directs dans les tests).

Fichier `xiaomi.json` (~/.config/euryclee, 0600) : [{"name", "ip", "token", "model"}] — le token est un SECRET.
"""

from __future__ import annotations

import json
import queue
import re
import threading
import time
from dataclasses import dataclass, field
from typing import Callable, Optional

from . import miio, store

# ------------------------------------------------ modèles
# xiaomi.vacuum.c102gl (Xiaomi Robot Vacuum X20+), spécification « urn:miot-spec-v2:device:vacuum:0000A006:
# xiaomi-c102gl:1 » lue sur miot-spec.org le 01/12/2026.
X20 = {
    "props": {
        "status": (2, 1), "fault": (2, 2), "suction": (2, 3),
        "battery": (3, 1), "charging": (3, 2),
        "clean_time": (4, 2), "mop_mode": (4, 5), "waterbox": (4, 6), "child_lock": (4, 27),
        "brush_main": (9, 2), "brush_side": (10, 2), "filter": (11, 1), "mop": (18, 1),
        "volume": (7, 1), "total_time": (12, 2), "total_count": (12, 3),
    },
    "actions": {
        "start": (2, 1), "stop": (2, 2), "dock": (3, 1), "locate": (7, 1),
        "empty_dust": (2, 4), "wash_mop": (2, 6), "dry": (2, 8), "stop_dry": (2, 9),
    },
    "suction": [0, 1, 2, 3],          # Silencieux, Standard, Fort, Maximum
    "mop_mode": [1, 2, 3],            # Faible, Moyen, Élevé
    "working": {1, 5, 7, 9, 10, 11, 12, 21, 22, 23},
    # Station : (action, état(s) où elle tourne, action qui l'arrête, état(s) en pause, action qui reprend).
    # La spécification n'a un « arrêt » propre que pour le séchage (2.9) ; lavage et vidage s'arrêtent par
    # stop-sweeping (2.2), qui met le lavage en pause (état 21 « WashingMopPause »).
    "station": {
        "empty_dust": ({22}, "stop", set(), None),
        "wash_mop": ({9, 10}, "stop", {21}, "wash_mop"),
        "dry": ({8}, "stop_dry", set(), None),
    },
}
MODELS = {"xiaomi.vacuum.c102gl": X20}


def station_button(spec: dict, name: str, status) -> str:
    """Ce que fait le bouton d'une action de la station selon l'état : « start », « stop » ou « resume »."""
    running, _stop, paused, _resume = spec["station"][name]
    if status in running:
        return "stop"
    if status in paused:
        return "resume"
    return "start"


def station_action(spec: dict, name: str, mode: str) -> str:
    running, stop, paused, resume = spec["station"][name]
    return {"stop": stop, "resume": resume or name}.get(mode, name)


def supported(model: str) -> bool:
    return model in MODELS


# ------------------------------------------------ fichier des aspirateurs
@dataclass
class VacuumConfig:
    name: str
    ip: str
    token: str
    model: str

    @property
    def id(self) -> str:
        return "xiaomi:" + self.ip


def xiaomi_path() -> str:
    import os
    return os.path.join(store.config_dir(), "xiaomi.json")


def load_configs() -> list[VacuumConfig]:
    data = store.read_json(xiaomi_path())
    out = []
    for e in data if isinstance(data, list) else []:
        if not isinstance(e, dict):
            continue
        vals = [e.get(k) for k in ("name", "ip", "token", "model")]
        if all(isinstance(v, str) and v.strip() for v in vals):
            out.append(VacuumConfig(*(v.strip() for v in vals)))
    return out


def save_configs(configs: list[VacuumConfig]):
    data = [{"name": c.name, "ip": c.ip, "token": c.token, "model": c.model} for c in configs]
    store.write_private(xiaomi_path(), json.dumps(data, indent=1, ensure_ascii=True).encode())


IP_RE = re.compile(r"^\d{1,3}(\.\d{1,3}){3}$")
TOKEN_RE = re.compile(r"^[0-9a-fA-F]{32}$")


def check_config(c: VacuumConfig) -> Optional[str]:
    """None si bon, sinon « name », « ip », « token » ou « model »."""
    if not c.name.strip():
        return "name"
    if not IP_RE.match(c.ip) or any(int(x) > 255 for x in c.ip.split(".")):
        return "ip"
    if not TOKEN_RE.match(c.token):
        return "token"
    if not supported(c.model):
        return "model"
    return None


def parse_extractor(text: str) -> dict:
    """Sortie de « Xiaomi Cloud Tokens Extractor » (NAME: / IP: / TOKEN: / MODEL:) → champs trouvés ; le premier
    appareil seulement."""
    out = {}
    for key, field_ in (("NAME", "name"), ("IP", "ip"), ("TOKEN", "token"), ("MODEL", "model")):
        m = re.search(rf"^\s*{key}\s*:\s*(\S.*?)\s*$", text or "", re.M)
        if m:
            out[field_] = m.group(1)
    return out


# ------------------------------------------------ état et fil de travail
@dataclass
class VacuumState:
    values: dict = field(default_factory=dict)        # nom → valeur (props du modèle)
    online: Optional[bool] = None                     # None = pas encore de nouvelles
    error: str = ""                                   # code de MiioError de la dernière lecture ratée
    seen: float = 0.0


class VacuumLink(threading.Thread):
    """Relit l'état et passe les commandes, une à la fois (l'appareil n'en traite qu'une)."""

    FAST, SLOW = 5.0, 20.0

    def __init__(self, config: VacuumConfig, post: Callable[[str, VacuumState], None],
                 done: Optional[Callable[[str, str, bool, str], None]] = None, port: int = miio.PORT):
        super().__init__(daemon=True)
        self.config = config
        self.spec = MODELS[config.model]
        self.dev = miio.Device(config.ip, config.token, port=port)
        self.post = post                    # (id, état)
        self.done = done                    # (id, commande, réussi, erreur)
        self.state = VacuumState()
        self.commands: queue.Queue = queue.Queue()
        self._stop = threading.Event()

    def stop(self):
        self._stop.set()
        self.commands.put(None)

    def refresh(self):
        self.commands.put(("refresh", None))

    def action(self, name: str):
        self.commands.put(("action", name))

    def set(self, name: str, value):
        self.commands.put(("set", (name, value)))

    def save_cleanset(self, cleanset: dict):
        """Réglages par pièce enregistrés DANS l'aspirateur (action 6.2, local) : Xiaomi Home les voit aussi."""
        self.commands.put(("cleanset", dict(cleanset)))

    def edit_map(self, what: str, params: list):
        """Modification de la carte enregistrée (action 6.2, local) : `what` = rename / merge / split / restricted
        (rendu tel quel à `done`), `params` = ceux de dreame_map.*_params."""
        self.commands.put(("mapedit", (what, list(params))))

    def clean_zones(self, zones: list):
        """[(x1, y1, x2, y2 mm, passages, aspiration, eau)] → nettoyage de ces zones (action 4.1, local)."""
        self.commands.put(("zones", list(zones)))

    def clean_rooms(self, selects: list):
        """[(pièce, passages, aspiration, eau)] → nettoyage de ces pièces (action 4.1, local)."""
        self.commands.put(("rooms", list(selects)))

    def _read(self):
        props = self.spec["props"]
        try:
            got = self.dev.get_properties(list(props.values()))
        except miio.MiioError as e:
            self.state.online = False
            self.state.error = e.code
        else:
            by_key = {v: k for k, v in props.items()}
            self.state.values.update({by_key[k]: v for k, v in got.items() if k in by_key})
            self.state.online, self.state.error, self.state.seen = True, "", time.time()
        self.post(self.config.id, VacuumState(dict(self.state.values), self.state.online, self.state.error,
                                              self.state.seen))

    def _run_command(self, kind: str, arg):
        ok, err = False, ""
        try:
            if kind == "action":
                ok = self.dev.action(*self.spec["actions"][arg])
            elif kind == "cleanset":
                from .dreame_map import cleanset_params
                result = self.dev.send("action", {"did": "call-6-2", "siid": 6, "aiid": 2,
                                                  "in": cleanset_params(arg)})
                ok = isinstance(result, dict) and result.get("code", 0) == 0
            elif kind == "mapedit":
                result = self.dev.send("action", {"did": "call-6-2", "siid": 6, "aiid": 2, "in": arg[1]})
                ok = isinstance(result, dict) and result.get("code", 0) == 0
            elif kind in ("rooms", "zones"):
                from .dreame_map import room_clean_params, zone_clean_params
                params = room_clean_params(arg) if kind == "rooms" else zone_clean_params(arg)
                result = self.dev.send("action", {"did": "call-4-1", "siid": 4, "aiid": 1, "in": params})
                ok = isinstance(result, dict) and result.get("code", 0) == 0
            else:
                name, value = arg
                ok = self.dev.set_property(*self.spec["props"][name], value)
                if ok:
                    self.state.values[name] = value
        except miio.MiioError as e:
            err = e.code
        if self.done is not None:
            self.done(self.config.id, arg if kind == "action" else kind if kind in ("rooms", "zones", "cleanset")
                      else arg[0], ok, err)

    def run(self):
        while not self._stop.is_set():
            self._read()
            working = self.state.values.get("status") in self.spec["working"]
            wait = self.FAST if working or not self.state.online else self.SLOW
            deadline = time.monotonic() + wait
            while not self._stop.is_set():
                try:
                    cmd = self.commands.get(timeout=max(0.05, deadline - time.monotonic()))
                except queue.Empty:
                    break
                if cmd is None:
                    return
                kind, arg = cmd
                if kind == "refresh":
                    break
                self._run_command(kind, arg)
                time.sleep(0.8)              # l'appareil change d'état un peu après
                break
