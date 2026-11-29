"""Faux appareils Tuya pour les tests : une passerelle Zigbee (protocole 3.5, comme celle de Tof) avec ses
enfants, ou un appareil Wi-Fi (3.3). Le vrai tinytuya d'Euryclée s'y connecte en TCP local.

Côté appareil : négociation de la clé de session (3.5), DP_QUERY / DP_QUERY_NEW (avec cid pour un enfant),
CONTROL / CONTROL_NEW (valeurs changées puis annoncées en STATUS, comme une vraie passerelle), battement,
`subdev_online_stat_query`. Un enfant « endormi » (capteur sur pile) ne répond pas aux questions.
`push(dev_id, dps)` imite un événement venu de l'appareil (porte ouverte, bouton)."""

from __future__ import annotations

import hmac
import json
import os
import socket
import struct
import sys
import threading
import time
from hashlib import sha256

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from euryclee.vendor.tinytuya.core import command_types as CT  # noqa: E402
from euryclee.vendor.tinytuya.core import header as H  # noqa: E402
from euryclee.vendor.tinytuya.core.crypto_helper import AESCipher  # noqa: E402
from euryclee.vendor.tinytuya.core.message_helper import (TuyaMessage, pack_message, parse_header,  # noqa: E402
                                                          unpack_message)
from euryclee.vendor.tinytuya.core.udp_helper import udpkey  # noqa: E402


class FakeTuya:
    def __init__(self, dev_id: str, key: str, version: float = 3.5, children: dict | None = None,
                 dps: dict | None = None, asleep=(), offline=(), host: str = "127.0.0.1", port: int = 0):
        """children : {cid: {dp: valeur}} ; dps : valeurs de l'appareil lui-même (Wi-Fi)."""
        self.id = dev_id
        self.key = key.encode()
        self.version = version
        self.children = {cid: dict(v) for cid, v in (children or {}).items()}
        self.dps = dict(dps or {})
        self.asleep = set(asleep)
        self.offline = set(offline)
        self.received: list = []            # (cid, dps) des commandes reçues
        self.lock = threading.Lock()
        self.srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.srv.bind((host, port))
        self.srv.listen(4)
        self.port = self.srv.getsockname()[1]
        self.clients: list = []
        self._halt = threading.Event()
        self.connections = 0
        threading.Thread(target=self._accept, daemon=True).start()

    # ------------------------------------------------ pilotage par le test
    def push(self, cid_or_none, dps: dict):
        with self.lock:
            (self.children[cid_or_none] if cid_or_none else self.dps).update(dps)
            clients = list(self.clients)
        for c in clients:
            c.status(cid_or_none, dps)

    def drop_clients(self):
        with self.lock:
            clients, self.clients = list(self.clients), []
        for c in clients:
            c.close()

    def close(self):
        self._halt.set()
        self.drop_clients()
        self.srv.close()

    def _accept(self):
        while not self._halt.is_set():
            try:
                conn, _ = self.srv.accept()
            except OSError:
                return
            c = _Client(self, conn)
            with self.lock:
                self.clients.append(c)
                self.connections += 1
            threading.Thread(target=c.run, daemon=True).start()


class _Client:
    def __init__(self, dev: FakeTuya, conn: socket.socket):
        self.dev = dev
        self.conn = conn
        self.key = dev.key                   # clé de session après négociation (3.5)
        self.seq = 100
        self.send_lock = threading.Lock()
        self.nonce = b""
        self.pending = b""

    def close(self):
        try:
            self.conn.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        self.conn.close()

    # ------------------------------------------------ trames
    def _recv(self) -> bytes:
        """Une trame ; ce qui suit dans le même paquet TCP est gardé pour la suivante."""
        buf = self.pending
        while len(buf) < 20:
            chunk = self.conn.recv(4096)
            if not chunk:
                raise ConnectionError
            buf += chunk
        header = parse_header(buf)
        while len(buf) < header.total_length:
            chunk = self.conn.recv(4096)
            if not chunk:
                raise ConnectionError
            buf += chunk
        self.pending = buf[header.total_length:]
        return buf[:header.total_length]

    def _send(self, cmd: int, payload: bytes, key=None):
        key = key or self.key
        with self.send_lock:
            self.seq += 1
            if self.dev.version >= 3.5:
                msg = TuyaMessage(self.seq, cmd, 0, payload, 0, True, H.PREFIX_6699_VALUE, True)
                data = pack_message(msg, hmac_key=key)
            else:
                body = payload
                if payload:
                    enc = AESCipher(self.dev.key).encrypt(payload, False)
                    body = (H.PROTOCOL_33_HEADER + enc) if cmd == CT.STATUS else enc
                msg = TuyaMessage(self.seq, cmd, 0, struct.pack(">I", 0) + body, 0, True, H.PREFIX_55AA_VALUE, None)
                data = pack_message(msg)
            try:
                self.conn.sendall(data)
            except OSError:
                pass

    def _json(self, cmd: int, obj: dict):
        raw = json.dumps(obj, separators=(",", ":")).encode()
        if self.dev.version >= 3.5 and cmd == CT.STATUS:
            raw = H.PROTOCOL_35_HEADER + raw
        self._send(cmd, raw)

    def status(self, cid, dps: dict):
        if self.dev.version >= 3.5:
            data = {"dps": dps}
            if cid:
                data["cid"] = cid
            self._json(CT.STATUS, {"protocol": 4, "t": int(time.time()), "data": data})
        else:
            obj = {"devId": self.dev.id, "dps": dps, "t": int(time.time())}
            if cid:
                obj["cid"] = cid
            self._json(CT.STATUS, obj)

    # ------------------------------------------------ dialogue
    def run(self):
        try:
            while True:
                self._handle(self._recv())
        except (ConnectionError, OSError, ValueError):
            pass
        finally:
            with self.dev.lock:
                if self in self.dev.clients:
                    self.dev.clients.remove(self)
            self.conn.close()

    def _decode(self, data: bytes):
        if self.dev.version >= 3.5:
            header = parse_header(data)
            key = self.dev.key if header.cmd in (CT.SESS_KEY_NEG_START, CT.SESS_KEY_NEG_FINISH) else self.key
            msg = unpack_message(data, hmac_key=key, header=header, no_retcode=True)
            payload = msg.payload
            if payload.startswith(H.PROTOCOL_VERSION_BYTES_35):
                payload = payload[len(H.PROTOCOL_35_HEADER):]
            return msg.cmd, payload
        msg = unpack_message(data, no_retcode=True)
        payload = msg.payload
        if payload.startswith(H.PROTOCOL_VERSION_BYTES_33):
            payload = payload[len(H.PROTOCOL_33_HEADER):]
        if payload:
            payload = AESCipher(self.dev.key).decrypt(payload, False, decode_text=False)
        return msg.cmd, payload

    def _handle(self, data: bytes):
        cmd, payload = self._decode(data)
        dev = self.dev
        if cmd == CT.SESS_KEY_NEG_START:
            self.nonce = payload
            self.remote = os.urandom(16)
            answer = self.remote + hmac.new(dev.key, self.nonce, sha256).digest()
            self._send(CT.SESS_KEY_NEG_RESP, answer, key=dev.key)
            return
        if cmd == CT.SESS_KEY_NEG_FINISH:
            x = bytes(a ^ b for a, b in zip(self.nonce, self.remote))
            self.key = AESCipher(dev.key).encrypt(x, use_base64=False, pad=False, iv=self.nonce[:12])[12:28]
            return
        if cmd == CT.HEART_BEAT:
            self._send(CT.HEART_BEAT, b"")
            return
        try:
            req = json.loads(payload.decode()) if payload else {}
        except ValueError:
            req = {}
        data = req.get("data") if isinstance(req.get("data"), dict) else {}
        cid = req.get("cid") or data.get("cid")
        if cmd == CT.LAN_EXT_STREAM and req.get("reqType") == "subdev_online_stat_query":
            online = [c for c in dev.children if c not in dev.offline]
            self._json(CT.LAN_EXT_STREAM, {"reqType": "subdev_online_stat_report",
                                           "data": {"online": online, "offline": sorted(dev.offline)}})
            return
        if cmd in (CT.DP_QUERY, CT.DP_QUERY_NEW):
            if cid in dev.asleep or cid in dev.offline:
                return                                   # endormi : pas de réponse
            with dev.lock:
                dps = dict(dev.children.get(cid, {})) if cid else dict(dev.dps)
            obj = {"dps": dps, "t": int(time.time())}
            if cid:
                obj["cid"] = cid
            else:
                obj["devId"] = dev.id
            self._json(cmd, obj)
            return
        if cmd in (CT.CONTROL, CT.CONTROL_NEW):
            dps = data.get("dps") if "dps" in data else req.get("dps", {})
            dps = {str(k): v for k, v in (dps or {}).items()}
            with dev.lock:
                dev.received.append((cid, dps))
                (dev.children.setdefault(cid, {}) if cid else dev.dps).update(dps)
            self._send(cmd, b"")                         # accusé de réception vide
            time.sleep(0.05)
            for c in list(dev.clients):
                c.status(cid, dps)


def announce(dev_id: str, ip: str, version: str, port: int):
    """Annonce UDP d'un appareil Wi-Fi (3.3 : chiffrée avec la clé UDP commune, comme les vrais)."""
    payload = json.dumps({"ip": ip, "gwId": dev_id, "active": 2, "ability": 0, "mode": 0, "encrypt": True,
                          "productKey": "x", "version": version}).encode()
    enc = AESCipher(udpkey).encrypt(payload, False)
    msg = TuyaMessage(0, 0x13, 0, struct.pack(">I", 0) + enc, 0, True, H.PREFIX_55AA_VALUE, None)
    data = pack_message(msg)
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.sendto(data, ("127.0.0.1", port))
    s.close()
