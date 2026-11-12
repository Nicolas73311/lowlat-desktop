# Lowlat Desktop

Host a Linux desktop for unmodified Parsec clients. This desktop-focused fork
adds local connection approval, live guest permissions and visible tray controls
to [nomi-san/lowlat](https://github.com/nomi-san/lowlat).

**Version 0.1.0 is a preview release.** The desktop changes have been exercised
on Arch/GNOME. Arch/Hyprland and Intel hybrid laptops are release targets
that have not been tested yet. This is an independent project,
not an official Parsec host. See [NOTICE.md](NOTICE.md) for provenance.

## Install on Arch

Download the native Arch package from the
[latest release](https://github.com/chopin014/lowlat-desktop/releases/latest) and install it on an up-to-date x86_64
Arch system:

```sh
sudo pacman -Syu
sudo pacman -U ./lowlat-desktop-0.1.0-1-x86_64.pkg.tar.zst
sudo lowlat-login --install
lowlat-launch --check
```

Otherwise, build from the portable source release:

Extract the release source archive, open a terminal in its folder, then run:

```sh
sudo pacman -Syu --needed base-devel rust cargo
makepkg -si
sudo lowlat-login --install
lowlat-launch --check
```

Build as your regular user. `makepkg` builds locally, runs the desktop-tool
tests and installs a native package. The initial build needs Internet access
to fetch locked Cargo dependencies. Login supports a password and two-factor
code; credentials are entered privately in the terminal. The saved session is
root-only in `/etc/lowlat/lowlatd.env`. Installing and logging in leave hosting
off.

For Hyprland, have a tray host running, for example Waybar with `"tray"` in
its `modules-right` list. A polkit authentication agent must also be available
for the start-host authorization dialog. Launch **Lowlat (Parsec Host)** from
your application menu, or run `lowlat-launch`. Run desktop commands without
sudo. The tray shows hosting status, connection requests and connected guests.

## Intel + NVIDIA MX110 laptops

The MX110 has **no NVENC hardware encoder**. Use the Intel graphics for capture
and encoding. Check `lowlat-launch --check` for the Intel card, its connected
outputs and an H.264 `VAEntrypointEncSlice` or `VAEntrypointEncSliceLP` profile.
Install the Intel VA-API driver appropriate to the actual processor; for
supported newer Intel graphics this is typically:

```sh
sudo pacman -Syu --needed intel-media-driver libva-utils vulkan-intel
```

Use `libva-intel-driver` for supported older Intel hardware instead. The Intel
GPU model still matters: this implementation requires Haswell or newer graphics
for colour conversion, plus a working VA-API encoding driver.

If several GPUs have active displays, select an Intel-driven output explicitly:

```sh
sudo lowlatd --outputs
sudoedit /etc/lowlat/lowlatd.env
```

Append `--output cardN:eDP-1 --encoder vaapi` to the existing `LOWLATD_ARGS`,
replacing the example display ID with the one reported on that laptop.
**Do not copy another computer's card number.** Capture and encoding currently
need the same GPU; `--encoder vaapi` cannot offload an NVIDIA-driven display to
Intel. Rendering applications on the MX110 while the Intel GPU drives the
screen is a separate hybrid-graphics configuration.

See [the desktop guide](docs/desktop-release.md) for compatibility sources,
driver selection, troubleshooting and other Linux installations.

## Controls and defaults

- Parsec's authenticated owner and “can connect without your approval” trust
  flags are respected. Other guests require **Allow once** within 30 seconds;
  otherwise the connection is refused before media starts.
- **Guests → name** changes gamepad, keyboard and mouse permission during a
  session, or kicks that guest. These changes apply to the current session;
  persistent friend trust remains managed through Parsec.
- **Quit** is the last tray option and stops hosting before closing the tray.
  Losing the desktop tray host also stops hosting after a short grace period.
- The packaged defaults use H.264, one guest, a 60fps ceiling and 10 Mbit/s,
  and keep local audio playing. Sound is discovered from the active seat,
  without a fixed user ID. Guest clipboard sharing is off; the account owner retains upstream clipboard access.
- Hosting requires the active desktop and its controls. Installation does not
  enable unattended startup. Capture runs as a system service because reading
  DRM scanout requires elevated privileges.

To stop from a terminal: `lowlat-launch --quit`. To revoke this computer's
saved login: `sudo lowlat-login --logout`.

## Develop and prepare a GitHub repository

```sh
cargo build --locked --release -p lowlatd
cargo test -p lowlatd -p lowlat-host -p lowlat-inject -p lowlat-capture
python3 -m unittest discover -s tests
```

A generic systemd installer is available after building:
`sudo packaging/install.sh`. `DESTDIR=/some/staging/root packaging/install.sh`
stages a package without changing the running system. The architecture and
protocol documentation under [docs](docs) comes from upstream; historical
upstream test results are distinguished from this release's validation in
[RELEASE-NOTES.md](RELEASE-NOTES.md).

The repository keeps upstream history and license. Its `upstream` remote points
to the original project; `origin` is deliberately unset until the new GitHub
repository exists. Create an **empty** GitHub repository, then:

```sh
git remote add origin git@github.com:YOUR_ACCOUNT/lowlat-desktop.git
git push -u origin main
git push origin v0.1.0
```

`packaging/release.sh` creates a source archive and checksums from a clean,
tagged checkout. No credentials, installed configuration, build cache or
personal setup files are included. The source archive can be shared before
GitHub is configured.
