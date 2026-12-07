"""Performance: background work waits for a quieter PC, full quality pictures only make the
JPEGs they need, and face checks are spaced by how long they take."""
import threading
import types

from camhub import quiet
from camhub.camera import Camera
from camhub.tsbuffer import PACKET, count_pictures


def _hub(cpus, step=5):
    rows = [{"t": i * step, "cpu": c} for i, c in enumerate(cpus)]
    return types.SimpleNamespace(perf=types.SimpleNamespace(live=rows))


def test_busy_uses_the_last_half_minute():
    assert quiet.pc_cpu(types.SimpleNamespace()) is None
    assert not quiet.busy(types.SimpleNamespace())
    # Busy long ago, quiet now.
    assert not quiet.busy(_hub([95] * 20 + [20] * 7))
    assert quiet.busy(_hub([20] * 20 + [90] * 7))


def test_wait_until_quiet_gives_up_in_time():
    hub = _hub([99] * 10)
    clock = [0.0]

    class Stop:
        def wait(self, s):
            clock[0] += s
            return False

    waited = quiet.wait_until_quiet(hub, Stop(), "test", max_wait=60, clock=lambda: clock[0])
    assert 60 <= waited <= 70
    # Not busy: no wait at all.
    assert quiet.wait_until_quiet(_hub([10] * 10), threading.Event(), "test") < 1


def _pkt(pid, start):
    return bytes([0x47, (0x40 if start else 0) | (pid >> 8), pid & 0xFF, 0x10]) + bytes(PACKET - 4)


def test_count_pictures():
    data = b"".join(_pkt(256, True) + _pkt(256, False) + _pkt(257, True) for _ in range(12))
    assert count_pictures(data, 256) == 12
    assert count_pictures(data, None) is None
    assert count_pictures(b"\x00" + data, 256) is None


def test_hires_select_only_the_last_pictures():
    assert Camera._hires_select(None, 15) == "select='not(mod(n\\,3))'"
    assert Camera._hires_select(10, 15) == "select='not(mod(n\\,3))'"
    assert Camera._hires_select(60, 15) == "select='gte(n\\,45)*not(mod(n-45\\,3))'"


def test_face_checks_spaced_by_their_cost():
    from camhub import smart
    assert smart.FACE_DUTY > 0
    # A 1.4 s face check on a slow PC: the next one waits 4 s rather than 1.5 s.
    assert max(smart.LOOK_EVERY, 1.4 / smart.FACE_DUTY) == 1.4 / smart.FACE_DUTY
