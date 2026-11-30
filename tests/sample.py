"""Un devices.json de démonstration, au format de tinytuya, calqué sur une vraie installation (passerelle
Zigbee 3.5 + ses enfants, deux prises Wi-Fi) : faux identifiants, fausses clés. Noms en anglais si
EURYCLEE_DEMO_EN est posé (captures du site)."""

from __future__ import annotations

import os

GW = "gwdemo0000000000000001"
KEY = "0123456789abcdef"
EN = bool(os.environ.get("EURYCLEE_DEMO_EN"))


def _b(code):
    return {"code": code, "type": "Boolean", "values": {}}


def _i(code, lo=0, hi=1000, scale=0, unit="", step=1):
    return {"code": code, "type": "Integer", "values": {"min": lo, "max": hi, "scale": scale, "unit": unit,
                                                        "step": step}}


def _e(code, *rng):
    return {"code": code, "type": "Enum", "values": {"range": list(rng)}}


HSV = {"code": "colour_data_v2", "type": "Json", "values": {"h": {"min": 0, "max": 360}, "s": {"min": 0, "max": 1000},
                                                             "v": {"min": 0, "max": 1000}}}
LIGHT = {"1": _b("switch_led"), "2": _e("work_mode", "white", "colour", "scene", "music"),
         "3": _i("bright_value", 10, 1000), "4": _i("temp_value_v2", 0, 1000)}
STRIP = {"1": _b("switch_led"), "2": _e("work_mode", "white", "colour", "scene", "music"),
         "3": _i("bright_value_v2", 10, 1000), "4": _i("temp_value_v2", 0, 1000), "5": HSV}
SWITCH2 = {"1": _b("switch_1"), "2": _b("switch_2"), "15": _e("light_mode", "none", "relay", "pos")}
SWITCH1 = {"1": _b("switch_1"), "14": _e("relay_status", "power_off", "power_on", "last")}
PLUG = {"1": _b("switch_1"), "9": _i("countdown_1", 0, 43200, unit="s"), "17": _i("add_ele", 0, 100000000, 3, "kwh", 100),
        "18": _i("cur_current", 0, 30000, unit="mA"), "19": _i("cur_power", 0, 50000, 1, "W"),
        "20": _i("cur_voltage", 0, 5000, 1, "V"), "27": _e("relay_status", "power_off", "power_on", "last"),
        "29": _b("child_lock")}
WIFIPLUG = {"1": _b("switch"), "2": _i("countdown_1", 0, 86400, unit="s")}
CONTACT = {"101": _b("switch"), "103": _i("battery", 0, 500)}
CLIMATE = {"1": _i("va_temperature", -200, 600, 1, "°C"), "2": _i("va_humidity", 0, 100, 0, "%"),
           "3": _e("battery_state", "low", "middle", "high")}
SMOKE = {"101": _e("smoke_sensor_state", "1", "2"), "102": _i("battery_percentage", 0, 100, 0, "%")}
SIREN = {"5": _e("alarm_volume", "mute", "low", "middle", "high"), "13": _b("alarm_switch"),
         "14": _i("battery_percentage", 0, 500, 0, "%")}
SOS = {"3": _i("battery_percentage", 0, 100, 0, "%"), "29": _e("sos", "sos")}
BUTTON = {"1": _e("switch1_value", "single_click", "double_click", "long_press"),
          "10": _i("battery_percentage", 0, 100, 0, "%")}

# (nom fr, nom en, catégorie, mapping, cid, valeurs de départ)
CHILDREN = [
    ("Plafonnier salon", "Living room ceiling", "dj", LIGHT, "c-light-1", {"1": True, "2": "white", "3": 700, "4": 300}),
    ("Chevet", "Bedside", "dj", LIGHT, "c-light-2", {"1": False, "2": "white", "3": 400, "4": 100}),
    ("Cuisine", "Kitchen", "dj", LIGHT, "c-light-3", {"1": True, "2": "white", "3": 1000, "4": 800}),
    ("Bandeau TV", "TV strip", "dj", STRIP, "c-strip-1",
     {"1": True, "2": "colour", "3": 600, "4": 500, "5": '{"h":265,"s":800,"v":700}'}),
    ("Buffet", "Sideboard", "dj", STRIP, "c-strip-2", {"1": False, "2": "white", "3": 500, "4": 500,
                                                        "5": '{"h":30,"s":900,"v":800}'}),
    ("Entrée / porche", "Hall / porch", "kg", SWITCH2, "c-sw-1", {"1": True, "2": False, "15": "relay"}),
    ("Salle de bain", "Bathroom", "kg", SWITCH2, "c-sw-2", {"1": False, "2": False}),
    ("Terrasse", "Terrace", "kg", SWITCH1, "c-sw-3", {"1": False, "14": "last"}),
    ("Prise portable", "Laptop plug", "cz", PLUG, "c-plug-1",
     {"1": True, "17": 52340, "18": 180, "19": 382, "20": 2312, "27": "last", "29": False}),
    ("Prise chambre", "Bedroom plug", "cz", PLUG, "c-plug-2",
     {"1": False, "17": 1210, "18": 0, "19": 0, "20": 2318, "27": "power_off", "29": False}),
    ("Porte d'entrée", "Front door", "mcs", CONTACT, "c-door-1", {"101": False, "103": 480}),
    ("Fenêtre chambre", "Bedroom window", "mcs", CONTACT, "c-door-2", {"101": True, "103": 300}),
    ("Cellier", "Pantry", "mcs", CONTACT, "c-door-3", {"101": False, "103": 60}),
    ("Salle de bain", "Bathroom", "wsdcg", CLIMATE, "c-clim-1", {"1": 214, "2": 63, "3": "high"}),
    ("Détecteur de fumée", "Smoke detector", "ywbj", SMOKE, "c-smoke", {"101": "2", "102": 90}),
    ("Sirène", "Siren", "sgbj", SIREN, "c-siren", {"5": "high", "13": False, "14": 450}),
    ("Télécommande alarme", "Alarm remote", "sos", SOS, "c-sos", {"3": 80}),
    ("Bouton cuisine", "Kitchen button", "wxkg", BUTTON, "c-btn-1", {"10": 100}),
    ("Bouton garage", "Garage button", "wxkg", BUTTON, "c-btn-2", {"10": 35}),
]
ASLEEP = {"c-door-1", "c-door-2", "c-door-3", "c-clim-1", "c-smoke", "c-sos", "c-btn-1", "c-btn-2"}


def devices(gw_ip: str = "192.168.0.38", wifi_ip: str = "") -> list[dict]:
    out = [{"name": "Passerelle Zigbee" if not EN else "Zigbee gateway", "id": GW, "key": KEY,
            "category": "wfcon", "product_name": "Gateway Zigbee", "mapping": {}, "ip": gw_ip, "version": "3.5",
            "sub": False}]
    for i, (fr, en, cat, mapping, cid, _) in enumerate(CHILDREN):
        out.append({"name": en if EN else fr, "id": f"sub{i:02d}demo000000000000", "key": f"subkey{i:010d}",
                    "category": cat, "product_name": cat, "node_id": cid, "parent": GW, "mapping": mapping,
                    "sub": True, "ip": "", "version": ""})
    out.append({"name": "Prise lampadaire" if not EN else "Floor lamp plug", "id": "wifiplug000000000001",
                "key": "fedcba9876543210", "category": "cz", "product_name": "WiFi Plug", "mapping": WIFIPLUG,
                "ip": wifi_ip, "version": "3.3" if wifi_ip else "", "sub": False})
    return out


def child_values() -> dict:
    return {cid: dict(vals) for (_, _, _, _, cid, vals) in CHILDREN}


def dev_id_of(cid: str) -> str:
    for i, c in enumerate(CHILDREN):
        if c[4] == cid:
            return f"sub{i:02d}demo000000000000"
    raise KeyError(cid)
