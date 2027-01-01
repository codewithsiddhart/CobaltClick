"""Arch Linux environment diagnostics for Wayland/X11, uinput, input devices, and RGB backends."""

from __future__ import annotations

import grp
import os
import shutil
import socket
import subprocess
from dataclasses import dataclass
from pathlib import Path


@dataclass
class CheckResult:
    name: str
    ok: bool
    status: str
    detail: str
    fix_cmd: str = ""


def check_session() -> CheckResult:
    session = os.environ.get("XDG_SESSION_TYPE", "unknown")
    desktop = os.environ.get("XDG_CURRENT_DESKTOP", "unknown")
    return CheckResult(
        name="Display Session",
        ok=True,
        status=f"{session.capitalize()} ({desktop})",
        detail="Detected desktop session. uinput/evdev works natively on both Wayland and X11.",
    )


def check_uinput() -> CheckResult:
    uinput = Path("/dev/uinput")
    if not uinput.exists():
        return CheckResult(
            name="/dev/uinput Access",
            ok=False,
            status="Missing",
            detail="uinput kernel module is not loaded.",
            fix_cmd="sudo modprobe uinput",
        )
    readable = os.access(uinput, os.R_OK | os.W_OK)
    if readable:
        return CheckResult(
            name="/dev/uinput Access",
            ok=True,
            status="Ready (Read/Write)",
            detail="Native kernel-level mouse clicking is available on Wayland & X11.",
        )
    return CheckResult(
        name="/dev/uinput Access",
        ok=False,
        status="Permission Denied",
        detail="Your user needs read/write access to /dev/uinput for native Wayland clicking.",
        fix_cmd='echo \'KERNEL=="uinput", GROUP="input", MODE="0660"\' | sudo tee /etc/udev/rules.d/99-cobalt-uinput.rules && sudo usermod -aG input $USER && sudo udevadm control --reload-rules && sudo udevadm trigger',
    )


def check_input_group() -> CheckResult:
    user_groups = set(os.getgroups())
    try:
        input_gid = grp.getgrnam("input").gr_gid
    except KeyError:
        return CheckResult(
            name="Global Hotkeys (input group)",
            ok=False,
            status="No 'input' group",
            detail="System 'input' group not found.",
        )
    if input_gid in user_groups:
        return CheckResult(
            name="Global Hotkeys (input group)",
            ok=True,
            status="Member of 'input'",
            detail="Global Wayland hotkeys via /dev/input/event* are active.",
        )
    return CheckResult(
        name="Global Hotkeys (input group)",
        ok=False,
        status="Not in 'input' group",
        detail="Join the 'input' group so hotkeys work even when CobaltClick is unfocused on Wayland.",
        fix_cmd="sudo usermod -aG input $USER  # then log out and back in",
    )


def check_ydotool() -> CheckResult:
    path = shutil.which("ydotool")
    if not path:
        return CheckResult(
            name="ydotool Fallback",
            ok=False,
            status="Not installed",
            detail="Optional fallback clicker backend for Wayland.",
            fix_cmd="sudo pacman -S ydotool",
        )
    # Check if ydotoold socket exists
    uid = os.getuid()
    sockets = [
        Path(f"/run/user/{uid}/.ydotool_socket"),
        Path("/tmp/.ydotool_socket"),
    ]
    running = any(s.exists() for s in sockets)
    if running:
        return CheckResult(
            name="ydotool Fallback",
            ok=True,
            status="Installed & Daemon Active",
            detail=f"Found {path} with active ydotoold socket.",
        )
    return CheckResult(
        name="ydotool Fallback",
        ok=True,
        status="Installed (ydotoold idle)",
        detail="ydotool is installed; start ydotoold if you choose the ydotool backend.",
        fix_cmd="systemctl --user enable --now ydotool",
    )


def check_openrgb(host: str = "127.0.0.1", port: int = 6742) -> CheckResult:
    path = shutil.which("openrgb")
    reachable = False
    try:
        with socket.create_connection((host, port), timeout=0.35):
            reachable = True
    except OSError:
        reachable = False

    if reachable:
        return CheckResult(
            name="OpenRGB SDK Server",
            ok=True,
            status=f"Connected ({host}:{port})",
            detail="OpenRGB SDK server is reachable for universal mouse RGB control.",
        )
    if path:
        return CheckResult(
            name="OpenRGB SDK Server",
            ok=False,
            status="Installed (Server Stopped)",
            detail="Launch OpenRGB with --server to enable live SDK RGB control.",
            fix_cmd="openrgb --startminimized --server &",
        )
    return CheckResult(
        name="OpenRGB SDK Server",
        ok=False,
        status="Not Installed",
        detail="OpenRGB supports hundreds of gaming mice on Arch Linux.",
        fix_cmd="sudo pacman -S openrgb",
    )


def check_ratbag() -> CheckResult:
    path = shutil.which("ratbagctl")
    if not path:
        return CheckResult(
            name="libratbag (ratbagctl)",
            ok=False,
            status="Not Installed",
            detail="libratbag controls Logitech, SteelSeries, Glorious, Roccat, and more.",
            fix_cmd="sudo pacman -S libratbag",
        )
    try:
        res = subprocess.run(
            ["ratbagctl", "list"],
            capture_output=True,
            text=True,
            timeout=1.5,
        )
        out = res.stdout.strip()
        lower = out.lower()
        if any(err in lower for err in ("could not", "unable to", "error", "failed")):
            return CheckResult(
                name="libratbag (ratbagctl)",
                ok=False,
                status="ratbagd Not Running",
                detail=out.splitlines()[0],
                fix_cmd="sudo systemctl enable --now ratbagd",
            )
        if res.returncode == 0 and out and "no devices" not in lower:
            first = out.splitlines()[0]
            return CheckResult(
                name="libratbag (ratbagctl)",
                ok=True,
                status="Device Detected",
                detail=first,
            )
        return CheckResult(
            name="libratbag (ratbagctl)",
            ok=True,
            status="Installed (No supported mouse)",
            detail="ratbagctl is installed; no libratbag-managed mouse is currently connected.",
        )
    except Exception as exc:
        return CheckResult(
            name="libratbag (ratbagctl)",
            ok=False,
            status="ratbagd Unavailable",
            detail=f"Could not query ratbagctl: {exc}",
            fix_cmd="sudo systemctl enable --now ratbagd",
        )


def run_all_diagnostics(openrgb_host: str = "127.0.0.1", openrgb_port: int = 6742) -> list[CheckResult]:
    return [
        check_session(),
        check_uinput(),
        check_input_group(),
        check_ydotool(),
        check_ratbag(),
        check_openrgb(openrgb_host, openrgb_port),
    ]
