# CobaltClick — Arch Linux Autoclicker, Easy CPS & Mouse RGB Studio

A native **GTK4 + Libadwaita** autoclicker, **Easy CPS** floating controller, and automatic **Mouse RGB** studio built for **Arch Linux** (Wayland / Hyprland / Sway / KDE / GNOME & X11), styled in a refined obsidian **blue-black** aesthetic.

## Highlights

- **Easy CPS Floating Controller**: Function-first, draggable, easily-minimizable floating window with 1-click **Compact** strip mode, CPS presets (`1 / 10 / 20 / 50`), exact `H / M / S / MS` intervals, Mouse Button, Click Type, Repeat Limit, Custom X/Y (`Get` cursor picker), **Humanize (%)**, **Gaming Burst**, and Hold Dwell.
- **Gaming Mode (Multi-Click Trigger)**: Bind a mouse side button (or any key) so **1 press = 2x, 3x, 4x, or N rapid clicks** automatically.
- **Zero-Setup Mouse RGB**: Automatically installs and configures **OpenRGB**, starts a completely silent headless backend (`openrgb --server`) with no popups or tray windows, and connects automatically for Static, Breathing, Spectrum Cycle, Reactive State, and Click Pulse lighting.
- **Clean, Customizable UI**: Switch between **Sidebar** and **Top Bar** navigation, pick from 5 blue-black palettes, use the interactive **? Guide** and **`?`** help icons everywhere, and optionally enable the hidden **Advanced** (Keyboard Integration, Scheduler, Anti-AFK, Patterns) and **Macros** tabs in Settings.
- **Native Arch Wayland & X11 Input**: Uses Linux kernel `/dev/uinput` (`python-evdev`) with automatic `ydotool` / `xdotool` fallback. Local-first, no accounts, no root required at runtime.

---

## Install on Arch Linux (CachyOS, EndeavourOS, Manjaro, Vanilla Arch)

### Option 1: Quick Installer (Recommended)
```bash
git clone https://github.com/codewithsiddhart/cobalt-clicker.git
cd cobalt-clicker
chmod +x install.sh
./install.sh
```
The installer automatically:
1. Installs `gtk4`, `libadwaita`, `python-gobject`, `python-evdev`, and `openrgb` via `pacman`.
2. Sets up `/dev/uinput` and OpenRGB USB mouse udev rules so clicking & RGB work without root.
3. Adds your user to the `input` group for global Wayland hotkeys.
4. Installs the `cobalt-clicker` command and desktop app launcher.

### Option 2: Native Arch Package (`makepkg`)
```bash
git clone https://github.com/codewithsiddhart/cobalt-clicker.git
cd cobalt-clicker
makepkg -si
```

Then launch **CobaltClick** from your app menu or run:
```bash
cobalt-clicker
```
