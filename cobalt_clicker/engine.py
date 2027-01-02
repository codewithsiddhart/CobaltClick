"""High-precision Autoclicker, Keyboard, Macro Playback & Anti-AFK Engine for Arch Linux."""

from __future__ import annotations

import os
import random
import shutil
import subprocess
import threading
import time
from collections import deque
from dataclasses import dataclass
from typing import Callable

from .config import ClickerConfig
from .macro import MacroScript, MacroStep, get_cursor_position

try:
    import evdev
    from evdev import UInput, ecodes
except ImportError:  # pragma: no cover
    evdev = None
    UInput = None
    ecodes = None


BUTTON_ECODES = {
    "left": 0x110,    # BTN_LEFT
    "right": 0x111,   # BTN_RIGHT
    "middle": 0x112,  # BTN_MIDDLE
    "side1": 0x114,   # BTN_EXTRA (Front thumb button)
    "extra": 0x114,   # alias for Side 1 (Front)
    "side2": 0x113,   # BTN_SIDE (Back thumb button)
    "side": 0x113,    # alias for Side 2 (Back)
}

YDOTOOL_CODES = {
    "left": ("0x40", "0x80", "0xC0"),
    "right": ("0x41", "0x81", "0xC1"),
    "middle": ("0x42", "0x82", "0xC2"),
    "side1": ("0x44", "0x84", "0xC4"),
    "extra": ("0x44", "0x84", "0xC4"),
    "side2": ("0x43", "0x83", "0xC3"),
    "side": ("0x43", "0x83", "0xC3"),
}

XDOTOOL_CODES = {
    "left": "1",
    "middle": "2",
    "right": "3",
    "side1": "9",
    "extra": "9",
    "side2": "8",
    "side": "8",
}


def parse_key_combo(combo: str) -> list[str]:
    """Parses strings like 'KEY_LEFTCTRL+KEY_R' or 'Ctrl+R' into evdev KEY_* names."""
    aliases = {
        "CTRL": "KEY_LEFTCTRL",
        "CONTROL": "KEY_LEFTCTRL",
        "SHIFT": "KEY_LEFTSHIFT",
        "ALT": "KEY_LEFTALT",
        "SUPER": "KEY_LEFTMETA",
        "META": "KEY_LEFTMETA",
        "ENTER": "KEY_ENTER",
        "RETURN": "KEY_ENTER",
        "SPACE": "KEY_SPACE",
        "TAB": "KEY_TAB",
        "ESC": "KEY_ESC",
        "ESCAPE": "KEY_ESC",
        "BACKSPACE": "KEY_BACKSPACE",
    }
    parts = [p.strip() for p in combo.replace(" ", "").split("+") if p.strip()]
    out: list[str] = []
    for p in parts:
        up = p.upper()
        if up.startswith("KEY_"):
            out.append(up)
        elif up in aliases:
            out.append(aliases[up])
        else:
            out.append(f"KEY_{up}")
    return out


class ClickBackend:
    name: str = "base"

    def press(self, button: str) -> None:
        raise NotImplementedError

    def release(self, button: str) -> None:
        raise NotImplementedError

    def scroll(self, delta: int) -> None:
        pass

    def move_rel(self, dx: int, dy: int) -> None:
        pass

    def move_abs(self, x: int, y: int) -> None:
        pass

    def key_combo(self, key_names: list[str], hold_sec: float = 0.02) -> None:
        pass

    def close(self) -> None:
        pass


class UInputBackend(ClickBackend):
    """Native Linux kernel virtual mouse + keyboard via /dev/uinput (Wayland & X11).

    Uses separate virtual Mouse and Keyboard UInput devices so libinput/Wayland
    always classifies the virtual mouse cleanly as ID_INPUT_MOUSE=1.
    """

    name = "uinput (Native Kernel)"

    def __init__(self) -> None:
        if UInput is None or ecodes is None:
            raise RuntimeError("python-evdev is not installed")
        self._ui_lock = threading.Lock()
        mouse_caps = {
            ecodes.EV_KEY: [
                ecodes.BTN_LEFT,
                ecodes.BTN_RIGHT,
                ecodes.BTN_MIDDLE,
                ecodes.BTN_SIDE,
                ecodes.BTN_EXTRA,
            ],
            ecodes.EV_REL: [ecodes.REL_X, ecodes.REL_Y, ecodes.REL_WHEEL],
        }
        kbd_caps = {
            ecodes.EV_KEY: list(range(1, 249)),
        }
        self._mouse_ui = UInput(mouse_caps, name="CobaltClick Virtual Mouse")
        try:
            self._kbd_ui = UInput(kbd_caps, name="CobaltClick Virtual Keyboard")
        except Exception:
            self._kbd_ui = None

    def press(self, button: str) -> None:
        if button == "scroll_up":
            self.scroll(1)
            return
        if button == "scroll_down":
            self.scroll(-1)
            return
        code = BUTTON_ECODES.get(button, ecodes.BTN_LEFT)
        with self._ui_lock:
            self._mouse_ui.write(ecodes.EV_KEY, code, 1)
            self._mouse_ui.syn()

    def release(self, button: str) -> None:
        if button in ("scroll_up", "scroll_down"):
            return
        code = BUTTON_ECODES.get(button, ecodes.BTN_LEFT)
        with self._ui_lock:
            self._mouse_ui.write(ecodes.EV_KEY, code, 0)
            self._mouse_ui.syn()

    def scroll(self, delta: int) -> None:
        if delta:
            with self._ui_lock:
                self._mouse_ui.write(ecodes.EV_REL, ecodes.REL_WHEEL, int(delta))
                self._mouse_ui.syn()

    def move_rel(self, dx: int, dy: int) -> None:
        if dx or dy:
            with self._ui_lock:
                if dx:
                    self._mouse_ui.write(ecodes.EV_REL, ecodes.REL_X, int(dx))
                if dy:
                    self._mouse_ui.write(ecodes.EV_REL, ecodes.REL_Y, int(dy))
                self._mouse_ui.syn()

    def move_abs(self, x: int, y: int) -> None:
        if shutil.which("hyprctl"):
            subprocess.run(
                ["hyprctl", "dispatch", "movecursor", str(int(x)), str(int(y))],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        elif shutil.which("ydotool"):
            subprocess.run(
                ["ydotool", "mousemove", "-a", "--", str(int(x)), str(int(y))],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )

    def key_combo(self, key_names: list[str], hold_sec: float = 0.02) -> None:
        if self._kbd_ui is None:
            return
        codes = [ecodes.ecodes[k] for k in key_names if k in ecodes.ecodes]
        if not codes:
            return
        with self._ui_lock:
            for c in codes:
                self._kbd_ui.write(ecodes.EV_KEY, c, 1)
            self._kbd_ui.syn()
        time.sleep(max(0.005, hold_sec))
        with self._ui_lock:
            for c in reversed(codes):
                self._kbd_ui.write(ecodes.EV_KEY, c, 0)
            self._kbd_ui.syn()

    def close(self) -> None:
        for ui in (self._mouse_ui, self._kbd_ui):
            if ui is not None:
                try:
                    ui.close()
                except Exception:
                    pass


class YdotoolBackend(ClickBackend):
    """Wayland-compatible fallback using ydotool (verifies ydotoold socket is active)."""

    name = "ydotool"

    def __init__(self) -> None:
        if not shutil.which("ydotool"):
            raise RuntimeError("ydotool is not installed")
        # Verify ydotoold socket actually exists so we never silently swallow clicks!
        candidates = []
        env_sock = os.environ.get("YDOTOOL_SOCKET")
        if env_sock:
            candidates.append(env_sock)
        uid = os.getuid()
        candidates.extend([
            f"/run/user/{uid}/.ydotool_socket",
            "/tmp/.ydotool_socket",
        ])
        if not any(os.path.exists(p) for p in candidates):
            raise RuntimeError("ydotoold daemon is not running")

    def press(self, button: str) -> None:
        if button == "scroll_up":
            self.scroll(1)
            return
        if button == "scroll_down":
            self.scroll(-1)
            return
        down, _, _ = YDOTOOL_CODES.get(button, YDOTOOL_CODES["left"])
        subprocess.run(["ydotool", "click", down], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def release(self, button: str) -> None:
        if button in ("scroll_up", "scroll_down"):
            return
        _, up, _ = YDOTOOL_CODES.get(button, YDOTOOL_CODES["left"])
        subprocess.run(["ydotool", "click", up], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def scroll(self, delta: int) -> None:
        if delta:
            subprocess.run(
                ["ydotool", "mousemove", "-w", "--", "0", str(int(delta))],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )

    def move_rel(self, dx: int, dy: int) -> None:
        if dx or dy:
            subprocess.run(
                ["ydotool", "mousemove", "--", str(int(dx)), str(int(dy))],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )

    def move_abs(self, x: int, y: int) -> None:
        subprocess.run(
            ["ydotool", "mousemove", "-a", "--", str(int(x)), str(int(y))],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )

    def key_combo(self, key_names: list[str], hold_sec: float = 0.02) -> None:
        if ecodes is None:
            return
        codes = [ecodes.ecodes[k] for k in key_names if k in ecodes.ecodes]
        if not codes:
            return
        args = [f"{c}:1" for c in codes] + [f"{c}:0" for c in reversed(codes)]
        subprocess.run(["ydotool", "key"] + args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


class XdotoolBackend(ClickBackend):
    """X11 fallback using xdotool."""

    name = "xdotool (X11)"

    def __init__(self) -> None:
        if not shutil.which("xdotool"):
            raise RuntimeError("xdotool is not installed")

    def press(self, button: str) -> None:
        if button == "scroll_up":
            self.scroll(1)
            return
        if button == "scroll_down":
            self.scroll(-1)
            return
        code = XDOTOOL_CODES.get(button, "1")
        subprocess.run(["xdotool", "mousedown", code], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def release(self, button: str) -> None:
        if button in ("scroll_up", "scroll_down"):
            return
        code = XDOTOOL_CODES.get(button, "1")
        subprocess.run(["xdotool", "mouseup", code], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def scroll(self, delta: int) -> None:
        btn = "4" if delta > 0 else "5"
        for _ in range(abs(int(delta))):
            subprocess.run(["xdotool", "click", btn], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def move_rel(self, dx: int, dy: int) -> None:
        if dx or dy:
            subprocess.run(
                ["xdotool", "mousemove_relative", "--", str(int(dx)), str(int(dy))],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )

    def move_abs(self, x: int, y: int) -> None:
        subprocess.run(
            ["xdotool", "mousemove", str(int(x)), str(int(y))],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )

    def key_combo(self, key_names: list[str], hold_sec: float = 0.02) -> None:
        xnames = [k[4:].lower() if k.startswith("KEY_") else k.lower() for k in key_names]
        if xnames:
            subprocess.run(["xdotool", "key", "+".join(xnames)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


class DryRunBackend(ClickBackend):
    """Safe simulation backend when no input permission is available."""

    name = "Simulation (Dry-Run)"

    def press(self, button: str) -> None:
        pass

    def release(self, button: str) -> None:
        pass


def create_backend(preferred: str = "auto") -> tuple[ClickBackend, str]:
    order = (
        ["uinput", "ydotool", "xdotool", "dryrun"]
        if preferred == "auto"
        else [preferred, "dryrun"]
    )
    last_err = ""
    for item in order:
        try:
            if item == "uinput":
                return UInputBackend(), ""
            if item == "ydotool":
                return YdotoolBackend(), ""
            if item == "xdotool":
                if os.environ.get("XDG_SESSION_TYPE") == "wayland" and preferred == "auto":
                    continue
                return XdotoolBackend(), ""
            if item == "dryrun":
                return DryRunBackend(), last_err
        except Exception as exc:
            last_err = f"{item}: {exc}"
            continue
    return DryRunBackend(), last_err


@dataclass
class EngineStats:
    running: bool = False
    paused: bool = False
    macro_running: bool = False
    afk_active: bool = False
    total_clicks: int = 0
    session_clicks: int = 0
    live_cps: float = 0.0
    elapsed_sec: float = 0.0
    backend_name: str = ""
    warning: str = ""


class AutoclickerEngine:
    """Threaded autoclicker, keyboard automator, macro player, and Anti-AFK daemon."""

    def __init__(
        self,
        on_click: Callable[[], None] | None = None,
        on_state_change: Callable[[bool], None] | None = None,
    ) -> None:
        self._on_click = on_click
        self._on_state_change = on_state_change
        self._config = ClickerConfig()
        self._lock = threading.Lock()
        self._state_lock = threading.Lock()
        self._stop_event = threading.Event()
        self._burst_stop = threading.Event()
        self._pause_event = threading.Event()  # set = paused
        self._thread: threading.Thread | None = None
        self._run_token: int = 0

        self._backend, self._warning = create_backend("auto")
        self._running = False
        self._macro_running = False
        self._total_clicks = 0
        self._session_clicks = 0
        self._start_time = 0.0
        self._click_timestamps: deque[float] = deque(maxlen=400)
        self._cps_history: deque[float] = deque([0.0] * 40, maxlen=40)
        self._held_button: str | None = None

        # Independent Anti-AFK thread
        self._afk_stop = threading.Event()
        self._afk_thread: threading.Thread | None = None
        self._afk_running = False
        self._gaming_lock = threading.Lock()

    @property
    def is_running(self) -> bool:
        return self._running

    @property
    def is_paused(self) -> bool:
        return self._pause_event.is_set()

    @property
    def is_afk_running(self) -> bool:
        return self._afk_running

    @property
    def backend_name(self) -> str:
        return self._backend.name

    @property
    def warning(self) -> str:
        return self._warning

    def update_config(self, config: ClickerConfig) -> None:
        reinit_backend = False
        with self._lock:
            if config.backend != self._config.backend:
                reinit_backend = True
            self._config = config
        if reinit_backend and not self._running:
            self._backend.close()
            self._backend, self._warning = create_backend(config.backend)
        self.set_anti_afk(config.afk_enabled)

    def reset_counters(self) -> None:
        with self._lock:
            self._total_clicks = 0
            self._session_clicks = 0
            self._click_timestamps.clear()

    def get_stats(self) -> EngineStats:
        now = time.monotonic()
        with self._lock:
            while self._click_timestamps and (now - self._click_timestamps[0]) > 1.0:
                self._click_timestamps.popleft()
            live_cps = float(len(self._click_timestamps))
            self._cps_history.append(live_cps)
            elapsed = (now - self._start_time) if self._running and self._start_time > 0 else 0.0
            return EngineStats(
                running=self._running,
                paused=self._pause_event.is_set(),
                macro_running=self._macro_running,
                afk_active=self._afk_running,
                total_clicks=self._total_clicks,
                session_clicks=self._session_clicks,
                live_cps=live_cps,
                elapsed_sec=elapsed,
                backend_name=self._backend.name,
                warning=self._warning,
            )

    def get_cps_history(self) -> list[float]:
        with self._lock:
            return list(self._cps_history)

    def toggle_pause(self) -> bool:
        if not self._running:
            return False
        if self._pause_event.is_set():
            self._pause_event.clear()
        else:
            self._pause_event.set()
            if self._held_button is not None:
                try:
                    self._backend.release(self._held_button)
                except Exception:
                    pass
                self._held_button = None
        return self._pause_event.is_set()

    def start(self, config: ClickerConfig | None = None) -> None:
        if config is not None:
            self.update_config(config)
        with self._state_lock:
            if self._running:
                self._pause_event.clear()
                return
            self._run_token += 1
            token = self._run_token
            self._stop_event.clear()
            self._pause_event.clear()
            self._running = True
            self._macro_running = False
            self._session_clicks = 0
            self._start_time = time.monotonic()
            self._thread = threading.Thread(
                target=self._run_loop,
                args=(token,),
                name="CobaltEngine",
                daemon=True,
            )
            self._thread.start()
        if self._on_state_change:
            self._on_state_change(True)

    def play_macro(self, macro: MacroScript) -> None:
        if not macro.steps:
            return
        if self._running:
            self.stop()
            if self._thread and self._thread.is_alive():
                self._thread.join(timeout=0.3)
        with self._state_lock:
            self._run_token += 1
            token = self._run_token
            self._stop_event.clear()
            self._pause_event.clear()
            self._running = True
            self._macro_running = True
            self._session_clicks = 0
            self._start_time = time.monotonic()
            self._thread = threading.Thread(
                target=self._run_macro_loop,
                args=(macro, token),
                name="CobaltMacroPlayer",
                daemon=True,
            )
            self._thread.start()
        if self._on_state_change:
            self._on_state_change(True)

    def stop(self) -> None:
        self._burst_stop.set()
        with self._state_lock:
            if not self._running:
                return
            self._run_token += 1
            self._stop_event.set()
            self._pause_event.clear()
            self._running = False
            self._macro_running = False
            if self._held_button is not None:
                try:
                    self._backend.release(self._held_button)
                except Exception:
                    pass
                self._held_button = None
        if self._on_state_change:
            self._on_state_change(False)

    def toggle(self, config: ClickerConfig | None = None) -> None:
        if self._running:
            self.stop()
        else:
            self.start(config)

    # ------------------------------------------------------------ Gaming Mode
    def fire_gaming_burst(self, config: ClickerConfig | None = None) -> None:
        """Fires N rapid clicks on a single button/key press (Gaming Mode)."""
        with self._lock:
            cfg = config or self._config
        if not cfg.gaming_mode_enabled:
            return
        if not self._gaming_lock.acquire(blocking=False):
            return  # Already firing a burst

        # Use a dedicated burst stop event so stopping the main clicker NEVER blocks Gaming Burst!
        self._burst_stop.clear()

        def _burst() -> None:
            try:
                count = max(1, min(50, int(cfg.gaming_clicks_per_press)))
                btn = cfg.gaming_output_button or "left"
                base_delay_s = max(0.005, float(cfg.gaming_delay_ms) / 1000.0)
                hold_s = min(base_delay_s * 0.45, max(0.004, cfg.hold_duration_ms / 1000.0))

                for i in range(count):
                    if self._burst_stop.is_set():
                        break
                    self._backend.press(btn)
                    time.sleep(hold_s)
                    self._backend.release(btn)
                    self._record_action_tick()
                    if i < count - 1:
                        wait_s = max(0.002, base_delay_s - hold_s)
                        if cfg.randomize_enabled and cfg.jitter_percent > 0:
                            wait_s = self._apply_jitter(wait_s, cfg)
                        if self._burst_stop.wait(wait_s):
                            break
            finally:
                self._gaming_lock.release()

        threading.Thread(target=_burst, name="CobaltGamingBurst", daemon=True).start()

    # --------------------------------------------------------------- Anti-AFK
    def set_anti_afk(self, enabled: bool) -> None:
        if enabled and not self._afk_running:
            self._afk_stop.clear()
            self._afk_running = True
            self._afk_thread = threading.Thread(target=self._afk_loop, name="CobaltAntiAFK", daemon=True)
            self._afk_thread.start()
        elif not enabled and self._afk_running:
            self._afk_stop.set()
            self._afk_running = False

    def _afk_loop(self) -> None:
        while not self._afk_stop.is_set():
            with self._lock:
                cfg = self._config
            interval = max(5.0, float(cfg.afk_interval_sec))
            # Add +/- 15% natural jitter so idle timing isn't robotic
            wait_s = max(3.0, interval * random.uniform(0.85, 1.15))
            if self._afk_stop.wait(wait_s):
                break
            if self._running:
                continue  # Already actively clicking
            if cfg.afk_wiggle:
                self._backend.move_rel(2, 0)
                time.sleep(0.05)
                self._backend.move_rel(-2, 0)
            if cfg.afk_key_enabled and cfg.afk_key:
                self._backend.key_combo(parse_key_combo(cfg.afk_key), hold_sec=0.02)
        self._afk_running = False

    def shutdown(self) -> None:
        self.set_anti_afk(False)
        self.stop()
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=0.5)
        self._backend.close()

    # -------------------------------------------------------------- Internals
    def _base_interval_sec(self, cfg: ClickerConfig) -> float:
        if cfg.rate_mode == "cps":
            cps = max(0.1, min(1000.0, cfg.cps))
            return 1.0 / cps
        total_sec = (
            cfg.interval_hours * 3600.0
            + cfg.interval_minutes * 60.0
            + cfg.interval_seconds
            + cfg.interval_ms / 1000.0
        )
        return max(0.001, total_sec)

    def _apply_jitter(self, base_sec: float, cfg: ClickerConfig) -> float:
        if not cfg.randomize_enabled or cfg.jitter_percent <= 0:
            return base_sec
        spread = base_sec * (cfg.jitter_percent / 100.0)
        if cfg.jitter_distribution == "gaussian":
            delta = random.gauss(0.0, spread / 2.0)
            delta = max(-spread, min(spread, delta))
        else:
            delta = random.uniform(-spread, spread)
        return max(0.001, base_sec + delta)

    def _check_failsafe(self, cfg: ClickerConfig) -> bool:
        if not cfg.corner_failsafe:
            return False
        pos = get_cursor_position()
        if pos is not None and pos[0] <= 3 and pos[1] <= 3:
            self._stop_event.set()
            return True
        return False

    def _wait_if_paused(self) -> bool:
        while self._pause_event.is_set():
            if self._stop_event.wait(0.05):
                return True
        return self._stop_event.is_set()

    def _sleep_interruptible(self, seconds: float) -> bool:
        if seconds <= 0:
            return self._stop_event.is_set()
        if seconds < 0.015:
            target = time.perf_counter() + seconds
            while time.perf_counter() < target:
                if self._stop_event.is_set():
                    return True
                rem = target - time.perf_counter()
                if rem > 0.002:
                    time.sleep(0.001)
            return self._stop_event.is_set()
        return self._stop_event.wait(seconds)

    def _record_action_tick(self) -> None:
        now = time.monotonic()
        with self._lock:
            self._total_clicks += 1
            self._session_clicks += 1
            self._click_timestamps.append(now)
        if self._on_click:
            self._on_click()

    def _move_with_jitter(self, x: int, y: int, cfg: ClickerConfig) -> None:
        jx = random.randint(-cfg.coord_jitter_px, cfg.coord_jitter_px) if cfg.coord_jitter_px > 0 else 0
        jy = random.randint(-cfg.coord_jitter_px, cfg.coord_jitter_px) if cfg.coord_jitter_px > 0 else 0
        self._backend.move_abs(max(0, x + jx), max(0, y + jy))

    def _do_single_click(self, button: str, cfg: ClickerConfig) -> None:
        if cfg.micro_drift_enabled and cfg.micro_drift_px > 0:
            dx = random.randint(-cfg.micro_drift_px, cfg.micro_drift_px)
            dy = random.randint(-cfg.micro_drift_px, cfg.micro_drift_px)
            self._backend.move_rel(dx, dy)

        hold_ms = max(1.0, cfg.hold_duration_ms)
        if cfg.randomize_enabled and cfg.hold_variance_ms > 0:
            hold_ms = max(1.0, hold_ms + random.uniform(-cfg.hold_variance_ms, cfg.hold_variance_ms))

        self._backend.press(button)
        self._held_button = button
        self._sleep_interruptible(hold_ms / 1000.0)
        self._backend.release(button)
        self._held_button = None
        self._record_action_tick()

    def _run_macro_loop(self, macro: MacroScript, token: int) -> None:
        speed = max(0.1, min(10.0, macro.speed))
        loop_idx = 0
        while not self._stop_event.is_set():
            if macro.loops > 0 and loop_idx >= macro.loops:
                break
            loop_idx += 1
            for step in macro.steps:
                if self._wait_if_paused():
                    break
                with self._lock:
                    cfg = self._config
                if self._check_failsafe(cfg):
                    break

                if step.action == "click":
                    if step.x or step.y:
                        self._move_with_jitter(step.x, step.y, cfg)
                    for i in range(max(1, step.clicks)):
                        if self._stop_event.is_set():
                            break
                        self._do_single_click(step.button, cfg)
                        if i < step.clicks - 1:
                            self._sleep_interruptible(0.03)
                elif step.action == "move_abs":
                    self._move_with_jitter(step.x, step.y, cfg)
                elif step.action == "move_rel":
                    self._backend.move_rel(step.x, step.y)
                elif step.action == "scroll":
                    self._backend.scroll(step.scroll)
                    self._record_action_tick()
                elif step.action in ("key", "combo"):
                    self._backend.key_combo(parse_key_combo(step.key))
                    self._record_action_tick()
                elif step.action == "delay":
                    pass

                delay_s = max(0.002, (step.delay_ms / 1000.0) / speed)
                delay_s = self._apply_jitter(delay_s, cfg)
                if self._sleep_interruptible(delay_s):
                    break
        self._finish(token)

    def _run_loop(self, token: int) -> None:
        with self._lock:
            cfg = self._config

        if cfg.start_delay_sec > 0:
            if self._sleep_interruptible(cfg.start_delay_sec):
                self._finish(token)
                return
            self._start_time = time.monotonic()

        # Continuous Hold button mode
        if cfg.click_type == "hold" and cfg.keyboard_mode != "key_only":
            if cfg.position_mode == "fixed":
                self._move_with_jitter(cfg.fixed_x, cfg.fixed_y, cfg)
            self._backend.press(cfg.button)
            self._held_button = cfg.button
            while not self._stop_event.is_set():
                if self._wait_if_paused():
                    break
                if self._check_failsafe(cfg):
                    break
                if cfg.repeat_mode == "duration":
                    if (time.monotonic() - self._start_time) >= cfg.repeat_duration_sec:
                        break
                self._sleep_interruptible(0.05)
            self._backend.release(cfg.button)
            self._held_button = None
            self._finish(token)
            return

        burst_counter = 0
        seq_index = 0
        butterfly_phase = 0
        cycle_count = 0

        while not self._stop_event.is_set():
            if self._wait_if_paused():
                break
            with self._lock:
                cfg = self._config

            if self._check_failsafe(cfg):
                break
            if cfg.repeat_mode == "count" and self._session_clicks >= cfg.repeat_count:
                break
            if cfg.repeat_mode == "duration" and (time.monotonic() - self._start_time) >= cfg.repeat_duration_sec:
                break

            # Multi-point sequence mode
            if cfg.pattern_mode == "sequence" and cfg.sequence_points:
                pt = cfg.sequence_points[seq_index % len(cfg.sequence_points)]
                seq_index += 1
                self._move_with_jitter(int(pt.get("x", 0)), int(pt.get("y", 0)), cfg)
                pt_btn = str(pt.get("button", cfg.button))
                pt_clicks = max(1, int(pt.get("clicks", 1)))
                for i in range(pt_clicks):
                    if self._stop_event.is_set():
                        break
                    self._do_single_click(pt_btn, cfg)
                    if i < pt_clicks - 1:
                        self._sleep_interruptible(0.03)
                delay_s = max(0.005, float(pt.get("delay_ms", 100.0)) / 1000.0)
                if self._sleep_interruptible(self._apply_jitter(delay_s, cfg)):
                    break
                continue

            cycle_count += 1
            if cfg.keyboard_mode == "key_only":
                self._backend.key_combo(parse_key_combo(cfg.keyboard_combo), hold_sec=max(0.01, cfg.hold_duration_ms / 1000.0))
                self._record_action_tick()
            else:
                if cfg.position_mode == "fixed":
                    self._move_with_jitter(cfg.fixed_x, cfg.fixed_y, cfg)

                multi = {"single": 1, "double": 2, "triple": 3}.get(cfg.click_type, 1)
                for i in range(multi):
                    if self._stop_event.is_set():
                        break
                    self._do_single_click(cfg.button, cfg)
                    if i < multi - 1:
                        self._sleep_interruptible(0.035)

                if cfg.keyboard_mode == "with_click" and cfg.keyboard_combo:
                    every_n = max(1, int(cfg.keyboard_every_n))
                    if cycle_count % every_n == 0:
                        self._backend.key_combo(parse_key_combo(cfg.keyboard_combo))

            base_sec = self._base_interval_sec(cfg)
            hold_sec = min(base_sec * 0.6, cfg.hold_duration_ms / 1000.0)
            wait_sec = max(0.001, base_sec - hold_sec)

            if cfg.pattern_mode == "butterfly":
                butterfly_phase = 1 - butterfly_phase
                wait_sec = wait_sec * (0.55 if butterfly_phase == 1 else 1.45)
            elif cfg.pattern_mode == "burst":
                burst_counter += 1
                if burst_counter >= max(1, cfg.burst_clicks):
                    burst_counter = 0
                    wait_sec = max(0.01, cfg.burst_pause_ms / 1000.0)

            wait_sec = self._apply_jitter(wait_sec, cfg)
            if self._sleep_interruptible(wait_sec):
                break

        self._finish(token)

    def _finish(self, token: int) -> None:
        notify = False
        with self._state_lock:
            # Ignore stale thread exit if a newer run already started or stop() already ran
            if token != self._run_token:
                return
            if self._running:
                self._running = False
                notify = True
            self._macro_running = False
            self._pause_event.clear()
            if self._held_button is not None:
                try:
                    self._backend.release(self._held_button)
                except Exception:
                    pass
                self._held_button = None
        if notify and self._on_state_change:
            self._on_state_change(False)
