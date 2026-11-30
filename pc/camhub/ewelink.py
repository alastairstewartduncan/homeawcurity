"""Getting a Sonoff switch's device key from eWeLink, once.

eWeLink switches with "LAN control" only obey commands encrypted with their own device key, and
that key is only kept in the eWeLink account. This signs in once (eWeLink's own sign-in page,
OAuth 2.0, with an app the user makes for free at dev.ewelink.cc), reads the keys of the
user's switches, and then forgets the sign-in. Switching itself never uses eWeLink (sonoff.py).

Nothing is kept except the device keys the user chooses to save: not the password (it is typed
into eWeLink's page, never here), not the access token, and not the app secret.
"""
import base64
import hashlib
import hmac
import json
import secrets
import socket
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

AUTH_PAGE = "https://c2ccdn.coolkit.cc/oauth/index.html"
REGIONS = ("eu", "us", "as", "cn")
TIMEOUT = 15
PENDING_SECONDS = 15 * 60


class EwelinkError(Exception):
    pass


def api_base(region):
    region = region if region in REGIONS else "eu"
    return f"https://{region}-apia.coolkit.{'cn' if region == 'cn' else 'cc'}"


def sign(secret, text):
    return base64.b64encode(hmac.new(str(secret).encode(), text.encode(), hashlib.sha256).digest()).decode()


def login_url(app_id, app_secret, redirect, state):
    seq = str(int(time.time() * 1000))
    q = {"clientId": app_id, "seq": seq, "authorization": sign(app_secret, f"{app_id}_{seq}"),
         "redirectUrl": redirect, "nonce": secrets.token_hex(4), "grantType": "authorization_code",
         "state": state}
    return AUTH_PAGE + "?" + urllib.parse.urlencode(q)


def _call(method, url, app_id, body=None, auth=None, app_secret=None):
    data = None
    headers = {"X-CK-Appid": app_id, "X-CK-Nonce": secrets.token_hex(4)}
    if body is not None:
        data = json.dumps(body, separators=(",", ":"))
        headers["Content-Type"] = "application/json"
        headers["Authorization"] = "Sign " + sign(app_secret, data)
        data = data.encode()
    if auth:
        headers["Authorization"] = "Bearer " + auth
    req = urllib.request.Request(url, data=data, method=method, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
            res = json.loads(r.read().decode() or "{}")
    except urllib.error.HTTPError as err:
        raise EwelinkError(f"eWeLink answered with an error ({err.code}).")
    except (urllib.error.URLError, socket.timeout, OSError) as err:
        raise EwelinkError(f"Couldn't reach eWeLink ({getattr(err, 'reason', err)}).")
    except ValueError:
        raise EwelinkError("eWeLink sent something unexpected.")
    if res.get("error"):
        hint = {401: " Check the App ID and App Secret.", 407: " Your eWeLink app isn't allowed to do this.",
                10004: " Your account is in another region."}.get(res["error"], "")
        raise EwelinkError(f"eWeLink said: {res.get('msg') or 'error'} ({res['error']}).{hint}")
    return res.get("data") or {}


def find_keys(obj, out=None):
    """Every {deviceid, devicekey} anywhere in eWeLink's answer, with the switch's name."""
    out = {} if out is None else out
    if isinstance(obj, dict):
        if obj.get("deviceid") and obj.get("devicekey"):
            out[str(obj["deviceid"])] = {"deviceid": str(obj["deviceid"]), "name": str(obj.get("name") or ""),
                                         "devicekey": str(obj["devicekey"]),
                                         "model": str((obj.get("productModel") or
                                                      (obj.get("extra") or {}).get("model") or ""))}
        for v in obj.values():
            find_keys(v, out)
    elif isinstance(obj, list):
        for v in obj:
            find_keys(v, out)
    return out


def fetch_keys(app_id, app_secret, redirect, code, region, call=_call):
    """Swaps the sign-in code for a token, reads the switches, and returns their keys."""
    base = api_base(region)
    tok = call("POST", base + "/v2/user/oauth/token", app_id,
               body={"code": code, "redirectUrl": redirect, "grantType": "authorization_code"},
               app_secret=app_secret)
    at = tok.get("accessToken") or tok.get("at")
    if not at:
        raise EwelinkError("eWeLink didn't give an access token.")
    keys, begin = {}, None
    for _ in range(20):
        q = {"num": 30}
        if begin is not None:
            q["beginIndex"] = begin
        page = call("GET", base + "/v2/device/thing?" + urllib.parse.urlencode(q), app_id, auth=at)
        before = len(keys)
        find_keys(page, keys)
        things = page.get("thingList") or []
        if len(things) < 30 or len(keys) == before:
            break
        begin = things[-1].get("index")
        if begin is None:
            break
    return sorted(keys.values(), key=lambda k: k["name"].lower())


class KeyFetcher:
    """Remembers sign-ins in progress (for at most 15 minutes) and what they found."""

    def __init__(self, clock=time.time, fetch=fetch_keys):
        self.clock = clock
        self.fetch = fetch
        self._lock = threading.Lock()
        self._pending = {}      # state -> {app_id, app_secret, redirect, started, result|error}

    def _tidy(self):
        now = self.clock()
        for k in [k for k, v in self._pending.items() if now - v["started"] > PENDING_SECONDS]:
            del self._pending[k]

    def start(self, app_id, app_secret, redirect):
        app_id, app_secret, redirect = (str(x or "").strip() for x in (app_id, app_secret, redirect))
        if not app_id or not app_secret:
            raise EwelinkError("Enter your eWeLink App ID and App Secret first.")
        if not redirect.startswith(("http://", "https://")):
            raise EwelinkError("The return address isn't right.")
        state = secrets.token_urlsafe(16)
        with self._lock:
            self._tidy()
            self._pending[state] = {"app_id": app_id, "app_secret": app_secret, "redirect": redirect,
                                    "started": self.clock()}
        return state, login_url(app_id, app_secret, redirect, state)

    def finish(self, state, code, region):
        """Called when eWeLink sends the browser back. Returns a message for the page."""
        with self._lock:
            self._tidy()
            p = self._pending.get(str(state or ""))
            if p is None or "result" in p or "error" in p:
                return False, "This sign-in has expired. Start again from Settings > Smart home."
        try:
            keys = self.fetch(p["app_id"], p["app_secret"], p["redirect"], str(code or ""), str(region or "eu"))
        except EwelinkError as err:
            with self._lock:
                p.pop("app_secret", None)
                p["error"] = str(err)
            return False, str(err)
        with self._lock:
            p.pop("app_secret", None)
            p["result"] = keys
        return True, f"Found {len(keys)} switch{'es' if len(keys) != 1 else ''}. You can close this window."

    def result(self, state):
        """What a sign-in found, once. None while it's still going."""
        with self._lock:
            self._tidy()
            p = self._pending.get(str(state or ""))
            if p is None:
                return {"done": True, "ok": False, "message": "This sign-in has expired. Start again."}
            if "error" in p:
                del self._pending[state]
                return {"done": True, "ok": False, "message": p["error"]}
            if "result" in p:
                del self._pending[state]
                return {"done": True, "ok": True, "switches": p["result"]}
            return {"done": False}
