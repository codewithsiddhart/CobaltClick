#!/usr/bin/env bash
set -euo pipefail

# CobaltClick — Automatic Arch Linux Installer
# Installs dependencies (including OpenRGB), configures uinput + OpenRGB udev rules silently,
# and installs the CobaltClick app & desktop launcher.

INSTALL_DIR="${XDG_DATA_HOME:-$HOME/.local/share}/cobalt-clicker"
BIN_DIR="$HOME/.local/bin"
APP_DIR="$HOME/.local/share/applications"
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

echo "=== Installing CobaltClick for Arch Linux ==="

# 1. Install all required Arch packages (including OpenRGB for silent backend RGB control)
PKGS=(python python-gobject gtk4 libadwaita python-evdev openrgb)
MISSING=()
for pkg in "${PKGS[@]}"; do
    if ! pacman -Qi "$pkg" &>/dev/null; then
        MISSING+=("$pkg")
    fi
done

if (( ${#MISSING[@]} > 0 )); then
    echo "Installing required packages: ${MISSING[*]}"
    sudo pacman -S --needed --noconfirm "${MISSING[@]}"
else
    echo "[OK] All required packages are already installed."
fi

# 2. Configure /dev/uinput permissions (Wayland + X11 clicking without root)
UDEV_UINPUT="/etc/udev/rules.d/99-cobalt-uinput.rules"
if [[ ! -f "$UDEV_UINPUT" ]]; then
    echo 'KERNEL=="uinput", GROUP="input", MODE="0660", TAG+="uaccess", OPTIONS+="static_node=uinput"' | sudo tee "$UDEV_UINPUT" >/dev/null
fi
if [[ ! -f /etc/modules-load.d/uinput.conf ]]; then
    echo "uinput" | sudo tee /etc/modules-load.d/uinput.conf >/dev/null
fi
sudo modprobe uinput 2>/dev/null || true

# 3. Configure OpenRGB hardware udev rules silently so USB mouse RGB works without root
UDEV_OPENRGB="/etc/udev/rules.d/60-openrgb.rules"
if [[ ! -f "$UDEV_OPENRGB" ]] && command -v openrgb &>/dev/null; then
    echo "Configuring OpenRGB USB mouse permissions..."
    TMP_RULES="$(mktemp)"
    if openrgb --generate-udev-rules "$TMP_RULES" &>/dev/null && [[ -s "$TMP_RULES" ]]; then
        sudo install -Dm644 "$TMP_RULES" "$UDEV_OPENRGB"
    fi
    rm -f "$TMP_RULES"
fi

sudo udevadm control --reload-rules
sudo udevadm trigger

# 4. Pre-configure OpenRGB config directory silently (no GUI popup needed)
mkdir -p "${XDG_CONFIG_HOME:-$HOME/.config}/OpenRGB"

# 5. Add current user to 'input' group for global Wayland hotkeys & /dev/uinput
NEED_RELOGIN=0
if ! id -nG "$USER" | grep -qw input; then
    echo "Adding $USER to 'input' group..."
    sudo usermod -aG input "$USER"
    NEED_RELOGIN=1
fi

# 6. Copy application files & icon into ~/.local/share/cobalt-clicker
ICON_DIR="${XDG_DATA_HOME:-$HOME/.local/share}/icons/hicolor/256x256/apps"
mkdir -p "$INSTALL_DIR" "$BIN_DIR" "$APP_DIR" "$ICON_DIR"
if [[ "$SCRIPT_DIR" != "$INSTALL_DIR" ]]; then
    rm -rf "$INSTALL_DIR/cobalt_clicker" "$INSTALL_DIR/assets"
    cp -r "$SCRIPT_DIR/cobalt_clicker" "$INSTALL_DIR/"
    [[ -d "$SCRIPT_DIR/assets" ]] && cp -r "$SCRIPT_DIR/assets" "$INSTALL_DIR/"
    cp "$SCRIPT_DIR/main.py" "$INSTALL_DIR/main.py"
    [[ -f "$SCRIPT_DIR/CHANGELOG.md" ]] && cp "$SCRIPT_DIR/CHANGELOG.md" "$INSTALL_DIR/CHANGELOG.md"
fi
if [[ -f "$INSTALL_DIR/assets/dev.cobaltclick.app.png" ]]; then
    cp "$INSTALL_DIR/assets/dev.cobaltclick.app.png" "$ICON_DIR/dev.cobaltclick.app.png"
    cp "$INSTALL_DIR/assets/dev.cobaltclick.app.png" "$ICON_DIR/cobalt-clicker.png"
    gtk-update-icon-cache -f -t "${XDG_DATA_HOME:-$HOME/.local/share}/icons/hicolor" 2>/dev/null || true
fi
chmod +x "$INSTALL_DIR/main.py"
ln -sf "$INSTALL_DIR/main.py" "$BIN_DIR/cobalt-clicker"

# 7. Install Desktop Launcher
cat > "$APP_DIR/cobalt-clicker.desktop" <<EOF
[Desktop Entry]
Name=CobaltClick
Comment=Arch Linux Autoclicker, Easy CPS & Mouse RGB Controller
Exec=$INSTALL_DIR/main.py
Icon=$ICON_DIR/dev.cobaltclick.app.png
StartupWMClass=dev.cobaltclick.app
Terminal=false
Type=Application
Categories=Utility;Game;
Keywords=autoclicker;cps;mouse;rgb;arch;wayland;
StartupNotify=true
EOF

echo ""
echo "=== CobaltClick Installed Successfully! ==="
echo "Launch from your app menu ('CobaltClick') or run: cobalt-clicker"
echo "Mouse RGB will connect automatically in the background."
if (( NEED_RELOGIN == 1 )); then
    echo "[NOTE] Please log out and back in once so 'input' group permissions take effect."
fi
