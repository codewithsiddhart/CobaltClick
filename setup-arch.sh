#!/usr/bin/env bash
set -euo pipefail

PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

echo "=== CobaltClick Arch Linux Setup ==="
echo "Project directory: $PROJECT_DIR"

# 1. Check required Arch packages
MISSING=()
for pkg in python-gobject gtk4 libadwaita python-evdev; do
    if ! pacman -Qi "$pkg" &>/dev/null; then
        MISSING+=("$pkg")
    fi
done

if (( ${#MISSING[@]} > 0 )); then
    echo "Installing required Arch packages: ${MISSING[*]}"
    sudo pacman -S --needed "${MISSING[@]}"
else
    echo "[OK] Core Arch packages (gtk4, libadwaita, python-gobject, python-evdev) are installed."
fi

# 2. Configure udev rule for /dev/uinput (native Wayland & X11 clicking)
UDEV_RULE="/etc/udev/rules.d/99-cobalt-uinput.rules"
if [[ ! -f "$UDEV_RULE" ]]; then
    echo "Creating $UDEV_RULE for non-root /dev/uinput access..."
    echo 'KERNEL=="uinput", GROUP="input", MODE="0660", OPTIONS+="static_node=uinput"' | sudo tee "$UDEV_RULE" >/dev/null
    sudo udevadm control --reload-rules
    sudo udevadm trigger
else
    echo "[OK] $UDEV_RULE already exists."
fi

# 3. Ensure uinput kernel module loads on boot
if [[ ! -f /etc/modules-load.d/uinput.conf ]]; then
    echo "uinput" | sudo tee /etc/modules-load.d/uinput.conf >/dev/null
fi
sudo modprobe uinput || true

# 4. Add current user to 'input' group (for /dev/uinput + global Wayland hotkeys)
if ! id -nG "$USER" | grep -qw input; then
    echo "Adding $USER to 'input' group..."
    sudo usermod -aG input "$USER"
    echo "[NOTE] Log out and back in for the 'input' group change to take effect."
else
    echo "[OK] User $USER is already in the 'input' group."
fi

# 5. Install desktop launcher & CLI symlink
mkdir -p "$HOME/.local/bin" "$HOME/.local/share/applications"
chmod +x "$PROJECT_DIR/main.py"
ln -sf "$PROJECT_DIR/main.py" "$HOME/.local/bin/cobalt-clicker"

cat > "$HOME/.local/share/applications/cobalt-clicker.desktop" <<EOF
[Desktop Entry]
Name=CobaltClick
Comment=Arch Linux Autoclicker & Mouse RGB Controller
Exec=$PROJECT_DIR/main.py
Terminal=false
Type=Application
Categories=Utility;Game;
Keywords=autoclicker;mouse;rgb;arch;wayland;
StartupNotify=true
EOF

echo ""
echo "=== Setup Complete ==="
echo "Launch with: cobalt-clicker   (or python3 $PROJECT_DIR/main.py)"
echo "Optional RGB packages: sudo pacman -S openrgb libratbag"
