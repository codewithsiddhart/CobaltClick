# CobaltClick Changelog

## v1.2.1
- **Fixed Gaming Burst breaking after stopping the autoclicker** (gave Gaming Burst its own stop signal instead of sharing the clicker's `_stop_event`).
- **Fixed intermittent missed hotkeys & bursts** (stopped `GlobalHotkeyListener` from closing/dropping mouse devices on normal `BlockingIOError` / `EAGAIN` reads).
- **Fixed autoclicker Start/Stop race condition** (added run-token isolation so exiting threads can never stop a new run).
- **Fixed silent click failures on Arch** (`YdotoolBackend` now verifies `ydotoold` is actually running; `UInputBackend` now uses separate thread-safe virtual mouse & keyboard devices for clean `libinput`/Wayland classification).
- Added `TAG+="uaccess"` to udev rules in `PKGBUILD` and `install.sh` so `/dev/uinput` works immediately without needing a relogin.

## v1.2.0
- Added **Updates & Changelog** tab with automatic GitHub update checks, 1-click self-update, and 1-click app restart.
- Added custom transparent **CobaltClick** app icon.
- Main window and **Easy CPS** now auto-open together; minimizing Easy CPS reveals the main window.
- Fixed **Side 1 (Front)** and **Side 2 (Back)** mouse button mapping consistently everywhere.
- Added hot-plug USB mouse detection so mice plugged in after launch work immediately.
- Added silent headless **OpenRGB** backend auto-start & auto-connect (no popups or tray icons).

## v1.1.0
- Redesigned **Easy CPS** floating controller with compact 1-line collapse, CPS presets, H/M/S/MS intervals, Humanize (%), and Burst Clicks.
- Added **Gaming Mode** (1 side-button press = N rapid clicks).
- Added switchable **Sidebar** / **Top Bar** navigation, interactive **? Guide**, and **`?`** help icons next to settings.
- Hidden **Advanced** and **Macros** tabs by default (toggleable anytime in Settings).

## v1.0.0
- Initial Arch Linux GTK4 + Libadwaita release with native `/dev/uinput` Wayland/X11 clicking and obsidian blue-black theme.
