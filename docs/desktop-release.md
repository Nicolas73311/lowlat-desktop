# Desktop release guide

## Compatibility

The release targets Linux with systemd/logind, a logged-in graphical desktop,
a StatusNotifier tray host, PulseAudio or PipeWire's PulseAudio service, and
DRM atomic scanout with a supported hardware encoder. Kernel input injection
uses `/dev/uinput` and `/dev/uhid`. No proprietary Parsec SDK or host binary is
bundled; users sign into their own Parsec account.

| Setup | Release position |
| --- | --- |
| Arch, GNOME, NVIDIA | Desktop workflow exercised on the development machine |
| Arch, Hyprland, Intel + MX110 | Intended setup; physical laptop validation outstanding |
| Intel with VA-API | Uses Intel-driven outputs; conversion floor Haswell, actual driver capabilities must be checked |
| AMD with VA-API | Upstream backend retained; not revalidated for this desktop release |
| NVIDIA with NVENC | Requires a GPU and installed driver that actually support NVENC |
| MX110 alone | Cannot encode: this GPU has no NVENC; there is no software-encoder fallback |
| Other systemd distributions | Source installer supplied; dependency names and graphics stack vary |

Upstream's detailed generation matrix is [09-compatibility.md](09-compatibility.md).
Its measurements describe upstream hardware, not a new test of each combination.
A successful `vainfo` result proves a driver advertises encoding; it does not
prove scanout capture, buffer import or client rendering works.

Hardware and desktop references:

- [NVIDIA encode matrix](https://developer.nvidia.com/video-encode-decode-support-matrix): MX110/MX130 lists zero NVENC engines.
- [Intel media driver](https://github.com/intel/media-driver) lists supported platforms and codecs.
- [Arch hardware video acceleration](https://wiki.archlinux.org/title/Hardware_video_acceleration) covers Intel driver choice and `vainfo`.
- [Waybar tray module](https://github.com/Alexays/Waybar/wiki/Module:-Tray) documents the tray host configuration.
- [Hyprland systemd integration](https://wiki.hypr.land/configuring/extra/systemd/) describes graphical session integration.

## Hyprland and hybrid laptops

Enable Waybar's `tray` module in the configuration you already use, and make
sure the bar is running before opening Lowlat. Lowlat checks
`IsStatusNotifierHostRegistered`; a watcher process without a registered host
is insufficient. If the host disappears, the tray disconnects from the daemon,
and `--require-tray` ends hosting after its three-second grace period. Discovery
polls once a second with a bounded bus call, so detection is not instantaneous.

The launcher refreshes the user manager's compositor environment and starts
both user agents explicitly, so first use works without logging out after
installation. Hyprland's systemd session integration should remain enabled so
the agents end with the graphical session. Run the launcher from that session.
The start action uses polkit; a graphical polkit agent is needed for its prompt.

Use `lowlat-launch --check` to map `cardN` and `renderDN` to vendor/driver and
connected outputs. Intel's PCI vendor is `0x8086`; NVIDIA's is `0x10de`. Output
names can change across boots, docks and driver configurations. `sudo lowlatd
--outputs` gives the host's display IDs and dimensions; `vainfo --display drm
--device /dev/dri/renderDN` checks one specific render node.

An internal laptop panel is often Intel-driven, but verify it. External outputs
may be wired to the MX110 and therefore unsuitable for this implementation.
Choose the Intel display in `LOWLATD_ARGS`. Leave the conversion backend on
automatic first; if Vulkan conversion fails on a supported Intel GPU, try
`--convert gl`. `LIBVA_DRIVER_NAME=iHD` or `i965` can be added to the root-owned
environment file if the correct installed driver is not selected automatically.
Do not globally force NVIDIA GL/Vulkan variables for the host's Intel path.

For a slower laptop or Wi-Fi, use `--fps 30 --bitrate 5`. These limit the rate
and bandwidth; they do not resize the physical screen. Start with the internal
screen at 1920×1080 or lower using the desktop's normal display settings.

## Building and installing elsewhere

Use Rust/Cargo 1.98 or newer (1.98.1 was used for this release), a C compiler
and a systemd Linux environment. The binary loads graphics and audio libraries
at runtime; building does not establish that drivers are installed.

```sh
cargo build --locked --release -p lowlatd
sudo packaging/install.sh
sudo lowlat-login --install
```

Runtime tools: Python 3, systemctl, busctl, pkexec/polkit, Zenity, a tray host and
a polkit agent. Runtime libraries: libpulse, libva, EGL/OpenGL and/or Vulkan,
and the relevant vendor's graphics/VA-API drivers. Packages built on Arch use
Arch's glibc; rebuild from source on distributions with older glibc. The Arch
package recipe is a local recipe, not an AUR download recipe.

Configuration is `/etc/lowlat/lowlatd.env`. The template has no account token.
Login writes it atomically with mode 0600; package upgrades preserve it.
An explicit `PULSE_SERVER` or `--audio-server` overrides active-seat audio
discovery. On multi-user machines, restart hosting after switching users; the
audio server is selected when the daemon starts.

The generic installer and package upgrade stop hosting. Open the desktop
launcher again when ready. Uninstall with `sudo pacman -R lowlat-desktop` for
an Arch package, or `sudo packaging/install.sh --uninstall` for a manual install.
A manual uninstall keeps the saved login file; revoke it first if desired.

## Diagnose a failed connection

```sh
lowlat-launch --check
systemctl status lowlatd.service
journalctl -u lowlatd.service -b --no-pager -n 100
journalctl --user -u lowlat-tray.service -u lowlat-session.service -b --no-pager -n 100
```

If the host immediately exits with “not logged in”, run
`sudo lowlat-login --install`, then open Lowlat again. If it waits for a tray,
check that Waybar/AppIndicator is drawing one and that the launcher's session
matches the active logind seat. If `vainfo` reports no H.264 encode entry point,
resolve the Intel driver first. A display on MX110 cannot be fixed by installing
NVENC libraries. A frozen Windows picture still requires a real client test;
this release keeps H.264 enforced and periodic keyframes, but does not claim
that every client/driver combination is validated.

Do not share `/etc/lowlat/lowlatd.env`, login output that includes a session
token, or a private account-state directory. The diagnostic command does not
read credentials. `lowlat-login` without `--install` prints a session token for
advanced manual configuration; prefer `--install` for normal use.

## Current boundaries

Approval applies to screen/audio access as well as permitted input. Owners
and friends trusted through Parsec can connect automatically. Per-session
permission changes do not edit persistent friend trust on Parsec's service.
The active desktop user and root can control the local daemon; other local
users are refused. This is the release's access model, not a formal security
audit. Guest microphone device integration, relative pointer mode, software
encoding and cross-GPU capture-to-encode are not implemented here.
