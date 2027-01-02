"""Macro Recorder, Action-Level Script Editor model, and Arch/Hyprland Cursor Picker."""

from __future__ import annotations

import json
import os
import re
import select
import shutil
import subprocess
import threading
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Callable

try:
    import evdev
    from evdev import ecodes
except ImportError:  # pragma: no cover
    evdev = None
    ecodes = None

from .hotkeys import int_to_code_name


MACROS_DIR = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / "cobalt-clicker" / "macros"


def get_cursor_position() -> tuple[int, int] | None:
    """Reads current pointer (x, y) on Hyprland (Wayland) or X11."""
    # 1. Hyprland native (fast & exact)
    if shutil.which("hyprctl"):
        try:
            res = subprocess.run(["hyprctl", "cursorpos"], capture_output=True, text=True, timeout=0.6)
            if res.returncode == 0:
                m = re.match(r"\s*(-?\d+)\s*,\s*(-?\d+)", res.stdout.strip())
                if m:
                    return int(m.group(1)), int(m.group(2))
        except Exception:
            pass
    # 2. X11 fallback
    if shutil.which("xdotool"):
        try:
            res = subprocess.run(["xdotool", "getmouselocation"], capture_output=True, text=True, timeout=0.6)
            if res.returncode == 0:
                mx = re.search(r"x:(\d+)", res.stdout)
                my = re.search(r"y:(\d+)", res.stdout)
                if mx and my:
                    return int(mx.group(1)), int(my.group(2))
        except Exception:
            pass
    return None


@dataclass
class MacroStep:
    action: str = "click"  # "click", "move_rel", "move_abs", "scroll", "key", "combo", "delay"
    button: str = "left"   # left, right, middle, side, extra
    key: str = "KEY_SPACE" # key code name or combo like "KEY_LEFTCTRL+KEY_R"
    x: int = 0             # abs x or rel dx
    y: int = 0             # abs y or rel dy
    scroll: int = 0        # positive up, negative down
    delay_ms: float = 80.0 # wait AFTER this step (or pure delay for action=="delay")
    clicks: int = 1

    def summary(self) -> str:
        if self.action == "click":
            pos = f" @ ({self.x}, {self.y})" if (self.x or self.y) else ""
            cnt = f" x{self.clicks}" if self.clicks > 1 else ""
            return f"Mouse {self.button.title()} Click{cnt}{pos}  →  wait {int(self.delay_ms)} ms"
        if self.action == "move_abs":
            return f"Move Cursor to ({self.x}, {self.y})  →  wait {int(self.delay_ms)} ms"
        if self.action == "move_rel":
            return f"Move Relative ({self.x:+d}, {self.y:+d})  →  wait {int(self.delay_ms)} ms"
        if self.action == "scroll":
            direction = "Up" if self.scroll >= 0 else "Down"
            return f"Scroll {direction} ({abs(self.scroll)})  →  wait {int(self.delay_ms)} ms"
        if self.action == "key":
            return f"Key Press [{self.key}]  →  wait {int(self.delay_ms)} ms"
        if self.action == "combo":
            return f"Key Combo [{self.key}]  →  wait {int(self.delay_ms)} ms"
        if self.action == "delay":
            return f"Wait / Pause {int(self.delay_ms)} ms"
        return f"{self.action} ({int(self.delay_ms)} ms)"


@dataclass
class MacroScript:
    name: str = "New Macro"
    speed: float = 1.0
    loops: int = 1  # 0 = infinite
    steps: list[MacroStep] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "speed": self.speed,
            "loops": self.loops,
            "steps": [asdict(s) for s in self.steps],
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "MacroScript":
        steps = []
        for raw in data.get("steps", []):
            valid = {k: v for k, v in raw.items() if k in MacroStep.__dataclass_fields__}
            steps.append(MacroStep(**valid))
        return cls(
            name=str(data.get("name", "Imported Macro")),
            speed=float(data.get("speed", 1.0)),
            loops=int(data.get("loops", 1)),
            steps=steps,
        )


class MacroStore:
    def __init__(self) -> None:
        self._dir = MACROS_DIR
        try:
            self._dir.mkdir(parents=True, exist_ok=True)
        except OSError:
            pass

    def _path(self, name: str) -> Path:
        safe = "".join(c if c.isalnum() or c in "-_ " else "_" for c in name).strip() or "Macro"
        return self._dir / f"{safe}.json"

    def list_macros(self) -> list[str]:
        if not self._dir.exists():
            return []
        names = []
        for p in sorted(self._dir.glob("*.json")):
            try:
                d = json.loads(p.read_text(encoding="utf-8"))
                names.append(d.get("name", p.stem))
            except Exception:
                names.append(p.stem)
        return names

    def save_macro(self, macro: MacroScript) -> Path:
        self._dir.mkdir(parents=True, exist_ok=True)
        p = self._path(macro.name)
        p.write_text(json.dumps(macro.to_dict(), indent=2), encoding="utf-8")
        return p

    def load_macro(self, name: str) -> MacroScript:
        p = self._path(name)
        if p.exists():
            try:
                return MacroScript.from_dict(json.loads(p.read_text(encoding="utf-8")))
            except Exception:
                pass
        return MacroScript(name=name)

    def delete_macro(self, name: str) -> bool:
        p = self._path(name)
        if p.exists():
            p.unlink()
            return True
        return False


class MacroRecorder:
    """Real-time evdev input recorder capturing clicks, relative movement, scroll, and keystrokes."""

    BTN_MAP = {
        0x110: "left",
        0x111: "right",
        0x112: "middle",
        0x114: "side1",   # BTN_EXTRA (Front)
        0x115: "side1",   # BTN_FORWARD (Front alias)
        0x113: "side2",   # BTN_SIDE (Back)
        0x116: "side2",   # BTN_BACK (Back alias)
    }

    def __init__(self, on_step: Callable[[MacroStep], None] | None = None) -> None:
        self._on_step = on_step
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._devices: list = []
        self.recording = False
        self.record_moves = True
        self.steps: list[MacroStep] = []
        self.status_message = "Idle"

    def start(self, record_moves: bool = True) -> bool:
        if evdev is None:
            self.status_message = "python-evdev not installed"
            return False
        if self.recording:
            return True
        self.record_moves = record_moves
        self.steps = []
        self._open_devices()
        if not self._devices:
            self.status_message = "No readable /dev/input devices (run ./setup-arch.sh to join 'input' group)"
            return False
        self._stop_event.clear()
        self.recording = True
        self.status_message = f"Recording ({len(self._devices)} devices)..."
        self._thread = threading.Thread(target=self._loop, name="CobaltRecorder", daemon=True)
        self._thread.start()
        return True

    def stop(self) -> list[MacroStep]:
        self._stop_event.set()
        self.recording = False
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=0.5)
        for d in self._devices:
            try:
                d.close()
            except Exception:
                pass
        self._devices.clear()
        self.status_message = f"Recorded {len(self.steps)} steps"
        return list(self.steps)

    def _open_devices(self) -> None:
        self._devices.clear()
        try:
            paths = evdev.list_devices()
        except Exception:
            paths = []
        for path in paths:
            try:
                dev = evdev.InputDevice(path)
                if "CobaltClick" in (dev.name or ""):
                    dev.close()
                    continue
                caps = dev.capabilities()
                if ecodes.EV_KEY in caps or ecodes.EV_REL in caps:
                    self._devices.append(dev)
                else:
                    dev.close()
            except (PermissionError, OSError):
                continue

    def _emit_step(self, step: MacroStep, now: float, last_ts: list[float]) -> None:
        if self.steps:
            dt_ms = max(5.0, min(10000.0, (now - last_ts[0]) * 1000.0))
            self.steps[-1].delay_ms = round(dt_ms, 1)
        last_ts[0] = now
        self.steps.append(step)
        if self._on_step:
            self._on_step(step)

    def _loop(self) -> None:
        last_ts = [time.monotonic()]
        accum_dx = 0
        accum_dy = 0
        last_move_flush = time.monotonic()

        while not self._stop_event.is_set() and self._devices:
            fd_map = {d.fd: d for d in self._devices if d.fd >= 0}
            if not fd_map:
                break
            try:
                r, _, _ = select.select(list(fd_map.keys()), [], [], 0.08)
            except (OSError, ValueError):
                break

            now = time.monotonic()
            for fd in r:
                dev = fd_map.get(fd)
                if dev is None:
                    continue
                try:
                    for ev in dev.read():
                        if ev.type == ecodes.EV_REL:
                            if ev.code == ecodes.REL_WHEEL and ev.value != 0:
                                self._emit_step(MacroStep(action="scroll", scroll=int(ev.value), delay_ms=40.0), now, last_ts)
                            elif self.record_moves:
                                if ev.code == ecodes.REL_X:
                                    accum_dx += int(ev.value)
                                elif ev.code == ecodes.REL_Y:
                                    accum_dy += int(ev.value)
                        elif ev.type == ecodes.EV_KEY and ev.value == 1:
                            # Flush pending mouse move before click/key
                            if self.record_moves and (abs(accum_dx) >= 4 or abs(accum_dy) >= 4):
                                self._emit_step(
                                    MacroStep(action="move_rel", x=accum_dx, y=accum_dy, delay_ms=25.0),
                                    now,
                                    last_ts,
                                )
                                accum_dx, accum_dy = 0, 0
                                last_move_flush = now

                            if ev.code in self.BTN_MAP:
                                pos = get_cursor_position() or (0, 0)
                                self._emit_step(
                                    MacroStep(
                                        action="click",
                                        button=self.BTN_MAP[ev.code],
                                        x=pos[0],
                                        y=pos[1],
                                        delay_ms=60.0,
                                    ),
                                    now,
                                    last_ts,
                                )
                            else:
                                kname = int_to_code_name(ev.code)
                                # Ignore F8 emergency stop key in recordings
                                if kname != "KEY_F8":
                                    self._emit_step(MacroStep(action="key", key=kname, delay_ms=60.0), now, last_ts)
                except (OSError, BlockingIOError):
                    continue

            # Coalesce continuous mouse movement every ~90ms so scripts stay clean and editable
            if self.record_moves and (now - last_move_flush) >= 0.09 and (abs(accum_dx) >= 6 or abs(accum_dy) >= 6):
                self._emit_step(MacroStep(action="move_rel", x=accum_dx, y=accum_dy, delay_ms=30.0), now, last_ts)
                accum_dx, accum_dy = 0, 0
                last_move_flush = now
