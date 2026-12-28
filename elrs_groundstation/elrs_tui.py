#!/usr/bin/env python3
"""Fly through an XR1 Nano running ELRS *transmitter* firmware.

    Pocket (USB joystick) + neural net -> this app -> CP2102 -> XR1 -> drone

This file is only the display and keys. Decisions are in control.py and the
100 Hz loop in link.py, so a slow terminal cannot delay the controls.
"""

from __future__ import annotations

import argparse
import os
import pty
import sys
import threading
import time
import tty

try:
    import serial
    import serial.tools.list_ports
    from textual.app import App, ComposeResult
    from textual.binding import Binding
    from textual.widgets import Footer, Header, RichLog, Static
except ImportError as e:
    sys.exit(f"{e.name} missing: pip install 'elrs-groundstation[tui]'")

from .crsf import CH_MAX, CH_MIN, ch_to_us
from .link import Link
from .nn_stub import NNStub

BAUDS = (115200, 400000, 921600)        # rates an ELRS transmitter looks for
NAMES = ("roll", "pitch", "throttle", "yaw", "ARM", "mode", "takeover", "deadman")
HELP = "t TX on/off · k KILL · c clear kill · q quit"


def find_port() -> str | None:
    for p in serial.tools.list_ports.comports():
        if (p.vid, p.pid) == (0x10C4, 0xEA60):
            return p.device
    return None


def open_loopback() -> serial.Serial:
    """A fake serial port that echoes everything back."""
    master, slave = pty.openpty()
    tty.setraw(slave)

    def echo() -> None:
        try:
            while data := os.read(master, 4096):
                os.write(master, data)
        except OSError:
            pass

    threading.Thread(target=echo, daemon=True).start()
    return serial.Serial(os.ttyname(slave), 115200, timeout=0, write_timeout=0.02)


class ElrsApp(App):
    CSS = """
    #status { height: 4; padding: 0 1; background: $panel; }
    #channels { height: 9; padding: 0 1; }
    #events { height: 1fr; border: solid $primary; }
    """
    BINDINGS = [
        Binding("t", "tx", "TX"),
        Binding("k", "kill", "KILL", priority=True),
        Binding("c", "clear_kill", "clear kill"),
        Binding("q", "quit", "quit"),
        Binding("ctrl+q", "quit", "quit", show=False, priority=True),
    ]
    ENABLE_COMMAND_PALETTE = False

    def __init__(self, link: Link, where: str) -> None:
        super().__init__()
        self.link = link
        self.title = f"elrs-groundstation · {where}"
        self._rate = (time.monotonic(), 0, 0.0)

    def compose(self) -> ComposeResult:
        yield Header()
        yield Static(id="status", markup=False)
        yield Static(id="channels", markup=False)
        yield RichLog(id="events", max_lines=2000)
        yield Footer()

    def on_mount(self) -> None:
        self.say(HELP)
        self.link.start()
        self.set_interval(1 / 15, self.redraw)

    def say(self, text: str) -> None:
        if text:
            self.query_one("#events", RichLog).write(f"{time.strftime('%H:%M:%S')} {text}")

    def action_tx(self) -> None:
        self.say(self.link.set_tx(not self.link.tx_on))

    def action_kill(self) -> None:
        self.link.kill()
        self.say("KILL: sending disarm until cleared with c")

    def action_clear_kill(self) -> None:
        ok = self.link.clear_kill()
        self.say("kill cleared" if ok else "not cleared: Pocket must be connected, arm switch off")

    async def action_quit(self) -> None:
        if not self.link.can_quit():
            self.say("still armed: disarm first (or press k to kill)")
            return
        self.link.stop()
        self.exit()

    def redraw(self) -> None:
        link, now = self.link, time.monotonic()
        while link.log:
            self.say(link.log.popleft())
        t0, n0, fps = self._rate
        if now - t0 >= 1:
            fps = (link.sent - n0) / (now - t0)
            self._rate = (now, link.sent, fps)

        d, s = link.decision, link.link_stats
        if s and now - link.link_stats_at < 2:
            radio = (f"LQ {s.uplink_lq}% · RSSI {s.uplink_rssi_ant1} dBm · "
                     f"SNR {s.uplink_snr} dB")
        else:
            radio = "no link data from the XR1"
        self.query_one("#status", Static).update(
            f"IN CONTROL: {d.source.value}   {d.note}\n"
            f"TX: {'ON' if link.tx_on else 'off'} ({fps:.0f}/s)   "
            f"ARMED: {'YES' if link.control.armed else 'no'}   "
            f"Pocket: {link.pocket_name or 'not found'}\n"
            f"Radio: {radio}\n"
            + (link.failed or "Received: "
               + (", ".join(f"{k} {v}" for k, v in sorted(link.frames.items())) or "nothing")))
        if d.channels is None:
            text = "nothing to send"
        else:
            text = "\n".join(
                f"CH{i + 1} {NAMES[i]:<9}{ch_to_us(v):5d} "
                + "█" * round((v - CH_MIN) / (CH_MAX - CH_MIN) * 30)
                for i, v in enumerate(d.channels[:8]))
        self.query_one("#channels", Static).update(text)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--port", help="serial port (default: find the CP2102)")
    ap.add_argument("--baud", type=int, choices=BAUDS, default=115200)
    ap.add_argument("--joystick", help="/dev/input/eventN (default: find the Pocket)")
    ap.add_argument("--allow-tx", action="store_true", help="allow the t key to transmit")
    ap.add_argument("--deadman", action="store_true",
                    help="CH8 must be held HIGH to stay armed; releasing it disarms")
    ap.add_argument("--loopback", action="store_true", help="no radio: echo frames back")
    a = ap.parse_args()

    if a.loopback:
        ser, where = open_loopback(), "loopback"
    else:
        port = a.port or find_port()
        if port is None:
            sys.exit("CP2102 not found. Plug it in, pass --port, or try --loopback.")
        try:
            ser = serial.Serial(port, a.baud, timeout=0, write_timeout=0.02)
        except serial.SerialException as e:
            sys.exit(str(e))
        where = f"{port} @ {a.baud}"
    ElrsApp(Link(ser, NNStub(), a.allow_tx, a.joystick, a.deadman), where).run()


if __name__ == "__main__":
    main()
