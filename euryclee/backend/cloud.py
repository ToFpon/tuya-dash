"""Scènes et automatisations par le CLOUD de Tuya (seule exception au « tout en local », choix de Tof) : lister les
scènes (« Appuyer pour exécuter ») et les lancer, lister les automatisations et les activer ou les couper. Rien
d'autre ne passe par Internet ; sans réseau ou sans clés, le reste d'Euryclée ne change pas.

Clés : le tinytuya.json écrit par `python3 -m tinytuya wizard` (apiKey, apiSecret, apiRegion, apiDeviceID), copié
en privé à l'import. Signature des requêtes : celle de l'OpenAPI Tuya (HMAC-SHA256, algorithme de 2021, comme
tinytuya), par urllib : pas de python3-requests. Sans GTK ; appelé depuis un fil.

Points d'entrée (doc Tuya « Scene Automation », groupe « Smart Home Scene Linkage (Legacy) ») :
  GET  /v1.0/token?grant_type=1                         jeton
  GET  /v1.0/devices/{apiDeviceID}                       uid du compte (comme tinytuya)
  GET  /v1.0/users/{uid}/homes                           maisons
  GET  /v1.1/homes/{home}/scenes (repli /v1.0/…)         scènes
  POST /v1.0/homes/{home}/scenes/{id}/trigger            lancer
  GET  /v1.1/homes/{home}/automations (repli /v1.0/…)    automatisations
  PUT  /v1.0/homes/{home}/automations/{id}/actions/enable | disable
"""

from __future__ import annotations

import hashlib
import hmac
import json
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Optional

REGIONS = {
    "cn": "openapi.tuyacn.com", "us": "openapi.tuyaus.com", "us-e": "openapi-ueaz.tuyaus.com",
    "eu": "openapi.tuyaeu.com", "eu-w": "openapi-weaz.tuyaeu.com", "in": "openapi.tuyain.com",
    "sg": "openapi-sg.iotbing.com",
}
TIMEOUT = 12
# Vu chez Tof (essai IoT Core en service jusqu'en 2027) : un code 2884xxxx était pris pour « essai expiré ». Ces
# codes couvrent tous les refus d'autorisation (API non autorisée pour le projet, service non souscrit…) : seul le
# MESSAGE de Tuya dit si l'essai a expiré.
TOKEN_CODES = {1010, 1011}                           # jeton expiré ou invalide


class CloudError(Exception):
    def __init__(self, code, msg: str = "", path: str = ""):
        super().__init__(f"{code}: {msg}")
        self.code = code
        self.msg = msg
        self.path = path                  # requête refusée (diagnostic : quel service manque au projet)

    @property
    def expired(self) -> bool:
        return "expire" in self.msg.lower()

    @property
    def denied(self) -> bool:
        """Refus d'autorisation (API ou service non autorisé pour le projet iot.tuya.com)."""
        m = self.msg.lower()
        return not self.expired and (str(self.code).startswith("2884") or "permission" in m or "not authorized" in m
                                     or "subscribe" in m or self.code == 1106)


@dataclass
class Credentials:
    key: str
    secret: str
    region: str
    device_id: str

    @classmethod
    def from_tinytuya(cls, data) -> Optional["Credentials"]:
        """apiDeviceID peut être vide (vu chez Tof : le wizard le laisse vide si on ne le donne pas) : n'importe quel
        appareil du compte sert alors à trouver l'uid (`TuyaCloud(devices=…)`)."""
        if not isinstance(data, dict):
            return None
        vals = [data.get(k) for k in ("apiKey", "apiSecret", "apiRegion")]
        if not all(isinstance(v, str) and v.strip() for v in vals):
            return None
        dev = data.get("apiDeviceID")
        dev = dev.strip() if isinstance(dev, str) and dev.strip() not in ("", "scan") else ""
        return cls(*(v.strip() for v in vals), dev)


@dataclass
class Scene:
    id: str
    name: str
    enabled: bool = True
    automation: bool = False
    home: str = ""                    # maison du compte (un compte Smart Life peut en avoir plusieurs)


class TuyaCloud:
    def __init__(self, creds: Credentials, base: Optional[str] = None, devices: tuple = ()):
        self.creds = creds
        self.devices = tuple(d for d in devices if d)          # identifiants du devices.json (repli pour l'uid)
        host = REGIONS.get(creds.region.lower(), REGIONS["eu"])
        self.base = base or f"https://{host}"            # tests : http://127.0.0.1:port
        self.token: Optional[str] = None
        self.uid: Optional[str] = None
        self.home: Optional[str] = None
        self.homes_list: list[tuple[str, str]] = []      # (id, nom) de toutes les maisons du compte
        self.trace: list[str] = []                       # diagnostic : « GET … → 3 éléments »

    # ------------------------------------------------ requêtes signées
    def _sign(self, method: str, path: str, body: str, t: str, with_token: bool) -> str:
        payload = self.creds.key + (self.token if with_token and self.token else "") + t
        payload += (method + "\n" + hashlib.sha256(body.encode()).hexdigest() + "\n" + "\n" + path)
        return hmac.new(self.creds.secret.encode(), payload.encode(), hashlib.sha256).hexdigest().upper()

    def _raw(self, method: str, path: str, post=None, with_token: bool = True):
        body = json.dumps(post, separators=(",", ":")) if post is not None else ""
        t = str(int(time.time() * 1000))
        headers = {"client_id": self.creds.key, "t": t, "sign_method": "HMAC-SHA256",
                   "sign": self._sign(method, path, body, t, with_token)}
        if with_token and self.token:
            headers["access_token"] = self.token
        if post is not None:
            headers["Content-Type"] = "application/json"
        req = urllib.request.Request(self.base + path, data=body.encode() if post is not None else None,
                                     headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
                raw = resp.read(4 * 1024 * 1024)
        except urllib.error.HTTPError as e:
            raw = e.read(65536)
        except (urllib.error.URLError, OSError) as e:
            raise CloudError("network", str(getattr(e, "reason", e))) from None
        try:
            data = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            raise CloudError("response", raw[:200].decode("utf-8", "replace")) from None
        if not isinstance(data, dict):
            raise CloudError("response", "not an object")
        return data

    def _token(self):
        data = self._raw("GET", "/v1.0/token?grant_type=1", with_token=False)
        if not data.get("success"):
            raise CloudError(data.get("code", "token"), str(data.get("msg", "")))
        self.token = (data.get("result") or {}).get("access_token")
        if not self.token:
            raise CloudError("token", "no access_token")

    def call(self, method: str, path: str, post=None):
        if self.token is None:
            self._token()
        data = self._raw(method, path, post)
        if not data.get("success") and data.get("code") in TOKEN_CODES:
            self._token()                               # jeton périmé (2 h) : un seul nouvel essai
            data = self._raw(method, path, post)
        if not data.get("success"):
            raise CloudError(data.get("code", "error"), str(data.get("msg", "")), f"{method} {path.split('?')[0]}")
        return data.get("result")

    # ------------------------------------------------ maison, scènes, automatisations
    def home_id(self) -> str:
        if self.home:
            return self.home
        if self.uid is None:
            candidates = ([self.creds.device_id] if self.creds.device_id else []) + \
                [d for d in self.devices if d != self.creds.device_id]
            last = None
            for dev_id in candidates[:5]:                 # un appareil retiré du compte : le suivant
                try:
                    dev = self.call("GET", f"/v1.0/devices/{dev_id}") or {}
                except CloudError as e:
                    if e.expired or e.code in ("network", 1004):
                        raise
                    last = e
                    continue
                self.uid = dev.get("uid") if isinstance(dev, dict) else None
                if self.uid:
                    break
            if not self.uid:
                raise last or CloudError("uid", "no device to find the account (apiDeviceID)")
        homes = self.call("GET", f"/v1.0/users/{self.uid}/homes") or []
        if not isinstance(homes, list) or not homes:
            raise CloudError("home", "no home")
        self.homes_list = [(str(h.get("home_id") or h.get("id")), str(h.get("name") or ""))
                           for h in homes if isinstance(h, dict) and (h.get("home_id") or h.get("id"))]
        self.trace = [f"homes → {', '.join(f'{i} « {n} »' for i, n in self.homes_list)}"]
        self.home = self.homes_list[0][0]
        return self.home

    def all_homes(self) -> list[str]:
        """Toutes les maisons : les scènes de Tof pouvaient être dans une autre que la première (liste vide)."""
        self.home_id()
        return [h for h, _ in self.homes_list] or [self.home]

    def _list(self, kind: str, home: str):
        try:                                             # doc « Scene Automation » : v1.1 ; repli v1.0
            path = f"/v1.1/homes/{home}/{kind}"
            result = self.call("GET", path)
        except CloudError as e:
            if e.expired or e.code == "network":
                raise
            path = f"/v1.0/homes/{home}/{kind}"
            result = self.call("GET", path)
        items = self._items(result)
        shape = type(result).__name__ if not isinstance(result, dict) else "dict{" + ",".join(sorted(result)) + "}"
        self.trace.append(f"GET {path} → {len(items)} ({shape})")
        return items

    @staticmethod
    def _items(result) -> list:
        if isinstance(result, dict):
            for key in ("list", "scenes", "automations", "data"):
                if isinstance(result.get(key), list):
                    return result[key]
            return []
        return result if isinstance(result, list) else []

    def scenes(self) -> list[Scene]:
        out = []
        for home in self.all_homes():
            for s in self._list("scenes", home):
                if isinstance(s, dict):
                    sid = s.get("scene_id") or s.get("id")
                    if sid:
                        out.append(Scene(str(sid), str(s.get("name") or sid), s.get("enabled", True) is not False,
                                         home=home))
        return sorted(out, key=lambda x: x.name.casefold())

    def automations(self) -> list[Scene]:
        out = []
        for home in self.all_homes():
            for s in self._list("automations", home):
                if isinstance(s, dict):
                    sid = s.get("automation_id") or s.get("id")
                    if sid:
                        out.append(Scene(str(sid), str(s.get("name") or sid), bool(s.get("enabled", True)), True,
                                         home=home))
        return sorted(out, key=lambda x: x.name.casefold())

    def run_scene(self, scene_id: str, home: str = ""):
        self.call("POST", f"/v1.0/homes/{home or self.home_id()}/scenes/{scene_id}/trigger", {})

    def set_automation(self, automation_id: str, enabled: bool, home: str = ""):
        action = "enable" if enabled else "disable"
        self.call("PUT", f"/v1.0/homes/{home or self.home_id()}/automations/{automation_id}/actions/{action}", {})
