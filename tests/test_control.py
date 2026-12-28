"""Safety rules, the control loop and the TUI. Run: python3 tests/test_control.py"""

from __future__ import annotations

import asyncio
import os
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from elrs_groundstation import crsf  # noqa: E402
from elrs_groundstation import link as link_mod  # noqa: E402
from elrs_groundstation import pocket as pocket_mod  # noqa: E402
from elrs_groundstation.control import Control, Source  # noqa: E402
from elrs_groundstation.crsf import CH_MAX as HI, CH_MID as MID, CH_MIN as LO  # noqa: E402
from elrs_groundstation.elrs_tui import ElrsApp, open_loopback  # noqa: E402
from elrs_groundstation.nn_stub import NNStub, Sticks  # noqa: E402


def radio(arm=LO, takeover=LO, throttle=700, deadman=LO):
    return [1000, 900, throttle, 1100, arm, LO, takeover, deadman]


def net(at, **kw):
    return Sticks(**{"roll": 0.0, "pitch": 0.0, "throttle": 0.0, "yaw": 0.0, "at": at, **kw})


def test_still_sticks_never_time_out():
    c = Control()
    c.step(radio(), None, 0)
    for t in range(1, 1000):
        d = c.step(radio(arm=HI), None, float(t))
        assert d.source is Source.PILOT and d.channels[4] == HI and d.channels[2] == 700


def test_lost_pocket_goes_silent_even_with_nn_flying():
    c = Control()
    c.step(radio(), None, 0)
    assert c.step(radio(HI, HI), net(1), 1).source is Source.NN
    assert c.step(None, net(1), 1).channels is None


def test_arm_switch_on_at_start_or_reconnect_is_refused():
    c = Control()
    assert c.step(radio(arm=HI), None, 0).channels is None
    c.step(radio(), None, 1)
    assert c.step(radio(arm=HI), None, 2).channels[4] == HI
    c.step(None, None, 3)
    assert c.step(radio(arm=HI), None, 4).channels is None


def test_nn_only_gets_sticks():
    c = Control()
    c.step(radio(), None, 0)
    d = c.step(radio(LO, HI), net(1, throttle=1.0), 1)
    assert d.channels[:4] == [992, 992, HI, 992] and d.channels[4] == LO


def test_takeover_is_immediate():
    c = Control()
    c.step(radio(), None, 0)
    c.step(radio(HI, HI), net(1), 1)
    d = c.step(radio(HI, LO), net(1), 1)
    assert d.source is Source.PILOT and d.channels[:4] == radio()[:4]


def test_nn_dropout_returns_to_pilot_and_stays_there():
    c = Control()
    c.step(radio(), None, 0)
    assert c.step(radio(HI, HI), net(1), 1).source is Source.NN
    assert c.step(radio(HI, HI), net(1), 1.5).source is Source.PILOT
    assert c.step(radio(HI, HI), net(2), 2).source is Source.PILOT
    c.step(radio(HI, LO), net(2), 2)
    assert c.step(radio(HI, HI), net(2), 2).source is Source.NN


def test_nn_not_engaged_by_switch_left_on_and_bad_values_rejected():
    c = Control()
    assert c.step(radio(LO, HI), net(0), 0).source is Source.PILOT
    for bad in (float("nan"), float("inf"), 1.01):
        c.step(radio(), None, 1)
        assert c.step(radio(LO, HI), net(1, roll=bad), 1).source is Source.PILOT
    c.step(radio(), None, 1)
    assert c.step(radio(LO, MID), net(1), 1).source is Source.PILOT


def test_kill_latches_low_arm_and_needs_switch_off():
    c = Control()
    c.step(radio(), None, 0)
    c.kill()
    d = c.step(radio(HI, HI), net(1), 1)
    assert d.source is Source.KILL and d.channels == crsf.disarmed_channels()
    assert c.step(None, None, 1).channels == crsf.disarmed_channels()
    assert not c.clear_kill(None) and not c.clear_kill(radio(arm=HI))
    assert c.clear_kill(radio())


def test_deadman_release_disarms_even_with_nn_flying_and_latches():
    c = Control(deadman=True)
    c.step(radio(), None, 0)
    assert c.step(radio(HI, HI, deadman=HI), net(1), 1).source is Source.NN
    d = c.step(radio(HI, HI), net(1), 1)
    assert d.source is Source.DEADMAN and d.channels == crsf.disarmed_channels()
    assert c.step(radio(HI, deadman=HI), None, 1).source is Source.DEADMAN
    assert c.step(radio(), None, 1).source is Source.PILOT
    assert c.step(radio(HI, deadman=HI), None, 1).channels[4] == HI


def test_deadman_must_be_held_before_arming():
    c = Control(deadman=True)
    c.step(radio(), None, 0)
    assert c.step(radio(HI), None, 1).channels[4] == LO
    assert c.step(radio(HI, deadman=HI), None, 1).channels[4] == LO


def test_deadman_treats_lost_pocket_as_released():
    c = Control(deadman=True)
    c.step(radio(), None, 0)
    c.step(radio(HI, deadman=HI), None, 1)
    assert c.step(None, None, 1).channels == crsf.disarmed_channels()
    assert c.step(radio(HI, deadman=HI), None, 1).channels[4] == LO


def test_lost_pocket_while_disarmed_stays_silent_with_deadman():
    c = Control(deadman=True)
    c.step(radio(), None, 0)
    assert c.step(None, None, 1).channels is None


def test_axis_scaling():
    assert [pocket_mod.scale(v, 0, 2047) for v in (0, 1024, 2047)] == [LO, MID, HI]


class FakePocket:
    name = "Fake Pocket"
    axes = radio()
    gone = False

    def __init__(self, path):
        if self.gone:
            raise OSError("unplugged")

    def read(self):
        if FakePocket.gone:
            raise OSError("unplugged")
        return list(FakePocket.axes)

    def close(self):
        pass


def test_app_end_to_end_over_loopback():
    link_mod.Pocket = FakePocket
    FakePocket.gone, FakePocket.axes = False, radio()

    async def go():
        lk = link_mod.Link(open_loopback(), NNStub(), True, "fake")
        app = ElrsApp(lk, "test")
        async with app.run_test(size=(100, 32)) as ui:
            await ui.pause(0.3)
            assert lk.sent == 0, "transmitted before t was pressed"
            await ui.press("t")
            n, t0 = lk.sent, time.monotonic()
            await ui.pause(1.0)
            rate = (lk.sent - n) / (time.monotonic() - t0)
            assert 80 <= rate <= 105, rate   # test pauses overrun, so time it
            assert lk.frames["RC_CHANNELS_PACKED"] > 50

            FakePocket.axes = radio(arm=HI)
            await ui.pause(0.1)
            await ui.press("t")
            await ui.press("q")
            assert lk.tx_on and lk.is_alive(), "must not stop while armed"

            n = lk.sent                      # a frozen UI must not matter
            time.sleep(0.5)
            assert lk.sent - n > 35, lk.sent - n

            FakePocket.gone = True
            await ui.pause(0.05)
            n = lk.sent
            await ui.pause(0.3)
            assert lk.sent == n, "kept sending after the Pocket vanished"

            await ui.press("k")
            await ui.pause(0.1)
            assert lk.sent > n and lk.decision.source is Source.KILL
            await ui.press("q")
            lk.join(1)
            assert not lk.is_alive()

    asyncio.run(go())


def test_frozen_loop_sends_nothing():
    link_mod.Pocket = FakePocket
    FakePocket.gone, FakePocket.axes = False, radio()

    class Hung(NNStub):
        hang = False

        def latest(self):
            while self.hang:
                time.sleep(0.01)

    nn = Hung()
    lk = link_mod.Link(open_loopback(), nn, True, "fake")
    lk.start()
    time.sleep(0.1)
    assert lk.set_tx(True) == "TX ENABLED"
    time.sleep(0.1)
    nn.hang = True
    time.sleep(0.05)
    n = lk.sent
    time.sleep(0.3)
    assert n > 0 and lk.sent == n
    nn.hang = False
    lk.stop()
    lk.join(1)


class RecordingPort:
    in_waiting = 0

    def __init__(self):
        self.sent = []                  # (time, arm channel)

    def write(self, frame):
        self.sent.append((time.monotonic(), crsf.unpack_channels(frame[3:-1])[4]))

    def close(self):
        pass


def armed_link(nn, **kw):
    link_mod.Pocket = FakePocket
    FakePocket.gone, FakePocket.axes = False, radio()
    port = RecordingPort()
    lk = link_mod.Link(port, nn, True, "fake", **kw)
    lk.start()
    time.sleep(0.05)
    assert lk.set_tx(True) == "TX ENABLED"
    FakePocket.axes = radio(arm=HI)
    time.sleep(0.05)
    assert port.sent[-1][1] == HI
    return lk, port


def test_loop_frozen_while_armed_sends_disarm_and_stays_killed():
    class Hung(NNStub):
        hang = False

        def latest(self):
            while self.hang:
                time.sleep(0.005)

    nn = Hung()
    lk, port = armed_link(nn)
    nn.hang = True
    time.sleep(0.3)
    last_armed = max(t for t, arm in port.sent if arm == HI)
    first_disarm = min(t for t, arm in port.sent if t > last_armed)
    assert 0.08 < first_disarm - last_armed < 0.2, first_disarm - last_armed
    nn.hang = False
    time.sleep(0.05)
    assert port.sent[-1][1] == LO and lk.decision.source is Source.KILL
    lk.stop()
    lk.join(1)


def test_loop_crash_while_armed_sends_disarm():
    class Broken(NNStub):
        broken = False

        def latest(self):
            if self.broken:
                raise RuntimeError("boom")

    nn = Broken()
    lk, port = armed_link(nn)
    nn.broken = True
    lk.join(1)
    assert not lk.is_alive() and "boom" in lk.failed
    assert [arm for _, arm in port.sent[-5:]] == [LO] * 5


def test_custom_input_replaces_the_usb_pocket():
    class Custom(FakePocket):
        def __init__(self):
            self.name = "custom"

        def read(self):
            return radio(throttle=1234)

    lk = link_mod.Link(RecordingPort(), NNStub(), False, open_input=Custom)
    lk.start()
    time.sleep(0.05)
    assert lk.pocket_name == "custom" and lk.decision.channels[2] == 1234
    lk.stop()
    lk.join(1)


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            print("  ok ", name)
