# elrs-groundstation

Host-side control plane for an **XR1 Nano ELRS** receiver connected to
the PC through a **CP2102** USB-UART bridge. A Textual TUI that

- parses CRSF from the XR1 (link stats + any telemetry),
- reads a game controller as a manual-override HUD,
- mixes the controller with a (future) neural-net source through a
  safety arbiter,
- and encodes the mixed 16-channel vector back as CRSF
  `RC_CHANNELS_PACKED`.

End goal: control a drone from a PC-side neural net, with a physical
controller always able to intervene. **Phase 1 (this repo today)** is
the plumbing — the NN is a stub, and TX is off by default.

![topology](docs/topology.png)

Sister repo for the analog-video side of the setup:
[`c5vrx-groundstation`](https://github.com/Ad4mk0/c5vrx-groundstation).

---

## ⚠ SAFETY — read this first

This tool transmits RC channels to a radio device. Before you touch
`--allow-tx`, understand these rules:

- **Human controller always wins.** Any stick motion past the deadzone
  or any override button press hands HUMAN control for ~2 s before the
  NN gets to take over again.
- **Kill latches.** A kill button on the controller **or** the `k` key
  in the TUI flips the kill channel HIGH *and stays there* until you
  explicitly clear it with `K`.
- **Failsafe is explicit, never "last known".** If the controller
  disconnects, the NN source stalls, or anything goes wrong — the
  output instantly becomes throttle min, AETR centers, kill HIGH, arm
  LOW. There is no coasting.
- **TX is gated twice.** Launch with `--allow-tx`, *then* also press
  `t` in the TUI. One flag alone will not transmit.
- **The XR1 Nano is nominally a receiver.** PC → XR1 will only do
  something useful if the device is running a build that accepts
  channel input on its UART (dual-role / TX firmware). Start in
  observe-only mode to confirm the topology before enabling TX.

## Hardware

| # | Part | VID:PID | Linux node |
|---|---|---|---|
| 1 | Silicon Labs CP2102 USB-UART bridge | `10c4:ea60` | `/dev/ttyUSB0` |
| 1 | Radiomaster XR1 Nano ELRS receiver | — | wired behind the CP2102 |
| 1 | USB game controller (Xbox-style) | any | `/dev/input/event*` |

### Wiring

Standard CRSF half-duplex 8N1 at 420 000 baud (ELRS default):

```
CP2102 TX  ──►  XR1 RX
CP2102 RX  ◄──  XR1 TX        (yes, invert RX↔TX at the CP2102 end)
CP2102 GND ───  XR1 GND
XR1 5V     ───  5 V from the CP2102 (or external — check XR1 input range)
```

## Install

```sh
pip install --user textual pyserial evdev
#   textual  — TUI
#   pyserial — CP2102 access
#   evdev    — controller reader (Linux)
#   On macOS use pygame-ce instead of evdev:
#     pip install --user pygame-ce
```

Linux users need `dialout` for `/dev/ttyUSB0` and typically `input` for
`/dev/input/event*`:

```sh
sudo usermod -aG dialout,input "$USER" && newgrp dialout
```

## Run

```sh
# Observe-only (safe default):
python3 host/elrs_tui.py

# Allow transmit — still off until you press `t`:
python3 host/elrs_tui.py --allow-tx

# Dev loopback (no hardware at all — pty pair + TX echoes back as RX):
python3 host/elrs_tui.py --loopback --allow-tx
```

### Keys

| Key | Effect |
|---|---|
| `q` | Quit (sends one failsafe frame if TX was on, then closes port) |
| `space` | Toggle the controller input lane (HUMAN ↔ IDLE) |
| `k` | Request KILL (latches — stays HIGH on the kill channel) |
| `K` | Clear the kill latch |
| `t` | Toggle TX on/off (requires `--allow-tx` at launch) |
| `n` | Toggle the NN input lane |
| `?` | Help in the log pane |

## Verification

### Unit tests

```sh
python3 tests/test_crsf.py
# or with pytest:
#   pytest -q tests/
```

Covers CRC-8/DVB-S2 vectors, 10 000 random channel pack/unpack
round-trips, streaming parser resync after garbage and CRC failure,
and the failsafe channel composition.

### Loopback dry run (no hardware)

```sh
python3 host/elrs_tui.py --loopback --allow-tx
```

Press `t` to enable TX. The pty master echoes every TX frame back
as RX, so the HUD's `RATE: in / out` counters should both climb to
~100 fps and `frames by type` should show `RC_CHANNELS_PACKED=…`
growing. This proves the whole encode → decode → HUD path without
touching the XR1.

### Observe-only on real hardware

```sh
python3 host/elrs_tui.py
```

Expect `LINK_STATISTICS` frames (or `RC_CHANNELS_PACKED` echoes if the
XR1's UART is configured that way). If nothing shows up for ~30 s,
re-check wiring and baud. The XR1's baud is normally 420 000 but some
builds use 400 000 or 921 600 — try `--baud 400000` / `--baud 921600`.

### Safety drill

With `--loopback --allow-tx` and a controller plugged in:

1. Press `t` → TX counter climbs; source line reads `FAILSAFE` because
   the NN stub is a no-op and the controller is still centered.
2. Pull any stick past the deadzone → the source line flips to `HUMAN`
   and the controller lane drives the channels.
3. Press the kill button (or `k`) → source goes to `KILL`, channel 5
   latches HIGH. Pressing sticks after that doesn't release it. Press
   `K` to clear.
4. Unplug the controller → source returns to `FAILSAFE` within a
   couple of frames.

## Layout

```
host/
  elrs_tui.py     main TUI (textual, single-file, keyboard-only)
  crsf.py         CRSF framer + streaming parser + CRC-8/DVB-S2
  joystick.py     evdev (Linux) / pygame (macOS) controller reader
  arbiter.py      KILL > HUMAN > NN > FAILSAFE priority mixer
  nn_stub.py      no-op NN source returning failsafe channels
tests/
  test_crsf.py    CRC vectors + 10k random round-trips + parser fuzz
docs/
  topology.png    data-flow diagram (reproduce: python3 docs/make_topology.py)
  make_topology.py
```

## Future work

- Real NN client: ZMQ PUB/SUB (or plain TCP) carrying 16-int JSON
  arrays per frame at 50–250 Hz, from a separate repo.
- More CRSF telemetry decode (battery, GPS, attitude) as the XR1 /
  flight controller actually produces it.
- Controller mapping file at `~/.config/elrs-groundstation/mapping.toml`
  so people can swap away from Xbox layout without editing code.
- Session logging (CRSF frames + arbiter decisions → JSONL) for
  post-flight analysis.

## License

MIT — do what you want, no warranty. This is doubly true for the
flight-controls parts. Read **SAFETY** above.
