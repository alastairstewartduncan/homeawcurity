"""Keeps work that can wait out of the way of the recorder.

Search indexing, captions, AI descriptions of recordings and shrinking old recordings can all
be done a few minutes late without anyone noticing. Watching the cameras can't. So:

- background_thread() marks the thread it's called from as below-normal priority,
  so when the processor is short, Windows gives it to the recorder and the viewer first.
- wait_until_quiet() holds a job back while the PC has been busy (processor at BUSY_PERCENT or
  more over the last half minute, from the Server tab's readings), for at most MAX_WAIT
  seconds, so nothing waits forever on a PC that is always busy.
"""
import logging
import os
import threading
import time

log = logging.getLogger("camhub.quiet")

BUSY_PERCENT = 75
WINDOW = 30         # seconds of readings looked at
MAX_WAIT = 900      # never hold one job back longer than this
CHECK_EVERY = 10

_THREAD_PRIORITY_BELOW_NORMAL = -1
_told = {}


def background_thread():
    """Lowers the calling thread's priority."""
    if os.name != "nt":
        try:
            # On Linux this is for one thread, and ffmpeg started from it gets the same.
            os.setpriority(os.PRIO_PROCESS, threading.get_native_id(), 10)
            return True
        except (AttributeError, OSError):
            return False
    try:
        import ctypes
        k32 = ctypes.windll.kernel32
        return bool(k32.SetThreadPriority(k32.GetCurrentThread(), _THREAD_PRIORITY_BELOW_NORMAL))
    except Exception:
        return False


def pc_cpu(hub, seconds=WINDOW):
    """Average processor use (%) over the last `seconds`, or None if not known yet."""
    perf = getattr(hub, "perf", None)
    live = getattr(perf, "live", None)
    if not live:
        return None
    try:
        rows = list(live)
        now = rows[-1]["t"]
        vals = [r["cpu"] for r in rows if r.get("cpu") is not None and now - r["t"] <= seconds]
    except (KeyError, TypeError, IndexError):
        return None
    return sum(vals) / len(vals) if vals else None


def busy(hub):
    cpu = pc_cpu(hub)
    return cpu is not None and cpu >= BUSY_PERCENT


def wait_until_quiet(hub, stop, what="work", max_wait=MAX_WAIT, clock=time.monotonic):
    """Waits while the PC is busy. stop: a threading.Event (returns early when set).
    Returns the seconds waited."""
    start = clock()
    while busy(hub) and clock() - start < max_wait:
        if clock() - _told.get(what, -1e9) >= 600:
            _told[what] = clock()
            log.info("The PC is busy, so %s waits a little", what)
        if stop.wait(CHECK_EVERY):
            break
    return clock() - start


def ort_options(threads=2):
    """ONNX Runtime settings for the models on this PC (people, faces, plates, search).

    By default ONNX Runtime's worker threads keep spinning on the processor for a while after
    each look, waiting for more work. Looks here come a fraction of a second apart at most, so
    that spinning is pure waste: turned off, a look takes the same time and uses about a fifth
    less processor."""
    import onnxruntime as ort

    opts = ort.SessionOptions()
    opts.intra_op_num_threads = threads
    opts.inter_op_num_threads = 1
    for key in ("session.intra_op.allow_spinning", "session.inter_op.allow_spinning"):
        try:
            opts.add_session_config_entry(key, "0")
        except Exception:
            pass
    return opts
