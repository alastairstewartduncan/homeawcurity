"""Today at a glance, and what each recording shows.

- Each recording in the list gets "vehicle" and "parcel" flags (next to "person"), so the
  Recordings tab can show only the ones with a car or a parcel in them. They come from the
  names noted on the recording while it was made ("Unknown vehicle", one of your cars,
  "Parcel"), and from the smart alerts of that day: a parcel is usually spotted just after the
  person who left it has gone, so an alert a little after a recording ended still counts for it.
- Today at a glance (top of the Live tab): how many recordings today had people, cars,
  parcels and animals in them. Tapping one opens Recordings for today, showing just those.

Cars and parcels need the smart features for them on (Smart tab), so the counts say whether
they are.
"""
import datetime

VEHICLE_WORDS = {"unknown vehicle", "vehicle", "parked vehicle"}
PARCEL_WORDS = {"parcel"}
# Animal names written on a recording by the wildlife log (wildlife.SPECIES), plus the model's own words.
ANIMAL_WORDS = {"fox", "cat", "dog", "bird", "badger", "hedgehog", "deer", "squirrel", "rabbit",
                "horse", "sheep", "cow", "other animal", "animal", "some birds"}
EVENT_KINDS = {"vehicle": "vehicle", "parcel_arrived": "parcel"}
AFTER_SECONDS = 180     # an alert this long after a recording ended still belongs to it


def _car_names(hub):
    smart = getattr(hub, "smart", None)
    try:
        return {str(c.get("name") or "").strip().lower() for c in smart.store.known["cars"]} - {""}
    except AttributeError:
        return set()


def _time(text):
    try:
        return datetime.datetime.fromisoformat(str(text)[:19])
    except (TypeError, ValueError):
        return None


def _events(hub, day):
    """The smart alerts for cars and parcels on that day, oldest first."""
    smart = getattr(hub, "smart", None)
    try:
        activity = list(smart.activity)
    except (AttributeError, TypeError):
        return []
    out = [a for a in activity if isinstance(a, dict) and a.get("type") in EVENT_KINDS
           and str(a.get("time") or "").startswith(day)]
    return out[::-1]


def _clip_for(event, clips, by_id):
    """The recording an alert belongs to: the one it names, or (on the same camera) the one it
    happened during or shortly after."""
    c = by_id.get(event.get("clip"))
    if c is not None:
        return c
    t = _time(event.get("time"))
    if t is None:
        return None
    best, best_gap = None, None
    for c in clips:
        if c.get("camera") != event.get("camera"):
            continue
        start = _time(c.get("start"))
        if start is None:
            continue
        end = start + datetime.timedelta(seconds=float(c.get("duration") or 0))
        if start - datetime.timedelta(seconds=10) <= t <= end + datetime.timedelta(seconds=AFTER_SECONDS):
            gap = max(0.0, (t - end).total_seconds())
            if best_gap is None or gap < best_gap:
                best, best_gap = c, gap
    return best


def _animal_clips(hub, day):
    """Recordings the wildlife log saw an animal in, that day."""
    wl = getattr(hub, "wildlife", None)
    try:
        entries = list(wl.entries)
    except (AttributeError, TypeError):
        return set()
    return {e.get("clip") for e in entries if isinstance(e, dict) and e.get("clip")
            and str(e.get("time") or "").startswith(day)}


def annotate(hub, day, clips):
    """Adds "vehicle" and "parcel" to each recording of one day (a list from Storage.clips).
    Returns the alerts that matched no recording, as {"vehicle": n, "parcel": n}."""
    cars = _car_names(hub)
    by_id = {c["id"]: c for c in clips}
    for c in clips:
        labels = {str(x).strip().lower() for x in c.get("seen") or []}
        c["vehicle"] = bool(labels & VEHICLE_WORDS or labels & cars)
        c["parcel"] = bool(labels & PARCEL_WORDS)
        c["animal"] = bool(labels & ANIMAL_WORDS) or c.get("trigger") == "animal"
    for cid in _animal_clips(hub, day):
        if cid in by_id:
            by_id[cid]["animal"] = True
    unmatched = {"vehicle": 0, "parcel": 0}
    for e in _events(hub, day):
        kind = EVENT_KINDS[e["type"]]
        c = _clip_for(e, clips, by_id)
        if c is None:
            unmatched[kind] += 1
        else:
            c[kind] = True
    return unmatched


def features_on(hub):
    """Whether cars and parcels are being looked for at all."""
    smart = getattr(hub, "smart", None)
    out = {"vehicle": False, "parcel": False}
    if smart is None:
        return out
    try:
        s = smart.settings
        out["vehicle"] = bool(s["vehicles"]["enabled"]) or bool(smart.log_plates_on())
        out["parcel"] = any(bool((c.get("parcel") or {}).get("enabled")) for c in s["cameras"].values())
    except (AttributeError, KeyError, TypeError):
        pass
    return out


def today(hub, day=None):
    """Counts for Today at a glance: recordings today with people, cars and parcels in them.
    A long visit split into several recordings counts once (the follow-on parts don't count)."""
    day = day or datetime.date.today().isoformat()
    clips = hub.storage.clips(day)
    unmatched = annotate(hub, day, clips)
    firsts = [c for c in clips if c.get("trigger") != "continued"]
    return {
        "date": day,
        "people": sum(1 for c in firsts if c.get("person")),
        "vehicles": sum(1 for c in firsts if c.get("vehicle")) + unmatched["vehicle"],
        "parcels": sum(1 for c in firsts if c.get("parcel")) + unmatched["parcel"],
        "animals": sum(1 for c in firsts if c.get("animal")),
        "recordings": len(firsts),
        "on": features_on(hub),
        "parcel_hint": _parcel_hint(hub),
    }


def _parcel_hint(hub):
    """When a parcel is likely today, from the delivery log (deliveries.py)."""
    d = getattr(hub, "deliveries", None)
    try:
        return d.hint() if d is not None else ""
    except Exception:
        return ""
