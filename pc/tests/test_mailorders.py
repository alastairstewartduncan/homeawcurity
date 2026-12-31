"""Which order is that parcel? Delivery emails matched to parcels (mailorders.py)."""
import datetime
import email.message
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from camhub import deliveries, mailorders, stories  # noqa: E402
from test_captions_deliveries import make_hub  # noqa: E402

NOW = datetime.datetime(2026, 12, 1, 10, 30)


def mail(frm, subject, body, when=NOW, html=False):
    m = email.message.EmailMessage()
    m["From"] = frm
    m["Subject"] = subject
    m["Date"] = when.strftime("%a, %d %b %Y %H:%M:%S") + " +0000"
    if html:
        m.set_content("<html><body>" + body + "</body></html>", subtype="html")
    else:
        m.set_content(body)
    return m


def local(t):
    """Email Date headers are UTC; parse() turns them into this PC's local time."""
    return t.replace(tzinfo=datetime.timezone.utc).astimezone().replace(tzinfo=None)


def test_amazon_dispatched():
    e = mailorders.parse(mail('"Amazon.co.uk" <shipment-tracking@amazon.co.uk>',
                              'Dispatched: "Anker USB-C cable, 2m" and 1 more item',
                              "Arriving Wednesday 2 December\nOrder # 202-1234567-1234567\nTrack package"))
    assert e["stage"] == "shipped"
    assert e["shop"] == "Amazon"
    assert e["item"] == "Anker USB-C cable, 2m"
    assert e["order_no"] == "202-1234567-1234567"
    assert e["due"] == "2026-12-02"


def test_dpd_out_for_delivery_with_slot_and_shop():
    e = mailorders.parse(mail("DPD <noreply@dpd.co.uk>", "Your DPD parcel from Argos is on its way today",
                              "<p>Hi, your parcel from Argos is out for delivery.</p><p>Your driver Sam will deliver "
                              "between 10:15 and 11:15 today.</p><p>Parcel number: 15501234567890</p>", html=True))
    assert e["stage"] == "out"
    assert e["courier"] == "DPD"
    assert e["shop"] == "Argos"
    assert e["window"] == ["10:15", "11:15"]
    assert e["due"] == local(NOW).date().isoformat()
    assert e["tracking"] == "15501234567890"
    assert e["via_courier"]


def test_royal_mail_delivered_and_not_delivery():
    e = mailorders.parse(mail("Royal Mail <no-reply@royalmail.com>", "Your item has been delivered",
                              "Your item from Boots was delivered at 9:52am. Tracking number: AB123456789GB"))
    assert e["stage"] == "delivered" and e["courier"] == "Royal Mail" and e["shop"] == "Boots"
    assert e["tracking"] == "AB123456789GB"
    assert e["delivered"].endswith("09:52:00")
    assert mailorders.parse(mail("Shop <news@shop.com>", "Black Friday deals: 50% off", "Free delivery")) is None
    assert mailorders.parse(mail("Friend <a@b.com>", "Lunch?", "See you at 1")) is None
    will = mailorders.parse(mail("Argos <orders@argos.co.uk>", "Your order has been dispatched",
                                 "It will be delivered on Friday 4 December by DPD."))
    assert will["stage"] == "shipped" and will["due"] == "2026-12-04"


def setup(tmp_path):
    hub = make_hub(tmp_path)
    d = deliveries.Deliveries(hub)
    m = hub.mail_orders
    hub.config.data["mail_orders"].update({"enabled": True, "address": "me@gmail.com",
                                           "password": mailorders.hide("abcd")})
    return hub, d, m


def test_shop_and_courier_emails_merge_and_guess(tmp_path):
    hub, d, m = setup(tmp_path)
    day = local(NOW).date().isoformat()
    m.add({"time": f"{day}T07:00:00", "subject": "Dispatched", "stage": "shipped", "shop": "Argos",
           "item": "Kettle", "order_no": "AR123456"})
    m.add({"time": f"{day}T08:00:00", "subject": "Out for delivery", "stage": "out", "shop": "Argos",
           "courier": "DPD", "tracking": "15501234567890", "due": day, "window": ["10:15", "11:15"],
           "via_courier": True})
    m.add({"time": f"{day}T06:00:00", "subject": "Dispatched", "stage": "shipped", "shop": "Amazon",
           "item": "Cable", "order_no": "202-1234567-1234567", "due": "2026-12-05"})
    assert len(m.orders) == 2
    argos = next(o for o in m.orders if o["shop"] == "Argos")
    assert argos["stage"] == "out" and argos["item"] == "Kettle" and argos["courier"] == "DPD"
    g = m.guess(datetime.datetime.fromisoformat(f"{day}T10:40:00"))
    assert g["confidence"] == "probably" and g["shop"] == "Argos"
    assert g["text"] == "Probably your Argos order (Kettle), with DPD."
    # Hours away from its slot: not that one.
    late = m.guess(datetime.datetime.fromisoformat(f"{day}T18:40:00"))
    assert late is None or late["confidence"] == "maybe"
    exp = m.expected(datetime.datetime.fromisoformat(f"{day}T09:00:00"))
    assert [o["shop"] for o in exp] == ["Argos", "Amazon"]
    assert exp[0]["when"] == "today 10:15 to 11:15"
    assert "Expecting 1 parcel today: Argos (10:15 to 11:15)" in m.today_text(
        datetime.datetime.fromisoformat(f"{day}T09:00:00"))


def test_late_delivered_email_sends_follow_up(tmp_path):
    hub, d, m = setup(tmp_path)
    arrived = datetime.datetime.now().replace(microsecond=0) - datetime.timedelta(minutes=20)
    d.note({"type": "parcel_arrived", "camera": "front", "camera_name": "Front",
            "time": arrived.isoformat(), "clip": "c1"})
    assert m.rematch() == []
    m.add({"time": (arrived + datetime.timedelta(minutes=6)).isoformat(timespec="seconds"),
           "subject": "Delivered", "stage": "delivered", "shop": "Boots", "courier": "Royal Mail",
           "tracking": "AB123456789GB", "delivered": (arrived + datetime.timedelta(minutes=2)).isoformat(timespec="seconds")})
    got = []
    q = hub.events.subscribe()
    sent = m.rematch()
    assert len(sent) == 1
    assert sent[0]["type"] == "parcel_matched" and "Boots" in sent[0]["title"]
    got = q.get(timeout=1)
    assert got["type"] == "parcel_matched" and got["alert"]
    assert d.records[-1]["order"]["shop"] == "Boots"
    assert m.rematch() == []          # only once
    assert "Boots" in d.overview()["recent"][0]["order"]


def test_parcel_alert_and_story_name_the_order(tmp_path):
    hub, d, m = setup(tmp_path)
    now = datetime.datetime.now().replace(microsecond=0)
    m.add({"time": now.isoformat(), "subject": "Out", "stage": "out", "shop": "Argos", "courier": "DPD",
           "due": now.date().isoformat(), "tracking": "15501234567890"})
    g = m.for_alert(now)
    assert g["confidence"] == "probably"
    parts = [{"type": "person", "time": now.isoformat()},
             {"type": "parcel_arrived", "time": now.isoformat(), "order": g}]
    title, text = stories.narrate(parts)
    assert title == "A DPD courier left a parcel (your Argos order)"
    # Off: no guess, and the alert stays as it was.
    hub.config.data["mail_orders"]["enabled"] = False
    assert m.for_alert(now) is None


def test_settings_password_hidden_and_hosts(tmp_path):
    s = mailorders.clean_settings({"enabled": True, "address": "me@gmail.com", "password": "abcd efgh ijkl mnop"})
    assert s["password"] != "abcdefghijklmnop" and mailorders.reveal(s["password"]) == "abcdefghijklmnop"
    assert mailorders.clean_settings({"password": "saved"}, s)["password"] == s["password"]
    assert mailorders.guess_host("me@gmail.com") == "imap.gmail.com"
    assert mailorders.guess_host("me@example.co.uk") == ""
    try:
        mailorders.clean_settings({"address": "not an email"})
        assert False
    except ValueError:
        pass
    hub, d, m = setup(tmp_path)
    pub = m.public()
    assert "abcd" not in json.dumps(pub) and hub.config.data["mail_orders"]["password"] not in json.dumps(pub)
    assert pub["ready"] and pub["app_password_link"]


class FakeIMAP:
    log = []

    def __init__(self, host, port, timeout=None):
        self.host = host
        self.msgs = {b"7": mail('"Amazon.co.uk" <shipment-tracking@amazon.co.uk>', 'Arriving today: "Bird feeder"',
                                "Arriving today 7am - 9pm\nOrder # 202-7654321-7654321",
                                # sent now: check() forgets orders over KEEP_DAYS old, by the real clock
                                when=datetime.datetime.now(datetime.timezone.utc)).as_bytes(),
                     b"8": mail("Friend <a@b.com>", "Dinner", "Tonight?").as_bytes()}

    def login(self, user, pw):
        FakeIMAP.log.append(("login", user, pw))

    def select(self, folder, readonly=False):
        FakeIMAP.log.append(("select", folder, readonly))
        return "OK", [b"2"]

    def response(self, code):
        return code, [b"99"]

    def uid(self, cmd, *args):
        if cmd == "search":
            return "OK", [b"7 8"]
        uids, what = args
        assert "PEEK" in what      # never marks anything as read
        out = []
        for u in uids.split(","):
            raw = self.msgs[u.encode()]
            if "HEADER.FIELDS" in what:
                head = raw.split(b"\n\n")[0]
                out.append((f"{u} (UID {u} RFC822.SIZE {len(raw)} BODY[HEADER.FIELDS (FROM SUBJECT)] {{9}}".encode(), head))
            else:
                out.append((f"{u} (UID {u} BODY[] {{9}}".encode(), raw))
            out.append(b")")
        return "OK", out

    def logout(self):
        pass


def test_check_reads_inbox_read_only(tmp_path, monkeypatch):
    hub, d, m = setup(tmp_path)
    monkeypatch.setattr(mailorders.imaplib, "IMAP4_SSL", FakeIMAP)
    assert m.check() == 1
    assert ("login", "me@gmail.com", "abcd") in FakeIMAP.log
    assert ("select", '"INBOX"', True) in FakeIMAP.log
    assert m.orders[0]["item"] == "Bird feeder" and m.orders[0]["stage"] == "out"
    assert m.check() == 0              # already seen
    saved = json.load(open(m.path))
    assert "Tonight" not in json.dumps(saved) and "Arriving today 7am" not in json.dumps(saved)
