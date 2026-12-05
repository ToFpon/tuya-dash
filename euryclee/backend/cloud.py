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

Liste des appareils (bouton « Mettre à jour depuis le cloud », demande de Tof : plus besoin de relancer le wizard),
comme `python3 -m tinytuya wizard` (Cloud.getdevices / getmapping de tinytuya 1.21) :
  GET  /v1.3/iot-03/devices?page_size=75&source_id={uid}&source_type=tuyaUser   appareils + clés locales, par pages
  GET  /v1.1/devices/{id}/specifications                                        points de données d'un modèle
"""

from __future__ import annotations

import hashlib
import hmac
import json
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from typing import Any, Optional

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
class Link:
    """Un appareil cité par une scène ou une automatisation : condition (« va_temperature > 260 ») ou action
    (« switch_1 = true »). `code` = code du DP, ou « dp:101 » quand Tuya ne donne que son numéro."""
    device: str
    code: str
    op: str
    value: Any


@dataclass
class Scene:
    id: str
    name: str
    enabled: bool = True
    automation: bool = False
    home: str = ""                    # maison du compte (un compte Smart Life peut en avoir plusieurs)
    triggers: list = field(default_factory=list)     # Link : conditions portant sur un appareil
    actions: list = field(default_factory=list)      # Link : ce qui est envoyé à un appareil


DP_REF = re.compile(r"^\$dp(\d+)$")


def _expr_links(device: str, expr) -> list:
    """Condition « expr » (entity_type 13, vu chez Tof) : [[["$dp101", "==", true], …]] → Link(dp:101)."""
    out = []
    if isinstance(expr, list):
        if len(expr) == 3 and isinstance(expr[0], str) and DP_REF.match(expr[0]) and isinstance(expr[1], str):
            out.append(Link(device, "dp:" + DP_REF.match(expr[0]).group(1), expr[1], expr[2]))
        else:
            for x in expr:
                out.extend(_expr_links(device, x))
    return out


def parse_conditions(conds) -> list:
    """Conditions d'une automatisation (liste de l'API) → Link ; heure, soleil, météo (pas d'appareil) ignorés."""
    out = []
    for c in conds if isinstance(conds, list) else []:
        if not isinstance(c, dict) or not isinstance(c.get("entity_id"), str):
            continue
        disp = c.get("display") if isinstance(c.get("display"), dict) else {}
        kind = c.get("entity_type")
        if kind == 1 and isinstance(disp.get("code"), str):
            op = disp.get("operator") if isinstance(disp.get("operator"), str) else "=="
            out.append(Link(c["entity_id"], disp["code"], op, disp.get("value")))
        elif kind == 13:
            out.extend(_expr_links(c["entity_id"], disp.get("expr")))
    return out


def parse_actions(actions) -> list:
    """Actions → Link pour celles qui envoient des DP à un appareil (dpIssue, toggle = {"switch_1": "toggle"}, vus
    chez Tof) ; délais, scènes lancées (ruleTrigger), groupes (deviceGroupDpIssue : identifiant de groupe, pas
    d'appareil), commandes groupées (standardBatchControl, vide), notifications : ignorés."""
    out = []
    for a in actions if isinstance(actions, list) else []:
        if not isinstance(a, dict) or not isinstance(a.get("entity_id"), str):
            continue
        prop = a.get("executor_property")
        if a.get("action_executor") not in ("dpIssue", "toggle") or not isinstance(prop, dict):
            continue
        for code, value in prop.items():
            if isinstance(code, str):
                out.append(Link(a["entity_id"], code, "=", value))
    return out


def linked(device_id: str, items) -> list:
    """(scène ou automatisation, conditions sur cet appareil, actions sur cet appareil), dans l'ordre reçu."""
    out = []
    for s in items:
        t = [x for x in s.triggers if x.device == device_id]
        a = [x for x in s.actions if x.device == device_id]
        if t or a:
            out.append((s, t, a))
    return out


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
    def ensure_uid(self) -> str:
        """uid du compte Smart Life, d'après apiDeviceID ou un appareil du devices.json."""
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
        return self.uid

    def home_id(self) -> str:
        if self.home:
            return self.home
        self.ensure_uid()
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
                                         home=home, actions=parse_actions(s.get("actions"))))
        return sorted(out, key=lambda x: x.name.casefold())

    def automations(self) -> list[Scene]:
        out = []
        for home in self.all_homes():
            for s in self._list("automations", home):
                if isinstance(s, dict):
                    sid = s.get("automation_id") or s.get("id")
                    if sid:
                        out.append(Scene(str(sid), str(s.get("name") or sid), bool(s.get("enabled", True)), True,
                                         home=home, triggers=parse_conditions(s.get("conditions")),
                                         actions=parse_actions(s.get("actions"))))
        return sorted(out, key=lambda x: x.name.casefold())

    def run_scene(self, scene_id: str, home: str = ""):
        self.call("POST", f"/v1.0/homes/{home or self.home_id()}/scenes/{scene_id}/trigger", {})

    def set_automation(self, automation_id: str, enabled: bool, home: str = ""):
        action = "enable" if enabled else "disable"
        self.call("PUT", f"/v1.0/homes/{home or self.home_id()}/automations/{automation_id}/actions/{action}", {})


# ------------------------------------------------------------------ liste des appareils (devices.json)

# champs gardés tels quels, comme le wizard de tinytuya (DEVICEFILE_SAVE_VALUES, sans last_ip ni mapping)
DEVICE_FIELDS = ("category", "product_name", "product_id", "biz_type", "model", "sub", "icon", "version", "uuid",
                 "node_id", "sn")
GATEWAY_CATEGORIES = ("wfcon", "wg2", "zigbee", "gateway")


def _query(params: dict) -> str:
    """Paramètres triés : la signature de Tuya porte sur l'adresse avec ses paramètres dans cet ordre."""
    return "&".join(f"{k}={params[k]}" for k in sorted(params))


def build_mapping(spec) -> dict:
    """Réponse de /v1.1/devices/{id}/specifications → « mapping » du devices.json (status puis functions, le
    premier vu gagne ; valeurs JSON décodées, unités ℃ → °C), comme Cloud._build_mapping de tinytuya."""
    out: dict = {}
    if not isinstance(spec, dict):
        return out
    for part in ("status", "functions"):
        for m in spec.get(part) or []:
            if not isinstance(m, dict) or not isinstance(m.get("code"), str):
                continue
            dp = str(m["dp_id"]) if "dp_id" in m else m["code"]
            if dp in out:
                continue
            kind = str(m.get("type", ""))
            values = m.get("values")
            if kind.lower() != "string" and isinstance(values, str):
                try:
                    values = json.loads(values)
                except ValueError:
                    pass
            if isinstance(values, dict) and isinstance(values.get("unit"), str):
                values["unit"] = values["unit"].replace("℉", "°F").replace("℃", "°C")
            item = {"code": m["code"], "type": kind, "values": values}
            if kind.lower() == "json":
                item["raw_values"] = m.get("values")
            out[dp] = item
    return out


def refresh_devices(api: TuyaCloud, old: list) -> list[dict]:
    """Nouvelle liste au format du devices.json, d'après le cloud. Ce que l'ancien fichier savait et que le cloud ne
    redonne pas (adresse IP, mapping d'un modèle déjà connu) est gardé ; le mapping n'est redemandé que pour un
    appareil nouveau, réappairé (clé changée) ou sans mapping. Lève CloudError (liste vide comprise : rien n'est
    remplacé par du vide)."""
    uid = api.ensure_uid()
    params = {"page_size": "75", "source_type": "tuyaUser", "source_id": uid}
    raw: list = []
    for _ in range(100):                                   # 7 500 appareils : largement de quoi faire
        result = api.call("GET", "/v1.3/iot-03/devices?" + _query(params)) or {}
        items = result.get("list") if isinstance(result, dict) else None
        if isinstance(items, list):
            raw += [d for d in items if isinstance(d, dict) and d.get("id")]
        if not (isinstance(result, dict) and result.get("has_more") and result.get("last_row_key")):
            break
        params["last_row_key"] = str(result["last_row_key"])
    if not raw:
        raise CloudError("devices", "empty device list")
    old_by = {d["id"]: d for d in old if isinstance(d, dict) and isinstance(d.get("id"), str)}
    host = urllib.parse.urlparse(api.base).hostname or ""
    icon_host = "https://images." + host.split(".", 1)[1] + "/" if "." in host else ""
    mappings: dict = {}
    out = []
    for dev in raw:
        did = str(dev["id"])
        prev = old_by.get(did, {})
        item = dict(prev)
        item["name"] = str(dev.get("name") or prev.get("name") or did).strip()
        item["id"] = did
        item["key"] = str(dev.get("local_key") or prev.get("key") or "")
        for k in DEVICE_FIELDS:
            if k in dev and dev[k] not in (None, ""):
                item[k] = icon_host + dev[k] if k == "icon" and icon_host and not str(dev[k]).startswith("http") \
                    else dev[k]
        gw = dev.get("gateway_id")
        if isinstance(gw, str) and gw and gw != did:
            item["parent"] = gw
        need = not prev or not isinstance(prev.get("mapping"), dict) or prev.get("key") != item["key"]
        if need:
            pid = str(dev.get("product_id") or did)
            if pid not in mappings:
                try:
                    mappings[pid] = build_mapping(api.call("GET", f"/v1.1/devices/{did}/specifications"))
                except CloudError as e:
                    if e.code in ("network",) or e.expired:
                        raise
                    mappings[pid] = None                   # sans mapping : l'ancien reste, sinon rien
            if mappings[pid] is not None:
                item["mapping"] = mappings[pid]
            item.setdefault("mapping", {})
        out.append(item)
    # enfant Zigbee sans passerelle connue (le cloud ne l'a pas dit) : la seule passerelle du compte
    gateways = [d["id"] for d in out if not d.get("sub") and d.get("category") in GATEWAY_CATEGORIES]
    for d in out:
        if d.get("sub") and not d.get("parent") and len(gateways) == 1:
            d["parent"] = gateways[0]
    return out
