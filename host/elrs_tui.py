#!/usr/bin/env python3
"""elrs-groundstation TUI.

Bidirectional CRSF plumbing for the XR1 Nano over the CP2102 UART:

    [controller] + [nn_stub]  --arbiter-->  CRSF encoder --/dev/ttyUSB0--> XR1
                                 ^                                           |
                                 |                                           v
                                 +--- CRSF decoder <------------------- link stats

Launch:
    pip install --user textual pyserial evdev
    python3 host/elrs_tui.py [--port /dev/ttyUSB0] [--baud 420000] [--allow-tx]

Safety stance: TX is gated behind --allow-tx AND a runtime `t` toggle.
The human controller always wins; a dedicated kill button latches kill
until explicitly cleared.
"""

from __future__ import annotations

import argparse
import os
import pty
import sys
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

# Make sibling modules importable regardless of where you launch from.
_HERE = Path(__file__).parent.resolve()
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))

try:
    import serial
    import serial.tools.list_ports
except ImportError:
    sys.exit("pyserial missing — install with: pip install --user pyserial")

try:
    from textual.app import App, ComposeResult
    from textual.binding import Binding
    from textual.message import Message
    from textual.widgets import Footer, Header, RichLog, Static
except ImportError:
    sys.exit("textual missing — install with: pip install --user textual")

import crsf
from arbiter import (
    Arbiter, ArbiterConfig, ArbiterInputs, Source,
)
from joystick import JoystickReader
from nn_stub import NNStub


CP2102_VID_PID = (0x10C4, 0xEA60)
DEFAULT_BAUD = 420000
TX_RATE_HZ = 100            # CRSF channels rate; 50..250 Hz is typical
UI_REFRESH_HZ = 15


def find_cp2102_port() -> Optional[str]:
    for p in serial.tools.list_ports.comports():
        if p.vid == CP2102_VID_PID[0] and p.pid == CP2102_VID_PID[1]:
            return p.device
    import glob, platform
    system = platform.system()
    if system == "Linux":
        hits = sorted(glob.glob("/dev/ttyUSB*"))
    elif system == "Darwin":
        hits = sorted(glob.glob("/dev/cu.usbserial*") + glob.glob("/dev/cu.SLAB_USBtoUART*"))
    else:
        hits = []
    return hits[0] if hits else None


# ------------------------- serial worker thread -------------------------

@dataclass
class SerialFrame(Message):
    frame: crsf.Frame

@dataclass
class SerialLog(Message):
    text: str


class SerialWorker(threading.Thread):
    """Owns the serial port. Reads frames and writes TX frames on demand.

    TX is pumped from a callback the app sets via `set_tx_source`; when
    TX is disabled, the callback is not called.
    """

    def __init__(self, app: "ElrsApp", port: str, baud: int, allow_tx: bool,
                 loopback: bool) -> None:
        super().__init__(name="SerialWorker", daemon=True)
        self.app = app
        self.port = port
        self.baud = baud
        self.allow_tx = allow_tx
        self.loopback = loopback

        self._stop = threading.Event()
        self._tx_on = False
        self._tx_source = None            # callable returning list[int] | None
        self._ser: serial.Serial | None = None
        self._loopback_fds: tuple[int, int] | None = None
        self._parser = crsf.FrameParser()
        self._last_tx = 0.0
        self.rx_fps = 0.0
        self.tx_fps = 0.0
        self._rx_count = 0
        self._tx_count = 0
        self._fps_window_start = time.monotonic()
        self._lock = threading.Lock()

    # ---- public controls (main thread) ----

    def set_tx_source(self, fn) -> None:
        with self._lock:
            self._tx_source = fn

    def enable_tx(self, on: bool) -> bool:
        if on and not self.allow_tx:
            return False
        with self._lock:
            self._tx_on = bool(on)
        return True

    @property
    def tx_enabled(self) -> bool:
        return self._tx_on

    def stop(self) -> None:
        self._stop.set()

    # ---- thread body ----

    def run(self) -> None:
        try:
            self._open()
        except Exception as e:
            self._post_log(f"serial open failed: {e}")
            return
        self._post_log(f"serial open: {self.port} @ {self.baud} "
                       f"{'[LOOPBACK]' if self.loopback else ''}")

        tx_interval = 1.0 / TX_RATE_HZ
        last_fps_log = time.monotonic()

        while not self._stop.is_set():
            # ---- read whatever's available (non-blocking-ish) ----
            try:
                n = self._ser.in_waiting if self._ser else 0
                if n:
                    data = self._ser.read(n)
                    for fr in self._parser.feed(data):
                        self._rx_count += 1
                        self.app.post_message(SerialFrame(fr))
            except (serial.SerialException, OSError) as e:
                self._post_log(f"serial read error: {e}")
                break

            # ---- TX at fixed rate ----
            now = time.monotonic()
            if self._tx_on and (now - self._last_tx) >= tx_interval:
                with self._lock:
                    src = self._tx_source
                chs = src() if src else None
                if chs is not None and len(chs) == 16:
                    try:
                        self._ser.write(crsf.pack_channels(chs))
                        self._tx_count += 1
                    except (serial.SerialException, OSError) as e:
                        self._post_log(f"serial write error: {e}")
                        self._tx_on = False
                self._last_tx = now

            # ---- fps stats every second ----
            if now - last_fps_log >= 1.0:
                dt = now - self._fps_window_start
                self.rx_fps = self._rx_count / dt if dt > 0 else 0
                self.tx_fps = self._tx_count / dt if dt > 0 else 0
                self._rx_count = 0
                self._tx_count = 0
                self._fps_window_start = now
                last_fps_log = now

            time.sleep(0.001)

        self._close()

    def _open(self) -> None:
        if self.loopback:
            master_fd, slave_fd = pty.openpty()
            slave_name = os.ttyname(slave_fd)
            self._loopback_fds = (master_fd, slave_fd)
            self.port = slave_name
            self._ser = serial.Serial(slave_name, self.baud, timeout=0)
            # Also open the master end to echo frames back (for the test harness)
            threading.Thread(target=self._loopback_echo, args=(master_fd,),
                             name="LoopbackEcho", daemon=True).start()
        else:
            self._ser = serial.Serial(self.port, self.baud, timeout=0)

    def _loopback_echo(self, master_fd: int) -> None:
        """In loopback mode, mirror anything we write back as readable input."""
        try:
            while not self._stop.is_set():
                try:
                    data = os.read(master_fd, 4096)
                    if data:
                        os.write(master_fd, data)
                except BlockingIOError:
                    time.sleep(0.005)
                except OSError:
                    return
        except Exception:
            return

    def _close(self) -> None:
        try:
            if self._ser:
                self._ser.close()
        except Exception:
            pass
        if self._loopback_fds:
            for fd in self._loopback_fds:
                try:
                    os.close(fd)
                except OSError:
                    pass

    def _post_log(self, text: str) -> None:
        self.app.post_message(SerialLog(text))


# ------------------------- Textual app -------------------------

@dataclass
class RxState:
    link: crsf.LinkStats | None = None
    last_channels: list[int] | None = None
    frame_counts: dict[int, int] | None = None

    def __post_init__(self) -> None:
        if self.frame_counts is None:
            self.frame_counts = {}


class ElrsApp(App):
    CSS = """
    Screen { layout: vertical; }
    #status { height: 3; padding: 0 1; background: $panel; color: $text; }
    #hint   { height: 1; padding: 0 1; color: $text-muted; }
    #log    { height: 1fr; border: solid $primary; }
    """

    BINDINGS = [
        Binding("q", "quit_safe", "quit"),
        Binding("space", "toggle_controller", "ctrl"),
        Binding("k", "toggle_kill", "KILL"),
        Binding("K", "disarm_kill", "un-kill"),
        Binding("t", "toggle_tx", "TX"),
        Binding("n", "toggle_nn", "NN"),
        Binding("question_mark", "help", "help"),
    ]

    def __init__(self, port: str, baud: int, allow_tx: bool, loopback: bool) -> None:
        super().__init__()
        self._port = port
        self._baud = baud
        self._allow_tx = allow_tx
        self._loopback = loopback

        self._worker: SerialWorker | None = None
        self._joystick = JoystickReader()
        self._arbiter = Arbiter(ArbiterConfig())
        self._nn = NNStub(self._arbiter.cfg.kill_channel, self._arbiter.cfg.arm_channel)

        # UI toggles
        self._controller_enabled = True   # the HUMAN input lane
        self._nn_enabled = True
        self._kill_requested = False      # one-shot through arbiter

        # Latest frame from arbiter (for status + TX source)
        self._last_output: list[int] | None = None
        self._last_source = Source.FAILSAFE
        self._last_notes: list[str] = []

        self._rx = RxState()

    # ---- layout ----

    def compose(self) -> ComposeResult:
        yield Header(show_clock=False)
        yield Static("", id="status")
        yield Static("", id="hint")
        yield RichLog(id="log", highlight=False, markup=False, max_lines=5000)
        yield Footer()

    def on_mount(self) -> None:
        self.title = f"elrs-groundstation · {self._port} @ {self._baud}"
        self.query_one("#hint", Static).update(
            "q quit · space ctrl · k KILL · K un-kill · t TX · n NN · ? help"
        )
        self._joystick.start()
        self._worker = SerialWorker(self, self._port, self._baud,
                                    self._allow_tx, self._loopback)
        self._worker.set_tx_source(self._tx_source)
        self._worker.start()
        self._refresh_timer = self.set_interval(1 / UI_REFRESH_HZ, self._refresh)
        self._log("ready. TX " + ("allowed" if self._allow_tx else "DISABLED (no --allow-tx)"))

    # ---- actions ----

    def action_quit_safe(self) -> None:
        # Send one failsafe frame before shutdown (if TX was enabled).
        if self._worker and self._worker.tx_enabled:
            try:
                self._worker._ser.write(crsf.pack_channels(
                    crsf.failsafe_channels(self._arbiter.cfg.kill_channel,
                                           self._arbiter.cfg.arm_channel)
                ))
            except Exception:
                pass
        if self._worker:
            self._worker.stop()
        self._joystick.stop()
        self.exit()

    def action_toggle_controller(self) -> None:
        self._controller_enabled = not self._controller_enabled
        self._log(f"controller: {'HUMAN' if self._controller_enabled else 'IDLE'}")

    def action_toggle_kill(self) -> None:
        self._kill_requested = True
        self._log("KILL requested (via UI)")

    def action_disarm_kill(self) -> None:
        self._arbiter.disarm_kill()
        self._log("KILL cleared")

    def action_toggle_tx(self) -> None:
        if not self._allow_tx:
            self._log("TX blocked: launch with --allow-tx to enable")
            return
        new = not self._worker.tx_enabled
        if self._worker.enable_tx(new):
            self._log(f"TX {'ENABLED' if new else 'disabled'}")

    def action_toggle_nn(self) -> None:
        self._nn_enabled = not self._nn_enabled
        self._log(f"NN: {'enabled' if self._nn_enabled else 'disabled'}")

    def action_help(self) -> None:
        self._log("keys: q quit · space ctrl lane · k KILL latch · K clear kill "
                  "· t TX toggle · n NN lane · ? help")

    # ---- serial messages ----

    def on_serial_frame(self, msg: "SerialFrame") -> None:
        fr = msg.frame
        self._rx.frame_counts[fr.type] = self._rx.frame_counts.get(fr.type, 0) + 1
        if fr.type == crsf.FrameType.LINK_STATISTICS:
            try:
                self._rx.link = crsf.parse_link_stats(fr.payload)
            except ValueError as e:
                self._log(f"bad link stats frame: {e}")
        elif fr.type == crsf.FrameType.RC_CHANNELS_PACKED:
            try:
                self._rx.last_channels = crsf.unpack_channels(fr.payload)
            except ValueError:
                pass

    def on_serial_log(self, msg: "SerialLog") -> None:
        self._log(msg.text)

    # ---- periodic refresh ----

    def _refresh(self) -> None:
        self._run_arbiter_once()
        self._update_status()

    def _run_arbiter_once(self) -> None:
        snap = self._joystick.snapshot()
        inp = ArbiterInputs(
            controller_connected=snap.connected and self._controller_enabled,
            controller_axes=snap.axes,
            controller_buttons=snap.buttons,
            controller_fresh_monotonic=snap.last_event_monotonic,
            nn_channels=self._nn.channels()[0] if self._nn_enabled else None,
            nn_fresh_monotonic=time.monotonic(),
            nn_enabled=self._nn_enabled,
            kill_from_ui=self._kill_requested,
        )
        self._kill_requested = False  # one-shot latch consumed
        out = self._arbiter.arbitrate(inp)
        self._last_output = out.channels
        if out.source != self._last_source:
            self._log(f"source: {self._last_source.value} → {out.source.value}"
                      + (f" ({', '.join(out.notes)})" if out.notes else ""))
            self._last_source = out.source

    def _tx_source(self) -> list[int] | None:
        return self._last_output

    def _update_status(self) -> None:
        link = self._rx.link
        snap = self._joystick.snapshot()
        tx_on = bool(self._worker and self._worker.tx_enabled)
        rx_fps = self._worker.rx_fps if self._worker else 0
        tx_fps = self._worker.tx_fps if self._worker else 0

        line1 = (
            f"CTRL: {self._last_source.value:<8s} · "
            f"KILL: {'LATCHED' if self._arbiter.is_killed() else 'armed  '} · "
            f"TX: {'ENABLED ' if tx_on else 'disabled'} · "
            f"NN: {'on ' if self._nn_enabled else 'off'} · "
            f"JS: {snap.name or '(none)'}"
        )
        if link:
            line2 = (
                f"LINK: RSSI1 {link.uplink_rssi_ant1:4d} dBm · "
                f"LQ {link.uplink_lq:3d} · SNR {link.uplink_snr:+3d} dB · "
                f"mode {link.rf_mode} · TXpw {link.uplink_tx_power}"
            )
        else:
            line2 = "LINK: no LINK_STATISTICS frames received yet"
        line3 = (
            f"RATE: in {rx_fps:5.1f} fps · out {tx_fps:5.1f} fps · "
            f"frames by type: " + ", ".join(
                f"{crsf.FrameType(t).name if t in crsf.FrameType._value2member_map_ else f'0x{t:02X}'}={n}"
                for t, n in sorted(self._rx.frame_counts.items())
            )
        )
        self.query_one("#status", Static).update(f"{line1}\n{line2}\n{line3}")

    # ---- logging ----

    def _log(self, text: str) -> None:
        stamp = time.strftime("%H:%M:%S")
        try:
            self.query_one("#log", RichLog).write(f"{stamp} {text}")
        except Exception:
            pass


# ------------------------- entry point -------------------------

def main() -> None:
    ap = argparse.ArgumentParser(description="elrs-groundstation TUI")
    ap.add_argument("--port", default=None,
                    help="serial port (auto-detects CP2102 10c4:ea60 if omitted)")
    ap.add_argument("--baud", type=int, default=DEFAULT_BAUD,
                    help=f"baud rate (default {DEFAULT_BAUD})")
    ap.add_argument("--allow-tx", action="store_true",
                    help="allow enabling TX from the TUI; off by default")
    ap.add_argument("--loopback", action="store_true",
                    help="use a pty loopback instead of a real device (dev/test)")
    args = ap.parse_args()

    if args.loopback:
        port = "(pty-loopback)"
    else:
        port = args.port or find_cp2102_port()
        if port is None:
            sys.exit("no serial port found (expected CP2102 10c4:ea60). "
                     "Plug the adapter or pass --port.")

    app = ElrsApp(port=port, baud=args.baud,
                  allow_tx=args.allow_tx, loopback=args.loopback)
    app.run()


if __name__ == "__main__":
    main()
