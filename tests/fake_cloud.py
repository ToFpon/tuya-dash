"""Faux serveur de l'OpenAPI Tuya (tests) : vérifie la SIGNATURE des requêtes comme le vrai, sert une maison, des
scènes et des automatisations. `expired = True` : réponses de l'essai expiré ; `expire_token()` : jeton périmé."""

from __future__ import annotations

import hashlib
import hmac
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import sample

KEY, SECRET, DEVICE, UID, HOME = "testkey0123", "testsecret456789", "gwdemo0000000000000001", "eu123uid", "4242"


class FakeCloud:
    def __init__(self):
        self.token = "tok-1"
        self.expired = False
        self.denied = False
        self.calls: list = []
        self.triggered: list = []
        # formes vues chez Tof (tools/automations.py) : conditions entity_type 1 (DP), 13 (expr), 16 (soleil)
        door, porch, lamp = sample.dev_id_of("c-door-1"), sample.dev_id_of("c-sw-1"), sample.dev_id_of("c-light-1")
        self.scenes = [{"scene_id": "s1", "name": "Soirée cinéma", "enabled": True, "actions": [
                           {"entity_id": lamp, "action_executor": "dpIssue",
                            "executor_property": {"switch_led": True, "bright_value": 505}},
                           {"entity_id": "delay", "action_executor": "delay",
                            "executor_property": {"minutes": "0", "seconds": "5"}}]},
                       {"scene_id": "s2", "name": "Tout éteindre", "enabled": True}]
        self.automations = [
            {"automation_id": "a1", "name": "Porte ouverte → entrée", "enabled": True,
             "conditions": [{"display": {"code": "switch", "operator": "==", "value": True}, "entity_id": door,
                             "entity_type": 1, "order_num": 1},
                            {"display": {"expr": [[[["$dp101", "==", True], "condCalculate", "$calObj"], "==", True]]},
                             "entity_id": door, "entity_type": 13, "order_num": 2}],
             "actions": [{"entity_id": porch, "action_executor": "dpIssue", "executor_property": {"switch_1": True}},
                         {"entity_id": "delay", "action_executor": "delay",
                          "executor_property": {"minutes": "0", "seconds": "1"}},
                         {"entity_id": porch, "action_executor": "toggle", "executor_property": {"switch_2": "toggle"}},
                         {"entity_id": "13259233", "action_executor": "deviceGroupDpIssue",
                          "executor_property": {"switch_led": True}},
                         {"action_executor": "appPushTrigger"}]},
            {"automation_id": "a2", "name": "Coucher du soleil", "enabled": False,
             "conditions": [{"display": {"expr": [{"type": "sunset", "sunset": 10}]}, "entity_id": "sunsetriseTimer",
                             "entity_type": 16, "order_num": 1}],
             "actions": [{"entity_id": lamp, "action_executor": "dpIssue", "executor_property": {"switch_led": True}}]}]
        # liste des appareils (« Mettre à jour depuis le cloud ») : ceux de sample.py + une nouvelle prise, en DEUX
        # pages ; le chevet a été réappairé (clé changée), la sirène n'est plus dans le compte
        self.devices = []
        for d in sample.devices():
            if d["id"] == sample.dev_id_of("c-siren"):
                continue
            e = {"id": d["id"], "name": d["name"], "local_key": d["key"], "category": d["category"],
                 "product_id": "p-" + d["category"], "product_name": d["product_name"], "sub": d.get("sub", False),
                 "icon": "smart/icon/x.png", "uuid": "u" + d["id"][:6]}
            if d.get("node_id"):
                e.update(node_id=d["node_id"], gateway_id=d["parent"])
            if d["id"] == sample.dev_id_of("c-light-2"):
                e["local_key"] = "nouvelleclef0001"
            self.devices.append(e)
        self.devices.append({"id": "newplug000000000000001", "name": "Prise bureau", "local_key": "cle-bureau-00001",
                             "category": "cz", "product_id": "p-new", "product_name": "Prise", "sub": True,
                             "node_id": "c-new", "icon": "smart/icon/p.png"})
        self.specs = {"p-new": {"category": "cz", "functions": [
            {"code": "switch_1", "dp_id": 1, "type": "Boolean", "values": "{}"}], "status": [
            {"code": "switch_1", "dp_id": 1, "type": "Boolean", "values": "{}"},
            {"code": "cur_power", "dp_id": 19, "type": "Integer",
             "values": '{"unit":"W","min":0,"max":50000,"scale":1,"step":1}'}]}}
        self.spec_calls: list = []
        handler = self._handler()
        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        self.base = f"http://127.0.0.1:{self.srv.server_address[1]}"
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def close(self):
        self.srv.shutdown()
        self.srv.server_close()

    def expire_token(self):
        self.token = self.token + "x"

    def _handler(self):
        cloud = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass

            def _answer(self, obj):
                raw = json.dumps(obj).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def _do(self, method):
                n = int(self.headers.get("Content-Length") or 0)
                body = self.rfile.read(n).decode() if n else ""
                cloud.calls.append((method, self.path))
                token = self.headers.get("access_token") or ""
                t = self.headers.get("t", "")
                payload = KEY + token + t + method + "\n" + hashlib.sha256(body.encode()).hexdigest() + "\n\n" + self.path
                want = hmac.new(SECRET.encode(), payload.encode(), hashlib.sha256).hexdigest().upper()
                if self.headers.get("client_id") != KEY or self.headers.get("sign") != want:
                    return self._answer({"success": False, "code": 1004, "msg": "sign invalid"})
                if self.path.startswith("/v1.0/token"):
                    return self._answer({"success": True, "result": {"access_token": cloud.token, "expire_time": 7200}})
                if token != cloud.token:
                    return self._answer({"success": False, "code": 1010, "msg": "token invalid"})
                if cloud.denied and "/scenes" in self.path or cloud.denied and "/automations" in self.path:
                    return self._answer({"success": False, "code": 28841004,
                                         "msg": "No permissions. This project is not authorized to call this API."})
                if cloud.expired:
                    return self._answer({"success": False, "code": 28841004,
                                         "msg": "No permissions. Your subscription to cloud development plan has expired."})
                p = self.path
                if p == f"/v1.0/devices/{DEVICE}":
                    return self._answer({"success": True, "result": {"uid": UID, "id": DEVICE}})
                if p.startswith("/v1.3/iot-03/devices?"):
                    from urllib.parse import parse_qs
                    q = {k: v[0] for k, v in parse_qs(p.split("?", 1)[1]).items()}
                    if q.get("source_id") != UID or q.get("source_type") != "tuyaUser":
                        return self._answer({"success": False, "code": 1109, "msg": "param is illegal"})
                    start = int(q.get("last_row_key", "0"))
                    page = cloud.devices[start:start + 12]
                    more = start + 12 < len(cloud.devices)
                    return self._answer({"success": True, "result": {
                        "list": page, "has_more": more, "last_row_key": str(start + 12) if more else ""}})
                if p.startswith("/v1.1/devices/") and p.endswith("/specifications"):
                    did = p.split("/")[3]
                    cloud.spec_calls.append(did)
                    dev = next((d for d in cloud.devices if d["id"] == did), None)
                    spec = cloud.specs.get(dev["product_id"]) if dev else None
                    if spec is None:
                        return self._answer({"success": False, "code": 2009, "msg": "not support this device"})
                    return self._answer({"success": True, "result": spec})
                if p == f"/v1.0/users/{UID}/homes":
                    # vu chez Tof : liste vide → les scènes sont peut-être dans une AUTRE maison que la première
                    return self._answer({"success": True, "result": [{"home_id": 9999, "name": "Vide"},
                                                                     {"home_id": int(HOME), "name": "Maison"}]})
                if p in ("/v1.1/homes/9999/scenes", "/v1.1/homes/9999/automations"):
                    return self._answer({"success": True, "result": []})
                if p == f"/v1.1/homes/{HOME}/scenes":
                    return self._answer({"success": True, "result": cloud.scenes})
                if p == f"/v1.1/homes/{HOME}/automations":
                    return self._answer({"success": True, "result": cloud.automations})
                if p.startswith(f"/v1.0/homes/{HOME}/scenes/") and p.endswith("/trigger") and method == "POST":
                    cloud.triggered.append(p.split("/")[-2])
                    return self._answer({"success": True, "result": True})
                if p.startswith(f"/v1.0/homes/{HOME}/automations/") and method == "PUT":
                    aid, action = p.split("/")[-3], p.split("/")[-1]
                    for a in cloud.automations:
                        if a["automation_id"] == aid:
                            a["enabled"] = action == "enable"
                    return self._answer({"success": True, "result": True})
                return self._answer({"success": False, "code": 1108, "msg": "uri path invalid"})

            def do_GET(self):
                self._do("GET")

            def do_POST(self):
                self._do("POST")

            def do_PUT(self):
                self._do("PUT")
        return H


def tinytuya_json() -> dict:
    return {"apiKey": KEY, "apiSecret": SECRET, "apiRegion": "eu", "apiDeviceID": DEVICE}
