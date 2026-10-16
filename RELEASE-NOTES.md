# Lowlat Desktop 0.1.0

Preview desktop release, based on upstream lowlat commit
`f78fc47ff56072a8cb9ac9033568dc5376bbeb8a`. The original MIT license and history
are retained. There is no GitHub origin or published GitHub release yet.

## Changes

- Connection approval follows authenticated Parsec owner/trust flags. Other
  guests need a request-specific local approval; requests expire, cancel and
  fail closed without a usable desktop indicator.
- Per-session gamepad, keyboard and mouse controls, plus Kick, are available
  under each connected guest. Revocation releases held input state.
- Quit is the final tray action and stops hosting first. Desktop installation
  uses manual hosting, requires a real tray host and stops if that host is lost.
- H.264 remains enforced when configured, including client reconfiguration;
  periodic keyframes improve recovery for modern clients. GNOME connector-name
  matching is preserved.
- Active-seat sound discovery replaces machine-specific user/socket paths.
  Login saves credentials atomically with mode 0600 and leaves hosting off.
- Added a hardware diagnostic command, Arch package recipe, generic staged
  installer, build workflows and Intel/MX110 + Hyprland setup documentation.

## Validation on the development machine

Arch Linux x86_64, Rust 1.98.1, glibc 2.44, GNOME/Wayland, NVIDIA graphics.

- Rust tests across daemon, host, input and capture: **355 passed, 32 ignored**.
  Ignored tests require specific hardware or desktop integration.
- Clippy for the same packages and all targets with warnings denied, rustfmt,
  Python syntax, shell syntax and systemd unit verification passed.
- Seven Python desktop-tool tests cover secure configuration writes, login,
  logout failure, a missing tray and nondefault graphics-device numbering.
- The real daemon against isolated fake signaling passed consent, stale-ID
  rejection, concurrent-request refusal, trust/owner bypass, permission changes,
  cancellation, 30-second expiry and indicator-loss refusal.
- A private D-Bus visibility test passed: a watcher without a host cannot
  enable advertising; a registered host permits it; host loss stops the daemon
  even while its tray process stays alive.
- An isolated headless GNOME shell passed 20 menu/submenu cycles, rendered guest
  controls and their actions, consent default/allow and dialog cancellation.
- A native Arch package was built with makepkg. The staged installer and
  packaged defaults were checked without replacing the installed application
  or starting real hosting. Release sources were scanned for populated session
  assignments, private keys and machine-specific home paths.

Reproduce the integration probes after building:

```sh
python3 scripts/admission-security-probe.py
python3 scripts/tray-visibility-probe.py
LOWLAT_SECURITY_UI=1 python3 scripts/gnome-tray-probe.py
```

These need an active logind seat and optional test tools: bubblewrap,
dbus-run-session, Python GObject, and (for the GNOME probe) GNOME Shell with
AppIndicator support. They use private runtime directories and synthetic or
fixture state, without a real login or screen capture. For a makepkg build,
set `LOWLAT_SECURITY_BINARY="$PWD/src/target/release/lowlatd"` for the first two
commands and `LOWLAT_TRAY_BINARY` to that path for the GNOME probe.

## Remaining validation

No end-to-end stream has been tested on the friend's Arch/Hyprland laptop or
its Intel integrated GPU. The MX110 has no NVENC; Intel must drive the selected
display and expose a usable hardware encode/conversion path. External display
wiring can affect this. The Windows frozen-picture report has compatibility
mitigations, but its specific client/driver setup has not been confirmed fixed.
This release does not claim full Parsec feature parity; microphone device
integration, relative pointer mode, software encoding and cross-GPU encoding
remain outside the implemented feature set.

Share the source archive for a local build, or the native x86_64 Arch package
with an up-to-date compatible Arch system. Native package metadata records its
build environment; it contains no saved login or installed host configuration.
