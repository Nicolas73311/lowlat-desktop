#!/usr/bin/env python3
"""Exercise panel loss against real tray/daemon on a private D-Bus and /run.

Needs bubblewrap, dbus-run-session and Python GObject (python-gobject on Arch).
Uses synthetic frames and fake signaling; never logs in or captures a screen.
"""
import importlib.util
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time

ROOT = Path(__file__).resolve().parents[1]
BINARY = Path(os.environ.get('LOWLAT_SECURITY_BINARY', ROOT / 'target/release/lowlatd')).resolve()


def inside():
    import gi
    gi.require_version('Gio', '2.0')
    from gi.repository import Gio, GLib

    spec = importlib.util.spec_from_file_location('admission_probe', ROOT / 'scripts/admission-security-probe.py')
    fixture = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(fixture)
    signaling = fixture.Signaling()
    connection = Gio.bus_get_sync(Gio.BusType.SESSION, None)
    visible = False
    xml = '''<node><interface name="org.kde.StatusNotifierWatcher">
      <method name="RegisterStatusNotifierItem"><arg type="s" direction="in"/></method>
      <property name="IsStatusNotifierHostRegistered" type="b" access="read"/>
    </interface></node>'''
    info = Gio.DBusNodeInfo.new_for_xml(xml).interfaces[0]
    connection.register_object('/StatusNotifierWatcher', info,
                               lambda conn, sender, path, iface, method, args, invocation: invocation.return_value(None),
                               lambda *args: GLib.Variant('b', visible), None)
    connection.call_sync('org.freedesktop.DBus', '/org/freedesktop/DBus',
                         'org.freedesktop.DBus', 'RequestName',
                         GLib.Variant('(su)', ('org.kde.StatusNotifierWatcher', 0)),
                         GLib.VariantType('(u)'), Gio.DBusCallFlags.NONE, 3000, None)
    loop = GLib.MainLoop()
    threading.Thread(target=loop.run, daemon=True).start()
    env = dict(os.environ, KESSEL_SESSION='isolated-fixture', LOWLAT_STUN='127.0.0.1:9',
               KESSEL_WS_SERVER=f'ws://127.0.0.1:{signaling.listener.getsockname()[1]}')
    with tempfile.TemporaryFile(mode='w+') as log:
        host = subprocess.Popen([str(BINARY), '--synth', '--require-tray', '--no-host-mute'],
                                env=env, stdout=log, stderr=log)
        tray = subprocess.Popen([str(BINARY), 'tray'], stdout=log, stderr=log)
        try:
            time.sleep(2)
            assert host.poll() is None
            assert not signaling.ready.is_set(), 'Host advertised without a visible tray host'
            print('Watcher without a host cannot enable hosting', flush=True)
            visible = True
            assert signaling.ready.wait(8), 'Host did not start after the tray host appeared'
            print('A visible tray host allows advertising', flush=True)
            visible = False
            assert host.wait(timeout=8) == 0, 'Panel loss did not stop hosting cleanly'
            print('Losing the tray host stops the real daemon even while its tray process remains alive', flush=True)
            assert tray.poll() is None
        except Exception:
            log.seek(0)
            print(log.read()[-6000:])
            raise
        finally:
            for process in [host, tray]:
                if process.poll() is None:
                    process.terminate()
                    process.wait(timeout=5)
            loop.quit()
            signaling.listener.close()


if __name__ == '__main__':
    if sys.argv[1:] == ['--inside']:
        inside()
    else:
        command = ['bwrap', '--bind', '/', '/', '--dev-bind', '/dev', '/dev', '--tmpfs', '/run',
                   '--ro-bind', '/run/systemd', '/run/systemd', '--ro-bind', '/run/dbus', '/run/dbus',
                   '--dir', '/run/lowlatd', 'dbus-run-session', '--', sys.executable, __file__, '--inside']
        sys.exit(subprocess.run(command).returncode)
