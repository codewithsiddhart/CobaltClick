# Maintainer: CobaltClick
pkgname=cobalt-clicker
pkgver=1.2.1
pkgrel=1
pkgdesc="Native Arch Linux autoclicker, Easy CPS floating controller & silent OpenRGB mouse lighting studio"
arch=('any')
url="https://github.com/codewithsiddhart/CobaltClick"
license=('MIT')
install=cobalt-clicker.install
depends=(
    'python'
    'python-gobject'
    'gtk4'
    'libadwaita'
    'python-evdev'
    'openrgb'
)
optdepends=(
    'libratbag: Additional mouse RGB backend via ratbagctl'
    'ydotool: Optional Wayland fallback clicker backend'
    'xdotool: Optional X11 fallback clicker backend'
)
source=()

package() {
    install -dm755 "$pkgdir/usr/lib/$pkgname"
    cp -r "$startdir/cobalt_clicker" "$pkgdir/usr/lib/$pkgname/"
    cp -r "$startdir/assets" "$pkgdir/usr/lib/$pkgname/"
    install -Dm755 "$startdir/main.py" "$pkgdir/usr/lib/$pkgname/main.py"
    install -Dm644 "$startdir/CHANGELOG.md" "$pkgdir/usr/lib/$pkgname/CHANGELOG.md"
    install -Dm644 "$startdir/assets/dev.cobaltclick.app.png" "$pkgdir/usr/share/icons/hicolor/256x256/apps/dev.cobaltclick.app.png"
    install -Dm644 "$startdir/assets/dev.cobaltclick.app.png" "$pkgdir/usr/share/icons/hicolor/256x256/apps/cobalt-clicker.png"

    install -dm755 "$pkgdir/usr/bin"
    cat > "$pkgdir/usr/bin/$pkgname" <<'EOF'
#!/usr/bin/env bash
exec python3 /usr/lib/cobalt-clicker/main.py "$@"
EOF
    chmod 755 "$pkgdir/usr/bin/$pkgname"

    install -Dm644 /dev/stdin "$pkgdir/usr/share/applications/$pkgname.desktop" <<'EOF'
[Desktop Entry]
Name=CobaltClick
Comment=Arch Linux Autoclicker, Easy CPS & Mouse RGB Controller
Exec=cobalt-clicker
Icon=/usr/share/icons/hicolor/256x256/apps/dev.cobaltclick.app.png
StartupWMClass=dev.cobaltclick.app
Terminal=false
Type=Application
Categories=Utility;Game;
Keywords=autoclicker;cps;mouse;rgb;arch;wayland;
StartupNotify=true
EOF

    install -Dm644 /dev/stdin "$pkgdir/usr/lib/udev/rules.d/99-cobalt-uinput.rules" <<'EOF'
KERNEL=="uinput", GROUP="input", MODE="0660", TAG+="uaccess", OPTIONS+="static_node=uinput"
EOF

    install -Dm644 /dev/stdin "$pkgdir/usr/lib/modules-load.d/cobalt-uinput.conf" <<'EOF'
uinput
EOF
}
