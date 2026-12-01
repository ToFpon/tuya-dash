"""Diagnostic : l'aspirateur Xiaomi donne-t-il sa carte EN LOCAL ? Lit l'aspirateur déclaré dans Euryclée
(~/.config/euryclee/xiaomi.json) et lui demande sa carte complète (action MIoT « map-req », service 6) ; affiche ce
qui revient : tailles, début des champs, nom de fichier. N'affiche ni le token ni la carte entière.

    python3 tools/vacuum_map.py
"""

from __future__ import annotations

import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from euryclee.backend import miio, vacuum  # noqa: E402


def show(label, value):
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
    print(f"  {label} : {len(text)} caractères — début : {text[:80]!r}")


def main() -> int:
    configs = vacuum.load_configs()
    if not configs:
        print("Aucun aspirateur dans Euryclée (Préférences → Appareils → Aspirateurs Xiaomi).")
        return 1
    c = configs[0]
    dev = miio.Device(c.ip, c.token, timeout=8)
    for frame in ("I", "P"):
        params = {"did": "call-6-1", "siid": 6, "aiid": 1,
                  "in": [{"piid": 2, "value": json.dumps({"frame_type": frame})}]}
        print(f"\nmap-req, image « {frame} » :")
        try:
            result = dev.send("action", params)
        except miio.MiioError as e:
            print("  erreur :", e)
            continue
        if not isinstance(result, dict):
            show("réponse", result)
            continue
        print("  code :", result.get("code"))
        for item in result.get("out") or []:
            if isinstance(item, dict):
                show(f"piid {item.get('piid')}", item.get("value"))
            else:
                show("valeur", item)
    try:
        got = dev.get_properties([(6, 3), (6, 5), (2, 4)])
        print("\nPropriétés 6.3 (nom du fichier), 6.5 (heure), 2.4 (pièces) :")
        for key, value in got.items():
            show(f"{key[0]}.{key[1]}", value)
        if not got:
            print("  aucune réponse")
    except miio.MiioError as e:
        print("\nPropriétés : erreur", e)
    return 0


if __name__ == "__main__":
    sys.exit(main())
