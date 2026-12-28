"""Reads the RadioMaster Pocket in USB Joystick mode (Linux, stdlib only).

The kernel is asked for the current stick positions on every call, instead
of collecting change events. A stick held perfectly still therefore stays
valid, and an unplugged radio raises an error on the very next read.

EdgeTX sends the model's CH1..CH8 as the joystick's eight axes, in order.
"""

from __future__ import annotations

import fcntl
import os
import struct
from pathlib import Path

from .crsf import CH_MAX, CH_MIN

SYSFS = Path("/sys/class/input")
EDGETX_USB_ID = ("1209", "4f54")
NAME_HINTS = ("radiomaster", "edgetx", "opentx", "pocket")
AXES = 8
_ABSINFO = struct.Struct("6i")          # value, min, max, fuzz, flat, resolution


def _eviocgabs(code: int) -> int:
    return (2 << 30) | (_ABSINFO.size << 16) | (ord("E") << 8) | (0x40 + code)


def _axis_codes(event_dir: Path) -> list[int]:
    words = (event_dir / "device/capabilities/abs").read_text().split()
    mask = 0
    for w in words:
        mask = (mask << 64) | int(w, 16)
    return [c for c in range(64) if mask >> c & 1]


def find_pocket() -> str | None:
    """Device path of the radio, or None. Never guesses at other devices."""
    for d in sorted(SYSFS.glob("event*")):
        try:
            name = (d / "device/name").read_text().strip().lower()
            usb = tuple((d / f"device/id/{k}").read_text().strip().lower()
                        for k in ("vendor", "product"))
            codes = _axis_codes(d)
        except (OSError, ValueError):
            continue
        known = usb == EDGETX_USB_ID or any(h in name for h in NAME_HINTS)
        if known and len(codes) >= AXES:
            return f"/dev/input/{d.name}"
    return None


def scale(value: int, lo: int, hi: int) -> int:
    if hi <= lo:
        raise OSError("joystick reports an invalid axis range")
    frac = min(1.0, max(0.0, (value - lo) / (hi - lo)))
    return round(CH_MIN + frac * (CH_MAX - CH_MIN))


class Pocket:
    def __init__(self, path: str) -> None:
        d = SYSFS / Path(path).resolve().name
        self.name = (d / "device/name").read_text().strip()
        self._codes = _axis_codes(d)[:AXES]
        if len(self._codes) < AXES:
            raise OSError(f"{self.name}: needs {AXES} axes, has {len(self._codes)}")
        self._fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK)

    def read(self) -> list[int]:
        """CH1..CH8 in CRSF units. Raises OSError once the radio is gone."""
        out = []
        for code in self._codes:
            raw = fcntl.ioctl(self._fd, _eviocgabs(code), bytes(_ABSINFO.size))
            value, lo, hi, *_ = _ABSINFO.unpack(raw)
            out.append(scale(value, lo, hi))
        return out

    def close(self) -> None:
        os.close(self._fd)
