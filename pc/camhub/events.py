"""A small publish/subscribe hub for live events (recording started, person seen)."""
import collections
import itertools
import queue
import threading
import time

# Bookkeeping events: a recording got its caption or AI description. A catch-up of old
# recordings sends hundreds of these in a few minutes. They only update lists on screen, so
# they're not kept for phones catching up after a dropped connection (they used to push real
# alerts out of the 50 kept), and phones, which ignore them, aren't sent them at all.
QUIET = frozenset({"clip_captioned", "clip_described"})


class EventBus:
    def __init__(self, keep=50):
        self._subs = {}     # queue -> also gets the QUIET events
        self._lock = threading.Lock()
        # Numbers carry on rising after a restart, so a phone catching up after a power cut
        # still gets the events it missed.
        self._seq = itertools.count(int(time.time() * 1000))
        self.recent = collections.deque(maxlen=keep)
        # Optional function that adds details to each event before it goes out
        # (home/away marks motion events with whether to alert).
        self.enrich = None

    def publish(self, event):
        event = dict(event)
        if self.enrich is not None:
            try:
                event = self.enrich(event) or event
            except Exception:
                pass
        event["seq"] = next(self._seq)
        quiet = event.get("type") in QUIET
        with self._lock:
            if not quiet:
                self.recent.append(event)
            subs = list(self._subs.items())
        for q, everything in subs:
            if quiet and not everything:
                continue
            try:
                q.put_nowait(event)
            except queue.Full:
                pass

    def subscribe(self, bookkeeping=False):
        """A queue of events from now on. bookkeeping=True: the QUIET ones too (the viewer
        uses them to update its lists; nothing else needs them, and in a busy catch-up they'd
        fill the queue so real events were dropped)."""
        q = queue.Queue(maxsize=200)
        with self._lock:
            self._subs[q] = bookkeeping
        return q

    def unsubscribe(self, q):
        with self._lock:
            self._subs.pop(q, None)

    def since(self, seq):
        with self._lock:
            return [e for e in self.recent if e["seq"] > seq]
