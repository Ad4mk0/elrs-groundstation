"""Control arbiter — turns multiple input sources into one 16-channel
vector, with safety rules that always let the human win.

Priority (highest first):
    1. KILL             — latched; any kill source stays until explicit re-arm
    2. HUMAN_OVERRIDE   — any axis past deadzone or override button pressed
    3. NN               — the neural net stub (always available)
    4. FAILSAFE         — anything missing/stale → explicit safe values

The arbiter is a pure function of its inputs (controller snapshot,
NN channels, kill latch, mode). The TUI's serial writer calls
`arbitrate()` at a fixed rate and sends whatever comes back.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from enum import Enum

from crsf import (
    CH_MIN, CH_MID, CH_MAX,
    failsafe_channels,
)


# Default Xbox-layout mapping: axis name → (channel index 0-based, invert)
# ELRS/BetaFlight AETR layout: CH1 roll, CH2 pitch, CH3 throttle, CH4 yaw.
DEFAULT_MAPPING = {
    "ABS_X":   (0, False),   # left stick X → roll
    "ABS_Y":   (1, True),    # left stick Y → pitch (invert: up = +)
    "ABS_RZ":  (2, True),    # right trigger → throttle (if mapped to RZ)
    "ABS_Z":   (3, False),   # right stick X → yaw (varies by driver)
    # Pygame fallback names
    "AXIS_0":  (0, False),
    "AXIS_1":  (1, True),
    "AXIS_2":  (3, False),
    "AXIS_3":  (2, True),
}

# Override-trigger buttons (any of these also forces HUMAN).
OVERRIDE_BUTTONS = {"BTN_SOUTH", "BTN_A", "BTN_0", "BTN_TL", "BTN_TR"}
# Kill-trigger buttons (any of these latches kill).
KILL_BUTTONS = {"BTN_START", "BTN_MODE", "BTN_8", "BTN_9"}


class Source(Enum):
    HUMAN = "HUMAN"
    NN = "NN"
    KILL = "KILL"
    FAILSAFE = "FAILSAFE"


@dataclass
class ArbiterConfig:
    kill_channel: int = 5                    # 1-indexed channel for kill
    arm_channel: int = 6                     # 1-indexed channel for arm
    override_deadzone: float = 0.15          # axis threshold that triggers override
    override_hold_s: float = 2.0             # HUMAN stays active this long after last motion
    source_timeout_s: float = 0.25           # NN/controller snapshot ages out


@dataclass
class ArbiterInputs:
    controller_connected: bool = False
    controller_axes: dict[str, float] = field(default_factory=dict)
    controller_buttons: dict[str, bool] = field(default_factory=dict)
    controller_fresh_monotonic: float = 0.0

    nn_channels: list[int] | None = None     # None = NN disabled or stale
    nn_fresh_monotonic: float = 0.0

    # UI toggles
    nn_enabled: bool = True
    kill_from_ui: bool = False


@dataclass
class ArbiterOutput:
    channels: list[int]
    source: Source
    kill_latched: bool
    notes: list[str] = field(default_factory=list)


class Arbiter:
    def __init__(self, config: ArbiterConfig | None = None) -> None:
        self.cfg = config or ArbiterConfig()
        self._kill_latched = False
        self._human_hold_until = 0.0

    # ---- kill latch (one-way: only clears on explicit disarm_kill) ----

    def disarm_kill(self) -> None:
        self._kill_latched = False

    def is_killed(self) -> bool:
        return self._kill_latched

    # ---- main entry ----

    def arbitrate(self, inp: ArbiterInputs, now: float | None = None) -> ArbiterOutput:
        now = now if now is not None else time.monotonic()
        notes: list[str] = []

        # 1. KILL — latch if anything requests it; latch sticks.
        kill_requested = (
            inp.kill_from_ui
            or any(inp.controller_buttons.get(b, False) for b in KILL_BUTTONS)
        )
        if kill_requested:
            if not self._kill_latched:
                notes.append("KILL latched")
            self._kill_latched = True
        if self._kill_latched:
            ch = failsafe_channels(self.cfg.kill_channel, self.cfg.arm_channel)
            # explicit: throttle min, sticks center, kill HIGH, arm LOW
            return ArbiterOutput(channels=ch, source=Source.KILL,
                                 kill_latched=True, notes=notes)

        # 2. HUMAN_OVERRIDE — motion or explicit button, with a hold window.
        controller_fresh = (
            inp.controller_connected
            and (now - inp.controller_fresh_monotonic) < self.cfg.source_timeout_s
        )
        if controller_fresh:
            motion = any(abs(v) > self.cfg.override_deadzone
                         for v in inp.controller_axes.values())
            btn = any(inp.controller_buttons.get(b, False) for b in OVERRIDE_BUTTONS)
            if motion or btn:
                self._human_hold_until = now + self.cfg.override_hold_s

        human_active = controller_fresh and now < self._human_hold_until

        if human_active:
            ch = self._channels_from_controller(inp)
            return ArbiterOutput(channels=ch, source=Source.HUMAN,
                                 kill_latched=False, notes=notes)

        # 3. NN — only if enabled, fresh, and the right shape.
        nn_fresh = (
            inp.nn_enabled
            and inp.nn_channels is not None
            and len(inp.nn_channels) == 16
            and (now - inp.nn_fresh_monotonic) < self.cfg.source_timeout_s
        )
        if nn_fresh:
            clamped = [max(CH_MIN, min(CH_MAX, int(c))) for c in inp.nn_channels]
            return ArbiterOutput(channels=clamped, source=Source.NN,
                                 kill_latched=False, notes=notes)

        # 4. FAILSAFE — always a complete, safe frame.
        if not controller_fresh and inp.controller_connected:
            notes.append("controller stale")
        if inp.nn_enabled and not nn_fresh:
            notes.append("NN stale")
        ch = failsafe_channels(self.cfg.kill_channel, self.cfg.arm_channel)
        return ArbiterOutput(channels=ch, source=Source.FAILSAFE,
                             kill_latched=False, notes=notes)

    # ---- controller → channels ----

    def _channels_from_controller(self, inp: ArbiterInputs,
                                  mapping: dict | None = None) -> list[int]:
        mapping = mapping or DEFAULT_MAPPING
        ch = failsafe_channels(self.cfg.kill_channel, self.cfg.arm_channel)
        ch[self.cfg.kill_channel - 1] = CH_MIN   # not killed in human mode
        ch[self.cfg.arm_channel - 1] = CH_MIN    # user must explicitly arm
        for axis_name, value in inp.controller_axes.items():
            if axis_name not in mapping:
                continue
            idx, invert = mapping[axis_name]
            v = -value if invert else value
            v = max(-1.0, min(1.0, v))
            ch[idx] = int(CH_MID + v * (CH_MAX - CH_MIN) / 2)
            ch[idx] = max(CH_MIN, min(CH_MAX, ch[idx]))
        # Arm button → arm HIGH
        if any(inp.controller_buttons.get(b, False) for b in OVERRIDE_BUTTONS):
            ch[self.cfg.arm_channel - 1] = CH_MAX
        return ch
