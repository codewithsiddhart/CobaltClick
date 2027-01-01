"""Multi-backend Mouse RGB controller for Arch Linux.

Supports:
  1. OpenRGB SDK (native pure-Python TCP protocol v0: parses exact modes & LED counts,
     supports both Direct/Per-LED UpdateLEDs AND Mode-Specific UpdateMode!)
  2. OpenRGB CLI fallback (`openrgb --noautoconnect -d <idx> ...`) when SDK server is not running
  3. libratbag via `ratbagctl` (Logitech, SteelSeries, Glorious, Roccat, etc.)
  4. Linux sysfs LEDs (`/sys/class/leds`)
  5. USB mouse hardware discovery + live software animation engine for preview & reactive click sync
"""

from __future__ import annotations

import colorsys
import math
import re
import shutil
import socket
import struct
import subprocess
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from .config import RGBConfig


# OpenRGB mode flags
MODE_FLAG_HAS_SPEED = 1 << 0
MODE_FLAG_HAS_BRIGHTNESS = 1 << 4
MODE_FLAG_HAS_PER_LED_COLOR = 1 << 5
MODE_FLAG_HAS_MODE_SPECIFIC_COLOR = 1 << 6
MODE_FLAG_HAS_RANDOM_COLOR = 1 << 7

MODE_COLORS_NONE = 0
MODE_COLORS_PER_LED = 1
MODE_COLORS_MODE_SPECIFIC = 2
MODE_COLORS_RANDOM = 3


def hex_to_rgb(hex_str: str) -> tuple[int, int, int]:
    h = hex_str.strip().lstrip("#")
    if len(h) == 3:
        h = "".join(c * 2 for c in h)
    if len(h) != 6:
        return (37, 99, 235)
    try:
        return (int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16))
    except ValueError:
        return (37, 99, 235)


def rgb_to_hex(r: int, g: int, b: int) -> str:
    return f"#{max(0, min(255, int(r))):02X}{max(0, min(255, int(g))):02X}{max(0, min(255, int(b))):02X}"


def scale_rgb(rgb: tuple[int, int, int], factor: float) -> tuple[int, int, int]:
    f = max(0.0, min(1.0, factor))
    return (int(rgb[0] * f), int(rgb[1] * f), int(rgb[2] * f))


def lerp_rgb(a: tuple[int, int, int], b: tuple[int, int, int], t: float) -> tuple[int, int, int]:
    t = max(0.0, min(1.0, t))
    return (
        int(a[0] + (b[0] - a[0]) * t),
        int(a[1] + (b[1] - a[1]) * t),
        int(a[2] + (b[2] - a[2]) * t),
    )


@dataclass
class OpenRGBMode:
    index: int
    name: str
    value: int
    flags: int
    speed_min: int
    speed_max: int
    colors_min: int
    colors_max: int
    speed: int
    direction: int
    color_mode: int
    colors: list[tuple[int, int, int]] = field(default_factory=list)


@dataclass
class RGBDevice:
    id: str
    name: str
    backend: str  # "openrgb", "openrgb_cli", "ratbag", "sysfs", "usb_detected"
    device_type: str = "mouse"
    led_count: int = 1
    controllable: bool = True
    index: int = 0
    extra: str = ""
    modes: list[OpenRGBMode] = field(default_factory=list)
    cli_modes: list[str] = field(default_factory=list)
    supports_direct: bool = False
    direct_mode_idx: int | None = None
    active_mode: int = 0


class OpenRGBClient:
    """Pure-Python OpenRGB SDK TCP client (Protocol v0 — compatible with OpenRGB 0.5 through 1.1+)."""

    HEADER_FMT = "<4sIII"
    HEADER_SIZE = 16
    MAGIC = b"ORGB"

    PKT_REQUEST_CONTROLLER_COUNT = 0
    PKT_REQUEST_CONTROLLER_DATA = 1
    PKT_SET_CLIENT_NAME = 50
    PKT_UPDATE_LEDS = 1050
    PKT_SET_CUSTOM_MODE = 1100
    PKT_UPDATE_MODE = 1101

    def __init__(self, host: str = "127.0.0.1", port: int = 6742) -> None:
        self.host = host
        self.port = port
        self._sock: socket.socket | None = None
        self._lock = threading.Lock()
        self._direct_initialized: set[int] = set()

    @property
    def connected(self) -> bool:
        return self._sock is not None

    def connect(self, timeout: float = 0.6) -> bool:
        self.disconnect()
        try:
            sock = socket.create_connection((self.host, self.port), timeout=timeout)
            sock.settimeout(1.5)
            self._sock = sock
            self._send_packet(0, self.PKT_SET_CLIENT_NAME, b"CobaltClick\x00")
            return True
        except OSError:
            self._sock = None
            return False

    def disconnect(self) -> None:
        self._direct_initialized.clear()
        if self._sock is not None:
            try:
                self._sock.close()
            except OSError:
                pass
            self._sock = None

    def _send_packet(self, dev_idx: int, pkt_id: int, payload: bytes = b"") -> None:
        if self._sock is None:
            raise OSError("Not connected")
        header = struct.pack(self.HEADER_FMT, self.MAGIC, dev_idx, pkt_id, len(payload))
        self._sock.sendall(header + payload)

    def _recv_exact(self, n: int) -> bytes:
        if self._sock is None:
            raise OSError("Not connected")
        buf = bytearray()
        while len(buf) < n:
            chunk = self._sock.recv(n - len(buf))
            if not chunk:
                raise OSError("Connection closed")
            buf.extend(chunk)
        return bytes(buf)

    def _recv_packet(self) -> tuple[int, int, bytes]:
        raw = self._recv_exact(self.HEADER_SIZE)
        magic, dev_idx, pkt_id, length = struct.unpack(self.HEADER_FMT, raw)
        if magic != self.MAGIC:
            raise OSError("Invalid OpenRGB packet header")
        payload = self._recv_exact(length) if length > 0 else b""
        return dev_idx, pkt_id, payload

    @staticmethod
    def _read_string(data: bytes, offset: int) -> tuple[str, int]:
        if offset + 2 > len(data):
            return "", offset
        (slen,) = struct.unpack_from("<H", data, offset)
        offset += 2
        raw = data[offset : offset + slen]
        return raw.rstrip(b"\x00").decode("utf-8", errors="replace"), offset + slen

    @staticmethod
    def _pack_string(s: str) -> bytes:
        raw = s.encode("utf-8") + b"\x00"
        return struct.pack("<H", len(raw)) + raw

    def _parse_controller_data(self, idx: int, data: bytes) -> RGBDevice:
        # Protocol v0 layout:
        # data_size(I), type(i), name(str), desc(str), version(str), serial(str), location(str)
        _, dev_type = struct.unpack_from("<Ii", data, 0)
        off = 8
        name, off = self._read_string(data, off)
        _desc, off = self._read_string(data, off)
        _ver, off = self._read_string(data, off)
        _serial, off = self._read_string(data, off)
        _loc, off = self._read_string(data, off)

        modes: list[OpenRGBMode] = []
        active_mode = 0
        led_count = 1
        direct_idx: int | None = None
        supports_direct = False

        try:
            (num_modes,) = struct.unpack_from("<H", data, off)
            off += 2
            (active_mode,) = struct.unpack_from("<i", data, off)
            off += 4

            for m_i in range(num_modes):
                m_name, off = self._read_string(data, off)
                (
                    m_val,
                    m_flags,
                    s_min,
                    s_max,
                    c_min,
                    c_max,
                    speed,
                    direction,
                    color_mode,
                    num_m_colors,
                ) = struct.unpack_from("<iIIIIIIIIH", data, off)
                off += 38
                m_colors: list[tuple[int, int, int]] = []
                for _ in range(num_m_colors):
                    cr, cg, cb, _ = struct.unpack_from("<BBBB", data, off)
                    off += 4
                    m_colors.append((cr, cg, cb))
                modes.append(
                    OpenRGBMode(
                        index=m_i,
                        name=m_name,
                        value=m_val,
                        flags=m_flags,
                        speed_min=s_min,
                        speed_max=s_max,
                        colors_min=c_min,
                        colors_max=c_max,
                        speed=speed,
                        direction=direction,
                        color_mode=color_mode,
                        colors=m_colors,
                    )
                )
                lname = m_name.lower()
                if lname in ("direct", "custom") or (
                    (m_flags & MODE_FLAG_HAS_PER_LED_COLOR) and direct_idx is None
                ):
                    if lname == "direct":
                        direct_idx = m_i
                        supports_direct = True
                    elif direct_idx is None:
                        direct_idx = m_i
                        supports_direct = True

            # Skip zones
            (num_zones,) = struct.unpack_from("<H", data, off)
            off += 2
            for _ in range(num_zones):
                _, off = self._read_string(data, off)
                off += 16  # type(i), leds_min(I), leds_max(I), leds_count(I)
                (matrix_len,) = struct.unpack_from("<H", data, off)
                off += 2 + matrix_len

            # Read LEDs count
            (num_leds,) = struct.unpack_from("<H", data, off)
            off += 2
            if num_leds > 0:
                led_count = num_leds
        except struct.error:
            pass

        type_label = {
            0: "motherboard",
            1: "dram",
            2: "gpu",
            3: "cooler",
            4: "ledstrip",
            5: "keyboard",
            6: "mouse",
            7: "mousemat",
            8: "headset",
        }.get(dev_type, "device")

        return RGBDevice(
            id=f"openrgb:{idx}",
            name=name or f"OpenRGB Device #{idx}",
            backend="openrgb",
            device_type=type_label,
            led_count=led_count,
            controllable=True,
            index=idx,
            modes=modes,
            supports_direct=supports_direct,
            direct_mode_idx=direct_idx,
            active_mode=active_mode,
        )

    def list_devices(self) -> list[RGBDevice]:
        devices: list[RGBDevice] = []
        with self._lock:
            if not self.connected and not self.connect():
                return devices
            try:
                self._send_packet(0, self.PKT_REQUEST_CONTROLLER_COUNT)
                _, _, payload = self._recv_packet()
                if len(payload) < 4:
                    return devices
                (count,) = struct.unpack_from("<I", payload, 0)
                for idx in range(count):
                    # Protocol v0 RequestControllerData has empty payload
                    self._send_packet(idx, self.PKT_REQUEST_CONTROLLER_DATA)
                    _, _, cdata = self._recv_packet()
                    if len(cdata) < 8:
                        continue
                    devices.append(self._parse_controller_data(idx, cdata))
            except OSError:
                self.disconnect()
        return devices

    def _pack_mode_update(self, mode: OpenRGBMode, r: int, g: int, b: int, speed_pct: int) -> bytes:
        # Compute speed in device's native range (note: some devices have speed_min > speed_max)
        s_min, s_max = mode.speed_min, mode.speed_max
        if mode.flags & MODE_FLAG_HAS_SPEED:
            speed_val = int(s_min + (s_max - s_min) * (max(0, min(100, speed_pct)) / 100.0))
        else:
            speed_val = mode.speed

        color_mode = mode.color_mode
        colors = list(mode.colors)
        if mode.flags & MODE_FLAG_HAS_MODE_SPECIFIC_COLOR:
            color_mode = MODE_COLORS_MODE_SPECIFIC
            count = max(1, mode.colors_min, len(colors))
            if mode.colors_max > 0:
                count = min(count, mode.colors_max)
            colors = [(r, g, b)] * count
        elif mode.flags & MODE_FLAG_HAS_PER_LED_COLOR:
            color_mode = MODE_COLORS_PER_LED

        body = bytearray()
        body.extend(struct.pack("<i", mode.index))
        body.extend(self._pack_string(mode.name))
        body.extend(
            struct.pack(
                "<iIIIIIIIIH",
                mode.value,
                mode.flags,
                mode.speed_min,
                mode.speed_max,
                mode.colors_min,
                mode.colors_max,
                speed_val,
                mode.direction,
                color_mode,
                len(colors),
            )
        )
        for cr, cg, cb in colors:
            body.extend(struct.pack("<BBBB", cr, cg, cb, 0))

        data_size = 4 + len(body)
        return struct.pack("<I", data_size) + bytes(body)

    def _pick_mode(self, dev: RGBDevice, desired: str) -> OpenRGBMode | None:
        if not dev.modes:
            return None
        keywords = {
            "off": ["off"],
            "breathing": ["breath", "pulse", "fade"],
            "cycle": ["spectrum", "rainbow", "cycle", "wave", "color"],
            "static": ["direct", "static", "custom", "steady", "fixed"],
        }.get(desired, ["static", "direct"])

        for kw in keywords:
            for m in dev.modes:
                if kw in m.name.lower():
                    return m
        # Fallback: any mode supporting mode-specific color, or mode 0
        for m in dev.modes:
            if m.flags & (MODE_FLAG_HAS_MODE_SPECIFIC_COLOR | MODE_FLAG_HAS_PER_LED_COLOR):
                return m
        return dev.modes[0]

    def apply_color(
        self,
        dev: RGBDevice,
        r: int,
        g: int,
        b: int,
        mode_hint: str = "static",
        speed_pct: int = 50,
    ) -> bool:
        with self._lock:
            if not self.connected and not self.connect():
                return False
            try:
                # Path A: Device supports Direct / Per-LED mode -> smooth 25 FPS UpdateLEDs
                if dev.supports_direct:
                    if dev.index not in self._direct_initialized:
                        if dev.direct_mode_idx is not None and dev.direct_mode_idx < len(dev.modes):
                            m = dev.modes[dev.direct_mode_idx]
                            self._send_packet(
                                dev.index,
                                self.PKT_UPDATE_MODE,
                                self._pack_mode_update(m, r, g, b, speed_pct),
                            )
                        else:
                            self._send_packet(dev.index, self.PKT_SET_CUSTOM_MODE)
                        self._direct_initialized.add(dev.index)

                    num = max(1, min(512, dev.led_count))
                    color_bytes = struct.pack("<BBBB", r, g, b, 0) * num
                    data_size = 4 + 2 + len(color_bytes)
                    payload = struct.pack("<IH", data_size, num) + color_bytes
                    self._send_packet(dev.index, self.PKT_UPDATE_LEDS, payload)
                    return True

                # Path B: Hardware-mode-only mouse (e.g. Static / Breathing / Off only) -> UpdateMode!
                target_mode = self._pick_mode(dev, mode_hint)
                if target_mode is not None:
                    payload = self._pack_mode_update(target_mode, r, g, b, speed_pct)
                    self._send_packet(dev.index, self.PKT_UPDATE_MODE, payload)
                    return True

                # Path C: Fallback to SetCustomMode + UpdateLEDs
                self._send_packet(dev.index, self.PKT_SET_CUSTOM_MODE)
                num = max(1, min(512, dev.led_count))
                color_bytes = struct.pack("<BBBB", r, g, b, 0) * num
                payload = struct.pack("<IH", 4 + 2 + len(color_bytes), num) + color_bytes
                self._send_packet(dev.index, self.PKT_UPDATE_LEDS, payload)
                return True
            except OSError:
                self.disconnect()
                return False


def discover_openrgb_cli_devices() -> list[RGBDevice]:
    """Discovers devices via `openrgb --list-devices` when the OpenRGB SDK server isn't running."""
    if not shutil.which("openrgb"):
        return []
    devices: list[RGBDevice] = []
    try:
        res = subprocess.run(
            ["openrgb", "--noautoconnect", "--list-devices"],
            capture_output=True,
            text=True,
            timeout=6.0,
        )
        if res.returncode != 0:
            return []
        current: RGBDevice | None = None
        for raw_line in res.stdout.splitlines():
            line = raw_line.strip()
            m = re.match(r"^(\d+):\s+(.+)$", line)
            if m:
                idx = int(m.group(1))
                name = m.group(2).strip()
                if not name:
                    continue
                current = RGBDevice(
                    id=f"openrgb_cli:{idx}",
                    name=name,
                    backend="openrgb_cli",
                    device_type="mouse" if "mouse" in name.lower() else "device",
                    led_count=1,
                    controllable=True,
                    index=idx,
                )
                devices.append(current)
            elif current is not None:
                if line.startswith("Type:"):
                    t = line.split(":", 1)[1].strip().lower()
                    current.device_type = t
                elif line.startswith("Modes:"):
                    raw_modes = line.split(":", 1)[1].strip()
                    # Modes look like: [Direct] 'Static' 'Breathing' 'Off'
                    found_modes = re.findall(r"[\[']([^\]']+)[\]']", raw_modes)
                    current.cli_modes = found_modes
                    current.supports_direct = any(md.lower() == "direct" for md in found_modes)
                elif line.startswith("LEDs:"):
                    raw_leds = line.split(":", 1)[1].strip()
                    leds = re.findall(r"'([^']+)'", raw_leds)
                    if leds:
                        current.led_count = len(leds)
    except Exception:
        pass
    return devices


def start_openrgb_server(host: str = "127.0.0.1", port: int = 6742) -> subprocess.Popen | None:
    """Starts OpenRGB completely headlessly (no GUI window, no tray icon) in SDK server mode."""
    if not shutil.which("openrgb"):
        return None
    try:
        return subprocess.Popen(
            [
                "openrgb",
                "--server",
                "--server-host",
                host,
                "--server-port",
                str(port),
            ],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
    except Exception:
        return None


def discover_ratbag_devices() -> list[RGBDevice]:
    if not shutil.which("ratbagctl"):
        return []
    devices: list[RGBDevice] = []
    try:
        res = subprocess.run(["ratbagctl", "list"], capture_output=True, text=True, timeout=1.5)
        if res.returncode != 0:
            return []
        for line in res.stdout.splitlines():
            line = line.strip()
            lower = line.lower()
            if (
                not line
                or ":" not in line
                or "no devices" in lower
                or "could not" in lower
                or "unable to" in lower
                or "error" in lower
                or "failed" in lower
            ):
                continue
            dev_id, name = line.split(":", 1)
            dev_id = dev_id.strip()
            if " " in dev_id:
                continue
            devices.append(
                RGBDevice(
                    id=f"ratbag:{dev_id}",
                    name=name.strip(),
                    backend="ratbag",
                    device_type="mouse",
                    led_count=1,
                    controllable=True,
                    extra=dev_id,
                )
            )
    except Exception:
        pass
    return devices


def discover_sysfs_leds() -> list[RGBDevice]:
    devices: list[RGBDevice] = []
    leds_root = Path("/sys/class/leds")
    if not leds_root.exists():
        return devices
    for entry in sorted(leds_root.iterdir()):
        lname = entry.name.lower()
        if any(k in lname for k in ("mouse", "rgb", "razer", "logitech", "g502", "steelseries", "multicolor")):
            writable = (entry / "brightness").exists()
            devices.append(
                RGBDevice(
                    id=f"sysfs:{entry.name}",
                    name=f"sysfs LED ({entry.name})",
                    backend="sysfs",
                    device_type="mouse",
                    led_count=1,
                    controllable=writable,
                    extra=str(entry),
                )
            )
    return devices


def discover_usb_mice() -> list[RGBDevice]:
    """Detects connected USB mice via lsusb so the user always sees their physical mouse."""
    if not shutil.which("lsusb"):
        return []
    devices: list[RGBDevice] = []
    try:
        res = subprocess.run(["lsusb"], capture_output=True, text=True, timeout=1.5)
        if res.returncode != 0:
            return []
        for line in res.stdout.splitlines():
            lower = line.lower()
            if "mouse" in lower or ("gaming" in lower and "keyboard" not in lower):
                parts = line.split("ID ", 1)
                if len(parts) == 2:
                    vid_pid_name = parts[1].strip()
                    vid_pid = vid_pid_name.split(" ", 1)[0]
                    name = vid_pid_name[len(vid_pid):].strip() or f"USB Mouse ({vid_pid})"
                    devices.append(
                        RGBDevice(
                            id=f"usb:{vid_pid}",
                            name=f"{name} [{vid_pid}]",
                            backend="usb_detected",
                            device_type="mouse",
                            led_count=3,
                            controllable=False,
                            extra=vid_pid,
                        )
                    )
    except Exception:
        pass
    return devices


class MouseRGBController:
    """Unified RGB controller with live software animation + multi-backend hardware output."""

    def __init__(self, on_preview_frame: Callable[[tuple[int, int, int], float], None] | None = None) -> None:
        self._config = RGBConfig()
        self._on_preview_frame = on_preview_frame
        self._openrgb = OpenRGBClient()
        self._devices: list[RGBDevice] = []
        self._active_device: RGBDevice | None = None

        self._lock = threading.Lock()
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None

        self._clicker_running = False
        self._last_click_time = 0.0
        self._current_rgb: tuple[int, int, int] = (37, 99, 235)
        self._current_glow: float = 0.85
        self._last_hw_push = 0.0
        self._last_hw_sig = ""
        self._cli_proc: subprocess.Popen | None = None
        self._managed_server_proc: subprocess.Popen | None = None
        self.status_text = "Connecting to Mouse RGB..."

    @property
    def devices(self) -> list[RGBDevice]:
        return list(self._devices)

    @property
    def active_device(self) -> RGBDevice | None:
        return self._active_device

    @property
    def current_rgb(self) -> tuple[int, int, int]:
        return self._current_rgb

    @property
    def current_glow(self) -> float:
        return self._current_glow

    def _ensure_openrgb_server(self) -> bool:
        """Silently ensures the headless OpenRGB SDK server is running and reachable."""
        if self._openrgb.connect(timeout=0.35):
            return True
        if not shutil.which("openrgb"):
            return False
        # Spawn a silent headless OpenRGB server if we haven't already (or if it exited)
        if self._managed_server_proc is None or self._managed_server_proc.poll() is not None:
            self._managed_server_proc = start_openrgb_server(self._openrgb.host, self._openrgb.port)
        if self._managed_server_proc is None:
            return False
        # Poll up to 4.5s for the headless SDK server to finish USB HID detection and bind port 6742
        deadline = time.monotonic() + 4.5
        while time.monotonic() < deadline:
            if self._stop_event.is_set():
                return False
            if self._openrgb.connect(timeout=0.3):
                return True
            time.sleep(0.25)
        return False

    def scan_devices(self, config: RGBConfig | None = None) -> list[RGBDevice]:
        if config is not None:
            self._config = config
        self._openrgb.host = self._config.openrgb_host
        self._openrgb.port = self._config.openrgb_port

        found: list[RGBDevice] = []
        # Silently auto-start & connect to headless OpenRGB SDK server
        self._ensure_openrgb_server()
        sdk_devs = self._openrgb.list_devices()
        found.extend(sdk_devs)

        # If OpenRGB SDK server still isn't reachable, fall back to OpenRGB CLI discovery
        if not sdk_devs:
            found.extend(discover_openrgb_cli_devices())

        found.extend(discover_ratbag_devices())
        found.extend(discover_sysfs_leds())
        found.extend(discover_usb_mice())

        self._devices = found
        selected = None
        if self._config.device_id:
            for d in found:
                if d.id == self._config.device_id:
                    selected = d
                    break
        if selected is None:
            for d in found:
                if d.controllable and d.device_type == "mouse":
                    selected = d
                    break
            if selected is None:
                for d in found:
                    if d.controllable:
                        selected = d
                        break
            if selected is None and found:
                selected = found[0]

        self._active_device = selected
        self._last_hw_sig = ""
        if selected is None:
            self.status_text = "Preview Mode (No RGB mouse backend active)"
        elif selected.backend == "openrgb":
            mode_kind = "Direct Per-LED" if selected.supports_direct else "Hardware Modes"
            self.status_text = f"OpenRGB SDK ({mode_kind}, {selected.led_count} LEDs): {selected.name}"
        elif selected.backend == "openrgb_cli":
            self.status_text = f"OpenRGB CLI: {selected.name} (Click 'Start Server' for real-time animations)"
        elif selected.controllable:
            self.status_text = f"Connected via {selected.backend.upper()}: {selected.name}"
        else:
            self.status_text = f"Detected {selected.name} — Live Preview (Click 'Start Server' in OpenRGB section)"

        self.apply_now()
        return self._devices

    def select_device(self, device_id: str) -> None:
        self._config.device_id = device_id
        for d in self._devices:
            if d.id == device_id:
                self._active_device = d
                if d.backend == "openrgb":
                    mode_kind = "Direct Per-LED" if d.supports_direct else "Hardware Modes"
                    self.status_text = f"OpenRGB SDK ({mode_kind}, {d.led_count} LEDs): {d.name}"
                elif d.backend == "openrgb_cli":
                    self.status_text = f"OpenRGB CLI: {d.name} (Start OpenRGB Server for smooth live animations)"
                elif d.controllable:
                    self.status_text = f"Connected via {d.backend.upper()}: {d.name}"
                else:
                    self.status_text = f"Detected {d.name} — Live Preview"
                break
        self._last_hw_sig = ""
        self.apply_now()

    def update_config(self, config: RGBConfig) -> None:
        with self._lock:
            self._config = config
        self._last_hw_sig = ""
        self.apply_now()

    def notify_clicker_state(self, running: bool) -> None:
        self._clicker_running = running

    def notify_click(self) -> None:
        self._last_click_time = time.monotonic()

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop_event.clear()
        self._thread = threading.Thread(target=self._anim_loop, name="CobaltRGB", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop_event.set()
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=0.5)
        self._openrgb.disconnect()
        # Cleanly terminate the headless OpenRGB server if we spawned it
        if self._managed_server_proc is not None and self._managed_server_proc.poll() is None:
            try:
                self._managed_server_proc.terminate()
                self._managed_server_proc.wait(timeout=1.0)
            except Exception:
                try:
                    self._managed_server_proc.kill()
                except Exception:
                    pass
            self._managed_server_proc = None

    def apply_now(self) -> None:
        rgb, glow = self._compute_frame(time.monotonic())
        self._current_rgb = rgb
        self._current_glow = glow
        self._push_to_hardware(rgb, force=True)

    def _compute_frame(self, now: float) -> tuple[tuple[int, int, int], float]:
        with self._lock:
            cfg = self._config

        if not cfg.enabled or cfg.mode == "off":
            return (0, 0, 0), 0.0

        brightness = max(0.0, min(1.0, cfg.brightness / 100.0))
        speed_hz = 0.15 + (cfg.speed / 100.0) * 1.85
        primary = hex_to_rgb(cfg.primary_color)
        secondary = hex_to_rgb(cfg.secondary_color)
        active = hex_to_rgb(cfg.active_color)

        if cfg.mode == "static":
            base = active if (cfg.sync_with_clicker and self._clicker_running) else primary
            return scale_rgb(base, brightness), brightness

        if cfg.mode == "breathing":
            wave = 0.5 + 0.5 * math.sin(now * speed_hz * 2.0 * math.pi)
            target = active if (cfg.sync_with_clicker and self._clicker_running) else primary
            mixed = lerp_rgb(secondary, target, wave)
            return scale_rgb(mixed, brightness), brightness * (0.25 + 0.75 * wave)

        if cfg.mode == "cycle":
            hue = (now * speed_hz * 0.25) % 1.0
            r, g, b = colorsys.hsv_to_rgb(hue, 0.78, 1.0)
            rgb = (int(r * 255), int(g * 255), int(b * 255))
            return scale_rgb(rgb, brightness), brightness

        if cfg.mode == "reactive_state":
            if self._clicker_running:
                wave = 0.65 + 0.35 * math.sin(now * speed_hz * 3.0 * math.pi)
                return scale_rgb(active, brightness * wave), brightness * wave
            return scale_rgb(primary, brightness * 0.55), brightness * 0.55

        if cfg.mode == "click_pulse":
            dt = now - self._last_click_time
            decay = math.exp(-dt * (4.0 + cfg.speed * 0.12)) if dt >= 0 else 0.0
            mixed = lerp_rgb(primary, active, decay)
            glow = brightness * (0.35 + 0.65 * decay)
            return scale_rgb(mixed, brightness), glow

        return scale_rgb(primary, brightness), brightness

    def _pick_cli_mode(self, dev: RGBDevice, cfg_mode: str) -> str | None:
        if not dev.cli_modes:
            return None
        keywords = {
            "off": ["off"],
            "breathing": ["breath", "pulse", "fade"],
            "cycle": ["spectrum", "rainbow", "cycle", "wave"],
            "static": ["direct", "static", "custom", "steady"],
            "reactive_state": ["direct", "static", "custom"],
            "click_pulse": ["direct", "static", "custom"],
        }.get(cfg_mode, ["static", "direct"])
        for kw in keywords:
            for m in dev.cli_modes:
                if kw in m.lower():
                    return m
        return dev.cli_modes[0]

    def _push_to_hardware(self, rgb: tuple[int, int, int], force: bool = False) -> None:
        dev = self._active_device
        if dev is None or not dev.controllable:
            return
        now = time.monotonic()
        with self._lock:
            cfg = self._config

        if dev.backend == "openrgb":
            # Direct mode can push smoothly at ~20 FPS; hardware-mode-only mice throttle to ~4 FPS
            min_interval = 0.05 if dev.supports_direct else 0.25
            mode_hint = "off" if (not cfg.enabled or cfg.mode == "off") else (
                cfg.mode if cfg.mode in ("static", "breathing", "cycle") else "static"
            )
            # For non-direct hardware-mode mice, avoid spamming UpdateMode if color & mode didn't change
            sig = f"{dev.index}:{mode_hint}:{rgb[0]}:{rgb[1]}:{rgb[2]}:{cfg.speed}"
            if not dev.supports_direct and not force and sig == self._last_hw_sig:
                return
            if not force and (now - self._last_hw_push) < min_interval:
                return
            self._last_hw_push = now
            self._last_hw_sig = sig
            self._openrgb.apply_color(dev, rgb[0], rgb[1], rgb[2], mode_hint=mode_hint, speed_pct=cfg.speed)

        elif dev.backend == "openrgb_cli":
            # Subprocess-based CLI fallback: only fire on meaningful config/color changes
            hex_c = f"{rgb[0]:02X}{rgb[1]:02X}{rgb[2]:02X}"
            cli_mode = self._pick_cli_mode(dev, "off" if not cfg.enabled else cfg.mode)
            sig = f"cli:{dev.index}:{cli_mode}:{hex_c}:{cfg.brightness}:{cfg.speed}"
            if not force and sig == self._last_hw_sig:
                return
            if not force and (now - self._last_hw_push) < 0.8:
                return
            if self._cli_proc is not None and self._cli_proc.poll() is None:
                return  # Previous CLI call still running
            self._last_hw_push = now
            self._last_hw_sig = sig
            cmd = ["openrgb", "--noautoconnect", "-d", str(dev.index)]
            if cli_mode:
                cmd += ["-m", cli_mode]
            if cfg.enabled and cfg.mode != "off":
                cmd += ["-c", hex_c]
            try:
                self._cli_proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            except Exception:
                pass

        elif dev.backend == "ratbag":
            mode_map = {
                "static": "on",
                "breathing": "breathing",
                "cycle": "cycle",
                "off": "off",
                "reactive_state": "on",
                "click_pulse": "on",
            }
            rb_mode = "off" if not cfg.enabled else mode_map.get(cfg.mode, "on")
            hex_c = f"{rgb[0]:02x}{rgb[1]:02x}{rgb[2]:02x}"
            sig = f"{dev.extra}:{rb_mode}:{hex_c}:{cfg.brightness}:{cfg.speed}"
            if not force and sig == self._last_hw_sig:
                return
            if not force and (now - self._last_hw_push) < 0.4:
                return
            self._last_hw_push = now
            self._last_hw_sig = sig
            try:
                cmd = ["ratbagctl", dev.extra, "led", "0", "set", "mode", rb_mode]
                if rb_mode != "off":
                    cmd += ["color", hex_c]
                subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            except Exception:
                pass

        elif dev.backend == "sysfs":
            if not force and (now - self._last_hw_push) < 0.15:
                return
            self._last_hw_push = now
            base = Path(dev.extra)
            try:
                mc = base / "multi_intensity"
                if mc.exists():
                    mc.write_text(f"{rgb[0]} {rgb[1]} {rgb[2]}\n", encoding="utf-8")
                br = base / "brightness"
                if br.exists():
                    lum = int(max(rgb) / 255.0 * 100)
                    br.write_text(f"{lum}\n", encoding="utf-8")
            except OSError:
                pass

    def _anim_loop(self) -> None:
        while not self._stop_event.is_set():
            now = time.monotonic()
            rgb, glow = self._compute_frame(now)
            self._current_rgb = rgb
            self._current_glow = glow
            self._push_to_hardware(rgb, force=False)
            if self._on_preview_frame:
                self._on_preview_frame(rgb, glow)
            self._stop_event.wait(0.04)  # ~25 FPS smooth preview
