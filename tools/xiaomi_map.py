"""Essai de la carte de l'aspirateur Xiaomi par le compte Xiaomi, en ligne de commande, avant de l'intégrer à
Euryclée. Lit l'aspirateur déclaré dans Euryclée (~/.config/euryclee/xiaomi.json), se connecte au compte Xiaomi
(mot de passe demandé, jamais gardé ; code de vérification si Xiaomi le demande), télécharge la carte, la SAUVEGARDE
dans ~/.local/share/euryclee/maps, la décode, écrit une image PNG à côté et liste les pièces.

    python3 tools/xiaomi_map.py [--pays=de] [--deconnecter]

N'affiche ni le token, ni le mot de passe, ni la clé de session.
"""

from __future__ import annotations

import getpass
import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from euryclee.backend import dreame_map, miio, vacuum  # noqa: E402
from euryclee.backend import xiaomi_cloud as xc  # noqa: E402

TYPES = {0: "Pièce", 1: "Salon", 2: "Chambre principale", 3: "Bureau", 4: "Cuisine", 5: "Salle à manger",
         6: "Salle de bain", 7: "Balcon", 8: "Couloir", 9: "Buanderie", 10: "Dressing", 11: "Salle de réunion",
         12: "Bureau", 13: "Salle de sport", 14: "Salle de jeux", 15: "Chambre"}


def maps_dir() -> str:
    base = os.environ.get("XDG_DATA_HOME") or os.path.expanduser("~/.local/share")
    return os.path.join(base, "euryclee", "maps")


def connect(country: str) -> xc.XiaomiCloud:
    cloud = xc.XiaomiCloud.from_saved()
    if cloud is not None:
        try:
            cloud.devices()
            print("Session Xiaomi gardée : toujours valable.")
            return cloud
        except xc.CloudError as e:
            print(f"Session Xiaomi gardée refusée ({e.code}) : nouvelle connexion.")
    cloud = xc.XiaomiCloud(country)
    user = input("Compte Xiaomi (courriel, téléphone ou identifiant) : ").strip()
    password = getpass.getpass("Mot de passe (pas affiché, jamais gardé) : ")
    state = cloud.login(user, password)
    while state == "captcha":
        path = os.path.join(maps_dir(), "captcha.png")
        os.makedirs(maps_dir(), exist_ok=True)
        with open(path, "wb") as fh:
            fh.write(cloud.captcha_png or b"")
        code = input(f"Xiaomi demande un captcha : ouvrez {path} et tapez les caractères : ").strip()
        state = cloud.answer_captcha(user, password, code)
    if state == "2fa":
        dest = cloud.send_code()
        code = input(f"Xiaomi a envoyé un code de vérification à {dest} : ").strip()
        cloud.verify_code(code)
    cloud.save_session()
    print("Connecté ; session gardée (fichier privé), pas le mot de passe.")
    return cloud


def main() -> int:
    args = dict(a[2:].split("=", 1) if "=" in a else (a[2:], "1") for a in sys.argv[1:] if a.startswith("--"))
    if "deconnecter" in args:
        xc.XiaomiCloud.forget()
        print("Session Xiaomi oubliée.")
        return 0
    configs = vacuum.load_configs()
    if not configs:
        print("Aucun aspirateur dans Euryclée (Préférences → Appareils → Aspirateurs Xiaomi).")
        return 1
    c = configs[0]
    try:
        cloud = connect(args.get("pays", "de"))
        dev = cloud.find_device(c.ip, c.model)
        if dev is None:
            print("Aspirateur introuvable dans le compte (autre pays ? essayez --pays=cn, us, ru, sg…).")
            return 1
        did, uid = str(dev.get("did")), str(dev.get("uid") or cloud.user_id)
        print(f"Aspirateur trouvé dans le compte : « {dev.get('name')} » ({dev.get('model')}).")
        # demande la carte à l'aspirateur (en local) : il la dépose sur le cloud
        try:
            miio.Device(c.ip, c.token, timeout=6).send("action", {
                "did": "call-6-1", "siid": 6, "aiid": 1,
                "in": [{"piid": 2, "value": json.dumps({"req_type": 1, "frame_type": "I", "force_type": 1},
                                                       separators=(",", ":"))}]})
            print("Carte demandée à l'aspirateur ; attente de son envoi…")
            time.sleep(4)
        except miio.MiioError as e:
            print(f"Aspirateur pas joignable en local ({e.code}) : on prend la dernière carte du cloud.")
        result = cloud.device_property(uid, did, "6.3")
        object_name = ""
        if isinstance(result, list) and result and isinstance(result[0], dict):
            try:
                object_name = json.loads(result[0].get("value") or "[]")[0]
            except (ValueError, IndexError, TypeError):
                object_name = ""
        if not object_name:
            object_name = f"{uid}/{did}/0"
            print("Pas de nom de fichier annoncé : essai du nom par défaut.")
        name, key = dreame_map.split_key(object_name)
        url = cloud.interim_file_url(name)
        if not url:
            print("Le cloud ne donne pas d'adresse pour la carte.")
            return 1
        text = cloud.download(url).decode("utf-8", "replace")
    except xc.CloudError as e:
        print(f"Erreur du cloud Xiaomi : {e}")
        return 1
    os.makedirs(maps_dir(), mode=0o700, exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    backup = os.path.join(maps_dir(), f"carte-{stamp}.json")
    with open(backup, "w", encoding="utf-8") as fh:
        json.dump({"model": c.model, "object": name, "key": key, "data": text, "saved": stamp}, fh)
    os.chmod(backup, 0o600)
    print(f"Carte sauvegardée : {backup} ({len(text)} caractères)")
    try:
        m = dreame_map.decode(text, key, c.model)
    except dreame_map.MapError as e:
        print(f"Décodage impossible : {e} (début du fichier : {text[:40]!r})")
        return 1
    image = backup[:-5] + ".png"
    with open(image, "wb") as fh:
        fh.write(dreame_map.png(m.width, m.height, dreame_map.rgba(m)))
    print(f"Image : {image} ({m.width} × {m.height} cases de {m.grid} mm, version {m.version})")
    print(f"{len(m.rooms)} pièces :")
    for rid, r in sorted(m.rooms.items()):
        label = r.name or TYPES.get(r.type, f"type {r.type}")
        print(f"  n° {rid} : {label} ({r.cells * m.grid * m.grid / 1e6:.1f} m²)")
    print("Clés du JSON de la carte :", ", ".join(sorted(m.info)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
