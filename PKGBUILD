# Local release recipe. From the extracted source folder: makepkg -si
pkgname=lowlat-desktop
pkgver=0.1.0
pkgrel=1
pkgdesc='Linux desktop hosting for Parsec clients, with local consent and tray controls'
arch=('x86_64')
license=('MIT')
depends=('glibc' 'gcc-libs' 'systemd' 'python' 'zenity' 'polkit' 'libpulse' 'libva' 'libglvnd' 'vulkan-icd-loader')
makedepends=('rust' 'cargo')
optdepends=(
    'libva-utils: diagnose H.264 encode profiles'
    'intel-media-driver: VA-API for supported Intel graphics'
    'libva-intel-driver: VA-API for older supported Intel graphics'
    'vulkan-intel: Vulkan conversion on Intel'
    'libva-mesa-driver: VA-API on AMD'
    'vulkan-radeon: Vulkan conversion on AMD'
    'waybar: tray host for Hyprland (enable the tray module)'
)
provides=('lowlat')
conflicts=('lowlat')
backup=('etc/lowlat/lowlatd.env')
options=('!lto' '!debug')
install=packaging/arch.install
source=()
sha256sums=()

build() {
    cd "$startdir"
    CARGO_TARGET_DIR="$srcdir/target" cargo build --locked --release -p lowlatd
}

check() {
    cd "$startdir"
    python3 -m unittest discover -s tests -p 'test_*.py'
    "$srcdir/target/release/lowlatd" --version
}

package() {
    cd "$startdir"
    DESTDIR="$pkgdir" LOWLAT_BINARY="$srcdir/target/release/lowlatd" sh packaging/install.sh
}
