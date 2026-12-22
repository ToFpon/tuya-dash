"""Fichiers d'Euryclée : la copie privée du devices.json (clés locales : lisible par l'utilisateur seul), les
adresses trouvées sur le réseau, et le dernier état connu de chaque appareil (un capteur sur pile ne répond
qu'à ses propres événements : sans cache, il resterait « inconnu » jusqu'au prochain).

Écriture sûre partout : nom caché dans le même dossier, fsync, `os.replace`."""

from __future__ import annotations

import json
import os
import tempfile
import time
from typing import Optional

from . import catalog


def config_dir() -> str:
    return os.path.join(os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config"), "euryclee")


def cache_dir() -> str:
    return os.path.join(os.environ.get("XDG_CACHE_HOME") or os.path.expanduser("~/.cache"), "euryclee")


def devices_path() -> str:
    return os.path.join(config_dir(), "devices.json")


def addresses_path() -> str:
    return os.path.join(config_dir(), "addresses.json")


def cloud_path() -> str:
    return os.path.join(config_dir(), "cloud.json")


def state_path() -> str:
    return os.path.join(cache_dir(), "state.json")


def write_private(path: str, data: bytes, mode: int = 0o600):
    folder = os.path.dirname(path)
    os.makedirs(folder, mode=0o700, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".euryclee-", dir=folder)
    try:
        os.fchmod(fd, mode)
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    try:
        dfd = os.open(folder, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(dfd)
        finally:
            os.close(dfd)
    except OSError:
        pass


def import_devices(src: str) -> list[catalog.Device]:
    """Vérifie le fichier choisi puis en garde une copie privée (0600). Le snapshot.json posé à côté
    (scan de tinytuya) complète les adresses des appareils Wi-Fi."""
    with open(src, "rb") as fh:
        raw = fh.read(20 * 1024 * 1024)
    try:
        data = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as e:
        raise catalog.DevicesFileError(str(e)) from e
    devices = catalog.parse_devices(data)
    write_private(devices_path(), raw)
    remember_addresses({d.id: (d.ip, d.version) for d in devices if d.ip and not d.is_sub})
    # clés de l'API cloud (scènes) : tinytuya.json écrit par le même wizard, s'il est à côté
    tt = os.path.join(os.path.dirname(os.path.abspath(src)), "tinytuya.json")
    if os.path.isfile(tt):
        try:
            import_cloud(tt)
        except (OSError, ValueError):
            pass
    snap = os.path.join(os.path.dirname(os.path.abspath(src)), "snapshot.json")
    if os.path.isfile(snap):
        try:
            with open(snap, encoding="utf-8") as fh:
                catalog.apply_snapshot(devices, json.load(fh))
            remember_addresses({d.id: (d.ip, d.version) for d in devices if d.ip and not d.is_sub})
        except (OSError, ValueError):
            pass
    return devices


def import_cloud(src: str):
    """Clés de l'API cloud de Tuya (tinytuya.json) : seules les quatre utiles sont gardées, en privé (0600)."""
    from .cloud import Credentials
    with open(src, encoding="utf-8") as fh:
        creds = Credentials.from_tinytuya(json.load(fh))
    if creds is None:
        raise ValueError("not a tinytuya.json")
    data = {"apiKey": creds.key, "apiSecret": creds.secret, "apiRegion": creds.region, "apiDeviceID": creds.device_id}
    write_private(cloud_path(), json.dumps(data, indent=1).encode())


def cloud_credentials():
    from .cloud import Credentials
    return Credentials.from_tinytuya(read_json(cloud_path()))


def load() -> Optional[list[catalog.Device]]:
    """Appareils de la copie privée, adresses connues comprises ; None sans fichier importé."""
    path = devices_path()
    if not os.path.isfile(path):
        return None
    devices = catalog.load_devices(path)
    known = read_json(addresses_path())
    if isinstance(known, dict):
        for d in devices:
            entry = known.get(d.id)
            if isinstance(entry, dict) and not d.is_sub:
                ip, ver = entry.get("ip"), entry.get("version")
                if isinstance(ip, str) and ip:         # trouvée ou tapée APRÈS l'import : plus récente que le fichier
                    d.ip = ip
                if isinstance(ver, str) and ver and not d.version:
                    d.version = ver
    return devices


def forget_devices():
    # xiaomi.json / xiaomi-cloud.json (l'aspirateur, avant Éole) : laissés, Éole les reprend à son premier lancement
    for p in (devices_path(), addresses_path(), state_path(), cloud_path()):
        try:
            os.unlink(p)
        except OSError:
            pass


def read_json(path: str):
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return None


def remember_addresses(found: dict):
    """{id: (ip, version)} ajoutés aux adresses connues."""
    data = read_json(addresses_path())
    data = data if isinstance(data, dict) else {}
    changed = False
    for dev_id, (ip, ver) in found.items():
        entry = {"ip": ip, "version": str(ver or "")}
        if data.get(dev_id) != entry:
            data[dev_id] = entry
            changed = True
    if changed:
        write_private(addresses_path(), json.dumps(data, indent=1, ensure_ascii=True).encode())


class StateCache:
    """Dernières valeurs connues : {id: {"dps": {...}, "t": horodatage, "events": {dp: [valeur, t]}}}.
    Écrite au plus toutes les 10 s, et à la fermeture."""

    def __init__(self, path: Optional[str] = None):
        self.path = path or state_path()
        data = read_json(self.path)
        self.data: dict = data if isinstance(data, dict) else {}
        for k in list(self.data):
            if not isinstance(self.data[k], dict) or not isinstance(self.data[k].get("dps"), dict):
                del self.data[k]
        self._dirty_since = 0.0

    def dps(self, dev_id: str) -> dict:
        return dict(self.data.get(dev_id, {}).get("dps", {}))

    def seen(self, dev_id: str) -> float:
        t = self.data.get(dev_id, {}).get("t", 0)
        return t if isinstance(t, (int, float)) else 0

    def update(self, dev_id: str, dps: dict, when: Optional[float] = None):
        entry = self.data.setdefault(dev_id, {"dps": {}})
        entry["dps"].update(dps)
        entry["t"] = when or time.time()
        if not self._dirty_since:
            self._dirty_since = time.time()

    def save(self, force: bool = False):
        if not self._dirty_since or (not force and time.time() - self._dirty_since < 10):
            return
        self._dirty_since = 0.0
        try:
            write_private(self.path, json.dumps(self.data, ensure_ascii=True).encode())
        except OSError:
            pass
