"""Where the neural net plugs in. The stub never has a command to offer.

A real source keeps the newest command and the time.monotonic() at which it
was produced. It only ever supplies the four sticks; arming, flight mode and
the takeover switch always come from the Pocket.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Sticks:
    """Each value is -1.0 .. +1.0. Throttle -1.0 is motors at minimum."""
    roll: float
    pitch: float
    throttle: float
    yaw: float
    at: float               # time.monotonic() when the net produced this


class NNStub:
    def latest(self) -> Sticks | None:
        return None
