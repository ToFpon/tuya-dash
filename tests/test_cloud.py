"""Scènes et automatisations par l'OpenAPI Tuya, contre un faux serveur qui vérifie la signature."""

import json
import os
import stat
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, HERE)

from euryclee.backend import cloud as cl  # noqa: E402
from fake_cloud import FakeCloud, tinytuya_json  # noqa: E402


class RefreshDevicesTest(unittest.TestCase):
    """« Mettre à jour depuis le cloud » (demande de Tof) : la liste du devices.json comme le wizard de tinytuya."""

    def setUp(self):
        import sample
        self.sample = sample
        self.fake = FakeCloud()
        self.old = sample.devices()
        self.old[0]["ip"] = "192.168.0.38"
        creds = cl.Credentials.from_tinytuya(dict(tinytuya_json(), apiDeviceID=""))
        self.api = cl.TuyaCloud(creds, base=self.fake.base, devices=(sample.GW,))

    def tearDown(self):
        self.fake.close()

    def test_new_rekeyed_removed(self):
        from euryclee.backend import catalog
        sample = self.sample
        new = cl.refresh_devices(self.api, self.old)
        by = {d["id"]: d for d in new}
        self.assertNotIn(sample.dev_id_of("c-siren"), by, "retiré du compte : retiré de la liste")
        plug = by["newplug000000000000001"]
        self.assertEqual((plug["key"], plug["parent"], plug["node_id"]), ("cle-bureau-00001", sample.GW, "c-new"),
                         "nouvel appareil : clé, passerelle (la seule du compte), cid")
        self.assertEqual(plug["mapping"]["19"]["code"], "cur_power")
        self.assertEqual(plug["mapping"]["19"]["values"]["unit"], "W")
        self.assertEqual(by[sample.dev_id_of("c-light-2")]["key"], "nouvelleclef0001", "réappairé : nouvelle clé")
        self.assertEqual(by[sample.dev_id_of("c-light-2")]["mapping"], sample.LIGHT,
                         "mapping introuvable au cloud (2009) : l'ancien est gardé")
        self.assertEqual(by[sample.GW]["ip"], "192.168.0.38", "ce que le cloud ne redit pas est gardé")
        self.assertEqual(by[sample.dev_id_of("c-sw-1")]["parent"], sample.GW)
        self.assertTrue(by[sample.GW]["icon"].startswith("https://images."))
        self.assertEqual(sorted(set(self.fake.spec_calls)), sorted({"newplug000000000000001",
                                                                    sample.dev_id_of("c-light-2")}),
                         "mapping demandé seulement pour le nouveau et le réappairé")
        self.assertEqual(len(new), len(self.old))                        # +1 nouveau, -1 retiré
        devs = catalog.parse_devices(json.loads(json.dumps(new)))      # Euryclée relit le fichier écrit
        d = next(x for x in devs if x.id == "newplug000000000000001")
        self.assertEqual((d.tab, d.parent, d.cid), ("plugs", sample.GW, "c-new"))

    def test_empty_list_refused(self):
        self.fake.devices = []
        with self.assertRaises(cl.CloudError):
            cl.refresh_devices(self.api, self.old)


class CloudTest(unittest.TestCase):
    def setUp(self):
        self.fake = FakeCloud()
        self.api = cl.TuyaCloud(cl.Credentials.from_tinytuya(tinytuya_json()), base=self.fake.base)

    def tearDown(self):
        self.fake.close()

    def test_list_run_toggle(self):
        scenes = self.api.scenes()
        self.assertEqual([s.name for s in scenes], ["Soirée cinéma", "Tout éteindre"])
        autos = self.api.automations()
        self.assertEqual([(a.name, a.enabled) for a in autos],
                         [("Coucher du soleil", False), ("Porte ouverte → entrée", True)])
        self.assertEqual({x.home for x in scenes}, {"4242"})          # trouvées dans la 2e maison
        self.assertTrue(any("9999" in t for t in self.api.trace))      # diagnostic : maisons et réponses
        self.api.run_scene("s1", scenes[0].home)
        self.assertEqual(self.fake.triggered, ["s1"])
        self.api.set_automation("a2", True, "4242")
        self.assertTrue(dict((a.id, a.enabled) for a in self.api.automations())["a2"])

    def test_linked_devices(self):
        """Conditions et actions qui citent un appareil (formes de la vraie API, vues chez Tof)."""
        import sample
        door, porch, lamp = sample.dev_id_of("c-door-1"), sample.dev_id_of("c-sw-1"), sample.dev_id_of("c-light-1")
        items = self.api.scenes() + self.api.automations()
        by_door = cl.linked(door, items)
        self.assertEqual([(s.name, [(x.code, x.op, x.value) for x in t], a) for s, t, a in by_door],
                         [("Porte ouverte → entrée", [("switch", "==", True), ("dp:101", "==", True)], [])])
        by_lamp = cl.linked(lamp, items)
        self.assertEqual(sorted(s.name for s, _t, _a in by_lamp), ["Coucher du soleil", "Soirée cinéma"])
        cinema = next(a for s, _t, a in by_lamp if s.name == "Soirée cinéma")
        self.assertEqual([(x.code, x.value) for x in cinema], [("switch_led", True), ("bright_value", 505)])
        self.assertEqual([(x.code, x.value) for _s, _t, a in cl.linked(porch, items) for x in a],
                         [("switch_1", True), ("switch_2", "toggle")])
        self.assertEqual(cl.parse_conditions([{"entity_id": "timer", "entity_type": 6, "display": {"time": "16:00"}}]),
                         [])

    def test_token_renewed_once(self):
        self.api.scenes()
        self.fake.expire_token()                      # jeton de 2 h périmé
        self.assertEqual(len(self.api.scenes()), 2)

    def test_expired_trial(self):
        self.fake.expired = True
        with self.assertRaises(cl.CloudError) as cm:
            self.api.scenes()
        self.assertTrue(cm.exception.expired)

    def test_denied_is_not_expired(self):
        """Vu chez Tof : essai en service, mais l'API des scènes pas autorisée pour le projet (code 2884…)."""
        self.fake.denied = True
        with self.assertRaises(cl.CloudError) as cm:
            self.api.scenes()
        self.assertFalse(cm.exception.expired)
        self.assertTrue(cm.exception.denied)

    def test_bad_secret(self):
        creds = cl.Credentials.from_tinytuya(dict(tinytuya_json(), apiSecret="faux"))
        with self.assertRaises(cl.CloudError) as cm:
            cl.TuyaCloud(creds, base=self.fake.base).scenes()
        self.assertEqual(cm.exception.code, 1004)

    def test_network_down(self):
        base = self.fake.base
        self.fake.close()
        self.fake = FakeCloud()
        with self.assertRaises(cl.CloudError) as cm:
            cl.TuyaCloud(cl.Credentials.from_tinytuya(tinytuya_json()), base=base).scenes()
        self.assertEqual(cm.exception.code, "network")

    def test_empty_device_id(self):
        """Vu chez Tof : apiDeviceID vide dans son tinytuya.json → refusé ; l'uid vient d'un appareil du devices.json."""
        creds = cl.Credentials.from_tinytuya(dict(tinytuya_json(), apiDeviceID=""))
        self.assertIsNotNone(creds)
        api = cl.TuyaCloud(creds, base=self.fake.base, devices=("retire-du-compte", tinytuya_json()["apiDeviceID"]))
        self.assertEqual(len(api.scenes()), 2)
        with self.assertRaises(cl.CloudError):
            cl.TuyaCloud(creds, base=self.fake.base).scenes()           # ni apiDeviceID ni appareil

    def test_credentials_imported_privately(self):
        tmp = tempfile.mkdtemp()
        os.environ["XDG_CONFIG_HOME"] = tmp
        from euryclee.backend import store
        src = os.path.join(tmp, "tinytuya.json")
        with open(src, "w") as fh:
            json.dump(dict(tinytuya_json(), apiKeyExtra="x"), fh)
        store.import_cloud(src)
        self.assertEqual(stat.S_IMODE(os.stat(store.cloud_path()).st_mode), 0o600)
        self.assertEqual(store.cloud_credentials().key, tinytuya_json()["apiKey"])
        self.assertIsNone(cl.Credentials.from_tinytuya({"apiKey": "x"}))


if __name__ == "__main__":
    unittest.main()
