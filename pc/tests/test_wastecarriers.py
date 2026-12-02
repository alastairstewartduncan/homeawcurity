"""Vans checked on the Environment Agency's waste carrier register.  Run:  python -m pytest tests"""
import json
import os
import sys
import urllib.error

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from camhub import companies as comod  # noqa: E402
from camhub import wastecarriers as wmod  # noqa: E402
from test_companies import config  # noqa: E402

NOW = 1_800_000_000.0   # 15 Jan 2027


def item(number, name, tier="Upper", expiry="2029-10-19", trading=None):
    it = {"@id": "http://environment.data.gov.uk/public-register/waste-carriers-brokers/registration/" + number,
          "registrationNumber": number, "registrationDate": "2026-09-21",
          "holder": {"name": name, "type": ["http://xmlns.com/foaf/0.1/Agent"]},
          "registrationType": {"label": "Carrier, Broker, Dealer"},
          "applicantType": {"prefLabel": "Sole trader"},
          "site": {"siteAddress": {"address": "6, FOLLY CRESCENT, HIGHWORTH, SWINDON, SN6 7JW, United Kingdom",
                                   "locality": "SWINDON", "organization_name": trading or name, "postcode": "SN6 7JW"}},
          "tier": {"label": tier}}
    if expiry:
        it["expiryDate"] = expiry
    return it


REGISTER = {"meta": {"limit": 2000}, "items": [
    item("CBDU359003", "GREAT WESTERN CLEARANCE LLP"),
    item("CBDL593496", "LEO SMITH", tier="Lower", expiry=None, trading="LEO'S CLEARANCES"),
    item("CBDU111111", "OLD TIP RUBBISH REMOVALS LTD", expiry="2025-03-01"),
]}


def make(tmp_path, answers=None):
    calls = []

    def opener(req):
        calls.append(req.full_url)
        assert "Authorization" not in req.headers           # no key, nothing personal
        url = req.full_url
        for k, a in (answers or {}).items():
            if k in url:
                if isinstance(a, int):
                    raise urllib.error.HTTPError(url, a, "x", {}, None)
                return 200, json.dumps(a).encode()
        if "/registration/" in url:
            num = url.rsplit("/", 1)[1].replace(".json", "")
            got = [it for it in REGISTER["items"] if it["registrationNumber"] == num]
            if not got:
                raise urllib.error.HTTPError(url, 404, "x", {}, None)
            return 200, json.dumps({"items": got}).encode()
        if "/registration.json?" in url:
            return 200, json.dumps(REGISTER).encode()
        raise AssertionError(url)
    co = comod.Companies(config(tmp_path), str(tmp_path / "smart"), opener=lambda r: (_ for _ in ()).throw(AssertionError("CH")),
                         clock=lambda: NOW, waste_opener=opener)
    return co, calls


def test_numbers_read_off_vans_even_when_misread():
    assert wmod.numbers_in("WASTE CARRIER NO C8DU 1234S6") == [("england", "CBDU123456")]
    assert wmod.numbers_in("REG NO CBDL12345O") == [("england", "CBDL123450")]
    assert wmod.numbers_in("WCR/R/1234567") == [("scotland", "WCR/R/1234567")]
    assert wmod.numbers_in("ROC UT 1234") == [("northern_ireland", "ROC UT 1234")]
    assert wmod.numbers_in("SMITH ROOFING 07700 900123") == []


def test_which_vans_are_waste_businesses():
    assert wmod.is_waste_trade(["A1 RUBBISH CLEARANCE"]) and wmod.is_waste_trade(["MAN AND VAN"])
    assert wmod.is_waste_trade(["SKIP HIRE"]) and wmod.is_waste_trade(["GARDEN WASTE COLLECTIONS"])
    assert not wmod.is_waste_trade(["SMITH PLUMBING LTD"]) and not wmod.is_waste_trade(["TRANSIT VAN"])


def test_register_entry_read():
    b = wmod.from_item(REGISTER["items"][0])
    assert b["number"] == "CBDU359003" and b["tier"] == "Upper" and b["expires"] == "2029-10-19"
    assert b["area"] == "Swindon" and b["applicant"] == "Sole trader" and not b["expired"]


def test_number_on_van_looked_up(tmp_path):
    co, calls = make(tmp_path)
    w = co.check_waste(number="CBDU359003")
    assert w["found"] and w["flag"] == "ok" and "upper tier waste carrier" in w["verdict"] and "19 Oct 2029" in w["verdict"]
    assert calls[0].endswith("/registration/CBDU359003.json")
    co.check_waste(number="CBDU359003")
    assert len(calls) == 1                              # kept for a week
    w = co.check_waste(number="CBDU999999")
    assert not w["found"] and w["flag"] == "bad_number" and "isn't on" in w["verdict"]
    w = co.check_waste(number="CBDU111111")
    assert w["flag"] == "expired" and "ran out on 1 Mar 2025" in w["verdict"]


def test_name_searched_including_trading_names(tmp_path):
    co, calls = make(tmp_path)
    w = co.check_waste(name="Great Western Clearance", waste_trade=True)
    assert w["found"] and w["best"]["number"] == "CBDU359003" and w["flag"] == "ok"
    assert "name-search=GREAT+WESTERN+CLEARANCE" in calls[0]
    w = co.check_waste(name="Leo's Clearances", waste_trade=True)
    assert w["found"] and w["best"]["tier"] == "Lower" and "until" not in w["verdict"]
    w = co.check_waste(name="Dodgy Dave Rubbish", waste_trade=True)
    assert w["flag"] == "missing" and "registration number" in w["verdict"]
    w = co.check_waste(name="Smith Plumbing", waste_trade=False)
    assert w["flag"] is None and w["verdict"] is None    # a plumber needn't be on it


def test_scottish_number_linked_not_looked_up(tmp_path):
    co, calls = make(tmp_path)
    w = co.check_waste(number="WCR/R/1234567", region="scotland")
    assert w["flag"] == "other_region" and "SEPA" in w["verdict"] and not calls


def test_register_down_is_an_error_not_a_warning(tmp_path):
    co, _ = make(tmp_path, {"/registration": 503})
    w = co.check_waste(name="Great Western Clearance")
    assert w["flag"] == "error" and co.public()["waste_error"]


def test_van_read_without_companies_house_key(tmp_path):
    co, calls = make(tmp_path)
    assert not co.on() and co.reading_vans()
    lines = [{"text": "DODGY DAVE RUBBISH CLEARANCE", "sure": 0.9, "height": 0.1},
             {"text": "07700 900123", "sure": 0.9, "height": 0.05}]
    e = co.van_seen(lines, clip="c1")
    assert e["waste"]["flag"] == "missing" and e["company"] is None
    v = comod.compact(e)
    assert v["waste"]["flag"] == "missing"
    assert "⚠ Not found on the waste carrier register" in comod.alert_words(v)
    lines = [{"text": "GREAT WESTERN", "sure": 0.9, "height": 0.1},
             {"text": "CLEARANCE", "sure": 0.9, "height": 0.08},
             {"text": "WASTE CARRIER CBDU359003", "sure": 0.8, "height": 0.03}]
    e = co.van_seen(lines, clip="c2")
    assert e["carrier_numbers"] == ["CBDU359003"] and e["waste"]["flag"] == "ok"
    assert "registered upper tier waste carrier" in comod.alert_words(comod.compact(e))
    co.update_settings({"waste_check": False})
    assert not co.reading_vans()


def test_plumber_not_on_register_says_nothing(tmp_path):
    co, _ = make(tmp_path)
    e = co.van_seen([{"text": "SMITH PLUMBING LTD", "sure": 0.9, "height": 0.1}])
    assert e["waste"]["flag"] is None and comod.compact(e)["waste"] is None
    assert "waste" not in comod.alert_words(comod.compact(e)).lower()


def test_pretend_waste_answers(tmp_path):
    co, calls = make(tmp_path)
    co.update_settings({"pretend": True})
    flags = {co.check_waste(name=n)["flag"] for n in ("A1 Clearances", "Bob's Skips", "Junk Away", "Man And Van Leeds",
                                                     "Quick Rubbish", "Green Waste", "Tip Runs", "Clear It")}
    assert not calls and flags <= {"ok", "expired", "missing"} and len(flags) >= 2
