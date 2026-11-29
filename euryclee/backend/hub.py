"""Connexions LOCALES aux appareils (rien ne passe par le cloud de Tuya), sans GTK.

Une `Link` par « racine » : une passerelle Zigbee et tous ses enfants (une seule connexion TCP, comme l'appli
Tuya), ou un appareil Wi-Fi seul. Chaque Link est un fil qui garde sa connexion ouverte (persist) :
  - au départ : appareils en ligne (`subdev_query`), puis l'état de chacun ;
  - ensuite : il ÉCOUTE (la passerelle annonce d'elle-même tout changement : lampe allumée à l'interrupteur,
    porte ouverte, bouton pressé), envoie les commandes de la file, un battement toutes les 10 s, et relit les
    prises à mesure de puissance toutes les minutes ;
  - connexion perdue : reprise après 3, 6, 12… s (60 s au plus).
tinytuya n'est pas fait pour plusieurs fils : un objet tinytuya n'est touché QUE par le fil de sa Link.

Les appareils Wi-Fi sans adresse connue sont trouvés par `Discovery` : les appareils Tuya annoncent leur
adresse en UDP (ports 6666, 6667, 7000) toutes les quelques secondes.

`emit(événement, *args)` est appelé depuis les fils ; l'interface le repasse dans la boucle GLib :
  ("state", dev_id, {dp: valeur}, poussé)  nouvelles valeurs (partielles) ; poussé = annoncé par l'appareil
                                        (STATUS : événement, bouton pressé), sinon réponse à une question
  ("online", dev_id, bool)              appareil joignable ou non
  ("link", root_id, statut, détail)     statut = connecting, online, offline, noaddress, badkey
  ("address", dev_id, ip, version)      adresse trouvée sur le réseau
"""

from __future__ import annotations

import json
import logging
import queue
import socket
import threading
import time
from typing import Callable, Optional

from . import catalog
from ..vendor import tinytuya
from ..vendor.tinytuya.core import udp_helper

log = logging.getLogger("euryclee.hub")

HEARTBEAT_S = 10
METER_S = 60
RECEIVE_TIMEOUT = 1.0
CONNECT_TIMEOUT = 4.0
BACKOFF_MAX = 60
COMMAND_GAP = 0.08
CONNECTION_ERRORS = (tinytuya.ERR_CONNECT, tinytuya.ERR_OFFLINE, tinytuya.ERR_KEY_OR_VER, tinytuya.ERR_PAYLOAD)


class LinkLost(Exception):
    pass


def _err(result) -> Optional[int]:
    if isinstance(result, dict) and "Err" in result:
        try:
            return int(result["Err"])
        except (TypeError, ValueError):
            return -1
    return None


class Link(threading.Thread):
    def __init__(self, root: catalog.Device, children: list[catalog.Device], emit: Callable, port: int = 6668):
        super().__init__(daemon=True, name=f"euryclee-link-{root.id[-6:]}")
        self.root = root
        self.children = {c.id: c for c in children}
        self.emit = emit
        self.port = port
        self.commands: queue.Queue = queue.Queue()
        self.wake = threading.Event()
        self._halt = threading.Event()
        self.status = "connecting"
        self.dev = None
        self.kids: dict = {}                   # id → objet tinytuya enfant
        self.by_cid: dict = {}                 # cid → id
        self.online: dict = {}                 # id → bool
        self._last_beat = 0.0
        self._last_meter = 0.0
        self.backoff = 3.0

    # ---------------------------------------------- depuis le fil principal
    def send(self, dev_id: str, dps: dict):
        self.commands.put(("set", dev_id, dict(dps)))
        self.wake.set()

    def refresh(self, dev_id: Optional[str] = None):
        self.commands.put(("refresh", dev_id, None))
        self.wake.set()

    def set_address(self, ip: str, version: str):
        if ip and (ip != self.root.ip or (version and version != self.root.version)):
            self.root.ip = ip
            if version:
                self.root.version = version
            self.commands.put(("reconnect", None, None))
            self.wake.set()

    def stop(self):
        self._halt.set()
        self.wake.set()

    # ---------------------------------------------- fil
    def _set_status(self, status: str, detail: str = ""):
        if status != self.status or detail:
            self.status = status
            self.emit("link", self.root.id, status, detail)

    def run(self):
        while not self._halt.is_set():
            if not self.root.ip:
                self._set_status("noaddress")
                self.wake.wait(5)
                self.wake.clear()
                self._drain(keep=True)
                continue
            self._set_status("connecting")
            try:
                self._connect()
                self.backoff = 3.0
                self._loop()
            except LinkLost as e:
                status = "badkey" if str(e) == str(tinytuya.ERR_KEY_OR_VER) else "offline"
                self._set_status(status, str(e))
            except Exception as e:             # noqa: BLE001 — jamais un fil mort en silence
                log.debug("link %s", self.root.id, exc_info=True)
                self._set_status("offline", str(e))
            self._close()
            if self._halt.is_set():
                break
            for dev_id in [self.root.id, *self.children]:
                if self.online.get(dev_id) is not False:
                    self.online[dev_id] = False
                    self.emit("online", dev_id, False)
            if self._halt.is_set():
                break
            self.wake.wait(self.backoff)
            self.wake.clear()
            self._drain(keep=True)
            self.backoff = min(BACKOFF_MAX, self.backoff * 2)

    def _drain(self, keep: bool):
        """Commandes en attente pendant une coupure : les ordres sont oubliés (une lampe allumée une minute
        plus tard surprendrait), les relectures gardées."""
        kept = []
        while True:
            try:
                item = self.commands.get_nowait()
            except queue.Empty:
                break
            if keep and item[0] == "refresh":
                kept.append(item)
        for item in kept:
            self.commands.put(item)

    def _close(self):
        try:
            if self.dev is not None:
                self.dev.close()
        except Exception:              # noqa: BLE001
            pass
        self.dev = None
        self.kids = {}

    def _connect(self):
        version = catalog.version_number(self.root.version)
        dev = tinytuya.Device(self.root.id, self.root.ip, self.root.key, version=version, persist=True,
                              connection_timeout=CONNECT_TIMEOUT, connection_retry_limit=1,
                              connection_retry_delay=1, port=self.port, send_retry_limit=1)
        dev.set_socketRetryLimit(1)
        self.dev = dev
        self.kids = {}
        self.by_cid = {}
        for c in self.children.values():
            self.kids[c.id] = tinytuya.Device(c.id, cid=c.cid, parent=dev, version=version)
            self.by_cid[c.cid] = c.id
        if self.children:
            result = dev.subdev_query()          # ouvre la connexion (et la session 3.4 / 3.5)
            code = _err(result)
            if code in CONNECTION_ERRORS:
                raise LinkLost(str(code))
            if code is None:
                self._online_report(result)
            self._set_status("online")
            self.online[self.root.id] = True
            self.emit("online", self.root.id, True)
            # questions envoyées sans attendre : un capteur sur pile endormi ne répond pas, et chaque attente
            # bloquait tout le reste (20 capteurs = plus d'une minute sans pouvoir allumer une lampe) ; les
            # réponses arrivent par la boucle d'écoute
            for c in self.children.values():
                if self.online.get(c.id) is False or self._halt.is_set():
                    continue
                self.kids[c.id].status(nowait=True)
                time.sleep(0.03)
        else:
            result = dev.status()
            code = _err(result)
            if code is not None:
                raise LinkLost(str(code))
            self._set_status("online")
            self.online[self.root.id] = True
            self.emit("online", self.root.id, True)
            self._handle(result, pushed=False)
        dev.set_socketTimeout(RECEIVE_TIMEOUT)
        self._last_beat = self._last_meter = time.monotonic()

    def _loop(self):
        while not self._halt.is_set():
            self._run_commands()
            now = time.monotonic()
            if now - self._last_beat >= HEARTBEAT_S:
                self._last_beat = now
                self.dev.heartbeat(nowait=True)
            if now - self._last_meter >= METER_S:
                self._last_meter = now
                for c in self.children.values() or [self.root]:
                    if c.dp_of("cur_power") and self.online.get(c.id, True):
                        (self.kids.get(c.id) or self.dev).status(nowait=True)
                if self.children:
                    self.dev.subdev_query(nowait=True)
            result = self.dev.receive()
            if result is None:
                if self.dev.socket is None and self.status == "online":
                    raise LinkLost("closed")
                continue
            code = _err(result)
            if code is not None:
                if code in CONNECTION_ERRORS:
                    raise LinkLost(str(code))
                continue
            raw = self.dev.raw_recv[-1] if getattr(self.dev, "raw_recv", None) else None
            self._handle(result, pushed=getattr(raw, "cmd", None) == tinytuya.STATUS)

    def _run_commands(self):
        while True:
            try:
                kind, dev_id, dps = self.commands.get_nowait()
            except queue.Empty:
                return
            if kind == "reconnect":
                raise LinkLost("address changed")
            target = self.kids.get(dev_id) if dev_id in self.children else self.dev
            if kind == "set" and target is not None:
                target.set_multiple_values({str(k): v for k, v in dps.items()}, nowait=True)
                time.sleep(COMMAND_GAP)        # une passerelle Zigbee digère mal une rafale (« Tout éteindre »)
            elif kind == "refresh":
                ids = [dev_id] if dev_id else list(self.children) or [self.root.id]
                for i in ids:
                    t = self.kids.get(i) or (self.dev if i == self.root.id else None)
                    if t is not None:
                        t.status(nowait=True)

    def _online_report(self, result: dict):
        data = result.get("data") if isinstance(result.get("data"), dict) else result
        for key, value in (("online", True), ("offline", False)):
            cids = data.get(key)
            if isinstance(cids, list):
                for cid in cids:
                    dev_id = self.by_cid.get(cid)
                    if dev_id and self.online.get(dev_id) is not value:
                        self.online[dev_id] = value
                        self.emit("online", dev_id, value)

    def _handle(self, result, dev_id: Optional[str] = None, pushed: bool = False):
        if not isinstance(result, dict):
            return
        if result.get("reqType") in ("subdev_online_stat_report", "subdev_online_stat_query") \
                or ("data" in result and isinstance(result["data"], dict)
                    and ("online" in result["data"] or "offline" in result["data"])):
            self._online_report(result)
            return
        dps = result.get("dps")
        if not isinstance(dps, dict):
            data = result.get("data")
            dps = data.get("dps") if isinstance(data, dict) else None
        if not isinstance(dps, dict) or not dps:
            return
        if dev_id is None:
            child = result.get("device")
            if child is not None and getattr(child, "id", None) in self.children:
                dev_id = child.id
            else:
                data = result.get("data") if isinstance(result.get("data"), dict) else {}
                cid = result.get("cid") or data.get("cid")
                dev_id = self.by_cid.get(cid) if cid else self.root.id
        if not dev_id:
            return
        if self.online.get(dev_id) is not True:
            self.online[dev_id] = True
            self.emit("online", dev_id, True)
        self.emit("state", dev_id, {str(k): v for k, v in dps.items()}, pushed)


class Discovery(threading.Thread):
    """Écoute les annonces UDP des appareils Tuya (adresse IP, version du protocole)."""

    PORTS = (6666, 6667, 7000)

    def __init__(self, wanted: set, emit: Callable, ports=PORTS):
        super().__init__(daemon=True, name="euryclee-discovery")
        self.wanted = wanted
        self.emit = emit
        self.ports = ports
        self._halt = threading.Event()
        self.socks = []
        self.found: dict = {}

    def stop(self):
        self._halt.set()

    def _open(self):
        for port in self.ports:
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEPORT, 1)
            except (AttributeError, OSError):
                pass
            try:
                s.bind(("", port))
            except OSError:
                s.close()
                continue
            s.settimeout(0.5)
            self.socks.append(s)

    def run(self):
        import selectors
        self._open()
        sel = selectors.DefaultSelector()
        for s in self.socks:
            sel.register(s, selectors.EVENT_READ)
        try:
            while not self._halt.is_set():
                for key, _ in sel.select(timeout=0.5):
                    try:
                        data, addr = key.fileobj.recvfrom(4096)
                    except OSError:
                        continue
                    self._packet(data, addr[0])
        finally:
            sel.close()
            for s in self.socks:
                s.close()

    def _packet(self, data: bytes, sender: str):
        try:
            text = udp_helper.decrypt_udp(data)
            info = json.loads(text) if isinstance(text, str) else json.loads(text.decode())
        except Exception:              # noqa: BLE001 — annonce d'un autre appareil, ou abîmée
            return
        if not isinstance(info, dict):
            return
        dev_id = info.get("gwId") or info.get("devId") or info.get("id")
        ip = info.get("ip") or sender
        version = str(info.get("version") or "")
        if not isinstance(dev_id, str) or dev_id not in self.wanted:
            return
        if self.found.get(dev_id) != (ip, version):
            self.found[dev_id] = (ip, version)
            self.emit("address", dev_id, ip, version)


class Hub:
    """Toutes les connexions d'une liste d'appareils."""

    def __init__(self, devices: list[catalog.Device], emit: Callable, port: int = 6668, discover: bool = True,
                 discovery_ports=Discovery.PORTS):
        self.devices = {d.id: d for d in devices}
        self.emit = emit
        self.links: dict[str, Link] = {}          # id de la racine → Link
        self.link_of: dict[str, Link] = {}        # id de n'importe quel appareil → sa Link
        roots = [d for d in devices if not d.is_sub]
        for root in roots:
            if not root.key:
                continue
            kids = [d for d in devices if d.is_sub and d.parent == root.id and d.key is not None]
            link = Link(root, kids, self._emit, port=port)
            self.links[root.id] = link
            self.link_of[root.id] = link
            for k in kids:
                self.link_of[k.id] = link
        self.discovery = Discovery({d.id for d in roots}, self._emit, discovery_ports) if discover else None

    def _emit(self, kind, *args):
        if kind == "address":
            dev_id, ip, version = args
            link = self.links.get(dev_id)
            if link is not None:
                link.set_address(ip, version)
        self.emit(kind, *args)

    def start(self):
        for link in self.links.values():
            link.start()
        if self.discovery is not None:
            self.discovery.start()

    def stop(self, wait: float = 2.0):
        for link in self.links.values():
            link.stop()
        if self.discovery is not None:
            self.discovery.stop()
        end = time.monotonic() + wait
        for link in self.links.values():
            link.join(max(0.0, end - time.monotonic()))

    def send(self, dev_id: str, dps: dict) -> bool:
        link = self.link_of.get(dev_id)
        if link is None:
            return False
        link.send(dev_id, dps)
        return True

    def refresh(self, dev_id: Optional[str] = None):
        if dev_id is None:
            for link in self.links.values():
                link.refresh()
        elif dev_id in self.link_of:
            self.link_of[dev_id].refresh(None if dev_id in self.links and self.links[dev_id].children else dev_id)

    def link_status(self, dev_id: str) -> str:
        link = self.link_of.get(dev_id)
        return link.status if link is not None else "nokey"
