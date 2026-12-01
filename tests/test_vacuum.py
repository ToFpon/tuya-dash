"""Aspirateur Xiaomi en local : vrai protocole miIO contre un faux X20+ (tests/fake_miio.py), faux token."""

import json
import os
import sys
import tempfile
import threading
import time
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, HERE)

TMP = tempfile.mkdtemp(prefix="euryclee-vac-")
os.environ["XDG_CONFIG_HOME"] = os.path.join(TMP, "config")

from euryclee.backend import miio, vacuum  # noqa: E402
from fake_miio import TOKEN, FakeVacuum  # noqa: E402


class MiioTest(unittest.TestCase):
    def setUp(self):
        self.fake = FakeVacuum()
        self.dev = miio.Device("127.0.0.1", TOKEN, port=self.fake.port, timeout=1.0)

    def tearDown(self):
        self.fake.close()

    def test_codec_roundtrip(self):
        c = miio.Codec(bytes.fromhex(TOKEN))
        packet = c.pack(42, 1000, b'{"id":1}')
        self.assertEqual(c.unpack(packet), (42, 1000, b'{"id":1}'))
        with self.assertRaises(miio.MiioError) as e:
            miio.Codec(bytes(16)).unpack(packet)
        self.assertEqual(e.exception.code, "token")

    def test_properties_and_actions(self):
        got = self.dev.get_properties([(2, 1), (3, 1), (99, 9)])
        self.assertEqual(got, {(2, 1): 6, (3, 1): 87})               # inconnue : ignorée
        self.assertTrue(self.dev.action(2, 1))
        self.assertEqual(self.dev.get_properties([(2, 1)]), {(2, 1): 1})
        self.assertTrue(self.dev.set_property(2, 3, 3))
        self.assertEqual(self.fake.props[(2, 3)], 3)

    def test_wrong_token_is_silence(self):
        bad = miio.Device("127.0.0.1", "ff" * 16, port=self.fake.port, timeout=0.5)
        with self.assertRaises(miio.MiioError) as e:
            bad.get_properties([(2, 1)])
        self.assertEqual(e.exception.code, "timeout")

    def test_long_list_split(self):
        self.dev.get_properties([(2, 1)] * 20)
        sizes = [len(p) for m, p in self.fake.calls if m == "get_properties"]
        self.assertEqual(sizes, [15, 5])


class VacuumTest(unittest.TestCase):
    def test_extractor_and_checks(self):
        text = ("   NAME:     Xiaomi X20+\n   ID:       123\n   IP:       192.168.0.40\n"
                f"   TOKEN:    {TOKEN}\n   MODEL:    xiaomi.vacuum.c102gl\n")
        f = vacuum.parse_extractor(text)
        self.assertEqual(f, {"name": "Xiaomi X20+", "ip": "192.168.0.40", "token": TOKEN,
                             "model": "xiaomi.vacuum.c102gl"})
        c = vacuum.VacuumConfig(**f)
        self.assertIsNone(vacuum.check_config(c))
        self.assertEqual(vacuum.check_config(vacuum.VacuumConfig("x", "192.168.0.400", TOKEN, c.model)), "ip")
        self.assertEqual(vacuum.check_config(vacuum.VacuumConfig("x", c.ip, "65587833", c.model)), "token")
        self.assertEqual(vacuum.check_config(vacuum.VacuumConfig("x", c.ip, TOKEN, "roborock.vacuum.s5")), "model")

    def test_configs_private(self):
        c = vacuum.VacuumConfig("X20+", "192.168.0.40", TOKEN, "xiaomi.vacuum.c102gl")
        vacuum.save_configs([c])
        self.assertEqual(os.stat(vacuum.xiaomi_path()).st_mode & 0o777, 0o600)
        self.assertEqual(vacuum.load_configs(), [c])

    def test_link_reads_and_commands(self):
        fake = FakeVacuum()
        try:
            states, results = [], []
            got = threading.Event()
            c = vacuum.VacuumConfig("X20+", "127.0.0.1", TOKEN, "xiaomi.vacuum.c102gl")
            link = vacuum.VacuumLink(c, lambda i, s: (states.append(s), got.set()),
                                     lambda i, n, ok, err: results.append((n, ok, err)), port=fake.port)
            link.start()
            self.assertTrue(got.wait(5))
            s = states[-1]
            self.assertTrue(s.online)
            self.assertEqual((s.values["status"], s.values["battery"], s.values["filter"]), (6, 87, 88))
            got.clear()
            link.action("start")
            link.set("suction", 2)
            deadline = time.time() + 8
            while len(results) < 2 and time.time() < deadline:
                got.wait(0.2)
            self.assertEqual(results, [("start", True, ""), ("suction", True, "")])
            self.assertEqual(fake.props[(2, 1)], 1)
            self.assertEqual(fake.props[(2, 3)], 2)
            link.clean_rooms([(3, 2, 1, 4), (1, 1, 2, 4)])
            deadline = time.time() + 8
            while fake.rooms is None and time.time() < deadline:
                got.wait(0.2)
            self.assertEqual(fake.rooms[0], {"piid": 1, "value": 18})
            self.assertEqual(json.loads(fake.rooms[1]["value"]), {"selects": [[3, 2, 1, 4, 1], [1, 1, 2, 4, 2]]})
            fake.rooms = None
            link.clean_zones([(100, 200, 900, 1200, 1, 2, 4)])
            deadline = time.time() + 8
            while fake.rooms is None and time.time() < deadline:
                got.wait(0.2)
            self.assertEqual(fake.rooms[0], {"piid": 1, "value": 19})
            self.assertEqual(json.loads(fake.rooms[1]["value"]), {"areas": [[100, 200, 900, 1200, 1, 2, 4]]})
            fake.silent = True                     # aspirateur débranché
            got.clear()
            link.refresh()
            deadline = time.time() + 15
            while (not states or states[-1].online is not False) and time.time() < deadline:
                got.wait(0.2)
            self.assertIs(states[-1].online, False)
            self.assertEqual(states[-1].error, "timeout")
            link.stop()
        finally:
            fake.close()


if __name__ == "__main__":
    unittest.main()
