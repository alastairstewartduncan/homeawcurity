"""The order cameras are shown in on the Live tab, and everywhere else that lists them."""
import json
import os
import sys

from fastapi.testclient import TestClient

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from camhub import auth  # noqa: E402
from camhub.__main__ import Hub  # noqa: E402
from camhub.config import Config  # noqa: E402
from camhub.server import create_app  # noqa: E402


def test_order_is_saved_and_used(tmp_path):
    path = tmp_path / "config.json"
    path.write_text(json.dumps({
        "server": {"password_hash": auth.hash_password("pw123456")},
        "storage": {"path": str(tmp_path / "rec")},
        "cameras": [{"id": i, "name": i.title()} for i in ("garden", "front", "garage")]}))
    hub = Hub(Config(str(path)))
    hub.ring.camera_list = lambda: [{"id": "ring-7", "name": "Front door", "ring": True}]
    c = TestClient(create_app(hub))
    assert c.put("/api/cameras/order", json={"order": ["front"]}).status_code == 401
    c.post("/api/login", json={"password": "pw123456"})
    shown = lambda: [x["id"] for x in c.get("/api/status").json()["cameras"]]  # noqa: E731
    assert shown() == ["garden", "front", "garage"]

    r = c.put("/api/cameras/order", json={"order": ["ring-7", "garage", "gone", "garage", "garden"]})
    assert r.json() == {"order": ["ring-7", "garage", "garden"]}
    assert shown() == ["garage", "garden", "front"]            # one that isn't in it goes last
    assert c.get("/api/status").json()["camera_order"] == ["ring-7", "garage", "garden"]
    assert [x["id"] for x in c.get("/api/cameras").json()] == ["garage", "garden", "front"]

    again = Config(str(path))
    assert again.data["camera_order"] == ["ring-7", "garage", "garden"]
    # "The first camera" (weather, door photos) doesn't change with the order on screen.
    assert [x["id"] for x in again.cameras] == ["garden", "front", "garage"]

    for bad in ({}, {"order": "front"}, {"order": [1]}, ["front"]):
        assert c.put("/api/cameras/order", json=bad).status_code == 400
