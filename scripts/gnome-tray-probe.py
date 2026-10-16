#!/usr/bin/env python3
"""Exercise the actual GNOME tray menu in an isolated, headless shell."""

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parent.parent


def inside():
    import gi
    gi.require_version("Gio", "2.0")
    from gi.repository import Gio, GLib

    folder = Path(os.environ["LOWLAT_TRAY_PROBE_DIR"])
    extension = folder / "data/gnome-shell/extensions/lowlat-tray-probe@local"
    extension.mkdir(parents=True)
    (extension / "metadata.json").write_text(json.dumps({
        "uuid": "lowlat-tray-probe@local", "name": "Isolated tray probe",
        "description": "Testing only", "shell-version": ["49", "50", "51"],
    }))
    # Eval is enabled only inside this private headless shell, never the
    # user's actual desktop. It lets the probe open real GNOME menus.
    (extension / "extension.js").write_text("""
import {Extension} from 'resource:///org/gnome/shell/extensions/extension.js';
import Clutter from 'gi://Clutter';
import GLib from 'gi://GLib';
export default class Probe extends Extension {
    enable() {
        global.context.unsafe_mode = true;
        this._keyboard = global.stage.context.get_backend().get_default_seat().create_virtual_device(Clutter.InputDeviceType.KEYBOARD_DEVICE);
        globalThis.lowlatProbeKey = key => {
            this._keyboard.notify_keyval(GLib.get_monotonic_time(), key, Clutter.KeyState.PRESSED);
            GLib.timeout_add(GLib.PRIORITY_DEFAULT, 50, () => {
                this._keyboard.notify_keyval(GLib.get_monotonic_time(), key, Clutter.KeyState.RELEASED);
                return GLib.SOURCE_REMOVE;
            });
        };
        globalThis.lowlatProbeActivate = actor => {
            actor.grab_key_focus();
            this._keyboard.notify_keyval(GLib.get_monotonic_time(), Clutter.KEY_Return, Clutter.KeyState.PRESSED);
            GLib.timeout_add(GLib.PRIORITY_DEFAULT, 50, () => {
                this._keyboard.notify_keyval(GLib.get_monotonic_time(), Clutter.KEY_Return, Clutter.KeyState.RELEASED);
                return GLib.SOURCE_REMOVE;
            });
        };
    }
    disable() { global.context.unsafe_mode = false; }
}
""")
    subprocess.run(["gsettings", "set", "org.gnome.shell", "enabled-extensions",
                    "['appindicatorsupport@rgcjonas.gmail.com', 'lowlat-tray-probe@local']"], check=True)
    subprocess.run(["gsettings", "set", "org.gnome.shell", "welcome-dialog-last-shown-version", "50.5"], check=True)
    connection = Gio.bus_get_sync(Gio.BusType.SESSION, None)

    def evaluate(script):
        result = connection.call_sync(
            "org.gnome.Shell", "/org/gnome/Shell", "org.gnome.Shell", "Eval",
            GLib.Variant("(s)", (script,)), GLib.VariantType("(bs)"),
            Gio.DBusCallFlags.NONE, 3000, None).unpack()
        if not result[0]:
            raise RuntimeError("Shell evaluation failed: " + result[1])
        return json.loads(result[1]) if result[1] else None

    log_path = folder / "gnome-shell.log"
    tray = None
    host = None
    with log_path.open("w") as log:
        shell = subprocess.Popen(["gnome-shell", "--wayland", "--headless", "--no-x11",
                                  "--virtual-monitor", "1280x720"], stdout=log, stderr=log)
        try:
            for _ in range(100):
                if shell.poll() is not None:
                    raise RuntimeError("Headless shell exited: " + log_path.read_text()[-4000:])
                try:
                    if evaluate("global.context.unsafe_mode"):
                        break
                except (GLib.Error, RuntimeError):
                    pass
                time.sleep(0.2)
            else:
                raise RuntimeError("Headless GNOME did not become ready: " + log_path.read_text()[-4000:])
            binary = os.environ.get("LOWLAT_TRAY_BINARY", str(ROOT / "target/release/lowlatd"))
            if os.environ.get("LOWLAT_PROBE_HOST"):
                host = subprocess.Popen([binary, "--synth", "--require-tray"],
                    env=dict(os.environ, KESSEL_SESSION="local-fixture",
                             KESSEL_WS_SERVER="wss://127.0.0.1:9"), stdout=log, stderr=log)
            fixture = None
            if os.environ.get("LOWLAT_SECURITY_UI"):
                import importlib.util
                spec = importlib.util.spec_from_file_location("security_fixture", ROOT / "scripts/security-tray-fixture.py")
                module = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(module)
                fixture = module.Fixture()
            tray = subprocess.Popen([binary, "tray"], stdout=log, stderr=log)
            # SNI id is exposed through the proxy's cached Id property on
            # some extension versions; the item's object path is stable.
            find_icon = "Object.values(Main.panel.statusArea).find(i => i?._indicator?.menuPath === '/MenuBar')"
            for _ in range(80):
                if evaluate(f"Boolean(({find_icon})?._menuClient?.isReady && ({find_icon}).menu.numMenuItems >= 6)"):
                    break
                time.sleep(0.1)
            else:
                raise RuntimeError("Tray did not appear: " + log_path.read_text()[-4000:])
            labels = evaluate(f"({find_icon}).menu._getMenuItems().map(i => i.label?.text || '')")
            if labels[-1] != "Quit" or "Close tray" in labels:
                raise RuntimeError("Quit is not the last menu action: " + repr(labels))
            print("Menu labels:", labels, flush=True)
            for _ in range(20):
                evaluate(f"({find_icon}).menu.open(false); true")
                time.sleep(0.1)
                evaluate(f"({find_icon}).menu._getMenuItems().find(i => i.label?.text === 'Bitrate').menu.open(false); true")
                time.sleep(0.05)
                evaluate(f"({find_icon}).menu._getMenuItems().find(i => i.label?.text === 'Bitrate').menu.close(false); true")
                evaluate(f"({find_icon}).menu.close(false); true")
                time.sleep(0.1)
            print("20 real GNOME menu and bitrate submenu open/close cycles completed", flush=True)
            if fixture:
                fixture.check(evaluate, find_icon)
                return
            # Activate the rendered GNOME row, including its real signal
            # handler; a direct D-Bus Event misses disappearing UI entries.
            evaluate(f"Main.overview.hide(); ({find_icon}).menu.open(false); true")
            time.sleep(0.2)
            if host and host.poll() is not None:
                raise RuntimeError("Fixture host stopped before Quit was clicked")
            evaluate(f"lowlatProbeActivate(({find_icon}).menu._getMenuItems().find(i => i.label?.text === 'Quit')); true")
            if tray.wait(timeout=5) != 0:
                raise RuntimeError("Tray did not quit successfully")
            if host and host.wait(timeout=5) != 0:
                raise RuntimeError("Quit did not stop the fixture host cleanly")
            print("Rendered final Quit entry stopped hosting and exited successfully", flush=True)
            time.sleep(0.3)
            errors = [line for line in log_path.read_text().splitlines()
                      if "Exception in callback" in line or "_replaceSelf@" in line or "menu.box.add" in line
                      or "DBusMenu: can't replace" in line]
            if errors:
                raise RuntimeError("GNOME menu errors: " + "\n".join(errors[:10]))
        finally:
            if host and host.poll() is None:
                host.terminate()
                host.wait(timeout=5)
            if tray and tray.poll() is None:
                tray.terminate()
                tray.wait(timeout=5)
            shell.terminate()
            try:
                shell.wait(timeout=5)
            except subprocess.TimeoutExpired:
                shell.kill()
                shell.wait()


if __name__ == "__main__":
    if sys.argv[1:] == ["--inside"]:
        inside()
    else:
        with tempfile.TemporaryDirectory(prefix="lowlat-tray-test-", ignore_cleanup_errors=True) as directory:
            folder = Path(directory)
            env = dict(os.environ, LOWLAT_TRAY_PROBE_DIR=directory)
            for variable, subdirectory in [("XDG_CONFIG_HOME", "config"), ("XDG_DATA_HOME", "data"),
                                           ("XDG_CACHE_HOME", "cache"), ("XDG_RUNTIME_DIR", "runtime")]:
                location = folder / subdirectory
                location.mkdir(mode=0o700)
                env[variable] = str(location)
            env.pop("GSETTINGS_BACKEND", None)
            command = ["dbus-run-session", "--", sys.executable, __file__, "--inside"]
            if os.environ.get("LOWLAT_PROBE_HOST") or os.environ.get("LOWLAT_SECURITY_UI"):
                command = ["bwrap", "--bind", "/", "/", "--dev-bind", "/dev", "/dev",
                           "--tmpfs", "/run", "--ro-bind", "/run/dbus", "/run/dbus",
                           "--dir", "/run/lowlatd"] + command
            result = subprocess.run(command, env=env, stdout=subprocess.PIPE,
                                    stderr=subprocess.PIPE, text=True)
            print(result.stdout, flush=True)
            if result.returncode:
                print(result.stderr[-3000:], flush=True)
            state = Path(os.environ.get("XDG_STATE_HOME", Path.home() / ".local/state")) / "lowlat"
            state.mkdir(parents=True, exist_ok=True)
            if (folder / "gnome-shell.log").exists():
                (state / "gnome-tray-probe.log").write_text((folder / "gnome-shell.log").read_text())
            subprocess.run(["fusermount3", "-uz", str(folder / "runtime/doc")],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            sys.exit(result.returncode)
