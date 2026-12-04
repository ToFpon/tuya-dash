"""Appareils Tuya décrits par le devices.json de tinytuya (`python -m tinytuya wizard`) : identité, clé locale,
passerelle, et la carte de leurs points de données (DP). Sans GTK, sans réseau.

Un appareil Zigbee est l'ENFANT d'une passerelle (`parent`, `node_id` = cid) : tout passe par la connexion de
la passerelle. Un appareil Wi-Fi se joint directement (adresse IP, version du protocole).

Les valeurs brutes des DP sont des entiers à virgule implicite (`scale`) : 215 avec scale 1 = 21,5. `Device`
traduit ces DP en notions communes (allumé, luminosité, puissance, batterie, ouvert…) d'après leurs CODES
(« switch_led », « cur_power »…), jamais d'après leurs numéros, qui changent d'un modèle à l'autre.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any, Optional

# onglets : (identifiant, catégories Tuya). Ordre = ordre des onglets.
TABS = [
    ("lights", ("dj", "dd", "fwd", "dc", "xdd", "fsd", "tgq", "tgkg")),
    ("switches", ("kg", "tdq", "pc", "ckmkzq", "cl", "clkg")),
    ("plugs", ("cz",)),
    ("sensors", ("mcs", "wsdcg", "pir", "hps", "ldcg", "sj", "zd", "cobj", "co2bj", "pm25", "wkcz")),
    ("security", ("ywbj", "sgbj", "sos", "rqbj", "jwbj", "mal")),
    ("buttons", ("wxkg", "ykq", "scene", "cjkg")),
]
GATEWAYS = ("wfcon", "wg2", "zigbee", "wg")
TAB_OF = {cat: tab for tab, cats in TABS for cat in cats}

POWER_CODES = ("switch_led", "switch", "switch_1", "switch_2", "switch_3", "switch_4", "switch_5", "switch_6")
BRIGHT_CODES = ("bright_value_v2", "bright_value", "bright_value_1")
TEMP_CODES = ("temp_value_v2", "temp_value")
COLOUR_CODES = ("colour_data_v2", "colour_data")
BATTERY_CODES = ("battery_percentage", "battery", "va_battery", "residual_electricity")
EVENT_CODES = re.compile(r"^(switch\d*_value|switch_mode\d*|scene_controller|sos|switch_controller)$")
# télécommande de lampes (« Télécommande 2 » de Tof) : allumer / éteindre, luminosité, blanc, mode — pas des Enum
# Touches déclarées mais sans rien derrière (retour de Tof : interrupteurs Aqara à UN bouton déclarés avec deux
# touches ; une commande « allume » de Mentor actionnait les deux, ses télérupteurs changeaient deux fois d'état).
# id de l'appareil → ids des DP à ignorer ; tenu à jour par la fenêtre d'après le réglage `unused_outlets`.
UNUSED_OUTLETS: dict = {}


def set_unused_outlets(value) -> None:
    UNUSED_OUTLETS.clear()
    UNUSED_OUTLETS.update(_dp_sets(value))


# Touches derrière un TÉLÉRUPTEUR (retour de Tof) : l'interrupteur envoie une impulsion, le télérupteur inverse la
# lampe ; seul « allumer » produit l'impulsion. Toute commande envoie donc « allumer » (comme ses routines Alexa,
# deux phrases qui allument toutes les deux) ; l'état de la touche ne dit rien de la lampe. Exclues de « Tout
# allumer / éteindre » (comme Smart Life). id → ids des DP ; posé par la fenêtre d'après `impulse_outlets`.
IMPULSE_OUTLETS: dict = {}


def _dp_sets(value) -> dict:
    out = {}
    if isinstance(value, dict):
        for dev_id, ids in value.items():
            if isinstance(dev_id, str) and isinstance(ids, list):
                out[dev_id] = {str(x) for x in ids if isinstance(x, (str, int)) and not isinstance(x, bool)}
    return out


def set_impulse_outlets(value) -> None:
    IMPULSE_OUTLETS.clear()
    IMPULSE_OUTLETS.update(_dp_sets(value))


CONTROLLER_CODES = ("switch_controller", "bright_controller", "temp_controller", "mode_controller")


class DevicesFileError(ValueError):
    pass


@dataclass
class Dp:
    """Un point de données : numéro (« 3 »), code (« bright_value »), type et limites."""
    id: str
    code: str
    type: str                        # Boolean, Integer, Enum, Json, Bitmap, String, Raw
    values: dict = field(default_factory=dict)

    @property
    def scale(self) -> int:
        s = self.values.get("scale", 0)
        return s if isinstance(s, int) and 0 <= s <= 6 else 0

    @property
    def unit(self) -> str:
        u = self.values.get("unit", "")
        return u if isinstance(u, str) else ""

    def _num(self, key: str, default: int) -> int:
        v = self.values.get(key, default)
        return v if isinstance(v, (int, float)) and not isinstance(v, bool) else default

    @property
    def min(self) -> int:
        return int(self._num("min", 0))

    @property
    def max(self) -> int:
        m = int(self._num("max", 100))
        return m if m > self.min else self.min + 1

    @property
    def range(self) -> list[str]:
        r = self.values.get("range", [])
        return [str(x) for x in r] if isinstance(r, list) else []

    def real(self, raw) -> Optional[float]:
        """Valeur réelle (215, scale 1 → 21.5) ; None si la valeur n'est pas un nombre."""
        if isinstance(raw, bool) or not isinstance(raw, (int, float)):
            return None
        return raw / (10 ** self.scale) if self.scale else raw

    def fraction(self, raw) -> Optional[float]:
        """Position de la valeur entre min et max (0 à 1)."""
        if isinstance(raw, bool) or not isinstance(raw, (int, float)):
            return None
        return max(0.0, min(1.0, (raw - self.min) / (self.max - self.min)))

    def raw_of_fraction(self, f: float) -> int:
        step = max(1, int(self._num("step", 1)))
        raw = self.min + f * (self.max - self.min)
        return int(max(self.min, min(self.max, round(raw / step) * step)))


@dataclass
class Device:
    id: str
    name: str
    key: str
    category: str
    product: str = ""
    cid: str = ""                    # node_id d'un appareil Zigbee
    parent: str = ""                 # identifiant de la passerelle
    ip: str = ""
    version: str = ""
    icon_url: str = ""
    dps: dict = field(default_factory=dict)            # numéro → Dp

    # -------------------------------------------------- nature
    @property
    def is_sub(self) -> bool:
        return bool(self.parent and self.cid)

    @property
    def is_gateway(self) -> bool:
        return self.category in GATEWAYS

    @property
    def tab(self) -> str:
        if self.category in TAB_OF:
            return TAB_OF[self.category]
        if self.power_dps() and (self.bright_dp() or self.colour_dp()):
            return "lights"
        if self.power_dps():
            return "switches"
        return "other"

    @property
    def kind(self) -> str:
        """Présentation : light, switch, plug, contact, climate, smoke, siren, sos, button, other."""
        c = self.category
        if self.tab == "lights":
            return "light"
        if c == "cz":
            return "plug"
        if self.tab == "switches":
            return "switch"
        if c == "mcs" or self.dp_of("doorcontact_state"):
            return "contact"
        if self.dp_of("va_temperature", "temp_current") or self.dp_of("va_humidity", "humidity_value"):
            return "climate"
        if c == "ywbj" or self.dp_of("smoke_sensor_state", "smoke_sensor_status"):
            return "smoke"
        if c == "sgbj" or self.dp_of("alarm_switch"):
            return "siren"
        if c == "sos":
            return "sos"
        if self.tab == "buttons":
            return "button"
        if c == "pir" or self.dp_of("pir"):
            return "motion"
        return "other"

    # -------------------------------------------------- points de données
    def dp_of(self, *codes: str) -> Optional[Dp]:
        by_code = {d.code: d for d in self.dps.values()}
        for code in codes:
            if code in by_code:
                return by_code[code]
        return None

    def power_dps(self) -> list[Dp]:
        """Interrupteurs : un pour une ampoule ou une prise, un par touche d'un interrupteur multiple — sans les
        touches déclarées « inutilisées » (`UNUSED_OUTLETS`), jamais vide s'il y en a une."""
        out = self.all_power_dps()
        unused = UNUSED_OUTLETS.get(self.id) or ()
        kept = [d for d in out if d.id not in unused]
        return kept or out[:1]

    def is_impulse(self, dp_id: str) -> bool:
        """Touche derrière un télérupteur : on n'envoie qu'« allumer », son état ne dit rien de la lampe."""
        return dp_id in (IMPULSE_OUTLETS.get(self.id) or ())

    def toggle_dps(self) -> list[Dp]:
        """Touches à état (allumé / éteint) : celles qui ne sont pas derrière un télérupteur."""
        return [d for d in self.power_dps() if not self.is_impulse(d.id)]

    def all_power_dps(self) -> list[Dp]:
        """Toutes les touches déclarées par l'appareil, même celles qui ne servent pas."""
        if self.category in ("mcs",) or self.kind_hint_sensor():
            return []
        out = [d for d in self.dps.values() if d.code in POWER_CODES and d.type == "Boolean"]
        return sorted(out, key=lambda d: (POWER_CODES.index(d.code), int(d.id) if d.id.isdigit() else 0))

    def kind_hint_sensor(self) -> bool:
        # « switch » d'un capteur d'ouverture = l'état de la porte, pas un interrupteur
        return self.category in ("mcs", "pir", "ywbj", "wsdcg", "sos", "wxkg", "ykq")

    def bright_dp(self) -> Optional[Dp]:
        return self.dp_of(*BRIGHT_CODES)

    def temp_dp(self) -> Optional[Dp]:
        return self.dp_of(*TEMP_CODES)

    def colour_dp(self) -> Optional[Dp]:
        return self.dp_of(*COLOUR_CODES)

    def mode_dp(self) -> Optional[Dp]:
        return self.dp_of("work_mode")

    def battery_dp(self) -> Optional[Dp]:
        return self.dp_of(*BATTERY_CODES)

    def event_dps(self) -> list[Dp]:
        return [d for d in self.dps.values() if (EVENT_CODES.match(d.code) and d.type == "Enum")
                or (d.code in CONTROLLER_CODES and d.type in ("Boolean", "Integer", "Enum"))]

    # -------------------------------------------------- lecture des valeurs
    def battery(self, state: dict) -> Optional[int]:
        """Batterie en % (0-100). Un DP « battery » de 0 à 500 est ramené à 100 ; « battery_state » (low,
        middle, high) donne 10 / 50 / 100."""
        d = self.battery_dp()
        if d is not None and d.id in state:
            raw = state[d.id]
            if isinstance(raw, bool) or not isinstance(raw, (int, float)):
                return None
            # Valeur BRUTE, sans le « scale » : vu chez Tof, détecteur de fumée déclaré en scale 1 mais qui envoie
            # 100 pour une pile neuve (affiché 10 % pour toujours). Beaucoup d'appareils Zigbee déclarent aussi un
            # maximum de 500 mais envoient des POURCENTS (capteur Sonoff neuf = 100, affiché 20 %) : ramené à 100
            # seulement si la valeur dépasse 100.
            top = d.max or 100
            pct = raw * 100 / top if raw > 100 and top > 100 else raw
            return int(max(0, min(100, round(pct))))
        s = self.dp_of("battery_state")
        if s is not None and state.get(s.id) in ("low", "middle", "high"):
            return {"low": 10, "middle": 50, "high": 100}[state[s.id]]
        return None

    def number(self, state: dict, *codes: str) -> Optional[float]:
        d = self.dp_of(*codes)
        if d is None or d.id not in state:
            return None
        return d.real(state[d.id])

    def is_on(self, state: dict) -> Optional[bool]:
        """Allumé si au moins une sortie est allumée ; None tant qu'on ne sait rien."""
        vals = [state.get(d.id) for d in self.toggle_dps() if isinstance(state.get(d.id), bool)]
        if not vals:
            return None
        return any(vals)

    def is_open(self, state: dict) -> Optional[bool]:
        d = self.dp_of("doorcontact_state", "switch")
        if d is None or not isinstance(state.get(d.id), bool):
            return None
        return state[d.id]

    def smoke_alarm(self, state: dict) -> Optional[bool]:
        d = self.dp_of("smoke_sensor_state", "smoke_sensor_status")
        if d is None or d.id not in state:
            return None
        v = str(state[d.id])
        # « 1 » = alarme, « 2 » = normal (capteurs Zigbee) ; « alarm » / « normal » ailleurs
        return v in ("1", "alarm")

    def in_colour(self, state: dict) -> bool:
        m = self.mode_dp()
        return self.colour_dp() is not None and m is not None and state.get(m.id) == "colour"

    def brightness(self, state: dict) -> Optional[float]:
        """Luminosité (0 à 1) : en mode couleur, c'est la « valeur » de la couleur, pas bright_value."""
        if self.in_colour(state):
            hsv = self.colour(state)
            return hsv[2] / 1000 if hsv else None
        b = self.bright_dp()
        return b.fraction(state.get(b.id)) if b is not None else None

    def colour(self, state: dict) -> Optional[tuple[int, int, int]]:
        """Teinte (0-360), saturation et valeur (0-1000) d'un « colour_data_v2 »."""
        d = self.colour_dp()
        if d is None or d.id not in state:
            return None
        return parse_hsv(state[d.id])


def parse_hsv(value) -> Optional[tuple[int, int, int]]:
    try:
        if isinstance(value, str):
            value = value.strip()
            if value.startswith("{"):
                value = json.loads(value)
            elif len(value) == 12:               # ancien format « hhhhssssvvvv » en hexadécimal
                return int(value[0:4], 16), int(value[4:8], 16), int(value[8:12], 16)
        if isinstance(value, dict):
            return int(value["h"]), int(value["s"]), int(value["v"])
    except (ValueError, KeyError, TypeError):
        pass
    return None


def hsv_value(h: int, s: int, v: int) -> str:
    return json.dumps({"h": int(h) % 361, "s": max(0, min(1000, int(s))), "v": max(0, min(1000, int(v)))},
                      separators=(",", ":"))


# -------------------------------------------------- lecture du fichier
def _str(d: dict, key: str) -> str:
    v = d.get(key, "")
    return v.strip() if isinstance(v, str) else ""


def parse_devices(data) -> list[Device]:
    """Liste d'appareils d'après le contenu (déjà décodé) d'un devices.json de tinytuya."""
    if not isinstance(data, list):
        raise DevicesFileError("not a list")
    out = []
    seen = set()
    for raw in data:
        if not isinstance(raw, dict):
            continue
        dev_id, key = _str(raw, "id"), _str(raw, "key")
        if not dev_id or dev_id in seen:
            continue
        seen.add(dev_id)
        dps = {}
        mapping = raw.get("mapping")
        if isinstance(mapping, dict):
            for num, m in mapping.items():
                if isinstance(m, dict) and isinstance(m.get("code"), str):
                    values = m.get("values") if isinstance(m.get("values"), dict) else {}
                    dps[str(num)] = Dp(str(num), m["code"], str(m.get("type", "")), values)
        version = raw.get("version", "")
        out.append(Device(
            id=dev_id, name=_str(raw, "name") or dev_id, key=key, category=_str(raw, "category"),
            product=_str(raw, "product_name"), cid=_str(raw, "node_id") or _str(raw, "cid"),
            parent=_str(raw, "parent"), ip=_str(raw, "ip"),
            version=str(version).strip() if isinstance(version, (str, int, float)) else "",
            icon_url=_str(raw, "icon"), dps=dps))
    if not out:
        raise DevicesFileError("no device")
    return out


def load_devices(path: str) -> list[Device]:
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError) as e:
        raise DevicesFileError(str(e)) from e
    return parse_devices(data)


def apply_snapshot(devices: list[Device], data) -> int:
    """Adresses et versions du snapshot.json de tinytuya (scan du réseau) pour les appareils qui n'en ont pas.
    Renvoie le nombre d'appareils complétés."""
    items = data.get("devices") if isinstance(data, dict) else data
    if not isinstance(items, list):
        return 0
    by_id = {d.id: d for d in devices}
    n = 0
    for raw in items:
        if not isinstance(raw, dict):
            continue
        d = by_id.get(_str(raw, "id"))
        ip = _str(raw, "ip")
        if d is None or not ip or d.is_sub:
            continue
        ver = raw.get("ver") or raw.get("version") or ""
        if not d.ip or not d.version:
            d.ip = d.ip or ip
            d.version = d.version or str(ver)
            n += 1
    return n


def version_number(text: str) -> float:
    try:
        v = float(text)
    except (TypeError, ValueError):
        return 3.3
    return v if v in (3.1, 3.2, 3.3, 3.4, 3.5) else 3.3


def describe_dp_value(dp: Dp, raw: Any) -> str:
    """Texte brut d'une valeur (onglet « Autres », détails)."""
    if isinstance(raw, bool):
        return "true" if raw else "false"         # brut : « ✗ » ressemblait à un bouton de fermeture
    real = dp.real(raw)
    if real is not None:
        text = f"{real:.{dp.scale}f}" if dp.scale else str(int(real))
        return f"{text} {dp.unit}".strip()
    return str(raw)
