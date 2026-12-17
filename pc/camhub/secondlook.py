"""AI second opinion on people it isn't sure about.

When face recognition isn't sure ("Is this Sarah?"), or someone it doesn't know is here, the
close-up and the whole picture go to your AI model (AI tab > AI sources: your local model, or a
service you added) with up to two of the named person's own face photos. It answers:

- for "Is this Sarah?": does it look like the same person (yes, no or can't tell)? The answer
  is shown with the question, so you can answer it quicker. It never decides on its own.
- for anyone: what they look like and are doing, in a line ("Man in a dark hooded coat
  carrying a parcel, walking to the front door"). Added to the alert in Recent smart alerts
  (as a "person_described" event, which sends no phone alert).

Off unless switched on (Smart tab > Family and friends). Only pictures from your property's
alerts are sent, at most MAX_PER_HOUR an hour. With a local model nothing leaves the PC.

Settings (config.json smart.second_opinion): {"enabled": false, "source": "", "model": ""}
"""
import logging
import queue
import threading
import time

from . import ai

log = logging.getLogger("camhub.secondlook")

DEFAULT_SECOND = {"enabled": False, "source": "", "model": ""}
MAX_PER_HOUR = 20
SYSTEM = (
    "You look at pictures from a home security camera in the UK. Picture 1 is a close-up of a "
    "person, picture 2 the whole camera view. Any further pictures are face photos of a named "
    "family member. Reply with JSON only: {\"same\": \"yes\"|\"no\"|\"unsure\", \"sure\": 0 to 1, "
    "\"description\": one short line (under 20 words) saying what the person looks like (build, "
    "clothes, hat or hood, glasses), what they are carrying and what they are doing}. "
    "\"same\" says whether the close-up shows the same person as the family photos; use \"unsure\" "
    "when there are no family photos or the face can't be seen well enough. Describe only what "
    "can be seen. Never guess anyone's name, age, race or religion.")


def clean(body, current=None):
    out = dict(DEFAULT_SECOND)
    out.update(current or {})
    body = body if isinstance(body, dict) else {}
    if "enabled" in body:
        out["enabled"] = bool(body["enabled"])
    for k in ("source", "model"):
        if k in body:
            out[k] = str(body[k] or "")[:120]
    return out


class SecondOpinion:
    def __init__(self, smart, threaded=True, clock=time.time):
        self.smart = smart
        self.clock = clock
        self._q = queue.Queue(maxsize=6)
        self._times = []
        self._threaded = threaded
        if threaded:
            threading.Thread(target=self._work, name="ai-second-opinion", daemon=True).start()

    @property
    def settings(self):
        return self.smart.settings.get("second_opinion") or DEFAULT_SECOND

    def _runner(self):
        return getattr(self.smart.hub, "agents", None)

    @property
    def on(self):
        return bool(self.settings.get("enabled")) and self._runner() is not None

    def ask(self, job):
        """job: {"close": jpeg, "picture": jpeg, "refs": [jpeg], "person_name", "camera",
        "camera_name", "question": id or None, "event": {"time", "camera", "title"} or None}.
        False when it's off or busy."""
        if not self.on or not job.get("close"):
            return False
        now = self.clock()
        self._times = [t for t in self._times if now - t < 3600]
        if len(self._times) >= MAX_PER_HOUR:
            return False
        self._times.append(now)
        if not self._threaded:
            self.run(job)
            return True
        try:
            self._q.put_nowait(job)
            return True
        except queue.Full:
            return False

    def _work(self):
        while True:
            job = self._q.get()
            try:
                self.run(job)
            except ai.AIError as e:
                log.warning("AI second opinion didn't work: %s", e)
            except Exception:
                log.exception("AI second opinion failed")

    def run(self, job):
        runner = self._runner()
        src = runner.source(self.settings.get("source"))
        model = self.settings.get("model") or None
        pics = [job["close"]] + ([job["picture"]] if job.get("picture") else []) + list(job.get("refs") or [])[:2]
        who = job.get("person_name")
        prompt = (f"Camera: {job.get('camera_name') or job.get('camera')}\n"
                  + (f"Family photos are of: {who}\nIs the close-up {who}?" if who and job.get("refs")
                     else "No family photos: just describe the person."))
        text = ai.chat(src, SYSTEM, prompt, pics, model=model, max_tokens=200, purpose="AI second opinion")
        reply = ai.parse_json(text) or {}
        same = str(reply.get("same") or "unsure").lower()
        if same not in ("yes", "no", "unsure") or not job.get("refs"):
            same = "unsure"
        try:
            sure = max(0.0, min(1.0, float(reply.get("sure") or 0)))
        except (TypeError, ValueError):
            sure = 0.0
        desc = " ".join(str(reply.get("description") or "").split())[:160]
        out = {"same": same, "sure": round(sure, 2), "description": desc, "person_name": who}
        self.smart.second_opinion_done(job, out)
        return out
