"""Carte des aspirateurs Dreame (dont le Xiaomi X20+ de Tof, `xiaomi.vacuum.c102gl`) : décodage, pièces, image.

Format repris du projet dreame-vacuum (Tasshack, licence MIT, crédité dans debian/copyright et le README) :
texte base64 (variante « _ » / « - »), suivi éventuellement de « ,CLÉ » ; chiffré en AES-256-CBC — clé = les 32
premiers caractères hexadécimaux du SHA-256 de CLÉ, vecteur = clé du MODÈLE (table de dreame-vacuum) ; puis zlib.
En clair : en-tête de 27 octets (petit-boutiste : carte, image, type, robot x/y/angle, base x/y/angle, taille d'une
case en mm, largeur, hauteur, gauche, haut), largeur × hauteur octets (une case chacun), puis du JSON (« seg_inf » :
pièces, nom en base64, type).
"""

from __future__ import annotations

import base64
import hashlib
import json
import re
import struct
import zlib
from dataclasses import dataclass, field
from typing import Optional

from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

# vecteurs AES des cartes, par modèle (dreame-vacuum, const.DEVICE_INFO)
MODEL_IV = {"xiaomi.vacuum.c102gl": "OFULk9To37qRdXY3"}
HEADER = 27


class MapError(ValueError):
    pass


@dataclass
class Room:
    id: int
    name: str = ""                   # nom donné dans l'appli (vide : nommer d'après le type)
    type: int = 0                    # 0 pièce, 1 salon, 2 chambre, 4 cuisine, 6 salle de bain…
    cells: int = 0
    center: tuple = (0, 0)           # case du milieu (image, y vers le bas)
    neighbors: tuple = ()            # pièces voisines (« nei_id » de seg_inf) : seules elles peuvent fusionner
    unique_id: object = None         # « roomID » de seg_inf, renvoyé tel quel en renommant


@dataclass
class MapData:
    map_id: int
    frame_type: int
    width: int
    height: int
    grid: int                        # mm par case
    left: int
    top: int
    robot: tuple
    charger: tuple
    version: int
    cells: bytes                     # classe de chaque case, ligne par ligne, y VERS LE BAS (image)
    rooms: dict = field(default_factory=dict)
    info: dict = field(default_factory=dict)
    saved: bool = False              # carte ENREGISTRÉE (« rism »), pas l'image du moment
    cleanset: dict = field(default_factory=dict)     # réglages par pièce de l'appli : {id: [aspiration, eau,
    #                                                  passages, ordre, …]} (vu chez Tof : [2, 4, 2, 1, 2, 0])
    path: list = field(default_factory=list)         # tracé du nettoyage en cours : [(mode, [(x, y) mm, …]), …]
    saved_id: int = 0                # numéro de la carte ENREGISTRÉE (« mapid » des modifications de carte)
    # murs virtuels [x1, y1, x2, y2] et zones interdites / sans lavage [x1, y1, x2, y2, …] en mm, comme le robot
    # les donne dans « vw » (valeurs en plus gardées telles quelles : renvoyées à l'identique)
    walls: list = field(default_factory=list)
    no_go: list = field(default_factory=list)
    no_mop: list = field(default_factory=list)

    @property
    def has_robot(self) -> bool:
        """Position connue (32767 = « pas de position » dans l'en-tête, robot sur sa base ou carte enregistrée)."""
        x, y, a = self.robot
        return not (x == 32767 and y == 32767) and a != 32767

    def to_image(self, x_mm: int, y_mm: int) -> tuple:
        x = (x_mm - self.left) / self.grid
        y = (y_mm - self.top) / self.grid
        return x, self.height - 1 - y


# classes des cases (cells) : 0 dehors, 1 sol sans pièce, 2 mur, 10 + id = pièce
OUTSIDE, FLOOR, WALL, ROOM = 0, 1, 2, 10
FRAME = -1                       # « version » de la carte du moment pendant un nettoyage (codage à part)


def _classify(pixel: int, version: int) -> int:
    if version == FRAME:
        # carte du moment pendant un nettoyage (« fsm » = 1, dreame-vacuum : frame_map) : pièce = pixel >> 2,
        # 63 mur, 62 sol, 61 inconnu ; sinon pixel & 0x3F : 2 mur, 1 / 3 sol pas encore rangé dans une pièce
        seg = pixel >> 2
        if 0 < seg < 64:
            if seg == 63:
                return WALL
            if seg in (61, 62):
                return FLOOR
            return ROOM + seg
        low = pixel & 0x3F
        if low == 2:
            return WALL
        return FLOOR if low in (1, 3) else OUTSIDE
    if version == 3:
        seg = pixel & 0x1F
        if seg == 0:
            return OUTSIDE
        wall = (pixel >> 5) & 0x03
        if seg == 31:
            return WALL if wall else FLOOR
        if wall == 3:
            return ROOM + seg          # bord de la pièce : la pièce
        if wall:
            return WALL
        return ROOM + seg
    seg = pixel & 0x3F
    if pixel >> 7:
        return WALL
    return ROOM + seg if seg else OUTSIDE


def split_key(text: str) -> tuple[str, Optional[str]]:
    text = text.strip()
    if "," in text:
        data, key = text.split(",", 1)
        return data, key.strip() or None
    return text, None


def decrypt(raw: bytes, key: str, iv: str) -> bytes:
    k = hashlib.sha256(key.encode()).hexdigest()[:32].encode()
    dec = Cipher(algorithms.AES(k), modes.CBC(iv.encode()[:16])).decryptor()
    return dec.update(raw) + dec.finalize()


def _unpack(data: str, key: Optional[str], iv: Optional[str]) -> bytes:
    raw_b64 = data.strip().replace("_", "/").replace("-", "+")
    try:
        raw = base64.b64decode(raw_b64 + "=" * (-len(raw_b64) % 4))
    except (ValueError, TypeError):
        raise MapError("base64") from None
    if key and iv:
        raw = decrypt(raw, key, iv)
    try:
        return zlib.decompressobj().decompress(raw)
    except zlib.error:
        raise MapError("zlib (chiffrement ?)") from None


def decode(text: str, key: Optional[str] = None, model: str = "xiaomi.vacuum.c102gl") -> MapData:
    """Texte du fichier de carte (« base64[,CLÉ] ») → MapData. `key` : celle du nom du fichier, si le texte ne la
    porte pas. Vu chez Tof : robot sur sa base, l'image du moment est VIDE (toutes les cases à 0) ; la carte
    enregistrée, avec ses pièces, est dans le champ « rism » (base64 + zlib, sans chiffrement) → c'est elle qui est
    rendue, la position du robot vient de l'image du moment."""
    data, own_key = split_key(text)
    current = parse(_unpack(data, key or own_key, MODEL_IV.get(model)))
    rism = current.info.get("rism")
    saved = None
    if isinstance(rism, str) and rism:
        try:
            saved = parse(_unpack(rism, None, None))
        except MapError:
            saved = None
    if saved is None:
        current.saved_id = current.map_id
        return current
    current.saved_id = saved.map_id
    if not (current.walls or current.no_go or current.no_mop):
        current.walls, current.no_go, current.no_mop = saved.walls, saved.no_go, saved.no_mop
    if current.rooms:
        # Pendant un nettoyage, la carte du moment porte les pièces (mêmes numéros) À JOUR : c'est elle qui est
        # rendue, le tracé y est à sa place. Vu chez Tof : la carte « rism » datait d'un ancien relevé (formes
        # différentes, tracé décalé d'un demi-mètre) ; ses noms de pièces servent toujours.
        for rid, room in current.rooms.items():
            old = saved.rooms.get(rid)
            if old is not None and not room.name:
                room.name, room.type = old.name, old.type
        current.info = {**{k: v for k, v in saved.info.items() if k == "seg_inf"}, **current.info}
        return current
    saved.saved = True
    saved.saved_id = saved.map_id
    if current.walls or current.no_go or current.no_mop:         # le plus récent : celui de la carte du moment
        saved.walls, saved.no_go, saved.no_mop = current.walls, current.no_go, current.no_mop
    saved.robot = current.robot
    saved.path = current.path                # le tracé n'existe que dans la carte du moment
    saved.info = {**saved.info, **{k: v for k, v in current.info.items() if k != "rism"}}
    saved.cleanset = current.cleanset
    return saved


_PATH = re.compile(r"([MWSLl])(-?\d+),(-?\d+)")
SWEEP, SWEEP_MOP, MOP = "S", "W", "M"


def parse_path(text) -> list:
    """Champ « tr » de la carte du moment (dreame-vacuum, map.py) : « S1200,-340L30,0L0,25W… » — une lettre de
    mode (S aspiration, W aspiration + lavage, M lavage) ouvre un morceau en coordonnées absolues (mm), chaque
    « L » le prolonge d'un déplacement RELATIF ; « l » (images partielles « P ») continue le morceau précédent en
    absolu. → [(mode, [(x, y), …]), …]."""
    if not isinstance(text, str):
        return []
    out: list = []
    x = y = 0
    for op, sx, sy in _PATH.findall(text):
        dx, dy = int(sx), int(sy)
        if op == "L":
            x, y = x + dx, y + dy
            if out:
                out[-1][1].append((x, y))
            continue
        x, y = dx, dy
        if op == "l" and out:
            out[-1][1].append((x, y))
            continue
        out.append((op if op != "l" else SWEEP, [(x, y)]))
    return [(mode, pts) for mode, pts in out if len(pts) > 1]


def parse(raw: bytes) -> MapData:
    """Carte en clair (en-tête, cases, JSON) → MapData."""
    if len(raw) < HEADER:
        raise MapError("header")
    map_id, _frame_id, frame_type = struct.unpack_from("<hhb", raw, 0)
    rx, ry, ra, cx, cy, ca, grid, width, height, left, top = struct.unpack_from("<11h", raw, 5)
    if width <= 0 or height <= 0 or grid <= 0 or len(raw) < HEADER + width * height:
        raise MapError("size")
    pixels = raw[HEADER:HEADER + width * height]
    info = {}
    try:
        info = json.loads(raw[HEADER + width * height:].decode("utf-8", "replace") or "{}")
    except ValueError:
        info = {}
    if not isinstance(info, dict):
        info = {}
    if isinstance(info.get("origin"), list) and len(info["origin"]) > 1:
        left, top = int(info["origin"][0]), int(info["origin"][1])
    version = 3 if any(k in info for k in ("saveMapId", "cover", "diff", "curtain")) else 1
    if info.get("fsm") == 1:
        version = FRAME
    # cases : de bas en haut dans le fichier, retournées pour l'image (y vers le bas)
    cells = bytearray(width * height)
    counts: dict = {}
    sums: dict = {}
    for y in range(height):
        row = pixels[y * width:(y + 1) * width]
        out_y = height - 1 - y
        base = out_y * width
        for x, p in enumerate(row):
            c = _classify(p, version)
            cells[base + x] = c
            if c >= ROOM:
                rid = c - ROOM
                counts[rid] = counts.get(rid, 0) + 1
                sx, sy = sums.get(rid, (0, 0))
                sums[rid] = (sx + x, sy + out_y)
    rooms = {}
    seg_inf = info.get("seg_inf") if isinstance(info.get("seg_inf"), dict) else {}
    for rid, n in counts.items():
        room = Room(rid, cells=n, center=(sums[rid][0] / n, sums[rid][1] / n))
        meta = seg_inf.get(str(rid)) if isinstance(seg_inf.get(str(rid)), dict) else {}
        if meta.get("name"):
            try:
                room.name = base64.b64decode(meta["name"]).decode("utf-8")
            except (ValueError, UnicodeDecodeError):
                room.name = ""
        if isinstance(meta.get("type"), int):
            room.type = meta["type"]
        nei = meta.get("nei_id")
        if isinstance(nei, list):
            room.neighbors = tuple(n for n in nei if isinstance(n, int))
        room.unique_id = meta.get("roomID")
        rooms[rid] = room
    cleanset = {}
    try:
        cs = info.get("cleanset")
        cs = json.loads(cs) if isinstance(cs, str) else cs
        if isinstance(cs, dict):
            cleanset = {int(k): v for k, v in cs.items() if str(k).isdigit() and isinstance(v, list)}
    except ValueError:
        cleanset = {}
    vw = info.get("vw") if isinstance(info.get("vw"), dict) else {}
    return MapData(map_id, frame_type, width, height, grid, left, top, (rx, ry, ra), (cx, cy, ca), version,
                   bytes(cells), rooms, info, cleanset=cleanset, path=parse_path(info.get("tr")),
                   walls=_shapes(vw.get("line")), no_go=_shapes(vw.get("rect")), no_mop=_shapes(vw.get("mop")))


def _shapes(items) -> list:
    """Murs / zones de « vw » : listes d'au moins 4 nombres, le reste ignoré (carte abîmée ou format inconnu)."""
    if not isinstance(items, list):
        return []
    return [list(it) for it in items if isinstance(it, list) and len(it) >= 4
            and all(isinstance(v, (int, float)) for v in it[:4])]


# ------------------------------------------------ image
PALETTE = [(0x8e, 0xc5, 0xfc), (0xf9, 0xc7, 0x8b), (0xa7, 0xe0, 0xa1), (0xf6, 0xa6, 0xb2), (0xc9, 0xb6, 0xf2),
           (0xfd, 0xe6, 0x8a), (0x9e, 0xe0, 0xd8), (0xf4, 0xb6, 0x8e), (0xb8, 0xd8, 0x8f), (0xd5, 0xb3, 0xe6)]
WALL_RGB = (0x55, 0x5a, 0x64)
FLOOR_RGB = (0xc8, 0xcc, 0xd2)


def room_color(rid: int) -> tuple:
    return PALETTE[(rid - 1) % len(PALETTE)]


def vivid(rgb: tuple) -> tuple:
    """Pièce choisie : couleur plus saturée et plus sombre (demande de Tof : la différence doit sauter aux yeux)."""
    gray = sum(rgb) / 3
    return tuple(max(0, min(255, int((gray + (c - gray) * 2.2) * 0.78))) for c in rgb)


def faded(rgb: tuple) -> tuple:
    """Pièce NON choisie quand d'autres le sont : presque effacée (gris très clair)."""
    return tuple((c + 5 * 228) // 6 for c in rgb)


def rgba(m: MapData, selected: frozenset = frozenset()) -> bytes:
    """Image RGBA de la carte (une case = un point) ; si des pièces sont choisies, elles sont vives et les autres
    presque effacées."""
    out = bytearray(m.width * m.height * 4)
    colors = {}
    for i, c in enumerate(m.cells):
        if c == OUTSIDE:
            continue
        if c == WALL:
            r, g, b = WALL_RGB
        elif c == FLOOR:
            r, g, b = FLOOR_RGB
        else:
            rid = c - ROOM
            if rid not in colors:
                base = room_color(rid)
                colors[rid] = base if not selected else vivid(base) if rid in selected else faded(base)
            r, g, b = colors[rid]
        out[i * 4:i * 4 + 4] = bytes((r, g, b, 255))
    return bytes(out)


def png(width: int, height: int, rgba_bytes: bytes) -> bytes:
    """PNG minimal (RGBA, sans GTK : outil en ligne de commande, sauvegardes)."""
    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xffffffff)
    rows = b"".join(b"\x00" + rgba_bytes[y * width * 4:(y + 1) * width * 4] for y in range(height))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(rows, 9)) + chunk(b"IEND", b""))


def room_at(m: MapData, x: float, y: float) -> Optional[int]:
    """Pièce sous la case (x, y) de l'image, ou dans les 4 cases autour (clic sur un mur fin)."""
    xi, yi = int(x), int(y)
    for r in range(0, 5):
        for dy in range(-r, r + 1):
            for dx in range(-r, r + 1):
                xx, yy = xi + dx, yi + dy
                if 0 <= xx < m.width and 0 <= yy < m.height:
                    c = m.cells[yy * m.width + xx]
                    if c >= ROOM:
                        return c - ROOM
    return None


def image_to_mm(m: MapData, x: float, y: float) -> tuple:
    """Case de l'image (y vers le bas) → millimètres du robot (inverse de `MapData.to_image`)."""
    return m.left + x * m.grid, m.top + (m.height - 1 - y) * m.grid


MIN_ZONE_MM = 300        # dreame-vacuum refuse moins de 2 cases de 50 mm ; une zone de moins de 30 cm n'a pas de sens
MAX_ZONES = 10


def zone_clean_params(zones: list[tuple]) -> list[dict]:
    """[(x1, y1, x2, y2 en mm, passages, aspiration, eau)] → paramètres de l'action « start-clean » (4.1) : statut
    19 (nettoyage de zone) + JSON {"areas": [[x1, y1, x2, y2, passages, aspiration, eau]]} (coins triés)."""
    areas = []
    for x1, y1, x2, y2, passes, suction, water in zones:
        xs, ys = sorted((int(round(x1)), int(round(x2)))), sorted((int(round(y1)), int(round(y2))))
        areas.append([xs[0], ys[0], xs[1], ys[1], max(1, passes), suction, water])
    return [{"piid": 1, "value": 19},
            {"piid": 10, "value": json.dumps({"areas": areas}, separators=(",", ":"))}]


# ------------------------------------------------ réglages par pièce (« cleanset »)
# Gardés par l'aspirateur dans sa carte : {pièce: [aspiration, eau, passages, ordre, mode, …]} (X20+ de Tof :
# [2, 4, 2, 1, 2, 0] = Fort, Niveau 3, 2 passages, 1re pièce, aspiration et lavage). Eau GARDÉE avec un cran de
# décalage (niveau 1 → 2 … niveau 3 → 4, comme dreame-vacuum : water_volume + 1). Mode : 0 aspiration, 1 lavage,
# 2 aspiration et lavage.
DEFAULT_CLEANSET = [1, 3, 1, 99, 2, 0]


def room_settings(cs: Optional[list]) -> dict:
    """Valeurs lisibles d'un réglage : aspiration 0-3, eau 1-3, passages 1-2, mode 0-2."""
    cs = list(cs) if isinstance(cs, list) and len(cs) >= 3 else list(DEFAULT_CLEANSET)
    def pick(i, ok, default):
        return cs[i] if len(cs) > i and isinstance(cs[i], int) and cs[i] in ok else default
    return {"suction": pick(0, range(4), 1), "water": max(1, min(3, pick(1, range(1, 5), 3) - 1)),
            "passes": pick(2, (1, 2), 1), "mode": pick(4, range(3), 2)}


def set_room_setting(cs: Optional[list], key: str, value: int) -> list:
    """Réglage modifié ; les valeurs qu'on ne comprend pas (ordre, la dernière) sont gardées telles quelles."""
    cs = list(cs) if isinstance(cs, list) and len(cs) >= 5 else list(DEFAULT_CLEANSET)
    index = {"suction": 0, "water": 1, "passes": 2, "mode": 4}[key]
    cs[index] = value + 1 if key == "water" else value
    return cs


def cleanset_params(cleanset: dict) -> list[dict]:
    """Tous les réglages par pièce → paramètres de l'action « update-map » (6.2) : {"customeClean": [[pièce,
    aspiration, eau, passages, mode, …]]} — la forme envoyée n'a PAS l'ordre (dreame-vacuum, MapEditor.cleanset)."""
    rows = []
    for rid in sorted(cleanset):
        cs = cleanset[rid]
        if isinstance(cs, list) and len(cs) >= 3:
            rows.append([rid, cs[0], cs[1], cs[2]] + list(cs[4:]))
    return [{"piid": 4, "value": json.dumps({"customeClean": rows}, separators=(",", ":"))}]


# ------------------------------------------------ nettoyage par pièce (local, action 4.1 de dreame-vacuum)
def room_clean_params(selects: list[tuple[int, int, int, int]]) -> list[dict]:
    """[(pièce, passages, aspiration 0-3, eau 1-3)] → paramètres de l'action « start-clean » (4.1) : statut 18
    (nettoyage de pièces) + JSON {"selects": [[pièce, passages, aspiration, eau, ordre]]}."""
    lst = [[rid, max(1, passes), suction, water, i + 1] for i, (rid, passes, suction, water) in enumerate(selects)]
    return [{"piid": 1, "value": 18},
            {"piid": 10, "value": json.dumps({"selects": lst}, separators=(",", ":"))}]


# ------------------------------------------------ modifications de la carte (local, action 6.2 « update-map »)
# Formes reprises de dreame-vacuum (device.py : set_segment_name, merge_segments, split_segments,
# set_restricted_zone) : un JSON dans le paramètre 4, comme les réglages par pièce.
MAX_WALLS = 20                   # Xiaomi Home en accepte une vingtaine ; au-delà, refusé ici


def map_edit_params(data: dict) -> list[dict]:
    return [{"piid": 4, "value": json.dumps(data, separators=(",", ":"), ensure_ascii=False)}]


def rename_params(m: MapData, rid: int, name: str) -> list[dict]:
    """Nom donné à une pièce (« nsr ») : nom en base64, type 0 (« nom libre »), comme dreame-vacuum."""
    info = {"name": base64.b64encode(name.encode("utf-8")).decode("ascii"), "type": 0, "index": 0}
    room = m.rooms.get(rid)
    if room is not None and room.unique_id is not None:
        info["roomID"] = room.unique_id
    return map_edit_params({"nsr": {str(rid): info}, "mapid": m.saved_id})


def merge_params(m: MapData, a: int, b: int) -> list[dict]:
    """Deux pièces voisines réunies (« msr ») ; le robot garde le numéro de la première."""
    return map_edit_params({"msr": [a, b], "mapid": m.saved_id})


def split_params(m: MapData, rid: int, line_mm: tuple) -> list[dict]:
    """Pièce coupée en deux par une ligne (« dsrid » = [x1, y1, x2, y2, pièce], en mm)."""
    x1, y1, x2, y2 = (int(round(v)) for v in line_mm)
    return map_edit_params({"dsrid": [x1, y1, x2, y2, rid], "mapid": m.saved_id})


def _rounded(shape: list) -> list:
    return [int(round(v)) if isinstance(v, float) else v for v in shape]


def restricted_params(walls: list, no_go: list, no_mop: list) -> list[dict]:
    """TOUS les murs virtuels et zones interdites (« vw » remplace l'ensemble) ; zones en coins triés."""
    def rect(r):
        xs, ys = sorted((r[0], r[2])), sorted((r[1], r[3]))
        return _rounded([xs[0], ys[0], xs[1], ys[1]] + list(r[4:]))
    return map_edit_params({"vw": {"line": [_rounded(list(w)) for w in walls], "rect": [rect(r) for r in no_go],
                                   "mop": [rect(r) for r in no_mop]}})


def room_crossed(m: MapData, line_img: tuple) -> Optional[int]:
    """Pièce que traverse une ligne tracée sur l'image (cases) : celle qui a le plus de points sur la ligne."""
    x1, y1, x2, y2 = line_img
    counts: dict = {}
    steps = max(2, int(max(abs(x2 - x1), abs(y2 - y1)) * 2))
    for i in range(steps + 1):
        x, y = x1 + (x2 - x1) * i / steps, y1 + (y2 - y1) * i / steps
        xi, yi = int(x), int(y)
        if 0 <= xi < m.width and 0 <= yi < m.height:
            c = m.cells[yi * m.width + xi]
            if c >= ROOM:
                counts[c - ROOM] = counts.get(c - ROOM, 0) + 1
    return max(counts, key=counts.get) if counts else None
