"""Game controller reader.

Linux: raw evdev (needs `pip install --user evdev`).
macOS: pygame-ce fallback (needs `pip install --user pygame-ce`).

The reader runs its own thread. The main thread sees a frozen snapshot
via `snapshot()`: a dict of normalized axes in [-1.0, 1.0] and a dict
of button states (bool). No callbacks — the arbiter polls at its own
rate.
"""

from __future__ import annotations

import os
import platform
import threading
import time
from dataclasses import dataclass, field


@dataclass
class ControllerState:
    connected: bool = False
    name: str = ""
    axes: dict[str, float] = field(default_factory=dict)
    buttons: dict[str, bool] = field(default_factory=dict)
    last_event_monotonic: float = 0.0


class JoystickReader:
    """Thread-safe controller reader. Call .start(), then .snapshot()."""

    def __init__(self, device_hint: str | None = None) -> None:
        self.device_hint = device_hint
        self._state = ControllerState()
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._backend_error: str | None = None

    # ---- lifecycle ----

    def start(self) -> None:
        if self._thread is not None:
            return
        target = self._run_linux if platform.system() == "Linux" else self._run_pygame
        self._thread = threading.Thread(target=target, name="JoystickReader", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    # ---- state ----

    def snapshot(self) -> ControllerState:
        with self._lock:
            return ControllerState(
                connected=self._state.connected,
                name=self._state.name,
                axes=dict(self._state.axes),
                buttons=dict(self._state.buttons),
                last_event_monotonic=self._state.last_event_monotonic,
            )

    @property
    def backend_error(self) -> str | None:
        return self._backend_error

    # ---- Linux evdev backend ----

    def _run_linux(self) -> None:
        try:
            from evdev import InputDevice, categorize, ecodes, list_devices
        except ImportError:
            self._backend_error = "evdev not installed (pip install --user evdev)"
            return

        dev = self._open_linux_device(InputDevice, list_devices, ecodes)
        if dev is None:
            self._backend_error = "no joystick with ABS axes found under /dev/input"
            return

        # Capture axis ranges so we can normalize.
        abs_ranges: dict[int, tuple[int, int]] = {}
        for code, absinfo in dev.capabilities().get(ecodes.EV_ABS, []):
            abs_ranges[code] = (absinfo.min, absinfo.max)

        with self._lock:
            self._state.connected = True
            self._state.name = dev.name

        try:
            for event in dev.read_loop():
                if self._stop.is_set():
                    break
                if event.type == ecodes.EV_ABS:
                    lo, hi = abs_ranges.get(event.code, (-32768, 32767))
                    mid = (lo + hi) / 2
                    half = (hi - lo) / 2 or 1
                    norm = (event.value - mid) / half
                    name = ecodes.ABS.get(event.code, f"ABS_{event.code}")
                    with self._lock:
                        self._state.axes[name] = max(-1.0, min(1.0, norm))
                        self._state.last_event_monotonic = time.monotonic()
                elif event.type == ecodes.EV_KEY:
                    name = ecodes.BTN.get(event.code, ecodes.KEY.get(event.code, f"BTN_{event.code}"))
                    if isinstance(name, list):
                        name = name[0]
                    with self._lock:
                        self._state.buttons[name] = bool(event.value)
                        self._state.last_event_monotonic = time.monotonic()
        except (OSError, IOError) as e:
            self._backend_error = f"controller read error: {e}"
            with self._lock:
                self._state.connected = False

    def _open_linux_device(self, InputDevice, list_devices, ecodes):
        candidates = []
        if self.device_hint and os.path.exists(self.device_hint):
            candidates.append(self.device_hint)
        else:
            candidates.extend(list_devices())
        for path in candidates:
            try:
                d = InputDevice(path)
            except OSError:
                continue
            caps = d.capabilities()
            if ecodes.EV_ABS in caps and caps[ecodes.EV_ABS]:
                return d
            d.close()
        return None

    # ---- macOS pygame backend (best-effort) ----

    def _run_pygame(self) -> None:
        try:
            import pygame
        except ImportError:
            self._backend_error = "pygame not installed (pip install --user pygame-ce)"
            return

        pygame.init()
        pygame.joystick.init()
        if pygame.joystick.get_count() == 0:
            self._backend_error = "no joystick detected (SDL)"
            return

        idx = 0
        if self.device_hint and self.device_hint.isdigit():
            idx = int(self.device_hint)
        js = pygame.joystick.Joystick(idx)
        js.init()

        with self._lock:
            self._state.connected = True
            self._state.name = js.get_name()

        try:
            while not self._stop.is_set():
                pygame.event.pump()
                axes = {f"AXIS_{i}": js.get_axis(i) for i in range(js.get_numaxes())}
                buttons = {f"BTN_{i}": bool(js.get_button(i)) for i in range(js.get_numbuttons())}
                with self._lock:
                    self._state.axes = axes
                    self._state.buttons = buttons
                    self._state.last_event_monotonic = time.monotonic()
                time.sleep(0.01)
        finally:
            pygame.joystick.quit()
            pygame.quit()
