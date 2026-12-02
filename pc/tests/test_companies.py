"""Vehicle recalls (DVSA) and van business names checked on Companies House.  Run:  python -m pytest tests"""
import json
import os
import sys
import urllib.error

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from camhub import companies as comod  # noqa: E402
from camhub import recalls as recmod  # noqa: E402
from camhub import vehicleinfo as vimod  # noqa: E402
from camhub.config import Config  # noqa: E402

CSV = """Launch Date,Recalls Number,Make,Recalls Model Information,Concern,Defect,Remedy,Vehicle Numbers,Manufacturer Ref,Model,VIN Start,VIN End,Build Start,Build End
12/05/2023,R/2023/118,FORD,"FOCUS, KUGA",SEAT BELT,Buckle may not lock,Refit buckle,1200,23S10,FOCUS,X,Y,01/03/2018,30/09/2020
03/02/2021,R/2021/044,FORD,TRANSIT CUSTOM,FIRE RISK,Fuel line may rub,Fit a clip,800,21C05,TRANSIT CUSTOM,X,Y,01/01/2016,31/12/2019
04/04/2022,R/2022/010,VAUXHALL,CORSA,BRAKES,Brake hose,Replace hose,50,22B,CORSA,X,Y,01/01/2019,31/12/2021
"""


def config(tmp_path):
    tmp_path.mkdir(parents=True, exist_ok=True)
    p = tmp_path / "config.json"
    p.write_text(json.dumps({"cameras": []}))
    return Config(str(p))


# ---- recalls ----

def test_recall_list_parsed_and_matched_by_make_model_and_year():
    rows = recmod.parse(CSV)
    assert len(rows) == 3 and rows[0]["from"] == 2018 and rows[0]["to"] == 2020 and rows[0]["date"] == "2023-05-12"
    got = recmod.for_vehicle(rows, "Ford", "Focus", 2019)
    assert [r["ref"] for r in got] == ["R/2023/118"]
    assert recmod.for_vehicle(rows, "FORD", "FOCUS", 2012) == []           # built well before
    assert [r["ref"] for r in recmod.for_vehicle(rows, "Ford", "Transit Custom", 2017)] == ["R/2021/044"]
    assert recmod.for_vehicle(rows, "Ford", "Fiesta", 2019) == []
    assert recmod.for_vehicle(rows, "Ford", None, 2019) == []              # no model, no list
    assert recmod.recall_state("Yes") == "yes" and recmod.recall_state("No") == "no"
    assert recmod.recall_state("Unavailable") == "unknown" and recmod.recall_state(None) is None


def test_recall_list_downloads_weekly_and_survives_failure(tmp_path):
    now = [1_800_000_000.0]
    calls = []

    def opener(url):
        calls.append(url)
        if len(calls) == 2:
            raise OSError("offline")
        return CSV.encode()
    rl = recmod.RecallList(str(tmp_path), opener=opener, clock=lambda: now[0], threaded=False)
    assert rl.find("Ford", "Focus", 2019) and len(calls) == 1
    rl.find("Ford", "Focus", 2019)
    assert len(calls) == 1                     # fresh enough on disk
    os.utime(rl.path, (now[0] - 8 * 86400, now[0] - 8 * 86400))
    assert rl.find("Ford", "Focus", 2019)      # download failed: the old list still answers
    assert len(calls) == 2 and rl.status()["error"]
    rl.find("Ford", "Focus", 2019)
    assert len(calls) == 2                     # not tried again straight away


def test_lookup_adds_recall_state_and_model_recalls(tmp_path):
    from test_vehicleinfo import make
    vi, _, _, _ = make(tmp_path, {vimod.MOT_URL + "AB12CDE": {**__import__("test_vehicleinfo").MOT,
                                                              "hasOutstandingRecall": "Yes"}})
    vi.recalls = recmod.RecallList(str(tmp_path), opener=lambda url: CSV.encode(), threaded=False)
    vi.update_settings({"dvla_key": "k", "mot_client_id": "a", "mot_client_secret": "b", "mot_api_key": "c",
                        "mot_token_url": "https://login.microsoftonline.com/x/oauth2/v2.0/token"})
    info = vi.lookup("AB12CDE")
    assert info["recall"] == "yes" and "Outstanding safety recall" in info["warnings"]
    assert [r["ref"] for r in info["recalls"]] == ["R/2023/118"]
    assert "recall that hasn't been fixed" in info["summary"]
    c = vimod.compact(info)
    assert c["recall"] == "yes" and c["recalls"] == 1
    assert vimod.links("AB12CDE")["recalls"] == recmod.CHECK_URL
    vi.update_settings({"recall_list": False})
    assert vi.lookup("AB12CDE", fresh=True)["recalls"] == []


def test_pretend_answers_have_recalls(tmp_path):
    seen = {vimod.pretend(p)["recall"] for p in ("AB12CDE", "XY19ABC", "LM68ZZZ", "AA11AAA", "BB22BBB", "CC33CCC",
                                                 "DD44DDD", "EE55EEE", "FF66FFF", "GG17GGG", "HH18HHH")}
    assert seen <= {"yes", "no", "unknown"} and len(seen) >= 2


# ---- the writing on vans ----

def test_business_name_phone_and_website_picked_from_van_writing():
    lines = [{"text": "SMITH SONS", "sure": 0.9, "height": 0.12},
             {"text": "PLUMBING HEATING LTD", "sure": 0.85, "height": 0.08},
             {"text": "TEL 07700 900123", "sure": 0.9, "height": 0.05},
             {"text": "WWWSMITHPLUMBINGCOUK", "sure": 0.8, "height": 0.04},
             {"text": "AB12CDE", "sure": 0.95, "height": 0.03},
             {"text": "TRANSIT CUSTOM", "sure": 0.9, "height": 0.02}]
    w = comod.describe_writing(lines)
    assert w["names"][0] == "Plumbing Heating Ltd" and "Smith Sons" in w["names"]
    assert w["phones"] == ["07700900123"] and w["websites"] == ["smithplumbing.co.uk"]
    assert not any("Ab12" in n or "Transit" in n for n in w["names"])


def test_lines_put_together_from_words():
    found = [{"text": "SONS", "sure": 0.9, "x": 300, "x2": 400, "y": 101, "h": 40},
             {"text": "SMITH", "sure": 0.9, "x": 100, "x2": 280, "y": 100, "h": 42},
             {"text": "07700900123", "sure": 0.8, "x": 100, "x2": 300, "y": 200, "h": 20}]
    lines = comod.lines_of(found, 1000)
    assert lines[0]["text"] == "SMITH SONS" and lines[1]["text"] == "07700900123"


def test_names_compared_ignoring_ltd_and_ampersands():
    assert comod.alike("Smith & Sons Plumbing Ltd", "SMITH AND SONS PLUMBING LIMITED") == 1.0
    assert comod.alike("Smith Plumbing", "SMITH PLUMBING & HEATING LTD") >= 0.8
    assert comod.alike("Smith Plumbing", "JONES ROOFING LTD") < 0.6
    assert comod.area_of("1 High Street, Leeds, LS1 1AA") == "Leeds"


# ---- Companies House ----

SEARCH = {"items": [
    {"title": "SMITH & SONS PLUMBING LIMITED", "company_number": "01234567", "company_status": "active",
     "company_type": "ltd", "date_of_creation": "2012-04-01", "address_snippet": "1 High Street, Leeds, LS1 1AA"},
    {"title": "SMITH PLUMBING SERVICES LTD", "company_number": "07654321", "company_status": "dissolved",
     "company_type": "ltd", "date_of_creation": "2009-01-01", "date_of_cessation": "2019-05-01",
     "address_snippet": "Unit 2, York, YO1 1AA"}]}
PROFILE = {"company_number": "01234567", "sic_codes": ["43220"], "accounts": {"overdue": True},
           "confirmation_statement": {"overdue": False}}


def companies(tmp_path, answers=None):
    calls = []

    def opener(req):
        calls.append(req)
        assert req.headers["Authorization"].startswith("Basic ")
        url = req.full_url
        for k, a in (answers or {}).items():
            if k in url:
                if isinstance(a, int):
                    raise urllib.error.HTTPError(url, a, "x", {}, None)
                return 200, json.dumps(a).encode()
        if "/search/companies" in url:
            return 200, json.dumps(SEARCH).encode()
        if "/company/" in url:
            return 200, json.dumps(PROFILE).encode()
        raise AssertionError(url)
    now = [1_800_000_000.0]
    co = comod.Companies(config(tmp_path), str(tmp_path / "smart"), opener=opener, clock=lambda: now[0],
                         waste_opener=lambda req: (200, b'{"items": []}'))
    return co, calls, now


def test_company_check_off_until_key_and_key_never_sent_back(tmp_path):
    co, calls, _ = companies(tmp_path)
    assert not co.on() and co.check("Smith Plumbing")["off"] and not calls
    pub = co.update_settings({"api_key": "abcd-1234-efgh-5678"})
    assert pub["on"] and pub["saved"] and "abcd" not in json.dumps(pub)
    co.update_settings({"api_key": "saved"})
    assert co.settings["api_key"] == "abcd-1234-efgh-5678"
    try:
        co.update_settings({"api_key": "not a key!"})
        assert False
    except ValueError:
        pass


def test_active_company_found_with_late_accounts(tmp_path):
    co, calls, _ = companies(tmp_path)
    co.update_settings({"api_key": "abcd-1234"})
    c = co.check("Smith & Sons Plumbing Ltd")
    assert c["found"] and c["best"]["number"] == "01234567" and c["best"]["status_words"] == "Active"
    assert c["best"]["does"] == "building work" and c["best"]["address_area"] == "Leeds"
    assert c["flag"] == "late" and "accounts are overdue" in c["verdict"]
    assert "q=Smith" in calls[0].full_url
    n = len(calls)
    co.check("SMITH AND SONS PLUMBING")          # same name: kept for a week
    assert len(calls) == n


def test_dissolved_company_and_no_company(tmp_path):
    co, _, _ = companies(tmp_path, {"/search/companies": {"items": [SEARCH["items"][1]]}})
    co.update_settings({"api_key": "abcd-1234"})
    c = co.check("Smith Plumbing Services")
    assert c["flag"] == "closed" and "dissolved" in c["verdict"].lower()
    co2, _, _ = companies(tmp_path / "b", {"/search/companies": {"items": []}})
    co2.update_settings({"api_key": "abcd-1234"})
    c = co2.check("Bob The Builder")
    assert not c["found"] and c["flag"] is None and "sole trader" in c["verdict"]


def test_bad_key_and_too_many_asks(tmp_path):
    co, _, now = companies(tmp_path, {"/search/companies": 401})
    co.update_settings({"api_key": "abcd-1234"})
    c = co.check("Smith Plumbing")
    assert c["flag"] == "error" and "API key" in c["error"] and co.public()["last_error"]
    co2, calls, now = companies(tmp_path / "b", {"/search/companies": 429})
    co2.update_settings({"api_key": "abcd-1234"})
    co2.check("Smith Plumbing")
    n = len(calls)
    assert "too often" in co2.check("Jones Roofing")["error"] and len(calls) == n


def test_van_seen_kept_and_found_by_plate_clip_or_sighting(tmp_path):
    co, _, _ = companies(tmp_path)
    co.update_settings({"api_key": "abcd-1234"})
    lines = [{"text": "SMITH SONS PLUMBING LTD", "sure": 0.9, "height": 0.1},
             {"text": "07700 900123", "sure": 0.9, "height": 0.05}]
    e = co.van_seen(lines, plate="AB12CDE", clip="c1", sighting="s_1", camera="cam1")
    assert e["company"]["found"] and e["phones"] == ["07700900123"]
    assert co.van_for(plate="AB12 CDE") is not None and co.van_for(clip="c1") is not None
    assert co.van_for(sightings=["s_1"]) is not None and co.van_for(clip="nope") is None
    assert co.van_seen([{"text": "AB12CDE", "sure": 0.9, "height": 0.1}]) is None
    v = comod.compact(e)
    assert v["company"] == "SMITH & SONS PLUMBING LIMITED" and v["flag"] == "late"
    assert '"Smith Sons Plumbing Ltd"' in comod.alert_words(v)
    co2 = comod.Companies(co.config, str(tmp_path / "smart"))   # remembered over a restart
    assert co2.van_for(clip="c1") is not None


def test_pretend_company_answers(tmp_path):
    co, calls, _ = companies(tmp_path)
    co.update_settings({"pretend": True})
    flags = {co.check(n)["flag"] for n in comod.PRETEND_NAMES + ["Acme Ltd", "Best Builders", "Top Roofs Ltd"]}
    assert not calls and flags <= {"ok", "late", "closed", None} and len(flags) >= 2


def test_parked_alert_names_the_van_company(tmp_path):
    from test_smart import FRAME, FakePlates, colour_frame, drain, make as make_smart, vehicle
    hub, w, q, _, _ = make_smart(tmp_path)
    hub.smart.plates = FakePlates("AB12CDE", 0.9)

    class FakeVan:
        available = True

        def read(self, img):
            return [{"text": "SMITH SONS PLUMBING LTD", "sure": 0.9, "height": 0.1}]
    hub.smart.van_reader = FakeVan()
    hub.smart.companies.update_settings({"pretend": True})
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
    assert got[0]["van"]["name"] == "Smith Sons Plumbing Ltd"
    assert 'The van says "Smith Sons Plumbing Ltd"' in got[0]["message"]


def test_name_over_two_lines_and_split_words_put_together():
    lines = [{"text": "SMITH 8C SONS", "sure": 0.9, "height": 0.11, "y": 0.25},
             {"text": "PLUMBING 8C HEATING LTD", "sure": 0.9, "height": 0.066, "y": 0.4},
             {"text": "07700 900123", "sure": 0.9, "height": 0.05, "y": 0.55}]
    assert comod.names_in(lines)[0] == "Smith & Sons Plumbing & Heating Ltd"
    lines = [{"text": "NORTHWAY BUIL DERS", "sure": 0.9, "height": 0.08, "y": 0.25},
             {"text": "EXTENSIONS A LOFTS I ROOFING", "sure": 0.7, "height": 0.044, "y": 0.4}]
    assert comod.names_in(lines)[0] == "Northway Builders"
    assert comod.website_in("WWSSMITHPLUMBINGSCOUK") == "smithplumbing.co.uk"
