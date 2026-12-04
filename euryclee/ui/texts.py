"""Ce que l'interface dit d'un appareil : onglets, icônes, état en clair."""

from __future__ import annotations

import time
import unicodedata
from typing import Optional

from ..backend import catalog
from ..i18n import decimal, ntr, tr
from ..settings import settings

TAB_INFO = {
    "lights": (lambda: tr("Lumières"), "euryclee-light-symbolic"),
    "switches": (lambda: tr("Interrupteurs"), "euryclee-switch-symbolic"),
    "plugs": (lambda: tr("Prises"), "euryclee-plug-symbolic"),
    "groups": (lambda: tr("Groupes"), "euryclee-group-symbolic"),      # groupes d'Euryclée (ui/groups.py)
    "sensors": (lambda: tr("Capteurs"), "euryclee-sensor-symbolic"),
    "security": (lambda: tr("Sécurité"), "security-high-symbolic"),
    "buttons": (lambda: tr("Boutons"), "euryclee-button-symbolic"),
    "other": (lambda: tr("Autres"), "euryclee-device-symbolic"),
}
TAB_ORDER = ["lights", "switches", "plugs", "groups", "sensors", "security", "buttons", "other"]

KIND_ICONS = {        # icônes couleur des tuiles et des détails (data/icons/hicolor/scalable/apps)
    "light": "euryclee-light", "switch": "euryclee-switch", "plug": "euryclee-plug",
    "contact": "euryclee-sensor", "climate": "euryclee-thermometer", "smoke": "euryclee-smoke",
    "siren": "euryclee-siren", "sos": "euryclee-remote", "button": "euryclee-button", "motion": "euryclee-motion",
    "other": "euryclee-device",
}
GATEWAY_ICON = "euryclee-gateway"

EVENTS = {
    "single_click": lambda: tr("Appui simple"), "click": lambda: tr("Appui simple"),
    "double_click": lambda: tr("Double appui"), "long_press": lambda: tr("Appui long"),
    "press": lambda: tr("Appui long"), "sos": lambda: tr("SOS"),
}


def fold(text: str) -> str:
    """Minuscules sans accents (recherche)."""
    return "".join(c for c in unicodedata.normalize("NFD", text.casefold()) if unicodedata.category(c) != "Mn")


def tab_title(tab: str) -> str:
    return TAB_INFO.get(tab, TAB_INFO["other"])[0]()


def tab_icon(tab: str) -> str:
    return TAB_INFO.get(tab, TAB_INFO["other"])[1]


def name_of(d: catalog.Device) -> str:
    names = settings["names"]
    n = names.get(d.id) if isinstance(names, dict) else None
    return n if isinstance(n, str) and n.strip() else d.name


def outlet_name(d: catalog.Device, index: int, full: bool = False) -> str:
    """Nom de la touche `index` parmi les touches UTILISÉES (`full` : parmi toutes celles déclarées). Les noms
    sont rangés d'après toutes les touches : une touche inutilisée ne décale pas les autres."""
    if not full:
        outs, every = d.power_dps(), d.all_power_dps()
        if index < len(outs) and outs[index] in every:
            index = every.index(outs[index])
    names = settings["outlet_names"]
    lst = names.get(d.id) if isinstance(names, dict) else None
    if isinstance(lst, list) and index < len(lst) and isinstance(lst[index], str) and lst[index].strip():
        return lst[index]
    return tr("Touche {n}").format(n=index + 1)


def event_text(value: str, code: str = "", dp: Optional[catalog.Dp] = None) -> str:
    """Texte d'un appui ; `code` / `dp` pour les télécommandes de lampes (valeurs booléennes ou nombres)."""
    if code == "switch_controller":
        return tr("Allumer") if value == "True" else tr("Éteindre")
    if code in ("bright_controller", "temp_controller"):
        try:
            raw = int(value)
        except ValueError:
            raw = None
        f = dp.fraction(raw) if dp is not None and raw is not None else None
        level = f"{round(f * 100)} %" if f is not None else value
        return (tr("Luminosité {level}") if code == "bright_controller" else tr("Blanc {level}")).format(level=level)
    if code == "mode_controller":
        modes = {"white": tr("Blanc"), "colour": tr("Couleur"), "scene": tr("Scène"), "music": tr("Musique")}
        return tr("Mode {mode}").format(mode=modes.get(value, value))
    fn = EVENTS.get(value)
    if fn:
        return fn()
    if value.startswith("scene_"):
        return tr("Scène {n}").format(n=value[6:])
    return value


def ago(t: float) -> str:
    if not t:
        return ""
    s = time.time() - t
    if s < 60:
        return tr("à l'instant")
    if s < 3600:
        m = int(s // 60)
        return ntr("il y a {n} minute", "il y a {n} minutes", m).format(n=m)
    if s < 86400:
        h = int(s // 3600)
        return ntr("il y a {n} heure", "il y a {n} heures", h).format(n=h)
    days = int(s // 86400)
    return ntr("il y a {n} jour", "il y a {n} jours", days).format(n=days)


def number(value: Optional[float], digits: int = 1) -> str:
    if value is None:
        return "—"
    if abs(value - round(value)) < 1e-9 and digits <= 1 and abs(value) >= 100:
        return str(int(round(value)))
    return decimal(value, digits)


def percent(dp: Optional[catalog.Dp], raw) -> Optional[int]:
    if dp is None:
        return None
    f = dp.fraction(raw)
    return None if f is None else int(round(f * 100))


def status(d: catalog.Device, dps: dict, online: Optional[bool], last_event=None) -> tuple[str, str]:
    """(texte d'état, humeur) ; humeur = on, off, alarm, warn, idle, offline, unknown."""
    if online is False:
        return tr("Hors ligne"), "offline"
    kind = d.kind
    if kind == "light":
        on = d.is_on(dps)
        if on is None:
            return tr("Pas encore de nouvelles"), "unknown"
        if not on:
            return tr("Éteinte"), "off"
        f = d.brightness(dps)
        pct = int(round(f * 100)) if f is not None else None
        return (tr("Allumée · {pct} %").format(pct=pct) if pct is not None else tr("Allumée")), "on"
    if kind == "switch":
        outs = d.toggle_dps()
        if not outs:                                     # tout derrière des télérupteurs : pas d'état à montrer
            return tr("Télérupteur"), "idle"
        vals = [dps.get(x.id) for x in outs]
        if all(v is None for v in vals):
            return tr("Pas encore de nouvelles"), "unknown"
        n_on = sum(1 for v in vals if v is True)
        if len(outs) > 1:
            if n_on == 0:
                return tr("Tout est éteint"), "off"
            return ntr("{n} allumée sur {total}", "{n} allumées sur {total}", n_on).format(n=n_on, total=len(outs)), "on"
        return (tr("Allumé"), "on") if n_on else (tr("Éteint"), "off")
    if kind == "plug":
        on = d.is_on(dps)
        if on is None:
            return tr("Pas encore de nouvelles"), "unknown"
        watts = d.number(dps, "cur_power")
        if not on:
            return tr("Éteinte"), "off"
        if watts is not None:
            return tr("Allumée · {w} W").format(w=number(watts)), "on"
        return tr("Allumée"), "on"
    battery = d.battery(dps)
    bat = tr(" · batterie {pct} %").format(pct=battery) if battery is not None else ""
    if kind == "contact":
        opened = d.is_open(dps)
        if opened is None:
            return tr("Pas encore de nouvelles") + bat, "unknown"
        return (tr("Ouverte") if opened else tr("Fermée")) + bat, "warn" if opened else "idle"
    if kind == "climate":
        temp = d.number(dps, "va_temperature", "temp_current")
        hum = d.number(dps, "va_humidity", "humidity_value")
        parts = []
        if temp is not None:
            parts.append(f"{number(temp)} °C")
        if hum is not None:
            parts.append(f"{number(hum, 0)} %")
        if not parts:
            return tr("Pas encore de nouvelles") + bat, "unknown"
        return " · ".join(parts) + bat, "idle"
    if kind == "smoke":
        alarm = d.smoke_alarm(dps)
        if alarm is None:
            return tr("Pas encore de nouvelles") + bat, "unknown"
        return (tr("Fumée détectée !"), "alarm") if alarm else (tr("Rien à signaler") + bat, "idle")
    if kind == "siren":
        sw = d.dp_of("alarm_switch")
        if sw is not None and dps.get(sw.id) is True:
            return tr("Sonne !"), "alarm"
        return tr("Silencieuse") + bat, "idle"
    if kind in ("button", "sos"):
        if last_event:
            code, value, t = last_event
            return f"{event_text(value, code, d.dp_of(code))} · {ago(t)}", "idle"
        if battery is not None:
            return tr("Batterie {pct} %").format(pct=battery), "idle"
        return tr("Aucun appui depuis l'ouverture"), "idle"
    if kind == "motion":
        d_pir = d.dp_of("pir")
        if d_pir is not None and d_pir.id in dps:
            moved = str(dps[d_pir.id]) in ("pir", "1", "True", "true")
            return (tr("Mouvement") if moved else tr("Calme")) + bat, "warn" if moved else "idle"
        return tr("Pas encore de nouvelles") + bat, "unknown"
    on = d.is_on(dps)
    if on is not None:
        return (tr("Allumé"), "on") if on else (tr("Éteint"), "off")
    if dps:
        return ntr("{n} valeur", "{n} valeurs", len(dps)).format(n=len(dps)) + bat, "idle"
    return tr("Pas encore de nouvelles"), "unknown"


def link_text(status_: str) -> str:
    return {
        "online": tr("Connectée"), "connecting": tr("Connexion…"), "offline": tr("Injoignable"),
        "noaddress": tr("Adresse inconnue"), "badkey": tr("Clé ou version refusée"),
    }.get(status_, status_)


# ------------------------------------------------ scènes et automatisations liées à un appareil
MEASURES = {
    "va_temperature": lambda: tr("Température"), "temp_current": lambda: tr("Température"),
    "va_humidity": lambda: tr("Humidité"), "humidity_value": lambda: tr("Humidité"),
    "cur_power": lambda: tr("Puissance"), "cur_voltage": lambda: tr("Tension"), "cur_current": lambda: tr("Courant"),
}
OPERATORS = {"==": "=", "=": "=", ">": ">", "<": "<", ">=": "≥", "<=": "≤", "!=": "≠"}


def cloud_link_text(d: catalog.Device, link) -> str:
    """Condition ou action d'une scène sur cet appareil, en clair : « Touche 1 · Appui simple », « Allumée »,
    « Température > 26,0 °C », « Luminosité 30 % ». Inconnue : « code = valeur »."""
    dp = None
    if link.code.startswith("dp:"):
        dp = d.dps.get(link.code[3:])
    else:
        dp = d.dp_of(link.code)
    code = dp.code if dp is not None else link.code
    v = link.value
    op = OPERATORS.get(link.op, link.op)
    if dp is not None and dp in d.event_dps():
        events = d.event_dps()
        prefix = ""
        if len([e for e in events if e.type == "Enum"]) > 1 and dp.type == "Enum":
            prefix = tr("Touche {n}").format(n=events.index(dp) + 1) + " · "
        return prefix + event_text(str(v), code, dp)
    if isinstance(v, bool):
        if d.kind == "contact" and code in ("switch", "doorcontact_state"):
            return tr("Ouverte") if v else tr("Fermée")
        if code in catalog.POWER_CODES:
            outs = d.power_dps()
            state = (tr("Allumée") if d.kind in ("light", "plug") else tr("Allumé")) if v else (
                tr("Éteinte") if d.kind in ("light", "plug") else tr("Éteint"))
            if len(outs) > 1 and dp in outs:
                return f"{outlet_name(d, outs.index(dp))} : {state.lower()}"
            return state
    if v == "toggle" and code in catalog.POWER_CODES:          # action « toggle » de Smart Life
        outs = d.power_dps()
        if len(outs) > 1 and dp in outs:
            return f"{outlet_name(d, outs.index(dp))} : {tr('inverser')}"
        return tr("Inverser")
    if code in ("smoke_sensor_state", "smoke_sensor_status"):
        return tr("Fumée détectée") if str(v) in ("1", "alarm") else tr("Pas de fumée")
    if dp is not None and dp.type == "Integer" and isinstance(v, (int, float)) and not isinstance(v, bool):
        if code in catalog.BRIGHT_CODES or code in catalog.TEMP_CODES or code in catalog.BATTERY_CODES:
            label = (tr("Luminosité") if code in catalog.BRIGHT_CODES else tr("Blanc") if code in catalog.TEMP_CODES
                     else tr("Batterie"))
            pct = percent(dp, v) if code not in catalog.BATTERY_CODES else int(v)
            return f"{label} {op} {pct} %" if op != "=" else f"{label} {pct} %"
        label = MEASURES[code]() if code in MEASURES else code
        real = dp.real(v)
        text = f"{number(real, dp.scale)} {dp.unit}".strip()
        return f"{label} {op} {text}"
    return f"{code} {op} {v}"
