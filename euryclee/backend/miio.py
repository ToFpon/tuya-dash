"""Protocole local miIO de Xiaomi (UDP 54321), sans le cloud : les appareils Xiaomi Wi-Fi récents (l'aspirateur
X20+ de Tof, `xiaomi.vacuum.c102gl`) répondent aux commandes MIoT `get_properties` / `set_properties` / `action`
(services et propriétés numérotés, miot-spec.org).

Trame : en-tête de 32 octets (0x2131, longueur, 0, identifiant de l'appareil, horodatage, somme MD5) puis le
JSON chiffré en AES-128-CBC — clé = MD5(token), vecteur = MD5(clé + token), bourrage PKCS#7 ; somme = MD5(16
premiers octets de l'en-tête + token + données chiffrées). Une trame « hello » (0x2131 suivi de 0xFF) donne
l'identifiant et l'horodatage de l'appareil.

Le token (32 caractères hexadécimaux) se récupère une fois avec le compte Xiaomi (« Xiaomi Cloud Tokens
Extractor ») : c'est un SECRET, comme les clés Tuya — jamais dans le dépôt ni dans un test.
"""

from __future__ import annotations

import hashlib
import json
import socket
import struct
import threading
import time
from typing import Any, Optional

from cryptography.hazmat.primitives import padding
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

PORT = 54321
HELLO = bytes.fromhex("21310020") + b"\xff" * 28
TIMEOUT = 4.0


class MiioError(Exception):
    """`code` : « timeout » (pas de réponse), « token » (réponse illisible : mauvais token), « device » (l'appareil
    répond par une erreur), « bad » (trame abîmée)."""

    def __init__(self, code: str, msg: str = ""):
        super().__init__(f"{code}: {msg}" if msg else code)
        self.code = code
        self.msg = msg


def parse_token(text: str) -> bytes:
    text = (text or "").strip().lower()
    if len(text) != 32:
        raise ValueError("token")
    return bytes.fromhex(text)


class Codec:
    """Chiffrement et sommes d'un appareil (une instance par token)."""

    def __init__(self, token: bytes):
        self.token = token
        self.key = hashlib.md5(token).digest()
        self.iv = hashlib.md5(self.key + token).digest()

    def encrypt(self, plain: bytes) -> bytes:
        padder = padding.PKCS7(128).padder()
        data = padder.update(plain) + padder.finalize()
        enc = Cipher(algorithms.AES(self.key), modes.CBC(self.iv)).encryptor()
        return enc.update(data) + enc.finalize()

    def decrypt(self, data: bytes) -> bytes:
        dec = Cipher(algorithms.AES(self.key), modes.CBC(self.iv)).decryptor()
        plain = dec.update(data) + dec.finalize()
        unpadder = padding.PKCS7(128).unpadder()
        return unpadder.update(plain) + unpadder.finalize()

    def pack(self, device_id: int, stamp: int, payload: bytes) -> bytes:
        data = self.encrypt(payload)
        head = struct.pack(">HHIII", 0x2131, 32 + len(data), 0, device_id, stamp)
        checksum = hashlib.md5(head + self.token + data).digest()
        return head + checksum + data

    def unpack(self, packet: bytes) -> tuple[int, int, bytes]:
        """(identifiant, horodatage, JSON en clair) ; MiioError("token") si la somme ne colle pas."""
        if len(packet) < 32:
            raise MiioError("bad", "short packet")
        magic, length, _unknown, device_id, stamp = struct.unpack(">HHIII", packet[:16])
        if magic != 0x2131 or length != len(packet):
            raise MiioError("bad", "header")
        data = packet[32:]
        if not data:
            return device_id, stamp, b""
        if hashlib.md5(packet[:16] + self.token + data).digest() != packet[16:32]:
            raise MiioError("token", "checksum")
        try:
            plain = self.decrypt(data)
        except ValueError:
            raise MiioError("token", "decrypt") from None
        return device_id, stamp, plain.rstrip(b"\x00")


class Device:
    """Un appareil miIO. Une demande à la fois (verrou) ; « hello » refait à chaque demande espacée de plus d'une
    minute ou après une erreur (l'horodatage de l'appareil sert d'anti-rejeu)."""

    def __init__(self, ip: str, token: str, port: int = PORT, timeout: float = TIMEOUT):
        self.ip, self.port, self.timeout = ip, port, timeout
        self.codec = Codec(parse_token(token))
        self.device_id: Optional[int] = None
        self._stamp = 0
        self._stamp_at = 0.0
        self._next_id = int(time.time()) % 10000 + 1
        self._lock = threading.Lock()

    def _exchange(self, sock: socket.socket, packet: bytes) -> bytes:
        sock.sendto(packet, (self.ip, self.port))
        try:
            data, _addr = sock.recvfrom(65535)
        except socket.timeout:
            raise MiioError("timeout") from None
        return data

    def _hello(self, sock: socket.socket):
        data = self._exchange(sock, HELLO)
        if len(data) < 32:
            raise MiioError("bad", "hello")
        _magic, _len, _unk, device_id, stamp = struct.unpack(">HHIII", data[:16])
        self.device_id, self._stamp, self._stamp_at = device_id, stamp, time.monotonic()

    def send(self, method: str, params: Any = None) -> Any:
        """Envoie une commande ; renvoie « result » (MiioError sinon). Deux essais."""
        with self._lock:
            last: Optional[MiioError] = None
            for attempt in range(2):
                sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
                sock.settimeout(self.timeout)
                try:
                    if self.device_id is None or attempt or time.monotonic() - self._stamp_at > 60:
                        self._hello(sock)
                    self._next_id = self._next_id % 9999 + 1
                    msg = {"id": self._next_id, "method": method, "params": params if params is not None else []}
                    stamp = self._stamp + int(time.monotonic() - self._stamp_at) + 1
                    reply = self._exchange(sock, self.codec.pack(self.device_id, stamp,
                                                                 json.dumps(msg, separators=(",", ":")).encode()))
                    _dev, _stamp, plain = self.codec.unpack(reply)
                    try:
                        answer = json.loads(plain.decode("utf-8", "replace"))
                    except ValueError:
                        raise MiioError("bad", "json") from None
                    if not isinstance(answer, dict):
                        raise MiioError("bad", "json")
                    if "error" in answer:
                        err = answer["error"]
                        raise MiioError("device", str(err.get("message") if isinstance(err, dict) else err))
                    return answer.get("result")
                except MiioError as e:
                    last = e
                    if e.code in ("token", "device"):
                        raise
                except OSError as e:
                    last = MiioError("timeout", str(e))
                finally:
                    sock.close()
            raise last or MiioError("timeout")

    # ------------------------------------------------ MIoT
    def get_properties(self, props: list[tuple[int, int]]) -> dict:
        """{(siid, piid): valeur} pour celles que l'appareil a données (code 0)."""
        params = [{"did": f"{s}-{p}", "siid": s, "piid": p} for s, p in props]
        out = {}
        for i in range(0, len(params), 15):               # l'appareil refuse les trop longues listes
            result = self.send("get_properties", params[i:i + 15])
            for r in result if isinstance(result, list) else []:
                if isinstance(r, dict) and r.get("code") == 0 and "value" in r:
                    out[(r.get("siid"), r.get("piid"))] = r["value"]
        return out

    def set_property(self, siid: int, piid: int, value) -> bool:
        result = self.send("set_properties", [{"did": f"{siid}-{piid}", "siid": siid, "piid": piid, "value": value}])
        return isinstance(result, list) and bool(result) and isinstance(result[0], dict) and result[0].get("code") == 0

    def action(self, siid: int, aiid: int, params: Optional[list] = None) -> bool:
        result = self.send("action", {"did": f"call-{siid}-{aiid}", "siid": siid, "aiid": aiid, "in": params or []})
        return isinstance(result, dict) and result.get("code", 0) == 0
