"""Neural-net channel source — stub only in Phase 1.

Always returns explicit failsafe channel values. Safe to leave selected
with TX enabled; the output does not fly.

Future: replace the body of `channels()` with a client for the real NN
process (ZMQ PUB/SUB or a plain TCP socket publishing one 16-int JSON
array per frame). The interface here stays the same: a method returning
(channels, fresh_monotonic).
"""

from __future__ import annotations

import time

from crsf import failsafe_channels


class NNStub:
    """No-op NN source that returns a safe channel vector."""

    def __init__(self, kill_channel: int = 5, arm_channel: int = 6) -> None:
        self._failsafe = failsafe_channels(kill_channel, arm_channel)

    def channels(self) -> tuple[list[int], float]:
        return list(self._failsafe), time.monotonic()
