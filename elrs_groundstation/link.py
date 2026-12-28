"""100 Hz control loop: read Pocket, decide, send. Separate from the UI.

Every frame is built from a fresh read immediately before it is sent. No
stick frame is ever stored and repeated. If this loop stops while armed, a
second thread sends disarm, because silence would leave the XR1 repeating the
last command for up to a second.
"""

from __future__ import annotations

import threading
import time
from collections import Counter, deque
from collections.abc import Callable
from typing import Protocol

import serial

from . import crsf
from .control import Control, Decision, Source
from .pocket import Pocket, find_pocket

RATE_HZ = 100
STALL_S = 0.1


class StickInput(Protocol):
    """A controller. `read()` gives CH1..CH8 in CRSF units, OSError once lost.

    It is called from the control loop's thread and must not block.
    """

    name: str

    def read(self) -> list[int]: ...

    def close(self) -> None: ...


class Link(threading.Thread):
    def __init__(self, ser, nn, allow_tx: bool, joystick: str | None = None,
                 deadman: bool = False,
                 open_input: Callable[[], StickInput | None] | None = None) -> None:
        super().__init__(name="ControlLoop", daemon=True)
        self.ser, self.nn, self.allow_tx = ser, nn, allow_tx
        self.control = Control(deadman)
        self.decision = Decision(None, Source.NO_POCKET)
        self.tx_on = False
        self.link_stats: crsf.LinkStats | None = None
        self.link_stats_at = 0.0
        self.frames: Counter = Counter()
        self.sent = 0
        self.failed: str | None = None
        self.pocket_name = ""
        self.log: deque[str] = deque(maxlen=500)
        self._joystick = joystick
        self._open_input = open_input or self._open_pocket
        self._pocket: StickInput | None = None
        self._axes: list[int] | None = None
        self._next_scan = 0.0
        self._last_problem = ""
        self._parser = crsf.FrameParser()
        self._lock = threading.Lock()
        self._halt = threading.Event()
        self._ticked = 0.0

    # ---- called from the UI ----

    def set_tx(self, on: bool) -> str:
        with self._lock:
            if on == self.tx_on:
                return ""
            if on:
                if not self.allow_tx:
                    return "TX blocked: start with --allow-tx"
                if self.failed:
                    return f"TX blocked: {self.failed}"
                if self.decision.channels is None:
                    return f"TX blocked: {self.decision.source.value}"
                if self.control.armed:
                    return "TX blocked: arm switch is on"
            elif self.control.armed:
                return "TX stays on: disarm first (or press k to kill)"
            self.tx_on = on
            return "TX ENABLED" if on else "TX disabled"

    def kill(self) -> None:
        with self._lock:
            self.control.kill()

    def clear_kill(self) -> bool:
        with self._lock:
            return self.control.clear_kill(self._axes)

    def can_quit(self) -> bool:
        with self._lock:
            return not (self.tx_on and self.control.armed)

    def stop(self) -> None:
        self._halt.set()

    # ---- loop ----

    def run(self) -> None:
        period = 1 / RATE_HZ
        self._ticked = time.monotonic()
        threading.Thread(target=self._watch, name="StallWatch", daemon=True).start()
        try:
            while not self._halt.is_set():
                started = time.monotonic()
                self.tick(started)
                self._ticked = time.monotonic()
                self._halt.wait(max(0.0, period - (time.monotonic() - started)))
        except Exception as e:                      # stop sending, say why
            self.failed = f"control loop stopped: {e}"
            self.log.append(self.failed)
            self._disarm_before_close()
        finally:
            with self._lock:
                self.tx_on = False
            try:
                self.ser.close()
            except Exception:
                pass

    def _watch(self) -> None:
        while self.is_alive():
            time.sleep(1 / RATE_HZ)
            with self._lock:
                stalled = time.monotonic() - self._ticked > STALL_S
                if not (stalled and self.tx_on and self.control.armed):
                    continue
                if not self.control.killed:
                    self.control.kill()
                    self.log.append("KILL: control loop stalled, sending disarm")
                self._send_disarm()

    def _send_disarm(self) -> None:
        try:
            self.ser.write(crsf.pack_channels(crsf.disarmed_channels()))
            self.sent += 1
        except (OSError, serial.SerialException):
            pass

    def _disarm_before_close(self) -> None:
        for _ in range(5):
            with self._lock:
                if not (self.tx_on and self.control.armed):
                    return
                self._send_disarm()
            time.sleep(1 / RATE_HZ)

    def tick(self, now: float) -> None:
        self._receive(now)
        axes = self._read_pocket(now)
        nn = self.nn.latest()
        with self._lock:
            self._axes = axes
            d = self.control.step(axes, nn, time.monotonic())
            if (d.source, d.note) != (self.decision.source, self.decision.note):
                self.log.append(f"{d.source.value}" + (f": {d.note}" if d.note else ""))
            self.decision = d
            if self.tx_on and d.channels is not None:
                try:
                    self.ser.write(crsf.pack_channels(d.channels))
                    self.sent += 1
                except serial.SerialTimeoutException:
                    self.ser.reset_output_buffer()  # drop it, never queue old frames

    def _open_pocket(self) -> StickInput | None:
        path = self._joystick or find_pocket()
        return Pocket(path) if path else None

    def _read_pocket(self, now: float) -> list[int] | None:
        try:
            if self._pocket is None:
                if now < self._next_scan:
                    return None
                self._next_scan = now + 1.0
                self._pocket = self._open_input()
                if self._pocket is None:
                    return None
                self.pocket_name = self._pocket.name
                self._last_problem = ""
                self.log.append(f"Pocket connected: {self.pocket_name}")
            return self._pocket.read()
        except OSError as e:
            if self._pocket is not None:
                self._pocket.close()
                self._pocket = None
                self.pocket_name = ""
            if str(e) != self._last_problem:
                self._last_problem = str(e)
                self.log.append(f"Pocket: {e}")
            return None

    def _receive(self, now: float) -> None:
        n = self.ser.in_waiting
        if not n:
            return
        for fr in self._parser.feed(self.ser.read(n)):
            self.frames[fr.type_name] += 1
            if fr.type == crsf.FrameType.LINK_STATISTICS and len(fr.payload) == 10:
                self.link_stats = crsf.parse_link_stats(fr.payload)
                self.link_stats_at = now
