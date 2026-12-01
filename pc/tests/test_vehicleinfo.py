"""Car tax and MOT lookups for number plates read (DVLA and DVSA).  Run:  python -m pytest tests"""
import json
import os
import sys
import urllib.error

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from camhub import vehicleinfo as vimod  # noqa: E402
from camhub.config import Config  # noqa: E402

DVLA = {"registrationNumber": "AB12CDE", "taxStatus": "Untaxed", "taxDueDate": "2026-03-01",
        "motStatus": "Valid", "motExpiry": "2027-06-05", "make": "FORD", "colour": "SILVER",
        "yearOfManufacture": 2019, "fuelType": "PETROL", "engineCapacity": 1499}
MOT = {"registration": "AB12CDE", "make": "FORD", "model": "FOCUS", "primaryColour": "Silver",
       "hasOutstandingRecall": "No",
       "motTests": [{"completedDate": "2025-06-01T10:00:00.000Z", "testResult": "PASSED", "expiryDate": "2026-06-05",
                     "odometerValue": "41000", "odometerUnit": "MI", "odometerResultType": "READ",
                     "defects": [{"text": "Tyre worn", "type": "ADVISORY", "dangerous": False}]},
                    {"completedDate": "2026-06-01T10:00:00.000Z", "testResult": "PASSED", "expiryDate": "2027-06-05",
                     "odometerValue": "48210", "odometerUnit": "MI", "odometerResultType": "READ", "defects": []}]}


def make(tmp_path, answers=None):
    p = tmp_path / "config.json"
    p.write_text(json.dumps({"cameras": []}))
    cfg = Config(str(p))
    calls = []

    def opener(req):
        calls.append(req)
        url = req.full_url
        if answers and url in answers:
            a = answers[url]
            if isinstance(a, int):
                raise urllib.error.HTTPError(url, a, "x", {}, None)
            return 200, json.dumps(a).encode()
        if "login.microsoftonline.com" in url:
            return 200, json.dumps({"access_token": "TOK", "expires_in": 3599}).encode()
        if url == vimod.DVLA_URL:
            return 200, json.dumps(DVLA).encode()
        if url.startswith(vimod.MOT_URL):
            return 200, json.dumps(MOT).encode()
        raise AssertionError(url)

    now = [1_800_000_000.0]
    vi = vimod.VehicleInfo(cfg, str(tmp_path / "smart"), threaded=False, opener=opener, clock=lambda: now[0])
    return vi, calls, now, cfg


def test_off_until_a_key_and_keys_never_sent_back(tmp_path):
    vi, calls, _, cfg = make(tmp_path)
    assert not vi.on()
    assert vi.lookup("AB12 CDE")["found"] is False and not calls
    pub = vi.update_settings({"dvla_key": " secret-key "})
    assert pub["on"] and pub["saved"]["dvla_key"] and "secret-key" not in json.dumps(pub)
    assert cfg.data["vehicle_info"]["dvla_key"] == "secret-key"
    vi.update_settings({"dvla_key": "saved"})     # the placeholder doesn't overwrite it
    assert cfg.data["vehicle_info"]["dvla_key"] == "secret-key"


def test_dvla_lookup_summary_warnings_and_cache(tmp_path):
    vi, calls, now, _ = make(tmp_path)
    vi.update_settings({"dvla_key": "K"})
    info = vi.lookup("ab12 cde")
    assert info["found"] and info["make"] == "Ford" and info["colour"] == "Silver" and info["year"] == 2019
    assert info["warnings"] == ["Not taxed"]
    assert info["summary"] == "Silver Ford, 2019. Not taxed. MOT until 5 Jun 2027."
    req = calls[0]
    assert json.loads(req.data) == {"registrationNumber": "AB12CDE"} and req.get_header("X-api-key") == "K"
    vi.lookup("AB12CDE")
    assert len(calls) == 1                  # kept for 24 hours
    now[0] += 25 * 3600
    vi.lookup("AB12CDE")
    assert len(calls) == 2
    # Remembered over a restart.
    vi2 = vimod.VehicleInfo(vi.config, vi.folder, threaded=False, opener=lambda r: 1 / 0, clock=lambda: now[0])
    assert vi2.cached("AB12CDE")["make"] == "Ford"


def test_mot_history_adds_model_mileage_and_tests(tmp_path):
    vi, calls, _, _ = make(tmp_path)
    vi.update_settings({"dvla_key": "K", "mot_client_id": "id", "mot_client_secret": "sec", "mot_api_key": "ak",
                        "mot_token_url": "https://login.microsoftonline.com/t/oauth2/v2.0/token"})
    info = vi.lookup("AB12CDE")
    h = info["history"]
    assert h["model"] == "Focus" and h["miles"] == 48210 and h["tests"][0]["date"] == "2026-06-01"
    assert h["tests"][1]["defects"][0]["type"] == "ADVISORY"
    assert "Silver Ford Focus, 2019" in info["summary"] and "48,210 miles" in info["summary"]
    mot_req = calls[-1]
    assert mot_req.get_header("Authorization") == "Bearer TOK" and mot_req.get_header("X-api-key") == "ak"
    vi.lookup("XY99ZZZ")
    assert sum("login.microsoftonline" in c.full_url for c in calls) == 1   # token kept for its hour
    try:
        vi.update_settings({"mot_token_url": "https://evil.example/token"})
        assert False
    except ValueError:
        pass


def test_not_found_and_bad_key(tmp_path):
    vi, calls, now, _ = make(tmp_path, {vimod.DVLA_URL: 404})
    vi.update_settings({"dvla_key": "K"})
    info = vi.lookup("ZZ99ZZZ")
    assert info["found"] is False and not info.get("error")
    (tmp_path / "b").mkdir()
    vi, calls, now, _ = make(tmp_path / "b", {vimod.DVLA_URL: 403})
    vi.update_settings({"dvla_key": "K"})
    info = vi.lookup("AB12CDE")
    assert "wasn't accepted" in info["error"] and vi.public()["last_error"]
    vi.lookup("AB12CDE")
    assert len(calls) == 1          # not asked again straight away
    now[0] += vimod.ERROR_RETRY + 1
    vi.lookup("AB12CDE")
    assert len(calls) == 2


def test_pretend_answers_without_a_key(tmp_path):
    vi, calls, _, _ = make(tmp_path)
    vi.update_settings({"pretend": True})
    a, b = vi.lookup("AB12CDE"), vi.lookup("AB12 CDE")
    assert a["found"] and a["pretend"] and a["summary"].startswith("Pretend: ") and a["year"] == 2012
    assert a["make"] == b["make"] and a["history"]["tests"] and not calls
    assert vimod.year_of("AB62CDE") == 2012 and vimod.year_of("AB74CDE") == 2024


def test_parked_alert_carries_tax_and_mot(tmp_path):
    from test_smart import FRAME, FakePlates, colour_frame, drain, make as make_smart, vehicle
    hub, w, q, _, _ = make_smart(tmp_path)
    hub.smart.plates = FakePlates("AB12CDE", 0.9)
    hub.smart.vehicle_info.update_settings({"pretend": True})
    hub.smart.update_settings({"vehicles": {"enabled": True, "parked_minutes": 1}})
    spot = (0.3, 0.3, 0.9, 0.9)
    w.on_frame(FRAME, 1, False, None, False)
    for t in (2, 3, 4):
        w.on_frame(FRAME, t, False, [], False)
    f = colour_frame((30, 30, 200), spot)
    for t in range(10, 100, 5):
        w.on_frame(f, t, t == 10, [vehicle(spot)], False)
    got = drain(q, "vehicle_parked")
    assert len(got) == 1
    vi = got[0]["vehicle_info"]
    assert vi["plate"] == "AB12CDE" and vi["pretend"] and vi["summary"] in got[0]["message"]
