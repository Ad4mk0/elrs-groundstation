# elrs-groundstation

Fly an ExpressLRS drone from a Linux PC, and take over by hand at any time.

## Description

This app sits between you, a program and your drone. A **RadioMaster Pocket**
plugs in over USB as a joystick, and the PC sends its stick movements to the
drone through a tiny **XR1 Nano** running ELRS *transmitter* firmware.

A switch on the Pocket is meant to hand the four sticks to a neural net, and
back to you. The net is not built yet, but everything around it is:

- 100 Hz control loop, separate from the terminal display
- takeover switch, with arming and flight mode always on the Pocket
- goes silent if the Pocket is lost, so the drone's own failsafe runs
- live channels, link quality and a kill key
- loopback mode to try it without a radio

For the drone's video, see
[c5vrx-groundstation](https://github.com/Ad4mk0/c5vrx-groundstation).

![topology](docs/topology.png)

**Status:** on the bench, the Pocket works as the joystick and the XR1 (ELRS
3.6.4) connects to the drone. Sticks and arming work, and the motors stop when
the CP2102 is unplugged. It has not been flown yet, and the neural net is a
stub that never takes control.

## Safety: read this first

- **Your takeover goes through the PC.** If the PC or this app dies, you
  cannot grab control with the Pocket. The XR1 can repeat the last command
  for up to 1 second, then goes quiet and the drone runs its own failsafe.
- **Set up and test the drone's failsafe with the props off**: quit the app
  with `kill -9`, unplug the Pocket, and unplug the CP2102.
- Keep the props off until every switch has been checked on the bench.
- Keep the Pocket's own RF module off.

What the app does:

| Situation | Result |
|---|---|
| Takeover switch at pilot | Pocket flies, from the next frame |
| Takeover switch at neural net | net gets CH1-4 only; arm and mode stay on the Pocket |
| Net stops for 0.2 s or sends bad values | Pocket flies; flip the switch back and forth to retry |
| Pocket unplugged | sends nothing, so the drone's failsafe runs |
| `--deadman`: CH8 released, or Pocket unplugged, while armed | sends disarm until the arm switch is off. **Motors stop.** |
| Arm switch already on at start or reconnect | sends nothing until it is off |
| `k` | sends disarm until cleared with `c` (arm switch must be off). **Motors stop.** |
| Control loop freezes while armed | sends disarm after 0.1 s and stays killed until `c`. **Motors stop.** |
| Control loop freezes while disarmed | nothing is sent; old frames are never repeated |

If the net drops out, control returns to your sticks **where they are**. Keep
the throttle near hover while the net is flying.

## Where to buy

| Part | Get this | Shop |
|---|---|---|
| **RadioMaster XR1 Nano** (ELRS radio) | **2.4GHz** or **Dual-Band** type, for a 2.4 GHz drone | [Rotorama](https://www.rotorama.com/product/radiomaster-xr1-nano-elrs-dual) |
| **CP2102 USB-UART adapter** | Any with a **5 V power pin and 3.3 V signals** | [GME](https://www.gme.cz/v/1514887/prevodnik-usb-uart-s-cp2102) |

You also need a RadioMaster Pocket with a USB data cable, an ELRS 3.x drone,
thin wire and a soldering iron.

**Check the adapter's signal voltage.** Some have a 3.3 V / 5 V jumper. The
XR1's ESP32-C3 uses 3.3 V signals, so 5 V on its RX pad could damage it.

## Pocket setup

Make a separate model with internal and external RF off, then choose
**USB Joystick** when plugging in. Channels:

| Channel | Use |
|---|---|
| CH1-4 | roll, pitch, throttle, yaw |
| CH5 | arm, HIGH = armed (ELRS convention) |
| CH6 | flight mode |
| CH7 | takeover, HIGH = neural net |
| CH8 | deadman, HIGH = held (only with `--deadman`) |

## XR1 Nano

ELRS **3.5.4 has no transmitter build for the XR1** (ESP32-C3 + LR1121). It
first appears in **3.6.0**. A 3.6.x transmitter uses the same over-the-air
version as a 3.5.4 receiver, so the drone can stay on 3.5.4. Do not use 4.x
on only one side.

In ELRS Configurator pick 3.6.x, the RadioMaster XR1, and RX-as-TX
**internal** (full duplex). Use the same binding phrase and regulatory domain
as the drone's receiver.

### Wiring

![CP2102 to XR1 Nano wiring](docs/wiring.png)

| CP2102 | XR1 Nano | Carries |
|---|---|---|
| 5V | 5V | power |
| GND | GND | ground |
| TXD | RX | commands to the XR1 |
| RXD | TX | replies and link quality |

Fit the antenna before applying power. The XR1 transmits as soon as the PC
talks to it.

After a full erase the XR1 starts on **900 MHz** (`200 Low Band`). For a
2.4 GHz drone its Packet Rate must be changed to a 2.4G option, such as
`250 2.4G`.

The XR1 and the Pocket share a binding UID. If the Pocket's Internal RF is
on, the drone may connect to the Pocket instead.

## Run (Linux)

```sh
python3 -m venv .venv && . .venv/bin/activate
pip install -e '.[tui]'
sudo usermod -aG dialout,input "$USER"     # then log out and in

python3 -m elrs_groundstation --loopback        # no radio needed
python3 -m elrs_groundstation                   # listen only
python3 -m elrs_groundstation --allow-tx        # then press t to transmit
```

A laptop on battery may go to sleep while you fly, which cuts the link. On
GNOME, prevent that with:

```sh
gnome-session-inhibit --inhibit idle:suspend python3 -m elrs_groundstation --allow-tx
```

The default is 115200 baud; `--baud 400000` and `921600` are the other rates
an ELRS transmitter looks for.

With `--deadman`, map a momentary switch to CH8 and hold it to fly. Test it with
the props off.

Keys: `t` TX on/off, `k` kill, `c` clear kill, `q` quit. TX-off and quit are
refused while armed.

## Tests

```sh
python3 tests/test_crsf.py
python3 tests/test_control.py
```

## Layout

In `elrs_groundstation/`:

```
elrs_tui.py   display and keys
link.py       100 Hz loop: read Pocket, decide, send
control.py    who is in control, and all safety rules
pocket.py     Pocket USB joystick reader
nn_stub.py    where the neural net plugs in
crsf.py       CRSF encoding and parsing
```

## Use from another program

```sh
pip install "elrs-groundstation @ https://github.com/Ad4mk0/elrs-groundstation/archive/refs/tags/<tag>.tar.gz"
```

`elrs_groundstation.link.Link` is the whole control path without the display.
The built-in Pocket reader is Linux only. On macOS, or with another
controller, pass `open_input`: a function returning an object with `name`,
`read()` and `close()` (see `StickInput` in `link.py`), or None if nothing is
connected yet.

To connect a real net, replace `NNStub` with an object whose `latest()`
returns the newest `Sticks` without blocking.
