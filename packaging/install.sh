#!/bin/sh
# Install lowlatd where no package does: the layout the Debian package makes,
# put in place by hand, with hosting started manually. Build it first, as yourself:
#
#     cargo build --release -p lowlatd
#     sudo packaging/install.sh                # then: sudo lowlat-login --install
#     sudo packaging/install.sh --uninstall    # keeps /etc/lowlat/lowlatd.env
#
# DESTDIR stages the files under a root of its own and touches nothing else on
# this machine, which is what a distribution's own package recipe wants.
set -eu

here=$(cd "$(dirname "$0")" && pwd)
top=$(dirname "$here")
dest=${DESTDIR:-}
binary=${LOWLAT_BINARY:-"$top/target/release/lowlatd"}
env_file=/etc/lowlat/lowlatd.env

# Every file but the configuration: where it goes, its mode, where it comes
# from. The configuration is kept apart because it is the administrator's once
# it exists.
files() {
    cat <<EOF
/usr/bin/lowlatd 755 $binary
/usr/bin/lowlat-login 755 $top/scripts/kessel-login.py
/usr/bin/lowlat-launch 755 $top/scripts/lowlat-launch
/usr/share/applications/lowlat.desktop 644 $here/lowlat.desktop
/usr/lib/systemd/system/lowlatd.service 644 $here/lowlatd.service
/usr/lib/systemd/user/lowlat-session.service 644 $here/lowlat-session.service
/usr/lib/systemd/user/lowlat-tray.service 644 $here/lowlat-tray.service
/usr/lib/udev/rules.d/70-lowlat-pads.rules 644 $here/70-lowlat-pads.rules
/usr/share/doc/lowlat/sddm-10-wayland.conf.example 644 $here/sddm-10-wayland.conf.example
/usr/share/doc/lowlat/README.md 644 $top/README.md
/usr/share/doc/lowlat/RELEASE-NOTES.md 644 $top/RELEASE-NOTES.md
/usr/share/doc/lowlat/NOTICE.md 644 $top/NOTICE.md
/usr/share/licenses/lowlat-desktop/LICENSE 644 $top/LICENSE
/usr/share/licenses/lowlat-desktop/NOTICE.md 644 $top/NOTICE.md
EOF
    for document in "$top"/docs/*.md; do
        echo "/usr/share/doc/lowlat/docs/$(basename "$document") 644 $document"
    done
}

install_all() {
    if [ ! -x "$binary" ]; then
        echo "install: $binary is missing; build it first: cargo build --release -p lowlatd" >&2
        exit 1
    fi
    if [ -z "$dest" ]; then
        for tool in python3 zenity pkexec busctl systemctl; do
            if ! command -v "$tool" >/dev/null 2>&1; then
                echo "install: required tool missing: $tool; see README.md" >&2
                exit 1
            fi
        done
    fi
    files | while read -r to mode from; do
        install -D -m "$mode" "$from" "$dest$to"
    done
    # A login writes the session into this file, so an existing one is kept.
    if [ ! -e "$dest$env_file" ]; then
        install -D -m 640 "$here/lowlatd.env" "$dest$env_file"
    fi
    [ -z "$dest" ] || return 0
    systemctl daemon-reload
    # Installing must not start a remote host or open its tray. The desktop
    # launcher starts them explicitly; the session helper remains available
    # for display layout and idle inhibition when hosting is requested.
    systemctl disable --now lowlatd.service
    systemctl --global disable lowlat-tray.service
    systemctl --global enable lowlat-session.service
    command -v update-desktop-database >/dev/null 2>&1 && update-desktop-database /usr/share/applications || true
    udevadm control --reload-rules 2>/dev/null || true
    echo "lowlat: installed; log the host in with: sudo lowlat-login --install"
}

uninstall_all() {
    if [ -z "$dest" ]; then
        systemctl disable --now lowlatd.service 2>/dev/null || true
        systemctl --global disable lowlat-session.service lowlat-tray.service 2>/dev/null || true
    fi
    files | while read -r to mode from; do
        rm -f "$dest$to"
    done
    rmdir "$dest/usr/share/doc/lowlat" 2>/dev/null || true
    [ -z "$dest" ] || return 0
    systemctl daemon-reload
    udevadm control --reload-rules 2>/dev/null || true
    echo "lowlat: removed; $env_file is kept, and it carries the login's session"
}

case "${1:-}" in
    "") action=install_all ;;
    --uninstall) action=uninstall_all ;;
    *)
        echo "usage: $0 [--uninstall]" >&2
        exit 2
        ;;
esac
if [ -z "$dest" ] && [ "$(id -u)" -ne 0 ]; then
    echo "install: run it as root (sudo), or stage it with DESTDIR=..." >&2
    exit 1
fi
$action
