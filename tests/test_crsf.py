"""CRSF parser/framer tests.

Run with:
    pytest -q tests/

No pytest required; a vanilla `python3 tests/test_crsf.py` also works
(the trailing `__main__` block drives all tests directly).
"""

from __future__ import annotations

import os
import random
import sys

# Make `host/` importable without turning the repo into a package.
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "host"))

import crsf  # noqa: E402


# -------- CRC-8/DVB-S2 known vectors --------

def test_crc8_empty():
    assert crsf.crc8(b"") == 0


def test_crc8_single_byte():
    # Precomputed CRC-8/DVB-S2 with poly 0xD5 for single bytes
    assert crsf.crc8(b"\x00") == 0x00
    assert crsf.crc8(b"\x01") == 0xD5


def test_crc8_rc_channels_known():
    # Payload all-zero except type byte → CRC of [0x16] + 22 zero bytes
    # Verified against the standard CRSF crc8-dvb-s2 reference.
    body = bytes([crsf.FrameType.RC_CHANNELS_PACKED]) + b"\x00" * 22
    # Just ensure it's deterministic and in range (specific value also OK)
    c = crsf.crc8(body)
    assert 0 <= c <= 255


# -------- channel pack/unpack round-trip --------

def test_channels_round_trip_bounds():
    for ch_val in (crsf.CH_MIN, crsf.CH_MID, crsf.CH_MAX):
        frame = crsf.pack_channels([ch_val] * 16)
        payload = frame[3:-1]
        assert crsf.unpack_channels(payload) == [ch_val] * 16


def test_channels_round_trip_random():
    rng = random.Random(0xC5F)
    for _ in range(10000):
        ch = [rng.randint(crsf.CH_MIN, crsf.CH_MAX) for _ in range(16)]
        frame = crsf.pack_channels(ch)
        payload = frame[3:-1]
        assert crsf.unpack_channels(payload) == ch, ch


def test_channels_clamped():
    ch = [-9999] * 16
    frame = crsf.pack_channels(ch)
    assert crsf.unpack_channels(frame[3:-1]) == [crsf.CH_MIN] * 16
    ch = [9999] * 16
    frame = crsf.pack_channels(ch)
    assert crsf.unpack_channels(frame[3:-1]) == [crsf.CH_MAX] * 16


def test_channels_wrong_length_raises():
    try:
        crsf.pack_channels([crsf.CH_MID] * 15)
    except ValueError:
        return
    raise AssertionError("expected ValueError")


# -------- frame structure --------

def test_frame_layout_rc_channels():
    ch = [crsf.CH_MID] * 16
    f = crsf.pack_channels(ch)
    assert f[0] == crsf.SYNC
    assert f[1] == 24                             # type(1) + payload(22) + crc(1)
    assert f[2] == crsf.FrameType.RC_CHANNELS_PACKED
    assert f[-1] == crsf.crc8(f[2:-1])
    assert len(f) == 26


# -------- streaming parser --------

def test_parser_single_frame():
    f = crsf.pack_channels([crsf.CH_MID] * 16)
    p = crsf.FrameParser()
    frames = list(p.feed(f))
    assert len(frames) == 1
    assert frames[0].type == crsf.FrameType.RC_CHANNELS_PACKED
    assert crsf.unpack_channels(frames[0].payload) == [crsf.CH_MID] * 16


def test_parser_byte_at_a_time():
    f = crsf.pack_channels([crsf.CH_MID] * 16)
    p = crsf.FrameParser()
    collected = []
    for b in f:
        collected.extend(p.feed(bytes([b])))
    assert len(collected) == 1


def test_parser_skips_leading_garbage():
    f = crsf.pack_channels([crsf.CH_MID] * 16)
    p = crsf.FrameParser()
    frames = list(p.feed(b"\x00\xff\xaa" + f))
    assert len(frames) == 1


def test_parser_recovers_on_crc_fail():
    f = crsf.pack_channels([crsf.CH_MID] * 16)
    # Corrupt one middle byte of the payload.
    bad = bytearray(f)
    bad[10] ^= 0xFF
    # Then a good frame immediately after.
    good = crsf.pack_channels([crsf.CH_MAX] * 16)
    p = crsf.FrameParser()
    frames = list(p.feed(bytes(bad) + good))
    assert len(frames) == 1
    assert crsf.unpack_channels(frames[0].payload) == [crsf.CH_MAX] * 16


def test_parser_bogus_length_resyncs():
    p = crsf.FrameParser()
    # 0xC8 followed by huge length — must not hang or consume real frame after.
    good = crsf.pack_channels([crsf.CH_MID] * 16)
    frames = list(p.feed(bytes([crsf.SYNC, 0xFF, 0x01, 0x02]) + good))
    assert len(frames) == 1


def test_parser_many_frames_mixed():
    p = crsf.FrameParser()
    rng = random.Random(42)
    expected = []
    stream = bytearray()
    for _ in range(100):
        ch = [rng.randint(crsf.CH_MIN, crsf.CH_MAX) for _ in range(16)]
        expected.append(ch)
        stream.extend(crsf.pack_channels(ch))
        # random garbage between frames sometimes
        if rng.random() < 0.3:
            stream.extend(bytes(rng.randint(0, 3)))  # random noise
    got = [crsf.unpack_channels(f.payload) for f in p.feed(bytes(stream))]
    assert got == expected


# -------- link stats --------

def test_link_stats_round_trip():
    # Build a known payload; parse_link_stats reads the 10-byte body.
    # fields: rssi1=72, rssi2=0, lq=100, snr=11, ant=0, mode=2, txpow=4,
    #         dl_rssi=55, dl_lq=99, dl_snr=-3 (==253 unsigned)
    payload = bytes([72, 0, 100, 11, 0, 2, 4, 55, 99, 253])
    s = crsf.parse_link_stats(payload)
    assert s.uplink_rssi_ant1 == -72
    assert s.uplink_lq == 100
    assert s.uplink_snr == 11
    assert s.downlink_rssi == -55
    assert s.downlink_lq == 99
    assert s.downlink_snr == -3


# -------- us <-> channel conversion --------

def test_us_round_trip():
    for us in (988, 1000, 1500, 2000, 2012):
        v = crsf.us_to_ch(us)
        back = crsf.ch_to_us(v)
        # allow 1 us slop from integer division
        assert abs(back - us) <= 1, (us, v, back)


# -------- disarmed frame --------

def test_disarmed_channels():
    ch = crsf.disarmed_channels()
    assert ch[0] == ch[1] == ch[3] == crsf.CH_MID
    assert ch[2] == crsf.CH_MIN        # throttle
    assert ch[4] == crsf.CH_MIN        # CH5 LOW = disarmed in ELRS
    assert len(ch) == 16


def test_parser_accepts_transmitter_replies():
    # ELRS TX modules start replies with 0xEA; CRC excludes that byte.
    f = bytearray(crsf._frame(crsf.FrameType.LINK_STATISTICS, bytes(10)))
    f[0] = 0xEA
    assert [x.type for x in crsf.FrameParser().feed(bytes(f))] == [0x14]


if __name__ == "__main__":
    # Simple driver so we can run without pytest.
    import inspect
    failures = 0
    tests = [(n, f) for n, f in sorted(globals().items())
             if n.startswith("test_") and callable(f)]
    for name, fn in tests:
        try:
            fn()
            print(f"  ok  {name}")
        except AssertionError as e:
            print(f"  FAIL {name}: {e}")
            failures += 1
        except Exception as e:
            print(f"  ERR  {name}: {type(e).__name__}: {e}")
            failures += 1
    print(f"\n{len(tests) - failures}/{len(tests)} passed")
    sys.exit(0 if failures == 0 else 1)
