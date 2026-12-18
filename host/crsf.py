"""CRSF (Crossfire Serial Protocol) framer and parser.

CRSF is the half-duplex 8N1 UART protocol ExpressLRS, TBS Crossfire, and
BetaFlight use between radios, receivers, and flight controllers.

Frame layout:

    [sync] [len] [type] [payload ...] [crc8]
       |     |     |         |          \\
       |     |     |         |           CRC-8/DVB-S2 over (type + payload)
       |     |     |         payload (len - 2 bytes)
       |     |     frame type byte
       |     len = len(payload) + 2  (type + crc)
       sync = 0xC8 (flight-controller address, the common bus sync byte)

Standard channel range in RC_CHANNELS_PACKED is 11-bit integers in
[172, 1811], where 992 maps to ~1500 us PWM center.

This module has no external deps (pure Python, stdlib only).
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import IntEnum
from typing import Iterator


SYNC = 0xC8                 # flight-controller address, also the bus sync byte
ADDR_FC = 0xC8
ADDR_RADIO_TX = 0xEA
ADDR_HANDSET = 0xEE

# Channel range (11-bit)
CH_MIN = 172                # ~988 us
CH_MID = 992                # ~1500 us
CH_MAX = 1811               # ~2012 us

# Safe failsafe values the arbiter also uses
FAILSAFE_THROTTLE = CH_MIN  # throttle zero
FAILSAFE_CENTER = CH_MID    # AETR centers
FAILSAFE_KILL_HIGH = CH_MAX # kill channel HIGH = killed
FAILSAFE_ARM_LOW = CH_MIN   # arm channel LOW = disarmed


class FrameType(IntEnum):
    GPS = 0x02
    VARIO = 0x07
    BATTERY_SENSOR = 0x08
    HEARTBEAT = 0x0B
    LINK_STATISTICS = 0x14
    RC_CHANNELS_PACKED = 0x16
    LINK_RX_ID = 0x1C
    LINK_TX_ID = 0x1D
    ATTITUDE = 0x1E
    FLIGHT_MODE = 0x21
    DEVICE_PING = 0x28
    DEVICE_INFO = 0x29
    PARAMETER_SETTINGS_ENTRY = 0x2B
    PARAMETER_READ = 0x2C
    PARAMETER_WRITE = 0x2D
    COMMAND = 0x32


# -------- CRC-8/DVB-S2 (poly 0xD5) --------

def _make_crc8_table(poly: int = 0xD5) -> list[int]:
    table = []
    for i in range(256):
        c = i
        for _ in range(8):
            c = ((c << 1) ^ poly) & 0xFF if c & 0x80 else (c << 1) & 0xFF
        table.append(c)
    return table


_CRC8_TABLE = _make_crc8_table()


def crc8(data: bytes) -> int:
    crc = 0
    for b in data:
        crc = _CRC8_TABLE[crc ^ b]
    return crc


# -------- framing --------

def _frame(type_: int, payload: bytes) -> bytes:
    """Build one CRSF frame with sync, length, type, payload, crc."""
    length = len(payload) + 2        # type + crc
    body = bytes([type_]) + payload
    return bytes([SYNC, length]) + body + bytes([crc8(body)])


# -------- RC channels (TX path) --------

def pack_channels(channels: list[int]) -> bytes:
    """Encode 16 channel values (CRSF range [172, 1811]) as one
    RC_CHANNELS_PACKED frame.

    Values are clamped to the valid range — callers should normally
    stay inside it, but we never want a wrong number to turn into a
    different frame type by overflowing.
    """
    if len(channels) != 16:
        raise ValueError(f"need 16 channels, got {len(channels)}")
    clamped = [max(CH_MIN, min(CH_MAX, int(c))) for c in channels]

    # Pack 16 × 11-bit LE into 22 bytes via a rolling bit buffer.
    buf = bytearray(22)
    bit = 0
    for v in clamped:
        v &= 0x7FF
        for i in range(11):
            if v & (1 << i):
                buf[bit >> 3] |= 1 << (bit & 7)
            bit += 1
    return _frame(FrameType.RC_CHANNELS_PACKED, bytes(buf))


def unpack_channels(payload: bytes) -> list[int]:
    if len(payload) != 22:
        raise ValueError(f"RC_CHANNELS_PACKED payload must be 22 bytes, got {len(payload)}")
    out = []
    bit = 0
    for _ in range(16):
        v = 0
        for i in range(11):
            if payload[bit >> 3] & (1 << (bit & 7)):
                v |= 1 << i
            bit += 1
        out.append(v)
    return out


def ch_to_us(v: int) -> int:
    """Convert CRSF 11-bit channel to classic PWM microseconds."""
    return int((v - CH_MID) * 5 / 8 + 1500)


def us_to_ch(us: int) -> int:
    return max(CH_MIN, min(CH_MAX, int((us - 1500) * 8 / 5 + CH_MID)))


# -------- link statistics (RX path) --------

@dataclass
class LinkStats:
    uplink_rssi_ant1: int    # dBm, negative (reported as unsigned, we negate)
    uplink_rssi_ant2: int    # dBm, negative
    uplink_lq: int           # 0..100
    uplink_snr: int          # dB, signed
    active_antenna: int
    rf_mode: int             # ELRS rate mode enum
    uplink_tx_power: int     # mW enum
    downlink_rssi: int       # dBm, negative
    downlink_lq: int
    downlink_snr: int


def parse_link_stats(payload: bytes) -> LinkStats:
    if len(payload) != 10:
        raise ValueError(f"LINK_STATISTICS payload must be 10 bytes, got {len(payload)}")
    # Fields are the absolute dBm as uint8; display as -value.
    snr1 = payload[3] if payload[3] < 128 else payload[3] - 256
    snr2 = payload[9] if payload[9] < 128 else payload[9] - 256
    return LinkStats(
        uplink_rssi_ant1=-payload[0],
        uplink_rssi_ant2=-payload[1],
        uplink_lq=payload[2],
        uplink_snr=snr1,
        active_antenna=payload[4],
        rf_mode=payload[5],
        uplink_tx_power=payload[6],
        downlink_rssi=-payload[7],
        downlink_lq=payload[8],
        downlink_snr=snr2,
    )


# -------- streaming parser --------

@dataclass
class Frame:
    type: int
    payload: bytes

    @property
    def type_name(self) -> str:
        try:
            return FrameType(self.type).name
        except ValueError:
            return f"UNKNOWN(0x{self.type:02X})"


class FrameParser:
    """Stateful byte-at-a-time CRSF parser.

    Resynchronizes on CRC failure by skipping one byte and resuming the
    hunt for a sync byte. Tolerates arbitrary garbage between frames.
    """

    MAX_PAYLOAD = 62        # CRSF max frame len = 64 (sync + len + 62)

    def __init__(self) -> None:
        self._buf = bytearray()

    def feed(self, data: bytes) -> Iterator[Frame]:
        self._buf.extend(data)
        while True:
            # Hunt for sync.
            if not self._buf:
                return
            if self._buf[0] != SYNC:
                self._buf.pop(0)
                continue
            if len(self._buf) < 2:
                return
            length = self._buf[1]
            if length < 2 or length > self.MAX_PAYLOAD + 2:
                # bogus length; skip the sync and try again
                self._buf.pop(0)
                continue
            frame_total = length + 2   # sync + len + (type + payload + crc)
            if len(self._buf) < frame_total:
                return
            body = bytes(self._buf[2 : 2 + length - 1])     # type + payload
            given = self._buf[2 + length - 1]
            if crc8(body) != given:
                # CRC fail — drop the sync and resync from next byte.
                self._buf.pop(0)
                continue
            frame = Frame(type=body[0], payload=body[1:])
            del self._buf[:frame_total]
            yield frame


# -------- convenience failsafe --------

def failsafe_channels(kill_channel: int = 5, arm_channel: int = 6) -> list[int]:
    """A fully-defined failsafe channel set.

    Channel numbering is 1-indexed in the UI, 0-indexed in the list.
    AETR layout: CH1 roll, CH2 pitch, CH3 throttle, CH4 yaw.
    """
    ch = [FAILSAFE_CENTER] * 16
    ch[2] = FAILSAFE_THROTTLE                # throttle to minimum
    ch[kill_channel - 1] = FAILSAFE_KILL_HIGH
    ch[arm_channel - 1] = FAILSAFE_ARM_LOW
    return ch
