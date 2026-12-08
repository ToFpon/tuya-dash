"""Carte Dreame (Xiaomi X20+) et chiffrement du cloud Xiaomi : carte fabriquée au même format (chiffrée, zlib,
en-tête, cases, JSON), RC4 contre un vecteur connu."""

import base64
import hashlib
import json
import os
import struct
import sys
import unittest
import zlib

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

from cryptography.hazmat.primitives import padding  # noqa: E402
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes  # noqa: E402

from euryclee.backend import dreame_map as dm  # noqa: E402
from euryclee.backend import xiaomi_cloud as xc  # noqa: E402


def saved_map_raw():
    """Carte 6 × 4 en clair : rangée du BAS (dans le fichier) = pièce 1, rangée du haut = mur, pièce 2 à droite."""
    w, h = 6, 4
    rows = [
        [1, 1, 1, 2, 2, 2],          # y = 0 (bas)
        [1, 1, 1, 2, 2, 2],
        [0, 1, 1, 2, 2, 0],
        [0x80] * 6,                  # y = 3 (haut) : mur
    ]
    pixels = bytes(v for row in rows for v in row)
    info = {"seg_inf": {"1": {"name": base64.b64encode("Séjour".encode()).decode(), "type": 1, "nei_id": [2],
                              "roomID": 5},
                        "2": {"type": 4, "nei_id": [1]}},
            "vw": {"line": [[-150, 0, 100, 0]], "rect": [[-100, -100, 0, 50, 9]], "mop": [], "bad": 1}}
    head = struct.pack("<hhb", 7, 1, 73) + struct.pack("<11h", 100, 200, 90, 0, 0, 0, 50, w, h, -150, -100)
    return head + pixels + json.dumps(info).encode()


def frame_map_raw(robot=(-625, -391, 0)):
    """Carte du moment PENDANT un nettoyage (« fsm » = 1), comme dans la sauvegarde de Tof : pièces codées
    pièce << 2, mur 252 ; cadre plus large que la carte enregistrée (8 × 4 depuis -250 mm), pièces redessinées."""
    w, h = 8, 4
    rows = [
        [0, 4, 4, 4, 4, 8, 8, 8],
        [0, 4, 4, 4, 4, 8, 8, 8],
        [0, 4, 4, 4, 4, 8, 8, 1],          # 1 : sol pas encore rangé
        [252] * 8,
    ]
    pixels = bytes(v for row in rows for v in row)
    info = {"fsm": 1, "tr": "S-100,0L200,0"}
    head = struct.pack("<hhb", 1, 2, 73) + struct.pack("<11h", *robot, 0, 0, 0, 50, w, h, -250, -100)
    return head, pixels, info


def make_map(key="clefdetest", model="xiaomi.vacuum.c102gl", rism=False, tr=None, robot=(-625, -391, 0),
             frame=False):
    """Fichier de carte chiffré ; `rism` : comme chez Tof (robot sur sa base), image du moment VIDE et carte
    enregistrée dans « rism » (base64 + zlib, sans chiffrement), réglages par pièce dans « cleanset »."""
    if rism:
        saved = base64.b64encode(zlib.compress(saved_map_raw())).decode().replace("/", "_").replace("+", "-")
        info = {"rism": saved, "cleanset": json.dumps({"1": [2, 4, 2, 2, 2, 0], "2": [1, 3, 1, 1, 2, 0]})}
        if tr is not None:
            info["tr"] = tr
        head = struct.pack("<hhb", 1, 2, 73) + struct.pack("<11h", *robot, 0, 0, 0, 50, 3, 2, 0, 0)
        cells = bytes(6)
        if frame:
            head, cells, extra = frame_map_raw(robot)
            info.update(extra)
        raw = zlib.compress(head + cells + json.dumps(info).encode())
    else:
        raw = zlib.compress(saved_map_raw())
    k = hashlib.sha256(key.encode()).hexdigest()[:32].encode()
    padder = padding.PKCS7(128).padder()
    data = padder.update(raw) + padder.finalize()
    enc = Cipher(algorithms.AES(k), modes.CBC(dm.MODEL_IV[model].encode())).encryptor()
    b64 = base64.b64encode(enc.update(data) + enc.finalize()).decode().replace("/", "_").replace("+", "-")
    return f"{b64},{key}"


class MapTest(unittest.TestCase):
    def test_decode(self):
        m = dm.decode(make_map())
        self.assertEqual((m.width, m.height, m.grid, m.map_id), (6, 4, 50, 7))
        self.assertEqual(sorted(m.rooms), [1, 2])
        self.assertEqual(m.rooms[1].name, "Séjour")
        self.assertEqual((m.rooms[2].name, m.rooms[2].type), ("", 4))
        # retournée : le mur (haut du fichier) est la PREMIÈRE ligne de l'image
        self.assertEqual(set(m.cells[0:6]), {dm.WALL})
        self.assertEqual(m.cells[6 * 3], dm.ROOM + 1)              # bas gauche de l'image = pièce 1
        self.assertEqual(dm.room_at(m, 4, 3), 2)
        self.assertEqual(dm.room_at(m, 0, 1), 1)                    # case vide : pièce la plus proche

    def test_saved_map_in_rism(self):
        m = dm.decode(make_map(rism=True))
        self.assertTrue(m.saved)
        self.assertEqual(sorted(m.rooms), [1, 2])
        self.assertEqual(m.rooms[1].name, "Séjour")
        self.assertEqual(m.cleanset[2], [1, 3, 1, 1, 2, 0])
        self.assertEqual(m.robot, (-625, -391, 0))                  # position : image du moment

    def test_path(self):
        p = dm.parse_path("S100,200L50,0L0,-30W150,170L10,10M0,0l5,5L1,1Sx")
        self.assertEqual(p, [("S", [(100, 200), (150, 200), (150, 170)]),
                             ("W", [(150, 170), (160, 180)]),
                             ("M", [(0, 0), (5, 5), (6, 6)])])
        self.assertEqual(dm.parse_path(None), [])
        self.assertEqual(dm.parse_path("S10,10"), [], "un point seul ne trace rien")

    def test_path_with_saved_map(self):
        m = dm.decode(make_map(rism=True, tr="S0,0L100,0L0,100", robot=(100, 100, 90)))
        self.assertTrue(m.saved and m.has_robot)
        self.assertEqual(m.path, [("S", [(0, 0), (100, 0), (100, 100)])], "tracé repris de la carte du moment")
        m = dm.decode(make_map(rism=True, robot=(32767, 32767, 32767)))
        self.assertFalse(m.has_robot)

    def test_frame_map_while_cleaning(self):
        """Vu chez Tof : pendant un nettoyage, la carte du moment porte ses pièces À JOUR (fsm = 1, codées
        pièce << 2) ; la carte « rism » datait d'un ancien relevé → tracé décalé d'un demi-mètre vers le bas.
        La carte du moment est rendue, avec les noms de « rism »."""
        m = dm.decode(make_map(rism=True, frame=True))
        self.assertFalse(m.saved)
        self.assertEqual((m.width, m.height, m.left), (8, 4, -250))
        self.assertEqual(sorted(m.rooms), [1, 2])
        self.assertEqual(m.rooms[1].name, "Séjour")
        self.assertEqual(m.rooms[2].type, 4)
        self.assertEqual(set(m.cells[0:8]), {dm.WALL})
        self.assertEqual(m.cells[8 * 3 + 1], dm.ROOM + 1)
        self.assertEqual(m.cells[8 * 1 + 7], dm.FLOOR)
        self.assertEqual(m.cleanset[2], [1, 3, 1, 1, 2, 0])
        self.assertEqual(m.path, [("S", [(-100, 0), (100, 0)])])
        self.assertEqual(dm.room_at(m, 6, 2), 2)

    def test_map_edits(self):
        """Modifier la carte (demande de Tof) : formes de dreame-vacuum, action locale 6.2 (paramètre 4)."""
        m = dm.decode(make_map(rism=True))
        self.assertEqual((m.saved_id, m.rooms[1].neighbors, m.rooms[1].unique_id), (7, (2,), 5))
        self.assertEqual((m.walls, m.no_go, m.no_mop), ([[-150, 0, 100, 0]], [[-100, -100, 0, 50, 9]], []))
        p = dm.rename_params(m, 1, "Salon")
        self.assertEqual(p[0]["piid"], 4)
        self.assertEqual(json.loads(p[0]["value"]), {"nsr": {"1": {"name": base64.b64encode(b"Salon").decode(),
                                                                   "type": 0, "index": 0, "roomID": 5}}, "mapid": 7})
        self.assertEqual(json.loads(dm.merge_params(m, 1, 2)[0]["value"]), {"msr": [1, 2], "mapid": 7})
        self.assertEqual(json.loads(dm.split_params(m, 2, (10.4, -90, 10.4, 90))[0]["value"]),
                         {"dsrid": [10, -90, 10, 90, 2], "mapid": 7})
        vw = json.loads(dm.restricted_params(m.walls, [[0, 50, -100, -100, 9]], [])[0]["value"])["vw"]
        self.assertEqual(vw, {"line": [[-150, 0, 100, 0]], "rect": [[-100, -100, 0, 50, 9]], "mop": []},
                         "coins triés, valeur en plus gardée")
        self.assertEqual(dm.room_crossed(m, (4.5, 0.2, 4.5, 3.8)), 2)
        # carte du moment pendant un nettoyage : mapid = celui de la carte ENREGISTRÉE, murs repris de « rism »
        f = dm.decode(make_map(rism=True, frame=True))
        self.assertEqual((f.saved, f.saved_id, f.walls), (False, 7, [[-150, 0, 100, 0]]))

    def test_backups(self):
        import tempfile
        from euryclee.backend import vacuum_maps as vm
        old = os.environ.get("XDG_DATA_HOME")
        os.environ["XDG_DATA_HOME"] = tempfile.mkdtemp()
        try:
            self.assertIsNone(vm.latest())
            text, key = dm.split_key(make_map(rism=True))
            path = vm.save_backup("xiaomi.vacuum.c102gl", "obj", key, text)
            self.assertEqual(os.stat(path).st_mode & 0o777, 0o600)
            m, found = vm.latest()
            self.assertEqual((found, sorted(m.rooms)), (path, [1, 2]))
        finally:
            if old is None:
                os.environ.pop("XDG_DATA_HOME", None)
            else:
                os.environ["XDG_DATA_HOME"] = old

    def test_wrong_key(self):
        text, _key = dm.split_key(make_map())
        with self.assertRaises(dm.MapError):
            dm.decode(text, "mauvaise")

    def test_png(self):
        m = dm.decode(make_map())
        data = dm.png(m.width, m.height, dm.rgba(m, frozenset({1})))
        self.assertTrue(data.startswith(b"\x89PNG"))
        self.assertEqual(struct.unpack(">II", data[16:24]), (6, 4))

    def test_zones(self):
        m = dm.decode(make_map())
        x, y = m.to_image(-150 + 3 * 50, -100 + 1 * 50)
        self.assertEqual(dm.image_to_mm(m, x, y), (0.0, -50.0))          # aller-retour image ↔ millimètres
        p = dm.zone_clean_params([(900, 400, 100, 1200, 2, 3, 4)])
        self.assertEqual(p[0], {"piid": 1, "value": 19})
        self.assertEqual(json.loads(p[1]["value"]), {"areas": [[100, 400, 900, 1200, 2, 3, 4]]})

    def test_cleanset(self):
        rs = dm.room_settings([2, 4, 2, 1, 2, 0])                   # pièce C de Tof, lue dans Xiaomi Home
        self.assertEqual(rs, {"suction": 2, "water": 3, "passes": 2, "mode": 2})
        cs = dm.set_room_setting([2, 4, 2, 1, 2, 0], "water", 1)
        self.assertEqual(cs, [2, 2, 2, 1, 2, 0])                      # niveau 1 gardé à 2, le reste intact
        p = dm.cleanset_params({2: [1, 3, 1, 2, 2, 0], 1: cs})
        self.assertEqual(json.loads(p[0]["value"]), {"customeClean": [[1, 2, 2, 2, 2, 0], [2, 1, 3, 1, 2, 0]]})
        self.assertEqual(p[0]["piid"], 4)

    def test_room_clean_params(self):
        p = dm.room_clean_params([(3, 1, 2, 2), (5, 2, 0, 1)])
        self.assertEqual(p[0], {"piid": 1, "value": 18})
        self.assertEqual(json.loads(p[1]["value"]), {"selects": [[3, 1, 2, 2, 1], [5, 2, 0, 1, 2]]})


class CloudCryptoTest(unittest.TestCase):
    def test_rc4_vector(self):
        self.assertEqual(xc.rc4(b"Key", b"Plaintext", drop=0).hex().upper(), "BBF316E8D940AF0AD3")

    def test_params_roundtrip(self):
        ssecurity = base64.b64encode(b"0123456789abcdef").decode()
        nonce = xc.generate_nonce(1_700_000_000_000)
        sn = xc.signed_nonce(ssecurity, nonce)
        url = "https://de.api.io.mi.com/app/home/device_list"
        out = xc.enc_params(url, "POST", sn, nonce, {"data": '{"a":1}'}, ssecurity)
        self.assertEqual(xc.rc4(base64.b64decode(sn), base64.b64decode(out["data"])), b'{"a":1}')
        self.assertEqual(set(out), {"data", "rc4_hash__", "signature", "ssecurity", "_nonce"})
        answer = base64.b64encode(xc.rc4(base64.b64decode(sn), b'{"code":0}')).decode()
        self.assertEqual(json.loads(xc.decrypt_answer(sn, answer)), {"code": 0})


if __name__ == "__main__":
    unittest.main()
