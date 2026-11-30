"""Session de démonstration d'Euryclée : dossiers XDG jetables, devices.json de `sample` importé, et une
fausse passerelle Zigbee 3.5 qui répond pour de vrai (tests/fake_tuya.py). À appeler AVANT d'importer Gtk.

    import demo; tmp, gw = demo.make()
"""

from __future__ import annotations

import json
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, HERE)


def make(home: str = ""):
    tmp = tempfile.mkdtemp(prefix="euryclee-demo-")
    root = home or tmp
    os.environ["XDG_CONFIG_HOME"] = os.path.join(root, ".config")
    os.environ["XDG_CACHE_HOME"] = os.path.join(root, ".cache")
    os.environ["XDG_DATA_HOME"] = os.path.join(root, ".local", "share")
    os.makedirs(os.environ["XDG_CONFIG_HOME"], exist_ok=True)
    import sample
    from fake_tuya import FakeTuya
    gw = FakeTuya(sample.GW, sample.KEY, 3.5, children=sample.child_values(), asleep=sample.ASLEEP)
    os.environ["EURYCLEE_PORT"] = str(gw.port)
    # la prise Wi-Fi : même port, autre adresse de la boucle locale (Euryclée vise le même port partout)
    plug = FakeTuya("wifiplug000000000001", "fedcba9876543210", 3.3, dps={"1": True, "2": 0}, host="127.0.0.2",
                    port=gw.port)
    gw.wifi = plug
    src = os.path.join(tmp, "import")
    os.makedirs(src, exist_ok=True)
    path = os.path.join(src, "devices.json")
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(sample.devices(gw_ip="127.0.0.1", wifi_ip="127.0.0.2"), fh, ensure_ascii=False)
    # faux cloud de Tuya (onglet Scènes) : tinytuya.json posé à côté, importé avec le devices.json
    from fake_cloud import FakeCloud, tinytuya_json
    gw.cloud = FakeCloud()
    os.environ["EURYCLEE_CLOUD"] = gw.cloud.base
    with open(os.path.join(src, "tinytuya.json"), "w", encoding="utf-8") as fh:
        json.dump(tinytuya_json(), fh)
    if os.environ.get("EURYCLEE_DEMO_EN"):
        gw.cloud.scenes = [{"scene_id": "s1", "name": "Movie night", "enabled": True},
                           {"scene_id": "s2", "name": "Good night", "enabled": True},
                           {"scene_id": "s3", "name": "Coming home", "enabled": True}]
        gw.cloud.automations = [{"automation_id": "a1", "name": "Front door opened → hall light", "enabled": True},
                                {"automation_id": "a2", "name": "Sunset → TV strip", "enabled": False},
                                {"automation_id": "a3", "name": "Smoke → siren", "enabled": True}]
    from euryclee.backend import store
    store.import_devices(path)
    # les capteurs endormis : dernier état connu, comme après une première journée
    from euryclee.backend.store import StateCache
    cache = StateCache()
    import time
    for i, (_, _, _, _, cid, vals) in enumerate(sample.CHILDREN):
        if cid in sample.ASLEEP:
            cache.update(sample.dev_id_of(cid), vals, time.time() - 600 * (i + 1))
    cache.save(force=True)
    return tmp, gw
