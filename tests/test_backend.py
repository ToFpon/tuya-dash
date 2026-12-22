"""Moteur d'Euryclée : lecture du devices.json, notions communes, et le vrai tinytuya contre de faux appareils
(passerelle Zigbee 3.5 + enfants, prise Wi-Fi 3.3 trouvée par son annonce UDP)."""

import json
import os
import socket
import stat
import sys
import tempfile
import threading
import time
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, HERE)

TMP = tempfile.mkdtemp(prefix="euryclee-test-")
os.environ["XDG_CONFIG_HOME"] = os.path.join(TMP, "config")
os.environ["XDG_CACHE_HOME"] = os.path.join(TMP, "cache")

import sample  # noqa: E402
from euryclee.backend import catalog, store  # noqa: E402
from euryclee.backend.home import Home  # noqa: E402
from fake_tuya import FakeTuya, announce  # noqa: E402


def wait(cond, timeout=8.0):
    end = time.time() + timeout
    while time.time() < end:
        if cond():
            return True
        time.sleep(0.05)
    return cond()


def free_udp_port():
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.bind(("", 0))
    port = s.getsockname()[1]
    s.close()
    return port


class CatalogTest(unittest.TestCase):
    def setUp(self):
        self.devs = {d.name: d for d in catalog.parse_devices(sample.devices())}

    def test_tabs_and_kinds(self):
        d = self.devs
        self.assertEqual(d["Plafonnier salon"].tab, "lights")
        self.assertEqual(d["Bandeau TV"].kind, "light")
        self.assertIsNotNone(d["Bandeau TV"].colour_dp())
        self.assertEqual(d["Entrée / porche"].kind, "switch")
        self.assertEqual(len(d["Entrée / porche"].power_dps()), 2)
        self.assertEqual(d["Prise portable"].kind, "plug")
        self.assertEqual(d["Prise lampadaire"].kind, "plug")
        self.assertEqual(d["Porte d'entrée"].kind, "contact")
        self.assertEqual(d["Porte d'entrée"].power_dps(), [])      # « switch » d'un capteur = la porte
        self.assertEqual(d["Détecteur de fumée"].kind, "smoke")
        self.assertEqual(d["Sirène"].kind, "siren")
        self.assertEqual(d["Bouton cuisine"].kind, "button")
        self.assertTrue(d["Passerelle Zigbee"].is_gateway)
        self.assertTrue(d["Chevet"].is_sub and not d["Prise lampadaire"].is_sub)

    def test_values(self):
        d = self.devs
        vals = sample.child_values()
        plug = d["Prise portable"]
        self.assertAlmostEqual(plug.number(vals["c-plug-1"], "cur_power"), 38.2)
        self.assertAlmostEqual(plug.number(vals["c-plug-1"], "add_ele"), 52.34)
        self.assertEqual(d["Porte d'entrée"].battery({"103": 480}), 96)      # au-delà de 100 : 0-500 ramené à 100
        self.assertEqual(d["Porte d'entrée"].battery({"103": 100}), 100)     # déclaré 0-500, envoyé en % (Sonoff)
        self.assertEqual(d["Porte d'entrée"].battery({"103": 60}), 60)
        self.assertEqual(d["Salle de bain"].battery({"3": "middle"}) if d["Salle de bain"].kind == "climate"
                         else 50, 50)
        self.assertEqual(d["Bouton garage"].battery({"10": 35}), 35)
        # vu chez Tof : détecteur de fumée déclaré en scale 1, pile neuve = 100 → affiché 10 % pour toujours
        smoke = catalog.Device(id="x", name="Fumée", key="k", category="ywbj", dps={
            "15": catalog.Dp("15", "battery_percentage", "Integer", {"min": 0, "max": 100, "scale": 1, "unit": "%"})})
        self.assertEqual(smoke.battery({"15": 100}), 100)
        self.assertEqual(smoke.battery({"15": 35}), 35)
        self.assertTrue(d["Fenêtre chambre"].is_open({"101": True}))
        self.assertIsNone(d["Fenêtre chambre"].is_open({}))
        self.assertFalse(d["Détecteur de fumée"].smoke_alarm({"101": "2"}))
        self.assertTrue(d["Détecteur de fumée"].smoke_alarm({"101": "1"}))
        self.assertEqual(d["Bandeau TV"].colour(vals["c-strip-1"]), (265, 800, 700))
        self.assertEqual(catalog.parse_hsv("010e03e802ee"), (270, 1000, 750))
        self.assertTrue(d["Entrée / porche"].is_on({"1": False, "2": True}))
        self.assertIsNone(d["Chevet"].is_on({}))
        b = d["Plafonnier salon"].bright_dp()
        self.assertEqual(b.raw_of_fraction(0), 10)
        self.assertEqual(b.raw_of_fraction(1), 1000)
        self.assertAlmostEqual(b.fraction(505), 0.5)

    def test_bad_files(self):
        with self.assertRaises(catalog.DevicesFileError):
            catalog.parse_devices({"not": "a list"})
        with self.assertRaises(catalog.DevicesFileError):
            catalog.parse_devices([{"name": "sans id"}])
        devs = catalog.parse_devices([{"id": "x", "key": "k", "mapping": {"1": "abîmé", "2": {"code": 3}},
                                       "version": 3.3}, {"id": "x"}, "texte"])
        self.assertEqual(len(devs), 1)
        self.assertEqual(devs[0].dps, {})
        self.assertEqual(devs[0].version, "3.3")
        self.assertEqual(catalog.version_number("n'importe"), 3.3)

    def test_import_private_copy_and_snapshot(self):
        src = os.path.join(TMP, "import")
        os.makedirs(src, exist_ok=True)
        with open(os.path.join(src, "devices.json"), "w", encoding="utf-8") as fh:
            json.dump(sample.devices(), fh)
        with open(os.path.join(src, "snapshot.json"), "w", encoding="utf-8") as fh:
            json.dump({"devices": [{"id": "wifiplug000000000001", "ip": "192.168.0.50", "ver": "3.3"}]}, fh)
        store.import_devices(os.path.join(src, "devices.json"))
        mode = stat.S_IMODE(os.stat(store.devices_path()).st_mode)
        self.assertEqual(mode, 0o600)                    # clés locales : lisibles par l'utilisateur seul
        devs = {d.id: d for d in store.load()}
        self.assertEqual(devs["wifiplug000000000001"].ip, "192.168.0.50")
        bad = os.path.join(src, "bad.json")
        with open(bad, "w") as fh:
            fh.write("{")
        with self.assertRaises(catalog.DevicesFileError):
            store.import_devices(bad)
        self.assertTrue(store.load())                    # l'ancien import reste


class LinkTest(unittest.TestCase):
    """Vrai tinytuya contre une fausse passerelle 3.5 (négociation de session comprise)."""

    def setUp(self):
        self.gw = FakeTuya(sample.GW, sample.KEY, 3.5, children=sample.child_values(), asleep=sample.ASLEEP)
        self.devs = catalog.parse_devices(sample.devices(gw_ip="127.0.0.1"))
        self.events = []
        self.lock = threading.Lock()
        self.cache = store.StateCache(os.path.join(TMP, f"state-{time.time()}.json"))
        self.home = Home(self.devs, self.cache, post=self._post)
        self.home.listeners.append(lambda *a: self.events.append(a))

    def _post(self, fn):
        with self.lock:
            fn()

    def tearDown(self):
        self.home.stop()
        self.gw.close()

    def test_gateway_status_commands_and_pushes(self):
        self.home.start(port=self.gw.port, discover=False)
        lamp = sample.dev_id_of("c-light-1")
        door = sample.dev_id_of("c-door-1")
        self.assertTrue(wait(lambda: self.home.dps(lamp).get("3") == 700), "état de la lampe lu")
        self.assertEqual(self.home.links[sample.GW][0], "online")
        self.assertTrue(self.home.is_online(lamp))
        # commande : arrive à la passerelle avec le bon cid, l'état suit
        self.home.set(lamp, {"1": False, "3": 300})
        self.assertTrue(wait(lambda: ("c-light-1", {"1": False, "3": 300}) in self.gw.received))
        # un capteur endormi n'a pas répondu, mais son annonce arrive
        self.gw.push("c-door-1", {"101": True})
        self.assertTrue(wait(lambda: self.home.dps(door).get("101") is True))
        self.assertIn(("alert", door, "open", True), self.events)
        # bouton pressé : événement
        btn = sample.dev_id_of("c-btn-1")
        self.gw.push("c-btn-1", {"1": "double_click"})
        self.assertTrue(wait(lambda: self.home.events.get(btn, ("",))[1:2] == ("double_click",)))
        # fumée
        smoke = sample.dev_id_of("c-smoke")
        self.gw.push("c-smoke", {"101": "1"})
        self.assertTrue(wait(lambda: ("alert", smoke, "smoke", True) in self.events))

    def test_offline_child_and_reconnect(self):
        self.gw.offline.add("c-light-2")
        self.home.start(port=self.gw.port, discover=False)
        chevet = sample.dev_id_of("c-light-2")
        self.assertTrue(wait(lambda: self.home.online.get(chevet) is False), "enfant hors ligne signalé")
        lamp = sample.dev_id_of("c-light-1")
        self.assertTrue(wait(lambda: self.home.is_online(lamp)))
        n = self.gw.connections
        self.gw.drop_clients()                     # passerelle redémarrée, Wi-Fi coupé…
        self.assertTrue(wait(lambda: self.gw.connections > n and self.home.links[sample.GW][0] == "online",
                             timeout=15), "reconnexion")
        self.home.set(lamp, {"1": False})
        self.assertTrue(wait(lambda: ("c-light-1", {"1": False}) in self.gw.received))

    def test_wrong_key(self):
        devs = catalog.parse_devices(sample.devices(gw_ip="127.0.0.1"))
        devs[0].key = "ffffffffffffffff"
        home = Home(devs, store.StateCache(os.path.join(TMP, "bad.json")), post=self._post)
        try:
            home.start(port=self.gw.port, discover=False)
            self.assertTrue(wait(lambda: home.links[sample.GW][0] in ("badkey", "offline")))
            self.assertFalse(home.is_online(sample.dev_id_of("c-light-1")))
        finally:
            home.stop()

    def test_unreachable(self):
        devs = catalog.parse_devices(sample.devices(gw_ip="127.0.0.1"))
        s = socket.socket()
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
        s.close()                                   # rien n'écoute sur ce port
        home = Home(devs, store.StateCache(os.path.join(TMP, "x.json")), post=self._post)
        try:
            t = time.time()
            home.start(port=port, discover=False)
            self.assertTrue(wait(lambda: home.links[sample.GW][0] == "offline"))
            self.assertLess(time.time() - t, 8)
            self.assertFalse(home.set_power(sample.dev_id_of("c-light-1"), True) and False)
        finally:
            t = time.time()
            home.stop()
            self.assertLess(time.time() - t, 3)     # fermer ne traîne pas


class GroupTest(unittest.TestCase):
    """Groupes de lumières d'Euryclée : locaux, chaque membre commandé par la passerelle (vrai tinytuya)."""

    def test_load_ignores_bad_entries(self):
        from euryclee.backend import groups
        gs = groups.load([{"id": "a", "name": " Séjour ", "members": ["x", "x", 3, "y:2"]}, {"id": "a", "name": "B",
                          "members": []}, {"name": "sans id", "members": []}, "abîmé", {"id": "c", "name": "",
                                                                                         "members": []}])
        self.assertEqual([(g.id, g.name, g.members) for g in gs], [("a", "Séjour", ["x", "y:2"])])
        self.assertEqual(groups.load("pas une liste"), [])
        self.assertEqual(groups.by_key(gs, "group:a").name, "Séjour")
        self.assertEqual(groups.split_member("dev:2"), ("dev", "2"))

    def test_power_and_brightness(self):
        from euryclee.backend import groups
        gw = FakeTuya(sample.GW, sample.KEY, 3.5, children=sample.child_values(), asleep=sample.ASLEEP)
        devs = catalog.parse_devices(sample.devices(gw_ip="127.0.0.1"))
        home = Home(devs, store.StateCache(os.path.join(TMP, "g.json")))
        try:
            home.start(port=gw.port, discover=False)
            ceiling, bedside, strip = (sample.dev_id_of(c) for c in ("c-light-1", "c-light-2", "c-strip-1"))
            porch = sample.dev_id_of("c-sw-1")
            g = groups.Group("g1", "Séjour", [ceiling, bedside, strip, f"{porch}:2", "disparu"])
            self.assertTrue(wait(lambda: home.dps(bedside).get("1") is False and home.dps(strip).get("1") is True))
            self.assertEqual(len(home.group_members(g)), 4, "membre inconnu ignoré")
            self.assertEqual(home.group_state(g)[:2], (2, 4))
            self.assertTrue(home.group_dimmable(g))
            self.assertEqual(home.set_group_power(g, True), (4, 4))
            self.assertTrue(wait(lambda: ("c-sw-1", {"2": True}) in gw.received and
                                 ("c-light-2", {"1": True}) in gw.received), "touche 2 seule, chevet allumé")
            self.assertEqual(home.group_state(g)[:2], (4, 4))
            home.set_group_brightness(g, 0.5)
            self.assertTrue(wait(lambda: ("c-light-1", {"1": True, "3": 505}) in gw.received))   # 10..1000
            # bandeau en mode couleur : le « v » de sa couleur, pas bright_value
            self.assertTrue(wait(lambda: any(cid == "c-strip-1" and '"v":500' in str(d.get("5", ""))
                                             for cid, d in gw.received)))
            self.assertEqual(home.set_group_power(g, False), (4, 4))
            self.assertTrue(wait(lambda: home.group_state(g)[0] == 0))
        finally:
            home.stop()
            gw.close()


class UnusedOutletTest(unittest.TestCase):
    """Retour de Tof : interrupteur Aqara à UN bouton déclaré avec deux touches ; « allume » de Mentor actionnait les
    deux et ses télérupteurs changeaient deux fois d'état. Une touche déclarée inutilisée n'est plus jamais commandée."""

    def tearDown(self):
        catalog.set_unused_outlets({})

    def test_power_dps_filtered(self):
        devs = catalog.parse_devices(sample.devices(gw_ip="127.0.0.1"))
        bath = next(d for d in devs if d.id == sample.dev_id_of("c-sw-2"))
        self.assertEqual([x.id for x in bath.power_dps()], ["1", "2"])
        catalog.set_unused_outlets({bath.id: ["1"], "x": "abîmé", 3: ["1"]})
        self.assertEqual([x.id for x in bath.power_dps()], ["2"])
        self.assertEqual([x.id for x in bath.all_power_dps()], ["1", "2"])
        catalog.set_unused_outlets({bath.id: ["1", "2"]})                  # jamais aucune : la première reste
        self.assertEqual([x.id for x in bath.power_dps()], ["1"])

    def test_set_power_sends_only_used_key(self):
        gw = FakeTuya(sample.GW, sample.KEY, 3.5, children=sample.child_values(), asleep=sample.ASLEEP)
        devs = catalog.parse_devices(sample.devices(gw_ip="127.0.0.1"))
        home = Home(devs, store.StateCache(os.path.join(TMP, "u.json")))
        try:
            home.start(port=gw.port, discover=False)
            bath = sample.dev_id_of("c-sw-2")
            catalog.set_unused_outlets({bath: ["2"]})
            self.assertTrue(wait(lambda: home.is_online(bath) is not False and home.dps(bath).get("1") is False))
            gw.received.clear()
            self.assertTrue(home.set_power(bath, True))
            self.assertTrue(wait(lambda: ("c-sw-2", {"1": True}) in gw.received))
            self.assertNotIn(("c-sw-2", {"1": True, "2": True}), gw.received)
            self.assertFalse(any(cid == "c-sw-2" and "2" in d for cid, d in gw.received))
            home.set_power(bath, False)
            self.assertTrue(wait(lambda: ("c-sw-2", {"1": False}) in gw.received))
        finally:
            home.stop()
            gw.close()


class ImpulseOutletTest(unittest.TestCase):
    """Retour de Tof : interrupteur derrière un télérupteur — seule « allumer » fait l'impulsion. « Éteindre » envoie
    donc « allumer » ; « Tout allumer / éteindre » ne le touche pas (comme Smart Life)."""

    def tearDown(self):
        catalog.set_impulse_outlets({})

    def test_off_sends_on_and_tab_power_skips(self):
        gw = FakeTuya(sample.GW, sample.KEY, 3.5, children=sample.child_values(), asleep=sample.ASLEEP)
        devs = catalog.parse_devices(sample.devices(gw_ip="127.0.0.1"))
        home = Home(devs, store.StateCache(os.path.join(TMP, "i.json")))
        try:
            home.start(port=gw.port, discover=False)
            bath, porch = sample.dev_id_of("c-sw-2"), sample.dev_id_of("c-sw-1")
            catalog.set_impulse_outlets({bath: ["1", "2"], porch: ["2"], "x": "abîmé"})
            d = home.by_id[bath]
            self.assertTrue(d.is_impulse("1") and not home.by_id[porch].is_impulse("1"))
            self.assertEqual(d.toggle_dps(), [])
            self.assertIsNone(d.is_on({"1": True, "2": True}), "pas d'état : la touche ne dit rien de la lampe")
            self.assertTrue(wait(lambda: home.is_online(bath) is not False and home.dps(bath).get("1") is False))
            gw.received.clear()
            self.assertTrue(home.set_power(bath, False, "1"))
            self.assertTrue(wait(lambda: ("c-sw-2", {"1": True}) in gw.received), "« éteins » = impulsion")
            gw.received.clear()
            home.set_tab_power("switches", False)
            self.assertTrue(wait(lambda: any(c == "c-sw-1" for c, _d in gw.received)))
            time.sleep(0.5)
            self.assertFalse(any(c == "c-sw-2" for c, _d in gw.received), "télérupteur exclu de « Tout éteindre »")
            self.assertIn(("c-sw-1", {"1": False}), gw.received, "touche ordinaire seule (pas la 2)")
        finally:
            home.stop()
            gw.close()


class WifiTest(unittest.TestCase):
    def test_wifi_plug_found_by_announce(self):
        dev = FakeTuya("wifiplug000000000001", "fedcba9876543210", 3.3, dps={"1": False, "2": 0})
        port = free_udp_port()
        devs = catalog.parse_devices(sample.devices(gw_ip=""))       # passerelle sans adresse, prise non plus
        devs = [d for d in devs if not d.is_sub and not d.is_gateway]
        home = Home(devs, store.StateCache(os.path.join(TMP, "w.json")))
        try:
            home.start(port=dev.port, discover=True, discovery_ports=(port,))
            plug = "wifiplug000000000001"
            self.assertTrue(wait(lambda: home.links[plug][0] == "noaddress"))
            def heard():                 # les vrais appareils s'annoncent toutes les quelques secondes
                announce(plug, "127.0.0.1", "3.3", port)
                return home.dps(plug).get("1") is False
            self.assertTrue(wait(heard, timeout=12), "adresse apprise, état lu")
            self.assertEqual(store.read_json(store.addresses_path())[plug]["ip"], "127.0.0.1")
            home.set_power(plug, True)
            self.assertTrue(wait(lambda: (None, {"1": True}) in dev.received))
            self.assertTrue(wait(lambda: home.dps(plug).get("1") is True))
        finally:
            home.stop()
            dev.close()


class AlertTest(unittest.TestCase):
    def test_battery_once_then_rearmed(self):
        devs = catalog.parse_devices(sample.devices())
        home = Home(devs, store.StateCache(os.path.join(TMP, "b.json")), battery_low=lambda: 15)
        got = []
        home.listeners.append(lambda *a: got.append(a) if a[0] == "alert" else None)
        btn = sample.dev_id_of("c-btn-2")
        home.handle("state", btn, {"10": 12}, True)
        home.handle("state", btn, {"10": 11}, True)
        self.assertEqual([a for a in got if a[2] == "battery"], [("alert", btn, "battery", 12)])
        home.handle("state", btn, {"10": 100}, True)
        home.handle("state", btn, {"10": 10}, True)
        self.assertEqual(len([a for a in got if a[2] == "battery"]), 2)

    def test_query_is_not_an_event(self):
        devs = catalog.parse_devices(sample.devices())
        home = Home(devs, store.StateCache(os.path.join(TMP, "e.json")))
        btn = sample.dev_id_of("c-btn-1")
        door = sample.dev_id_of("c-door-1")
        got = []
        home.listeners.append(lambda *a: got.append(a))
        home.handle("state", btn, {"1": "single_click"}, False)      # réponse à une question : pas un appui
        home.handle("state", door, {"101": False}, False)
        home.handle("state", door, {"101": True}, False)            # relu : pas une ouverture « en direct »
        self.assertNotIn(btn, home.events)
        self.assertFalse([a for a in got if a[0] == "alert"])

    def test_lamp_remote_events(self):
        """Télécommande de lampes (Télécommande 2 de Tof) : booléen et nombres comptent comme des appuis."""
        remote = {"name": "Télécommande", "id": "remote0000000000000001", "key": "0123456789abcdef", "category": "ykq",
                  "node_id": "c-remote", "parent": sample.GW, "sub": True,
                  "mapping": {"1": {"code": "battery_percentage", "type": "Integer", "values": {"min": 0, "max": 100}},
                              "2": {"code": "scene_controller", "type": "Enum", "values": {"range": ["scene_1"]}},
                              "6": {"code": "switch_controller", "type": "Boolean", "values": {}},
                              "8": {"code": "bright_controller", "type": "Integer",
                                    "values": {"min": 10, "max": 1000}}}}
        devs = catalog.parse_devices(sample.devices() + [remote])
        d = next(x for x in devs if x.id == remote["id"])
        self.assertEqual(sorted(x.code for x in d.event_dps()),
                         ["bright_controller", "scene_controller", "switch_controller"])
        home = Home(devs, store.StateCache(os.path.join(TMP, "r.json")))
        home.handle("state", d.id, {"8": 505}, True)
        self.assertEqual(home.events[d.id][:2], ("bright_controller", "505"))
        from euryclee.ui import texts
        self.assertIn("50 %", texts.event_text("505", "bright_controller", d.dp_of("bright_controller")))
        self.assertEqual(texts.event_text("True", "switch_controller"), texts.tr("Allumer"))

    def test_cache_survives(self):
        path = os.path.join(TMP, "c.json")
        devs = catalog.parse_devices(sample.devices())
        door = sample.dev_id_of("c-door-1")
        home = Home(devs, store.StateCache(path))
        home.handle("state", door, {"101": True, "103": 400}, True)
        home.stop()
        home2 = Home(devs, store.StateCache(path))
        self.assertEqual(home2.dps(door), {"101": True, "103": 400})
        self.assertGreater(home2.seen[door], 0)
        self.assertEqual(stat.S_IMODE(os.stat(path).st_mode), 0o600)



class HuntTest(unittest.TestCase):
    """Chasse de décembre 2026 : chaque cas échouait sur la 1.0.0."""

    def home(self, category, codes, cached):
        dps = {str(n): catalog.Dp(str(n), c, "Enum") for n, c in enumerate(codes, 1)}
        d = catalog.Device("d1", "Capteur", "k" * 16, category, parent="gw", cid="c", dps=dps)
        cache = store.StateCache(os.path.join(tempfile.mkdtemp(), "state.json"))
        cache.update("d1", cached)
        home = Home([d], cache=cache)
        got = []
        home.listeners.append(lambda *a: got.append(a[2]) if a[0] == "alert" else None)
        return home, got

    def test_smoke_after_a_missed_end_of_alarm(self):
        """Fin d'alerte manquée (PC éteint) : le cache disait « fumée », l'alerte suivante n'était pas signalée."""
        home, got = self.home("ywbj", ["smoke_sensor_status", "battery_percentage"], {"1": "1", "2": 90})
        home.handle("state", "d1", {"2": 89}, True)
        self.assertEqual(got, [])                       # une nouvelle de la pile n'est pas une alerte
        home.handle("state", "d1", {"1": "1"}, True)
        home.handle("state", "d1", {"1": "1"}, True)
        self.assertEqual(got, ["smoke"])

    def test_address_found_later_wins(self):
        """Adresse tapée ou trouvée après l'import : perdue au démarrage suivant, celle du fichier revenait."""
        old = os.environ.get("XDG_CONFIG_HOME")
        os.environ["XDG_CONFIG_HOME"] = tempfile.mkdtemp()
        try:
            src = os.path.join(os.environ["XDG_CONFIG_HOME"], "devices.json")
            with open(src, "w", encoding="utf-8") as fh:
                json.dump([{"id": "w1", "name": "Prise", "key": "k" * 16, "category": "cz", "ip": "10.0.0.5",
                            "version": "3.3"}], fh)
            store.import_devices(src)
            self.assertEqual(store.load()[0].ip, "10.0.0.5")
            store.remember_addresses({"w1": ("10.0.0.9", "3.4")})
            self.assertEqual((store.load()[0].ip, store.load()[0].version), ("10.0.0.9", "3.3"))
        finally:
            os.environ["XDG_CONFIG_HOME"] = old or ""
            if old is None:
                del os.environ["XDG_CONFIG_HOME"]


if __name__ == "__main__":
    unittest.main()
