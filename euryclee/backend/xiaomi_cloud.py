"""Compte Xiaomi (Mi Home), seulement pour la CARTE de l'aspirateur : le X20+ (fabriqué par Dreame) ne la donne
pas en local, il la dépose sur le cloud de Xiaomi (vu chez Tof : `map-req` en local renvoie des champs vides). Le
reste de l'aspirateur, et le nettoyage par pièce, reste en LOCAL (miio.py).

Connexion et appels repris du projet dreame-vacuum (Tasshack, licence MIT, crédité dans debian/copyright et le
README), réécrits sans `requests` ni `pycryptodome` (urllib, RC4 en Python) :
- connexion : account.xiaomi.com/pass/serviceLogin (sign) → serviceLoginAuth2 (MD5 du mot de passe en majuscules)
  → « location » (cookie serviceToken) ; double vérification par code (téléphone ou courriel) quand Xiaomi la
  demande (`notificationUrl`).
- appels : https://<pays>.api.io.mi.com/app/<chemin>, paramètres chiffrés en RC4 (« signed nonce » = SHA-256 de
  ssecurity + nonce), signature SHA-1, réponse chiffrée de même.

Ce qui est gardé (fichier privé xiaomi-cloud.json, 0600) : la clé de session (serviceToken, ssecurity, userId,
identifiant de l'appareil client, passToken) ; JAMAIS le mot de passe.
"""

from __future__ import annotations

import base64
import hashlib
import http.cookiejar
import json
import locale
import os
import random
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Optional

from . import store

USER_AGENT = "Android-7.1.1-1.0.0-ONEPLUS A3010-136-{} APP/xiaomi.smarthome APPV/62830"
ACCOUNT = "https://account.xiaomi.com"
TIMEOUT = 15
# serveurs : « de » pour l'Europe (France comprise), « cn » pour la Chine
COUNTRIES = ("de", "cn", "us", "ru", "sg", "in", "i2")


class CloudError(Exception):
    """`code` : « network », « auth » (identifiants refusés / session expirée), « 2fa » (code demandé),
    « captcha », « api » (réponse inattendue)."""

    def __init__(self, code: str, msg: str = ""):
        super().__init__(f"{code}: {msg}" if msg else code)
        self.code = code
        self.msg = msg


# ------------------------------------------------ RC4 (petit, en Python : pas de pycryptodome dans les dépôts)
def rc4(key: bytes, data: bytes, drop: int = 1024) -> bytes:
    s = list(range(256))
    j = 0
    for i in range(256):
        j = (j + s[i] + key[i % len(key)]) % 256
        s[i], s[j] = s[j], s[i]
    i = j = 0
    out = bytearray()
    for n in range(drop + len(data)):
        i = (i + 1) % 256
        j = (j + s[i]) % 256
        s[i], s[j] = s[j], s[i]
        if n >= drop:
            out.append(data[n - drop] ^ s[(s[i] + s[j]) % 256])
    return bytes(out)


def generate_nonce(now_ms: Optional[int] = None) -> str:
    millis = now_ms if now_ms is not None else int(time.time() * 1000)
    b = random.getrandbits(64).to_bytes(8, "big")
    part2 = millis // 60000
    b += part2.to_bytes((part2.bit_length() + 7) // 8, "big")
    return base64.b64encode(b).decode()


def signed_nonce(ssecurity: str, nonce: str) -> str:
    return base64.b64encode(hashlib.sha256(base64.b64decode(ssecurity) + base64.b64decode(nonce)).digest()).decode()


def enc_signature(url: str, method: str, snonce: str, params: dict) -> str:
    parts = [method.upper(), url.split("com", 1)[1].replace("/app/", "/")]
    parts += [f"{k}={v}" for k, v in params.items()]
    parts.append(snonce)
    return base64.b64encode(hashlib.sha1("&".join(parts).encode()).digest()).decode()


def enc_params(url: str, method: str, snonce: str, nonce: str, params: dict, ssecurity: str) -> dict:
    params = dict(params)
    params["rc4_hash__"] = enc_signature(url, method, snonce, params)
    key = base64.b64decode(snonce)
    for k, v in params.items():
        params[k] = base64.b64encode(rc4(key, v.encode())).decode()
    params["signature"] = enc_signature(url, method, snonce, params)
    params["ssecurity"] = ssecurity
    params["_nonce"] = nonce
    return params


def decrypt_answer(snonce: str, text: str) -> bytes:
    return rc4(base64.b64decode(snonce), base64.b64decode(text))


def to_json(text: str) -> Any:
    return json.loads(text.replace("&&&START&&&", ""))


# ------------------------------------------------ session gardée
def session_path() -> str:
    return os.path.join(store.config_dir(), "xiaomi-cloud.json")


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


class XiaomiCloud:
    def __init__(self, country: str = "de", base_url: Optional[str] = None, account_url: Optional[str] = None):
        self.country = country if country in COUNTRIES else "de"
        self.base_url = base_url          # tests : faux serveur local
        self.account = account_url or ACCOUNT
        self.client_id = "".join(chr(random.randint(97, 122)) for _ in range(16))
        self.user_agent = USER_AGENT.format(self.client_id)
        self.jar = http.cookiejar.CookieJar()
        self.opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(self.jar))
        self.raw_opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(self.jar), _NoRedirect())
        self.ssecurity = self.user_id = self.service_token = self.pass_token = None
        self.sign = self.location = None
        self.verification_url: Optional[str] = None
        self.verification_dest = ""
        self.captcha_png: Optional[bytes] = None
        self._captcha_ick = self._captcha_code = None
        loc = (locale.getlocale()[0] or "fr_FR")
        self.locale = loc
        offset = -(time.altzone if time.localtime().tm_isdst > 0 else time.timezone) // 60
        self.timezone = "GMT{}{:02d}:{:02d}".format("+" if offset >= 0 else "-", abs(offset) // 60, abs(offset) % 60)

    # ------------------------------------------------ cookies et HTTP
    def _cookie(self, name: str, value: str, domain: str):
        c = http.cookiejar.Cookie(0, name, value, None, False, domain, True, domain.startswith("."), "/", True,
                                  False, None, False, None, None, {})
        self.jar.set_cookie(c)

    def _cookie_value(self, name: str, domain_end: str = "") -> Optional[str]:
        found = None
        for c in self.jar:
            if c.name == name:
                if domain_end and c.domain.endswith(domain_end):
                    return c.value
                found = found or c.value
        return found

    def _http(self, url: str, data: Optional[dict] = None, params: Optional[dict] = None, follow: bool = True,
              headers: Optional[dict] = None):
        if params:
            url += ("&" if "?" in url else "?") + urllib.parse.urlencode(params)
        body = urllib.parse.urlencode(data).encode() if data is not None else None
        h = {"User-Agent": self.user_agent, "Content-Type": "application/x-www-form-urlencoded"}
        h.update(headers or {})
        req = urllib.request.Request(url, data=body, headers=h, method="POST" if body is not None else "GET")
        try:
            resp = (self.opener if follow else self.raw_opener).open(req, timeout=TIMEOUT)
        except urllib.error.HTTPError as e:
            if e.code in (301, 302, 303, 307) and not follow:
                return e.code, e.headers, e.read().decode("utf-8", "replace"), url
            raise CloudError("network", f"HTTP {e.code}") from None
        except (urllib.error.URLError, OSError) as e:
            raise CloudError("network", str(getattr(e, "reason", e))) from None
        with resp:
            return resp.status, resp.headers, resp.read().decode("utf-8", "replace"), resp.geturl()

    # ------------------------------------------------ session gardée
    def auth_key(self) -> dict:
        return {"serviceToken": self.service_token, "ssecurity": self.ssecurity, "userId": self.user_id,
                "clientId": self.client_id, "passToken": self.pass_token, "country": self.country}

    def save_session(self):
        store.write_private(session_path(), json.dumps(self.auth_key(), indent=1).encode())

    @classmethod
    def from_saved(cls, **kw) -> Optional["XiaomiCloud"]:
        data = store.read_json(session_path())
        if not isinstance(data, dict) or not all(isinstance(data.get(k), str) and data.get(k)
                                                 for k in ("serviceToken", "ssecurity", "userId")):
            return None
        c = cls(data.get("country") or "de", **kw)
        c.service_token, c.ssecurity, c.user_id = data["serviceToken"], data["ssecurity"], data["userId"]
        c.client_id = data.get("clientId") or c.client_id
        c.user_agent = USER_AGENT.format(c.client_id)
        c.pass_token = data.get("passToken")
        return c

    @staticmethod
    def forget():
        try:
            os.unlink(session_path())
        except OSError:
            pass

    @property
    def logged_in(self) -> bool:
        return bool(self.service_token and self.ssecurity and self.user_id)

    # ------------------------------------------------ connexion
    def login(self, username: str, password: str) -> str:
        """« ok », « 2fa » (code à demander : `send_code` puis `verify_code`) ou « captcha » (`captcha_png`, puis
        `login` de nouveau avec `captcha=`) ; CloudError sinon."""
        for domain in (".mi.com", ".xiaomi.com"):
            self._cookie("sdkVersion", "3.8.6", domain)
            self._cookie("deviceId", self.client_id, domain)
        self.location = None
        self._step1()
        if not self.location:
            state = self._step2(username, password)
            if state != "ok":
                return state
        self._step3()
        return "ok"

    def answer_captcha(self, username: str, password: str, code: str) -> str:
        self._captcha_code = code
        return self.login(username, password)

    def _step1(self):
        status, _h, text, _u = self._http(f"{self.account}/pass/serviceLogin?sid=xiaomiio&_json=true")
        data = to_json(text)
        self.sign = data.get("_sign")
        if data.get("code") == 0:              # déjà connu (passToken) : pas de mot de passe à donner
            self.user_id = str(data.get("userId") or self.user_id or "")
            self.ssecurity = data.get("ssecurity") or self.ssecurity
            self.location = data.get("location")

    def _step2(self, username: str, password: str) -> str:
        form = {"user": username, "hash": hashlib.md5(password.encode()).hexdigest().upper(),
                "callback": "https://sts.api.io.mi.com/sts", "sid": "xiaomiio",
                "qs": "%3Fsid%3Dxiaomiio%26_json%3Dtrue"}
        if self.sign:
            form["_sign"] = self.sign
        params = {"_json": "true"}
        if self._captcha_code and self._captcha_ick:
            form["captCode"] = self._captcha_code
            params["_dc"] = str(int(time.time() * 1000))
            self._cookie("ick", self._captcha_ick, ".account.xiaomi.com")
        _s, _h, text, _u = self._http(f"{self.account}/pass/serviceLoginAuth2", data=form, params=params)
        data = to_json(text)
        if data.get("location"):
            self.user_id = str(data.get("userId") or "")
            self.ssecurity = data.get("ssecurity")
            self.location = data["location"]
            self.pass_token = data.get("passToken") or self._cookie_value("passToken")
            return "ok"
        if data.get("notificationUrl"):
            url = data["notificationUrl"]
            self.verification_url = url if url.startswith("http") else self.account + url
            return "2fa"
        if data.get("captchaUrl"):
            url = data["captchaUrl"]
            url = url if url.startswith("http") else self.account + url
            req = urllib.request.Request(url, headers={"User-Agent": self.user_agent})
            try:
                with self.opener.open(req, timeout=TIMEOUT) as r:
                    self.captcha_png = r.read()
            except OSError as e:
                raise CloudError("network", str(e)) from None
            self._captcha_ick = self._cookie_value("ick")
            return "captcha"
        raise CloudError("auth", str(data.get("desc") or data.get("description") or data.get("code") or ""))

    def _step3(self):
        _s, _h, _t, _u = self._http(self.location)
        token = self._cookie_value("serviceToken")
        if not token:
            raise CloudError("auth", "no serviceToken")
        self.service_token = token
        self.pass_token = self._cookie_value("passToken", "account.xiaomi.com") or self.pass_token

    # ------------------------------------------------ double vérification (code par téléphone ou courriel)
    def _context(self) -> str:
        return urllib.parse.parse_qs(urllib.parse.urlparse(self.verification_url or "").query).get(
            "context", [""])[0]

    def _identity_flag(self) -> int:
        _s, _h, text, _u = self._http(f"{self.account}/identity/list",
                                      params={"sid": "xiaomiio", "context": self._context(), "_locale": self.locale})
        data = to_json(text)
        options = data.get("options", [])
        return 4 if 4 in options else 8 if 8 in options else int(data.get("flag", 4))

    def send_code(self) -> str:
        """Demande l'envoi du code ; renvoie la destination masquée (« 06******12 », « t***@… »)."""
        if not self.verification_url:
            raise CloudError("2fa", "no verification url")
        self._http(self.verification_url)
        flag = self._identity_flag()
        kind = "Phone" if flag == 4 else "Email"
        params = {"_flag": flag, "_json": "true", "sid": "xiaomiio", "context": self._context(), "mask": "0",
                  "_locale": self.locale}
        _s, _h, text, _u = self._http(f"{self.account}/identity/auth/verify{kind}", params=params)
        info = to_json(text)
        if info.get("code") != 0:
            raise CloudError("2fa", str(info.get("description") or info.get("message") or info.get("code")))
        _s, _h, text, _u = self._http(
            f"{self.account}/identity/auth/send{kind}Ticket",
            params={"_dc": str(int(time.time() * 1000)), "sid": "xiaomiio", "context": self._context(),
                    "mask": "0", "_locale": self.locale},
            data={"retry": "0", "icode": "", "_json": "true", "ick": self._cookie_value("ick") or ""})
        sent = to_json(text)
        if sent.get("code") != 0:
            raise CloudError("2fa", str(sent.get("description") or sent.get("message") or sent.get("code")))
        self.verification_dest = info.get("maskedPhone") or info.get("maskedEmail") or "*****"
        return self.verification_dest

    def verify_code(self, code: str):
        flag = self._identity_flag()
        kind = "Phone" if flag == 4 else "Email"
        _s, headers, text, _u = self._http(
            f"{self.account}/identity/auth/verify{kind}",
            params={"_flag": flag, "_json": "true", "sid": "xiaomiio", "context": self._context(), "mask": "0",
                    "_locale": self.locale},
            data={"_flag": str(flag), "ticket": code.strip(), "trust": "false", "_json": "true",
                  "ick": self._cookie_value("ick") or ""})
        try:
            data = to_json(text)
        except ValueError:
            data = {}
        if data.get("code") not in (0, None):
            raise CloudError("2fa", str(data.get("description") or data.get("message") or data.get("code")))
        location = data.get("location") or headers.get("Location")
        if location:
            self._http(location)
            for c in self.jar:
                if c.name in ("userId", "cUserId") and c.value:
                    self.user_id = str(c.value)
            self.location = None
            self._step1()
            if self.location:
                self._step3()
                self.verification_url = None
                return
        # chemin de repli de dreame-vacuum : result/check → extension-pragma (ssecurity) → sts
        status, headers, text, _u = self._http(
            f"{self.account}/identity/result/check",
            params={"sid": "xiaomiio", "context": self._context(), "_locale": self.locale}, follow=False)
        location = headers.get("Location") if status in (301, 302) else None
        if not location and text:
            try:
                location = to_json(text).get("location")
            except ValueError:
                location = None
        if not location:
            raise CloudError("2fa", "no location")
        status, headers, text, _u = self._http(location, follow=False)
        pragma = headers.get("extension-pragma") or ""
        if pragma.startswith("{"):
            self.ssecurity = json.loads(pragma).get("ssecurity", self.ssecurity)
        sts = headers.get("Location")
        if not sts:
            raise CloudError("2fa", "no sts")
        self._http(sts)
        self.service_token = self._cookie_value("serviceToken", "sts.api.io.mi.com") or \
            self._cookie_value("serviceToken")
        for c in self.jar:
            if c.name in ("userId", "cUserId") and c.value:
                self.user_id = str(c.value)
        if not self.logged_in:
            raise CloudError("2fa", "no serviceToken")
        self.verification_url = None

    # ------------------------------------------------ appels de l'API
    def api_url(self) -> str:
        if self.base_url:
            return self.base_url
        return f"https://{'' if self.country == 'cn' else self.country + '.'}api.io.mi.com/app"

    def call(self, path: str, params: Any) -> Any:
        if not self.logged_in:
            raise CloudError("auth", "not logged in")
        url = f"{self.api_url()}/{path}"
        nonce = generate_nonce()
        snonce = signed_nonce(self.ssecurity, nonce)
        fields = enc_params(url, "POST", snonce, nonce, {"data": json.dumps(params, separators=(",", ":"))},
                            self.ssecurity)
        cookies = {"userId": self.user_id, "yetAnotherServiceToken": self.service_token,
                   "serviceToken": self.service_token, "locale": self.locale, "timezone": self.timezone,
                   "is_daylight": str(time.daylight), "dst_offset": str(time.localtime().tm_isdst * 3600000),
                   "channel": "MI_APP_STORE"}
        req = urllib.request.Request(url, data=urllib.parse.urlencode(fields).encode(), method="POST", headers={
            "User-Agent": self.user_agent, "Accept-Encoding": "identity",
            "x-xiaomi-protocal-flag-cli": "PROTOCAL-HTTP2", "content-type": "application/x-www-form-urlencoded",
            "MIOT-ENCRYPT-ALGORITHM": "ENCRYPT-RC4",
            "Cookie": "; ".join(f"{k}={v}" for k, v in cookies.items())})
        try:
            with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
                text = r.read().decode("utf-8", "replace")
        except urllib.error.HTTPError as e:
            if e.code in (401, 403):
                raise CloudError("auth", f"HTTP {e.code}") from None
            raise CloudError("network", f"HTTP {e.code}") from None
        except (urllib.error.URLError, OSError) as e:
            raise CloudError("network", str(getattr(e, "reason", e))) from None
        try:
            answer = json.loads(decrypt_answer(snonce, text))
        except (ValueError, UnicodeDecodeError):
            raise CloudError("api", "undecodable answer") from None
        message = str(answer.get("message", ""))
        if answer.get("code") in (2, 3) or "auth err" in message or "invalid signature" in message \
                or "SERVICETOKEN_EXPIRED" in message:
            raise CloudError("auth", message or str(answer.get("code")))
        return answer

    # ------------------------------------------------ appareils et fichiers
    def devices(self) -> list[dict]:
        answer = self.call("home/device_list", {"getVirtualModel": False, "getHuamiDevices": 0})
        result = answer.get("result") if isinstance(answer, dict) else None
        lst = result.get("list") if isinstance(result, dict) else None
        return [d for d in lst if isinstance(d, dict)] if isinstance(lst, list) else []

    def find_device(self, ip: str = "", model: str = "") -> Optional[dict]:
        devs = self.devices()
        for d in devs:
            if ip and d.get("localip") == ip:
                return d
        for d in devs:
            if model and d.get("model") == model:
                return d
        return None

    def device_property(self, uid: str, did: str, key: str) -> Any:
        """Dernière valeur connue du cloud d'une propriété (« 6.3 » = nom du fichier de la carte)."""
        answer = self.call("user/get_user_device_data", {"uid": str(uid), "did": str(did), "time_end": 9999999999,
                                                         "time_start": 0, "limit": 1, "key": key, "type": "prop"})
        return answer.get("result") if isinstance(answer, dict) else None

    def rpc(self, did: str, method: str, params: Any) -> Any:
        answer = self.call(f"v2/home/rpc/{did}", {"method": method, "params": params})
        return answer.get("result") if isinstance(answer, dict) else None

    def interim_file_url(self, object_name: str) -> Optional[str]:
        for path in ("v2/home/get_interim_file_url_pro", "v2/home/get_interim_file_url"):
            try:
                answer = self.call(path, {"obj_name": object_name})
            except CloudError as e:
                if e.code == "api":
                    continue
                raise
            result = answer.get("result") if isinstance(answer, dict) else None
            if isinstance(result, dict) and result.get("url"):
                return result["url"]
        return None

    def download(self, url: str) -> bytes:
        req = urllib.request.Request(url, headers={"User-Agent": self.user_agent})
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                return r.read(64 * 1024 * 1024)
        except (urllib.error.URLError, OSError) as e:
            raise CloudError("network", str(getattr(e, "reason", e))) from None
