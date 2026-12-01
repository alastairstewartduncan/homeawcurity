"""Ring doorbell, against a fake Ring server.  Run:  python -m pytest tests"""
import datetime
import http.server
import json
import os
import sys
import threading
import urllib.parse

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import pytest  # noqa: E402

from camhub import ring as ringmod  # noqa: E402
from camhub.homelinks import event_keys  # noqa: E402
from camhub.ring import NeedCode, RingAuthError, RingClient, RingDoorbell, TokenStore  # noqa: E402
from test_alerts import FakeHub, make_config  # noqa: E402

JPEG = b"\xff\xd8\xff\xe0" + b"x" * 2000
VIDEO = b"\x00\x00\x00\x18ftypmp42" + b"v" * 5000


def utc_now(seconds_ago=0):
    t = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(seconds=seconds_ago)
    return t.strftime("%Y-%m-%dT%H:%M:%S.000Z")


class FakeRing:
    """Ring's sign-in and API, just enough of them."""

    def __init__(self):
        self.code = "123456"
        self.n = 0
        self.history = []
        self.tokens = {}            # access token -> valid
        self.refresh = set()
        self.calls = []
        self.recording_ready = True
        fake = self

        class H(http.server.BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def reply(self, code, body=None, raw=None, ctype="application/json"):
                data = raw if raw is not None else json.dumps(body or {}).encode()
                self.send_response(code)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_POST(self):
                n = int(self.headers.get("Content-Length") or 0)
                body = self.rfile.read(n).decode()
                fake.calls.append(("POST", self.path, self.headers))
                if self.path == "/oauth/token":
                    return fake.oauth(self, dict(urllib.parse.parse_qsl(body)))
                if not fake.authed(self):
                    return self.reply(401)
                if self.path == "/clients_api/session":
                    return self.reply(201, {"profile": {}})
                if self.path == "/clients_api/snapshots/timestamps":
                    return self.reply(200, {"timestamps": [{"doorbot_id": 1, "timestamp": 9e15}]})
                self.reply(404)

            def do_GET(self):
                fake.calls.append(("GET", self.path, self.headers))
                path = urllib.parse.urlparse(self.path).path
                if path == "/video.mp4":
                    if self.headers.get("Authorization"):
                        return self.reply(400)      # the signed link must not get the Ring sign-in
                    return self.reply(200, raw=VIDEO, ctype="video/mp4")
                if not fake.authed(self):
                    return self.reply(401)
                if path == "/clients_api/ring_devices":
                    return self.reply(200, {"doorbots": [{"id": 1, "description": "Front Door", "kind": "doorbell_v4",
                                                          "battery_life": 88}],
                                            "authorized_doorbots": [], "stickup_cams": [], "chimes": [{"id": 9}]})
                if path == "/clients_api/doorbots/1/history":
                    return self.reply(200, fake.history)
                if path == "/clients_api/snapshots/image/1":
                    return self.reply(200, raw=JPEG, ctype="image/jpeg")
                if path.startswith("/clients_api/dings/") and path.endswith("/share/play"):
                    if not fake.recording_ready:
                        return self.reply(404)
                    return self.reply(200, {"url": fake.base.replace("http://", "https://") + "/video.mp4"})
                self.reply(404)

        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.base = f"http://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def authed(self, h):
        a = h.headers.get("Authorization", "")
        return a.startswith("Bearer ") and self.tokens.get(a[7:])

    def new_token(self, h):
        self.n += 1
        at, rt = f"at{self.n}", f"rt{self.n}"
        self.tokens[at] = True
        self.refresh.add(rt)
        h.reply(200, {"access_token": at, "refresh_token": rt, "expires_in": 3600, "token_type": "Bearer"})

    def oauth(self, h, form):
        if not h.headers.get("hardware_id"):
            return h.reply(400, {"error": "hardware_id"})
        if form.get("grant_type") == "password":
            if form.get("username") != "me@example.com" or form.get("password") != "Doorb3ll-pw":
                return h.reply(401, {"error": "invalid_grant"})
            code = h.headers.get("2fa-code")
            if not code:
                return h.reply(412, {"tsv_state": "sms", "phone": "+xxxxxxxxx12"})
            if code != self.code:
                return h.reply(400, {"error": "Verification Code is invalid or expired"})
            return self.new_token(h)
        if form.get("grant_type") == "refresh_token":
            if form.get("refresh_token") not in self.refresh:
                return h.reply(401, {"error": "invalid_grant"})
            self.refresh.discard(form["refresh_token"])     # each refresh token works once
            return self.new_token(h)
        h.reply(400)

    def stop(self):
        self.server.shutdown()


class HttpsToHttp:
    """Ring's video links are https; the fake serves http."""

    def __init__(self):
        import urllib.request
        self.inner = urllib.request.build_opener()

    def open(self, req, timeout=None):
        if req.full_url.startswith("https://127.0.0.1"):
            req.full_url = "http://" + req.full_url[len("https://"):]
        return self.inner.open(req, timeout=timeout)


@pytest.fixture
def fake():
    f = FakeRing()
    yield f
    f.stop()


def make(tmp_path, fake, presence=None, extra=None):
    config, path = make_config(tmp_path, extra)
    hub = FakeHub(config)
    if presence is not None:
        hub.presence = presence

    def factory(**kw):
        return RingClient(oauth_url=fake.base + "/oauth/token", api_url=fake.base, opener=HttpsToHttp(), **kw)

    clock = [1000.0]
    ring = RingDoorbell(hub, client_factory=factory, start_threads=False, clock=lambda: clock[0])
    return ring, hub, clock


def events_of(hub):
    q = hub.events.recent
    return [e for e in q]


def test_token_store_round_trip(tmp_path):
    s = TokenStore(str(tmp_path / "ring" / "token.bin"), windows=False)
    assert s.load() is None
    s.save({"access_token": "a", "refresh_token": "r", "expires_at": 5, "other": "dropped"})
    raw = (tmp_path / "ring" / "token.bin").read_bytes()
    assert b"\"r\"" not in raw                  # not left lying around as plain JSON
    assert s.load() == {"access_token": "a", "refresh_token": "r", "expires_at": 5}
    if os.name == "posix":
        assert (os.stat(tmp_path / "ring" / "token.bin").st_mode & 0o077) == 0
    s.clear()
    assert s.load() is None


def test_sign_in_asks_for_code_then_works(tmp_path, fake):
    ring, hub, _ = make(tmp_path, fake)
    assert not ring.public()["signed_in"]
    with pytest.raises(RingAuthError):
        ring.sign_in("me@example.com", "wrong")
    with pytest.raises(NeedCode) as e:
        ring.sign_in("me@example.com", "Doorb3ll-pw")
    assert "+xxxxxxxxx12" in str(e.value)
    with pytest.raises(RingAuthError):
        ring.sign_in("me@example.com", "Doorb3ll-pw", "000000")
    res = ring.sign_in("me@example.com", "Doorb3ll-pw", "123456")
    assert res["signed_in"] and res["settings"]["enabled"]
    assert [d["name"] for d in res["devices"]] == ["Front Door"]
    assert res["devices"][0]["camera"] == "ring-1"
    # The password is never saved; the sign-in key is, in its own file.
    saved = json.loads(open(hub.config.path).read())
    assert "Doorb3ll-pw" not in json.dumps(saved) and "Doorb3ll-pw" not in str(ring.tokens.load())
    assert saved["ring"]["email"] == "me@example.com" and saved["ring"]["hardware_id"]
    assert ring.tokens.load()["refresh_token"] == "rt1"
    # Every call says which PC it is, and the PC was registered with Ring.
    assert any(c[1] == "/clients_api/session" for c in fake.calls)
    assert all(c[2].get("hardware_id") == saved["ring"]["hardware_id"] for c in fake.calls if c[1] != "/video.mp4")
    assert hub.config.data["ring"]["hardware_id"] == saved["ring"]["hardware_id"]
    assert ring.camera_list() == [{"id": "ring-1", "name": "Front Door", "ring": True}]


def test_refresh_keeps_the_new_token(tmp_path, fake):
    ring, _, _ = make(tmp_path, fake)
    ring.sign_in("me@example.com", "Doorb3ll-pw", "123456")
    fake.tokens["at1"] = False                  # Ring turns the access token down
    assert ring.client.history(1) == []
    assert ring.tokens.load()["refresh_token"] == "rt2"
    # Starting again later uses the saved (newest) sign-in.
    ring2, _, _ = make(tmp_path, fake)
    assert ring2.client.signed_in
    ring2.client.token["expires_at"] = 0
    ring2.client.history(1)
    assert ring2.tokens.load()["refresh_token"] == "rt3"


def test_signed_out_by_ring_raises_problem(tmp_path, fake):
    ring, hub, _ = make(tmp_path, fake)
    ring.sign_in("me@example.com", "Doorb3ll-pw", "123456")
    fake.tokens.clear()
    fake.refresh.clear()
    with pytest.raises(RingAuthError):
        ring.poll_once()
    ring._raise_problem("Ring has signed this PC out.")
    h = [e for e in events_of(hub) if e["type"] == "health"]
    assert h and h[-1]["state"] == "problem" and h[-1]["key"] == "ring"


def test_press_and_motion_become_alerts_and_recordings(tmp_path, fake):
    class Away:
        def __init__(self):
            self.alerts = "people"

        def should_alert(self, e):
            return self.alerts == "all" or (self.alerts == "people" and bool(e.get("person")))

    ring, hub, clock = make(tmp_path, fake, presence=Away())
    fake.history = [{"id": 100, "kind": "motion", "created_at": utc_now(3600)}]
    ring.sign_in("me@example.com", "Doorb3ll-pw", "123456")
    assert ring.poll_once() == 0                # what was there before starting is not alerted
    fake.history = [
        {"id": 102, "kind": "on_demand", "created_at": utc_now(5)},
        {"id": 101, "kind": "ding", "created_at": utc_now(10), "duration": 20, "recording": {"status": "ready"}},
        {"id": 103, "kind": "motion", "created_at": utc_now(2), "cv_properties": {"person_detected": False}},
        {"id": 100, "kind": "motion", "created_at": utc_now(3600)},
    ]
    assert ring.poll_once() == 2
    evs = [e for e in events_of(hub) if e.get("ring")]
    assert [e["type"] for e in evs] == ["doorbell", "doorbell_motion"]
    ding, motion = evs
    assert ding["smart"] and ding["alert"] and ding["camera"] == "ring-1" and ding["camera_name"] == "Front Door"
    assert "someone's at the door" in ding["title"]
    assert ding["picture"].startswith("/api/ring/pics/")
    assert open(ring.pic_path(ding["picture"].rsplit("/", 1)[1]), "rb").read() == JPEG
    assert motion["alert"] is False             # movement, no person, alerts for people only
    assert event_keys(ding) == {"doorbell", "person"} and event_keys(motion) == {"motion"}
    assert ring.poll_once() == 0                # not twice

    # Ring makes the video after the event: not tried until it's likely ready, then saved.
    fake.recording_ready = False
    ring.recordings_once()
    assert not [e for e in events_of(hub) if e["type"] == "clip_saved"]
    clock[0] += 41
    ring.recordings_once()
    assert not [e for e in events_of(hub) if e["type"] == "clip_saved"]
    fake.recording_ready = True
    clock[0] += ringmod.RECORDING_RETRY + 1
    ring.recordings_once()
    saved = [e for e in events_of(hub) if e["type"] == "clip_saved"]
    assert len(saved) == 2
    clip = next(e for e in saved if e["meta"]["ring_event"] == "101")
    base = hub.storage.clip_base(clip["clip"])
    assert open(base + ".mp4", "rb").read() == VIDEO
    assert open(base + ".jpg", "rb").read() == JPEG
    assert clip["meta"]["trigger"] == "doorbell" and clip["meta"]["source"] == "ring"
    day = clip["meta"]["start"][:10]
    listed = hub.storage.clips(day, "ring-1")
    assert {c["id"] for c in listed} == {e["clip"] for e in saved}
    assert any(r["clip"] == clip["clip"] for r in ring.public()["recent"])
    assert not ring._pending


def test_settings_and_device_choice(tmp_path, fake):
    ring, hub, _ = make(tmp_path, fake)
    ring.sign_in("me@example.com", "Doorb3ll-pw", "123456")
    res = ring.update_settings({"motion_alerts": "never", "poll_seconds": 1, "devices": {"1": {"use": False},
                                                                                       "bad id": {"use": True}},
                                "record": False, "email": "ignored@example.com"})
    s = res["settings"]
    assert s["motion_alerts"] == "never" and s["poll_seconds"] == 4 and not s["record"]
    assert s["devices"] == {"1": {"use": False}} and s["email"] == "me@example.com"
    assert ring.camera_list() == []
    fake.history = [{"id": 5, "kind": "ding", "created_at": utc_now(1)}]
    ring.poll_once()
    assert not [e for e in events_of(hub) if e.get("ring")]     # that doorbell is switched off


def test_sign_out_forgets_everything(tmp_path, fake):
    ring, hub, _ = make(tmp_path, fake)
    ring.sign_in("me@example.com", "Doorb3ll-pw", "123456")
    res = ring.sign_out()
    assert not res["signed_in"] and not res["settings"]["enabled"] and res["devices"] == []
    assert ring.tokens.load() is None
    assert not ring.active()


def test_off_by_default(tmp_path, fake):
    ring, hub, _ = make(tmp_path, fake)
    assert not ring.active()
    assert ring.public()["settings"]["enabled"] is False
    assert not fake.calls                       # nothing is sent to Ring until you sign in


def test_web_routes(tmp_path, fake):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    ring, hub, _ = make(tmp_path, fake)
    hub.ring = ring
    app = FastAPI()
    ringmod.add_ring_routes(app, hub)
    c = TestClient(app)
    assert c.get("/api/ring").json()["signed_in"] is False
    r = c.post("/api/ring/signin", json={"email": "me@example.com", "password": "Doorb3ll-pw"}).json()
    assert r == {"ok": False, "need_code": True, "message": r["message"]}
    r = c.post("/api/ring/signin", json={"email": "me@example.com", "password": "Doorb3ll-pw", "code": "123456"}).json()
    assert r["ok"] and r["signed_in"]
    r = c.post("/api/ring/devices/1/picture").json()
    assert r["ok"] and c.get(r["picture"]).content == JPEG
    assert c.get("/api/ring/pics/..%2Fconfig.json").status_code == 404
    assert c.post("/api/ring/devices/7/picture").json()["ok"] is False
    assert c.post("/api/ring/signout").json()["signed_in"] is False


def test_doorbell_alert_says_the_stranger_has_been_before(tmp_path, fake):
    class Visitors:
        def visits_within(self, vis, days):
            return 3

    class Smart:
        settings = {"visitors": {"visits": 3, "days": 7}}
        visitors = Visitors()

        def __init__(self):
            self.looks = []

        def family_in_picture(self, jpeg):
            return None

        def visitors_on(self):
            return True

        def log_people_on(self):
            return False

        def ring_look(self, jpeg, cam, name, when, key):
            self.looks.append((cam, name, key))
            return {"seen": {"times": 3, "cameras": ["Drive", "Front Door"], "elsewhere": ("Drive", 2),
                             "visitor": "vis_1", "label": None, "here": name},
                    "visitor": {"id": "vis_1", "label": "", "regular": False}}

    ring, hub, clock = make(tmp_path, fake)
    hub.smart = Smart()
    fake.history = []
    ring.sign_in("me@example.com", "Doorb3ll-pw", "123456")
    ring.poll_once()
    fake.history = [{"id": 201, "kind": "motion", "created_at": utc_now(2), "cv_properties": {"person_detected": True}}]
    assert ring.poll_once() == 1
    ev = [e for e in events_of(hub) if e.get("ring")][-1]
    assert hub.smart.looks == [("ring-1", "Front Door", "ring-201")]
    assert ev["title"] == "Front Door: returning stranger" and ev["returning"]
    assert "Seen 3 times this week, also on Drive 2 min ago." in ev["message"]
    assert ev["seen_times"] == 3 and ev["visitor"] == "vis_1"
