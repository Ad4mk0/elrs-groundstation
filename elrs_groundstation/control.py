"""Decides what is transmitted, one frame at a time.

Channel plan (set up in the Pocket's model):
    CH1-4  roll, pitch, throttle, yaw
    CH5    arm            HIGH = armed (ELRS convention)
    CH6    flight mode
    CH7    takeover       HIGH = neural net, anything else = pilot
    CH8    deadman        optional: HIGH = held

`step()` returns None for "transmit nothing". ELRS then goes quiet and the
drone runs its own failsafe, which is the right answer when the pilot's
radio is gone.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from enum import Enum

from .crsf import CH_MAX, CH_MID, CH_MIN, disarmed_channels
from .nn_stub import Sticks

ARM, TAKEOVER, DEADMAN = 4, 6, 7        # list indexes of CH5, CH7 and CH8
SWITCH_HIGH = 1400                    # above the middle of a 3-way switch
NN_TIMEOUT_S = 0.2


class Source(Enum):
    PILOT = "PILOT"
    NN = "NEURAL NET"
    KILL = "KILL"
    DEADMAN = "DEADMAN RELEASED"
    NO_POCKET = "NO POCKET"
    ARM_CHECK = "ARM SWITCH IS ON"


@dataclass(frozen=True)
class Decision:
    channels: list[int] | None
    source: Source
    note: str = ""


def _nn_channels(s: Sticks | None, now: float) -> list[int] | None:
    if s is None or not 0 <= now - s.at < NN_TIMEOUT_S:
        return None
    vals = (s.roll, s.pitch, s.throttle, s.yaw)
    if not all(math.isfinite(v) and -1 <= v <= 1 for v in vals):
        return None
    return [round(CH_MIN + (v + 1) / 2 * (CH_MAX - CH_MIN)) for v in vals]


class Control:
    def __init__(self, deadman: bool = False) -> None:
        self.deadman = deadman
        self._released = False          # latched until the arm switch is off
        self.killed = False
        self.armed = False              # arm state in the latest decision
        self._arm_seen_low = False
        self._nn_ready = False          # takeover switch seen at "pilot"

    def kill(self) -> None:
        self.killed = True

    def clear_kill(self, pocket: list[int] | None) -> bool:
        """Only allowed with the Pocket's arm switch off."""
        if pocket is None or pocket[ARM] > CH_MID:
            return False
        self.killed = False
        return True

    def step(self, pocket: list[int] | None, nn: Sticks | None,
             now: float) -> Decision:
        if self.deadman and self.armed and (
                pocket is None or pocket[DEADMAN] < SWITCH_HIGH):
            self._released = True
        self.armed = False
        if pocket is None:
            self._arm_seen_low = self._nn_ready = False
        if self.killed:
            self._nn_ready = False
            return Decision(disarmed_channels(), Source.KILL)
        if self._released:
            if pocket is None or pocket[ARM] > CH_MID:
                self._nn_ready = False
                return Decision(disarmed_channels(), Source.DEADMAN,
                                "switch arm off to reset")
            self._released = False
        if pocket is None:
            return Decision(None, Source.NO_POCKET, "not transmitting")

        arm = pocket[ARM] > CH_MID
        if not self._arm_seen_low:
            if arm:
                return Decision(None, Source.ARM_CHECK,
                                "switch arm off on the Pocket first")
            self._arm_seen_low = True
        if self.deadman and arm and pocket[DEADMAN] < SWITCH_HIGH:
            self._released = True
            self._nn_ready = False
            return Decision(disarmed_channels(), Source.DEADMAN,
                            "hold the deadman before arming")

        ch = list(pocket[:8]) + [CH_MIN] * 8
        ch[ARM] = CH_MAX if arm else CH_MIN
        self.armed = arm

        if pocket[TAKEOVER] < SWITCH_HIGH:
            self._nn_ready = True
            return Decision(ch, Source.PILOT)

        sticks = _nn_channels(nn, now)
        if self._nn_ready and sticks is not None:
            ch[:4] = sticks
            return Decision(ch, Source.NN)
        # A net that drops out does not get control back by itself.
        self._nn_ready = False
        return Decision(ch, Source.PILOT,
                        "neural net unavailable: flip takeover back to retry")
