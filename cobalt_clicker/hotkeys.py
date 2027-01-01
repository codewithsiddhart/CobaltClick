"""Global hotkey listener for Arch Linux (Wayland & X11) via evdev."""

from __future__ import annotations

import select
import threading
from typing import Callable

try:
    import evdev
    from evdev import ecodes
except ImportError:  # pragma: no cover
    evdev = None
    ecodes = None


# Friendly display labels for common hotkey codes
COMMON_KEYS: list[tuple[str, str]] = [
    ("KEY_F1", "F1"),
    ("KEY_F2", "F2"),
    ("KEY_F3", "F3"),
    ("KEY_F4", "F4"),
    ("KEY_F5", "F5"),
    ("KEY_F6", "F6"),
    ("KEY_F7", "F7"),
    ("KEY_F8", "F8"),
    ("KEY_F9", "F9"),
    ("KEY_F10", "F10"),
    ("KEY_F11", "F11"),
    ("KEY_F12", "F12"),
    ("KEY_GRAVE", "~ (Grave)"),
    ("KEY_CAPSLOCK", "Caps Lock"),
    ("KEY_SCROLLLOCK", "Scroll Lock"),
    ("KEY_PAUSE", "Pause"),
    ("KEY_INSERT", "Insert"),
    ("KEY_HOME", "Home"),
    ("KEY_END", "End"),
    ("KEY_PAGEUP", "Page Up"),
    ("KEY_PAGEDOWN", "Page Down"),
    ("BTN_SIDE", "Mouse Side 1 (Back)"),
    ("BTN_EXTRA", "Mouse Side 2 (Forward)"),
    ("BTN_MIDDLE", "Mouse Middle"),
    ("KEY_R", "R"),
    ("KEY_T", "T"),
    ("KEY_V", "V"),
    ("KEY_X", "X"),
    ("KEY_Z", "Z"),
]

_LABEL_MAP = dict(COMMON_KEYS)


def key_display_name(key_code_name: str) -> str:
    if key_code_name in _LABEL_MAP:
        return _LABEL_MAP[key_code_name]
    if key_code_name.startswith("KEY_"):
        return key_code_name[4:]
    if key_code_name.startswith("BTN_"):
        return f"Mouse {key_code_name[4:].title()}"
    return key_code_name


def code_name_to_int(name: str) -> int | None:
    if ecodes is None:
        return None
    return ecodes.ecodes.get(name)


def int_to_code_name(code: int) -> str:
    if ecodes is None:
        return f"KEY_{code}"
    if code in ecodes.KEY:
        val = ecodes.KEY[code]
        return val[0] if isinstance(val, list) else val
    if code in ecodes.BTN:
        val = ecodes.BTN[code]
        return val[0] if isinstance(val, list) else val
    return f"CODE_{code}"


class GlobalHotkeyListener:
    """Monitors /dev/input/event* keyboards & mice for global Wayland/X11 hotkeys."""

    def __init__(
        self,
        on_trigger_press: Callable[[], None],
        on_trigger_release: Callable[[], None],
        on_emergency_stop: Callable[[], None],
        on_pause_toggle: Callable[[], None] | None = None,
        on_gaming_trigger: Callable[[], None] | None = None,
    ) -> None:
        self._on_trigger_press = on_trigger_press
        self._on_trigger_release = on_trigger_release
        self._on_emergency_stop = on_emergency_stop
        self._on_pause_toggle = on_pause_toggle
        self._on_gaming_trigger = on_gaming_trigger

        self._trigger_code: int | None = code_name_to_int("KEY_F6")
        self._pause_code: int | None = code_name_to_int("KEY_F7")
        self._stop_code: int | None = code_name_to_int("KEY_F8")
        self._gaming_code: int | None = code_name_to_int("BTN_SIDE")
        self._capture_callback: Callable[[str], None] | None = None

        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._devices: list = []
        self.available: bool = False
        self.device_count: int = 0
        self.status_message: str = "Not started"

    def set_hotkeys(
        self,
        trigger_key: str,
        emergency_stop_key: str,
        pause_key: str = "KEY_F7",
        gaming_key: str = "BTN_SIDE",
    ) -> None:
        self._trigger_code = code_name_to_int(trigger_key)
        self._pause_code = code_name_to_int(pause_key)
        self._stop_code = code_name_to_int(emergency_stop_key)
        self._gaming_code = code_name_to_int(gaming_key)

    def capture_next_key(self, callback: Callable[[str], None]) -> None:
        self._capture_callback = callback

    def cancel_capture(self) -> None:
        self._capture_callback = None

    def start(self) -> None:
        if evdev is None:
            self.available = False
            self.status_message = "python-evdev not installed"
            return
        if self._thread and self._thread.is_alive():
            return
        self._stop_event.clear()
        self._open_devices()
        if not self._devices:
            self.available = False
            self.status_message = "No readable /dev/input devices (add user to 'input' group)"
            return
        self.available = True
        self.status_message = f"Active ({len(self._devices)} input devices)"
        self._thread = threading.Thread(target=self._loop, name="CobaltHotkeys", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop_event.set()
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=0.5)
        for dev in self._devices:
            try:
                dev.close()
            except Exception:
                pass
        self._devices.clear()

    def _open_devices(self) -> None:
        self._devices.clear()
        try:
            paths = evdev.list_devices()
        except Exception:
            paths = []

        for path in paths:
            try:
                dev = evdev.InputDevice(path)
                # Ignore our own virtual mouse to avoid feedback loops
                if "CobaltClick" in (dev.name or ""):
                    dev.close()
                    continue
                caps = dev.capabilities()
                if ecodes.EV_KEY in caps:
                    self._devices.append(dev)
                else:
                    dev.close()
            except (PermissionError, OSError):
                continue
        self.device_count = len(self._devices)

    def _loop(self) -> None:
        while not self._stop_event.is_set() and self._devices:
            fd_map = {d.fd: d for d in self._devices if d.fd >= 0}
            if not fd_map:
                break
            try:
                r, _, _ = select.select(list(fd_map.keys()), [], [], 0.15)
            except (OSError, ValueError):
                break

            for fd in r:
                dev = fd_map.get(fd)
                if dev is None:
                    continue
                try:
                    for event in dev.read():
                        if event.type != ecodes.EV_KEY:
                            continue
                        # value: 0 = release, 1 = press, 2 = repeat
                        if event.value == 2:
                            continue
                        if self._capture_callback is not None and event.value == 1:
                            # Ignore primary left click during capture so user can still click Cancel
                            if event.code == ecodes.BTN_LEFT:
                                continue
                            cb = self._capture_callback
                            self._capture_callback = None
                            cb(int_to_code_name(event.code))
                            continue

                        if self._stop_code is not None and event.code == self._stop_code and event.value == 1:
                            self._on_emergency_stop()
                        elif self._pause_code is not None and event.code == self._pause_code and event.value == 1:
                            if self._on_pause_toggle:
                                self._on_pause_toggle()
                        elif self._gaming_code is not None and event.code == self._gaming_code and event.value == 1:
                            if self._on_gaming_trigger:
                                self._on_gaming_trigger()
                        elif self._trigger_code is not None and event.code == self._trigger_code:
                            if event.value == 1:
                                self._on_trigger_press()
                            elif event.value == 0:
                                self._on_trigger_release()
                except (OSError, BlockingIOError):
                    continue
