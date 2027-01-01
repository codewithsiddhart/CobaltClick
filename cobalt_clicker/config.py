"""Configuration models, defaults, and JSON profile persistence for CobaltClick."""

from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any


CONFIG_DIR = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / "cobalt-clicker"
PROFILES_DIR = CONFIG_DIR / "profiles"
SETTINGS_FILE = CONFIG_DIR / "settings.json"


@dataclass
class ClickPoint:
    x: int = 0
    y: int = 0
    button: str = "left"
    delay_ms: float = 100.0
    clicks: int = 1


@dataclass
class ClickerConfig:
    # Timing
    rate_mode: str = "cps"  # "cps" or "interval"
    cps: float = 12.0
    interval_hours: int = 0
    interval_minutes: int = 0
    interval_seconds: int = 0
    interval_ms: float = 80.0

    # Click type & button
    button: str = "left"  # "left", "right", "middle", "side", "extra", "scroll_up", "scroll_down"
    click_type: str = "single"  # "single", "double", "triple", "hold"
    hold_duration_ms: float = 25.0  # press-to-release duration

    # Keyboard Integration
    keyboard_mode: str = "none"  # "none", "with_click", "key_only"
    keyboard_combo: str = "KEY_SPACE"  # single key or '+' combo e.g. KEY_LEFTCTRL+KEY_R
    keyboard_every_n: int = 1  # fire keystroke every N clicks

    # Trigger & Activation
    activation_mode: str = "toggle"  # "toggle" or "hold"
    trigger_key: str = "KEY_F6"
    pause_key: str = "KEY_F7"
    emergency_stop_key: str = "KEY_F8"
    start_delay_sec: float = 0.0
    corner_failsafe: bool = False

    # Limits / Stop Conditions
    repeat_mode: str = "infinite"  # "infinite", "count", "duration"
    repeat_count: int = 100
    repeat_duration_sec: float = 60.0

    # Humanization & Anti-Detection
    randomize_enabled: bool = True
    jitter_percent: float = 12.0  # +/- % timing variance
    jitter_distribution: str = "gaussian"  # "gaussian" or "uniform"
    hold_variance_ms: float = 8.0
    micro_drift_enabled: bool = False
    micro_drift_px: int = 2
    coord_jitter_px: int = 0  # pixel variance around fixed/sequence coordinates

    # Scheduled Execution
    schedule_enabled: bool = False
    schedule_start: str = "09:00"  # HH:MM 24h
    schedule_stop: str = "10:00"   # HH:MM 24h
    schedule_daily: bool = False

    # Anti-AFK Mode
    afk_enabled: bool = False
    afk_interval_sec: int = 45
    afk_wiggle: bool = True
    afk_key_enabled: bool = True
    afk_key: str = "KEY_LEFTSHIFT"

    # Gaming Mode (1 press = N rapid clicks)
    gaming_mode_enabled: bool = False
    gaming_trigger_key: str = "BTN_EXTRA"  # Side 1 (Front)
    gaming_output_button: str = "left"
    gaming_clicks_per_press: int = 3
    gaming_delay_ms: float = 22.0

    # Pattern / Burst / Sequence
    pattern_mode: str = "steady"  # "steady", "burst", "butterfly", "sequence"
    burst_clicks: int = 5
    burst_pause_ms: float = 350.0
    position_mode: str = "cursor"  # "cursor" or "fixed"
    fixed_x: int = 960
    fixed_y: int = 540
    sequence_points: list[dict[str, Any]] = field(default_factory=list)

    # Backend
    backend: str = "auto"  # "auto", "uinput", "ydotool", "xdotool", "dryrun"


@dataclass
class RGBConfig:
    enabled: bool = True
    backend: str = "auto"  # "auto", "openrgb", "ratbag", "sysfs", "preview"
    openrgb_host: str = "127.0.0.1"
    openrgb_port: int = 6742
    device_id: str = ""
    mode: str = "static"  # "static", "breathing", "cycle", "reactive_state", "click_pulse", "off"
    primary_color: str = "#2563EB"
    secondary_color: str = "#0F172A"
    active_color: str = "#60A5FA"
    brightness: int = 85  # 0-100
    speed: int = 50  # 1-100
    sync_with_clicker: bool = True


@dataclass
class ThemeConfig:
    accent_preset: str = "cobalt"  # "cobalt", "midnight_steel", "deep_indigo", "arctic_slate", "abyssal_teal"
    custom_accent: str = "#3B82F6"
    use_custom_accent: bool = False
    density: str = "comfortable"  # "compact", "comfortable"
    nav_layout: str = "sidebar"  # "sidebar" or "topbar"
    show_advanced_tab: bool = False
    show_macros_tab: bool = False
    corner_radius: int = 10  # 4-18
    window_opacity: float = 1.0  # 0.75-1.0
    show_cps_graph: bool = True
    mini_hud_enabled: bool = False
    minimize_to_hud: bool = False
    sound_feedback: bool = False


@dataclass
class Profile:
    name: str = "Default"
    description: str = "Balanced stealth blue-black profile"
    clicker: ClickerConfig = field(default_factory=ClickerConfig)
    rgb: RGBConfig = field(default_factory=RGBConfig)

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "description": self.description,
            "clicker": asdict(self.clicker),
            "rgb": asdict(self.rgb),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Profile":
        clicker_data = data.get("clicker", {})
        rgb_data = data.get("rgb", {})
        # Filter unknown keys gracefully for forward/backward compatibility
        valid_c = {k: v for k, v in clicker_data.items() if k in ClickerConfig.__dataclass_fields__}
        valid_r = {k: v for k, v in rgb_data.items() if k in RGBConfig.__dataclass_fields__}
        return cls(
            name=str(data.get("name", "Default")),
            description=str(data.get("description", "")),
            clicker=ClickerConfig(**valid_c),
            rgb=RGBConfig(**valid_r),
        )


class ConfigStore:
    """Manages loading and saving app settings and named profiles."""

    def __init__(self) -> None:
        CONFIG_DIR.mkdir(parents=True, exist_ok=True)
        PROFILES_DIR.mkdir(parents=True, exist_ok=True)
        self.theme = ThemeConfig()
        self.active_profile_name = "Default"
        self.load_settings()
        self._ensure_default_profiles()

    def load_settings(self) -> None:
        if not SETTINGS_FILE.exists():
            return
        try:
            data = json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))
            self.active_profile_name = data.get("active_profile", "Default")
            theme_data = data.get("theme", {})
            valid_t = {k: v for k, v in theme_data.items() if k in ThemeConfig.__dataclass_fields__}
            self.theme = ThemeConfig(**valid_t)
        except Exception:
            pass

    def save_settings(self) -> None:
        payload = {
            "active_profile": self.active_profile_name,
            "theme": asdict(self.theme),
        }
        SETTINGS_FILE.write_text(json.dumps(payload, indent=2), encoding="utf-8")

    def _profile_path(self, name: str) -> Path:
        safe = "".join(c if c.isalnum() or c in "-_ " else "_" for c in name).strip()
        if not safe:
            safe = "Default"
        return PROFILES_DIR / f"{safe}.json"

    def _ensure_default_profiles(self) -> None:
        if list(PROFILES_DIR.glob("*.json")):
            return
        presets = [
            Profile(
                name="Default",
                description="Balanced 12 CPS with gentle Gaussian humanization",
                clicker=ClickerConfig(cps=12.0, randomize_enabled=True, jitter_percent=12.0),
                rgb=RGBConfig(mode="static", primary_color="#2563EB", active_color="#60A5FA"),
            ),
            Profile(
                name="PvP Butterfly",
                description="High-speed 18 CPS butterfly rhythm with micro-jitter",
                clicker=ClickerConfig(
                    cps=18.0,
                    pattern_mode="butterfly",
                    randomize_enabled=True,
                    jitter_percent=16.0,
                    hold_duration_ms=18.0,
                    activation_mode="hold",
                ),
                rgb=RGBConfig(mode="click_pulse", primary_color="#1D4ED8", active_color="#93C5FD"),
            ),
            Profile(
                name="AFK Farm",
                description="Slow steady interval (1 click every 2s) for idle farming",
                clicker=ClickerConfig(
                    rate_mode="interval",
                    interval_seconds=2,
                    interval_ms=0.0,
                    randomize_enabled=True,
                    jitter_percent=8.0,
                    button="right",
                ),
                rgb=RGBConfig(mode="breathing", primary_color="#0F294A", active_color="#3B82F6", brightness=50),
            ),
        ]
        for p in presets:
            self.save_profile(p)

    def list_profiles(self) -> list[str]:
        names = []
        for path in sorted(PROFILES_DIR.glob("*.json")):
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
                names.append(data.get("name", path.stem))
            except Exception:
                names.append(path.stem)
        return names or ["Default"]

    def load_profile(self, name: str) -> Profile:
        path = self._profile_path(name)
        if not path.exists():
            # Fallback search by embedded name
            for candidate in PROFILES_DIR.glob("*.json"):
                try:
                    data = json.loads(candidate.read_text(encoding="utf-8"))
                    if data.get("name") == name:
                        return Profile.from_dict(data)
                except Exception:
                    continue
            return Profile(name=name)
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            return Profile.from_dict(data)
        except Exception:
            return Profile(name=name)

    def save_profile(self, profile: Profile) -> Path:
        path = self._profile_path(profile.name)
        path.write_text(json.dumps(profile.to_dict(), indent=2), encoding="utf-8")
        return path

    def delete_profile(self, name: str) -> bool:
        path = self._profile_path(name)
        if path.exists():
            path.unlink()
            return True
        return False

    def export_profile(self, profile: Profile, dest: Path) -> None:
        dest.write_text(json.dumps(profile.to_dict(), indent=2), encoding="utf-8")

    def import_profile(self, src: Path) -> Profile:
        data = json.loads(src.read_text(encoding="utf-8"))
        profile = Profile.from_dict(data)
        self.save_profile(profile)
        return profile
