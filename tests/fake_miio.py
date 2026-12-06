"""Faux appareil miIO (tests) : parle le VRAI protocole (hello, AES, sommes MD5) et répond comme l'aspirateur
Xiaomi X20+ (`xiaomi.vacuum.c102gl`, spécification MIoT de miot-spec.org). Faux token."""

from __future__ import annotations

import json
import os
import socket
import struct
import sys
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from euryclee.backend.miio import Codec  # noqa: E402

TOKEN = "00112233445566778899aabbccddeeff"
DEVICE_ID = 0x1234ABCD


class FakeVacuum:
    def __init__(self, host: str = "127.0.0.1", token: str = TOKEN):
        self.codec = Codec(bytes.fromhex(token))
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.sock.bind((host, 0))
        self.host, self.port = host, self.sock.getsockname()[1]
        self.start = time.time()
        self.silent = False
        self.calls: list = []
        self.rooms = None
        self.map_updates: list = []
        self.props = {
            (2, 1): 6, (2, 2): 0, (2, 3): 1, (3, 1): 87, (3, 2): 1,
            (4, 2): 42, (4, 3): 3550, (4, 5): 2, (4, 6): 1, (4, 27): 0,
            (9, 2): 71, (10, 2): 54, (11, 1): 88, (18, 1): 12, (7, 1): 60,
            (12, 2): 6120, (12, 3): 97, (12, 4): 812000,
        }
        self._stop = False
        threading.Thread(target=self._serve, daemon=True).start()

    def close(self):
        self._stop = True
        self.sock.close()

    def stamp(self) -> int:
        return int(time.time() - self.start) + 1000

    def _serve(self):
        while not self._stop:
            try:
                data, addr = self.sock.recvfrom(65535)
            except OSError:
                return
            if self.silent:
                continue
            if data[:4] == bytes.fromhex("21310020") and data[4:] == b"\xff" * 28:
                head = struct.pack(">HHIII", 0x2131, 32, 0, DEVICE_ID, self.stamp())
                self.sock.sendto(head + b"\x00" * 16, addr)
                continue
            try:
                _dev, _stamp, plain = self.codec.unpack(data)
            except Exception:                    # mauvais token : un vrai appareil ne répond pas
                continue
            msg = json.loads(plain)
            self.calls.append((msg["method"], msg["params"]))
            reply = {"id": msg["id"], "result": self._answer(msg["method"], msg["params"])}
            self.sock.sendto(self.codec.pack(DEVICE_ID, self.stamp(), json.dumps(reply).encode()), addr)

    def _answer(self, method, params):
        if method == "get_properties":
            out = []
            for p in params:
                key = (p["siid"], p["piid"])
                if key in self.props:
                    out.append({"did": p["did"], "siid": key[0], "piid": key[1], "code": 0, "value": self.props[key]})
                else:
                    out.append({"did": p["did"], "siid": key[0], "piid": key[1], "code": -4001})
            return out
        if method == "set_properties":
            out = []
            for p in params:
                self.props[(p["siid"], p["piid"])] = p["value"]
                out.append({"did": p["did"], "siid": p["siid"], "piid": p["piid"], "code": 0})
            return out
        if method == "action":
            key = (params["siid"], params["aiid"])
            if key == (2, 1):                    # start-sweep
                self.props[(2, 1)] = 1
            elif key == (2, 2):                  # stop-sweeping : en pause (lavage de la serpillière : 21)
                self.props[(2, 1)] = 21 if self.props.get((2, 1)) in (9, 10) else 3
            elif key == (2, 4):                  # start-dust-arrest
                self.props[(2, 1)] = 22
            elif key == (2, 6):                  # start-mop-wash
                self.props[(2, 1)] = 9
            elif key == (2, 8):                  # start-dry
                self.props[(2, 1)] = 8
            elif key == (2, 9):                  # stop-dry
                self.props[(2, 1)] = 6
            elif key == (4, 1):                  # start-clean (pièces : statut 18 + JSON « selects »)
                self.rooms = params["in"]
                self.props[(2, 1)] = 1
            elif key == (6, 2):                  # update-map (réglages par pièce)
                self.map_updates.append(params["in"])
            elif key == (3, 1):                  # start-charge
                self.props[(2, 1)] = 5
            return {"did": params["did"], "siid": key[0], "aiid": key[1], "code": 0, "out": []}
        return "unknown_method"
