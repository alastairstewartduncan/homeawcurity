"""Festive fun: Father Christmas and his sleigh, with a cracker joke, on some recordings.

Only the app draws it, over the picture. The saved recordings and photos are never changed,
so nothing festive ends up in evidence or backups. The "Festive photo" in the player makes a
separate copy with the sleigh drawn in, for sharing.

Settings ("festive" in config.json):
  mode: "season" (1 December to 6 January, the default), "always" or "off".
"""
import datetime

MODES = ("season", "always", "off")
DEFAULTS = {"mode": "season"}


def in_season(day=None):
    day = day or datetime.date.today()
    return day.month == 12 or (day.month == 1 and day.day <= 6)


def settings(config):
    raw = (getattr(config, "data", None) or {}).get("festive") or {}
    mode = raw.get("mode") if raw.get("mode") in MODES else DEFAULTS["mode"]
    return {"mode": mode}


def status(config, day=None):
    s = settings(config)
    season = in_season(day)
    active = s["mode"] == "always" or (s["mode"] == "season" and season)
    return {"settings": s, "season": season, "active": active}


def add_routes(app, hub):
    from fastapi import HTTPException, Request

    @app.get("/api/festive")
    def get_festive():
        return status(hub.config)

    @app.put("/api/festive")
    async def put_festive(request: Request):
        body = await request.json() or {}
        mode = body.get("mode")
        if mode not in MODES:
            raise HTTPException(400, "mode must be season, always or off")
        hub.config.data["festive"] = {"mode": mode}
        hub.config.save()
        return status(hub.config)
