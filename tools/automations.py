"""Diagnostic : ce que l'API cloud de Tuya renvoie pour les automatisations (leurs conditions citent-elles les
boutons et leurs appuis ?). Lit les clés cloud d'Euryclée (~/.config/euryclee/cloud.json) ; n'affiche AUCUNE clé.

    python3 tools/automations.py
"""

from __future__ import annotations

import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from euryclee.backend import cloud as cl, store  # noqa: E402


def short(value, width: int = 300) -> str:
    text = json.dumps(value, ensure_ascii=False)
    return text if len(text) <= width else text[:width] + " …"


def main() -> int:
    creds = store.cloud_credentials()
    if creds is None:
        print("Pas de clés cloud dans Euryclée (Préférences → Appareils → API cloud).")
        return 1
    devices = store.load() or []
    names = {d.id: d.name for d in devices}
    api = cl.TuyaCloud(creds, base=os.environ.get("EURYCLEE_CLOUD"), devices=tuple(d.id for d in devices if d.is_gateway)
                       + tuple(d.id for d in devices if not d.is_gateway))
    try:
        homes = api.all_homes()
    except cl.CloudError as e:
        print("Erreur :", e)
        print("\n".join(api.trace))
        return 1
    for home in homes:
        try:
            items = api._list("automations", home)
        except cl.CloudError as e:
            print(f"Maison {home} : erreur {e}")
            continue
        try:
            scenes = api._list("scenes", home)
        except cl.CloudError:
            scenes = []
        print(f"\n=== Maison {home} : {len(scenes)} scènes ({api.trace[-1]})")
        for sc in scenes[:40]:
            if isinstance(sc, dict):
                print(f"\n« {sc.get('name')} »  clés : {', '.join(sorted(sc))}")
                for act in sc.get("actions") if isinstance(sc.get("actions"), list) else []:
                    dev = act.get("entity_id") if isinstance(act, dict) else None
                    print(f"  action ({names.get(dev, '?')}) : {short(act)}")
        print(f"\n=== Maison {home} : {len(items)} automatisations")
        for a in items[:40]:
            if not isinstance(a, dict):
                continue
            print(f"\n« {a.get('name')} »  clés : {', '.join(sorted(a))}")
            conds = a.get("conditions")
            if isinstance(conds, list):
                for c in conds:
                    dev = c.get("entity_id") if isinstance(c, dict) else None
                    print(f"  condition ({names.get(dev, '?')}) : {short(c)}")
            else:
                print("  (pas de conditions dans la liste)")
            for act in a.get("actions") if isinstance(a.get("actions"), list) else []:
                dev = act.get("entity_id") if isinstance(act, dict) else None
                print(f"  action ({names.get(dev, '?')}) : {short(act)}")
        first = next((a for a in items if isinstance(a, dict) and not isinstance(a.get("conditions"), list)), None)
        if first is not None:                      # liste sans conditions : la fiche d'une automatisation les a-t-elle ?
            aid = first.get("automation_id") or first.get("id")
            try:
                detail = api.call("GET", f"/v1.0/homes/{home}/automations/{aid}")
                print(f"\nFiche de « {first.get('name')} » : {short(detail, 1500)}")
            except cl.CloudError as e:
                print(f"\nFiche de « {first.get('name')} » : erreur {e}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
