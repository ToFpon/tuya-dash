"""Carte de démonstration d'un faux appartement (captures, tests) : même format que celle du X20+ (fichier chiffré,
image du moment vide, carte enregistrée dans « rism », réglages par pièce « cleanset »)."""

from __future__ import annotations

import base64
import hashlib
import json
import struct
import zlib

from cryptography.hazmat.primitives import padding
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

ROOMS = [  # (id, nom, x0, y0, x1, y1) en cases, y vers le HAUT (comme le fichier)
    (1, "Séjour", 4, 30, 62, 78),
    (2, "Cuisine", 62, 52, 96, 78),
    (3, "Chambre", 62, 4, 96, 50),
    (4, "Salle de bain", 36, 4, 60, 28),
    (5, "Entrée", 4, 4, 34, 28),
]
NAMES_EN = {"Séjour": "Living room", "Cuisine": "Kitchen", "Chambre": "Bedroom", "Salle de bain": "Bathroom",
            "Entrée": "Hall"}


def saved_raw(english: bool = False) -> bytes:
    w, h = 100, 82
    cells = bytearray(w * h)
    for rid, _name, x0, y0, x1, y1 in ROOMS:
        for y in range(y0, y1):
            for x in range(x0, x1):
                edge = x in (x0, x1 - 1) or y in (y0, y1 - 1)
                cells[y * w + x] = (0x80 | rid) if edge else rid
    for x, y in ((34, 14), (35, 14), (60, 16), (61, 16), (40, 29), (41, 29), (62, 40), (62, 41)):   # portes
        cells[y * w + x] = 5
    info = {"seg_inf": {str(rid): {"name": base64.b64encode((NAMES_EN[n] if english else n).encode()).decode(),
                                   "type": 0} for rid, n, *_ in ROOMS}}
    head = struct.pack("<hhb", 3, 0, 73) + struct.pack("<11h", 0, 0, 0, 3600, 1900, 0, 50, w, h, -1000, -1000)
    return head + bytes(cells) + json.dumps(info).encode()


def live_trace() -> tuple[str, tuple]:
    """Nettoyage en cours dans le séjour : allers-retours (aspiration + lavage), puis un passage d'aspiration
    seule ; (texte « tr », position du robot)."""
    x, y = -600, 700
    parts = [f"W{x},{y}"]
    for i in range(7):
        dx = 2500 if i % 2 == 0 else -2500
        parts.append(f"L{dx},0")
        x += dx
        parts.append("L0,250")
        y += 250
    parts.append(f"S{x},{y}")
    parts.append("L1200,0")
    x += 1200
    return "".join(parts), (x, y, 0)


def map_text(key: str = "demo", english: bool = False, iv: str = "OFULk9To37qRdXY3", live: bool = False) -> str:
    rism = base64.b64encode(zlib.compress(saved_raw(english))).decode().replace("/", "_").replace("+", "-")
    cleanset = {str(rid): [2 if rid != 3 else 1, 4, 1 if rid != 2 else 2, i + 1, 2, 0]
                for i, (rid, *_r) in enumerate(ROOMS)}
    info = {"rism": rism, "cleanset": json.dumps(cleanset)}
    robot = (1200, 2400, 0)
    if live:
        info["tr"], robot = live_trace()
    head = struct.pack("<hhb", 1, 2, 73) + struct.pack("<11h", *robot, 3600, 1900, 0, 50, 2, 2, -1000, -1000)
    raw = zlib.compress(head + bytes(4) + json.dumps(info).encode())
    k = hashlib.sha256(key.encode()).hexdigest()[:32].encode()
    padder = padding.PKCS7(128).padder()
    data = padder.update(raw) + padder.finalize()
    enc = Cipher(algorithms.AES(k), modes.CBC(iv.encode())).encryptor()
    return base64.b64encode(enc.update(data) + enc.finalize()).decode().replace("/", "_").replace("+", "-")
