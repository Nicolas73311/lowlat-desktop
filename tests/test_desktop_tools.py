import importlib.machinery
import importlib.util
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]


def load(name, filename):
    loader = importlib.machinery.SourceFileLoader(name, str(ROOT / 'scripts' / filename))
    spec = importlib.util.spec_from_loader(name, loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


login = load('login', 'kessel-login.py')
launcher = load('launcher', 'lowlat-launch')


class LoginTests(unittest.TestCase):
    def test_install_preserves_settings_secures_file_and_never_starts_host(self):
        with tempfile.TemporaryDirectory() as folder:
            env = Path(folder) / 'lowlatd.env'
            env.write_text('LOWLATD_ARGS=--require-tray\nKESSEL_SESSION=old\n')
            env.chmod(0o644)
            with patch.object(login, 'ENV_FILE', str(env)), patch.object(login.subprocess, 'run') as command:
                login.install('example-token_123=', '3MkV5c6JqRDVhjiNC5BUshzmquH')
                self.assertEqual(
                    env.read_text(),
                    'LOWLATD_ARGS=--require-tray\nKESSEL_SESSION=example-token_123=\nKESSEL_HOST_PEER=3MkV5c6JqRDVhjiNC5BUshzmquH\n',
                )
                self.assertEqual(env.stat().st_mode & 0o777, 0o600)
                command.assert_called_once_with(['systemctl', 'stop', 'lowlatd'], check=True)
                login.install('')
                self.assertEqual(login.installed_token(), '')
            self.assertEqual(list(Path(folder).iterdir()), [env])

    def test_host_peer_is_written_and_must_be_base64url(self):
        with tempfile.TemporaryDirectory() as folder:
            env = Path(folder) / 'lowlatd.env'
            env.write_text('KESSEL_SESSION=kept\nKESSEL_HOST_PEER=old\n')
            with patch.object(login, 'ENV_FILE', str(env)), patch.object(login.subprocess, 'run') as command:
                login.install('token-1', '3MkV5c6JqRDVhjiNC5BUshzmquH')
                self.assertEqual(env.read_text(), 'KESSEL_SESSION=token-1\nKESSEL_HOST_PEER=3MkV5c6JqRDVhjiNC5BUshzmquH\n')
                for peer in ['12a', '1 2', 'peer\nOTHER=oops', 'seven', '-1',
                             'abcdefg', 'a' * 65, 'abc!defg', 'abc/defg']:
                    with self.assertRaises(ValueError):
                        login.install('token-1', peer)
                self.assertEqual(env.read_text(), 'KESSEL_SESSION=token-1\nKESSEL_HOST_PEER=3MkV5c6JqRDVhjiNC5BUshzmquH\n')
                # --peer rewrites only the peer id, never the session.
                login.install_peer('abcdefgh')
                self.assertEqual(env.read_text(), 'KESSEL_SESSION=token-1\nKESSEL_HOST_PEER=abcdefgh\n')
                with self.assertRaises(ValueError):
                    login.install_peer('not-a-number!')
                command.assert_called_once_with(['systemctl', 'stop', 'lowlatd'], check=True)

    def test_invalid_token_cannot_inject_configuration(self):
        with tempfile.TemporaryDirectory() as folder:
            env = Path(folder) / 'env'
            env.write_text('KESSEL_SESSION=old\n')
            with patch.object(login, 'ENV_FILE', str(env)), patch.object(login.subprocess, 'run') as command:
                for token in ['token\nOTHER=oops', '"quoted"', 'token space']:
                    with self.assertRaises(ValueError):
                        login.install(token)
                self.assertEqual(env.read_text(), 'KESSEL_SESSION=old\n')
                command.assert_not_called()

    def test_created_session_is_accepted_without_storing_password(self):
        answer = {'session_id': 'example', 'host_peer_id': '42'}
        with patch('builtins.input', side_effect=['a@example.org', '123456']), \
             patch.object(login.getpass, 'getpass', return_value='test-password'), \
             patch.object(login, 'call', return_value=(201, answer)) as api:
            self.assertEqual(login.login(), answer)
            self.assertEqual(api.call_args.args[2]['tfa'], '123456')

    def test_logout_stops_locally_even_when_remote_revoke_fails(self):
        with patch('sys.argv', ['lowlat-login', '--logout']), \
             patch.object(login, 'need_root'), \
             patch.object(login, 'installed_token', return_value='example'), \
             patch.object(login, 'call', return_value=(503, {})), \
             patch.object(login.subprocess, 'run') as command:
            with self.assertRaises(SystemExit):
                login.main()
            command.assert_called_once_with(['systemctl', 'stop', 'lowlatd'], check=True)

    def test_listed_host_peer_prefers_peer_id_and_falls_back_to_id(self):
        preferred = {'data': [{'id': '111', 'peer_id': '3MkV5c6JqRDVhjiNC5BUshzmquH', 'self': True}]}
        with patch.object(login, 'call', return_value=(200, preferred)):
            self.assertEqual(login.listed_host_peer('token'), '3MkV5c6JqRDVhjiNC5BUshzmquH')
        legacy = {'data': [{'id': 'abcdefgh', 'self': True}]}
        with patch.object(login, 'call', return_value=(200, legacy)):
            self.assertEqual(login.listed_host_peer('token'), 'abcdefgh')

    def test_listed_host_peer_explains_a_bad_peer_without_a_traceback(self):
        # A malformed id: the message names the field and the available keys
        # so the operator can see what the listing actually carries.
        bad = {'data': [{'id': 'bad peer!', 'self': True, 'name': 'desk'}]}
        with patch.object(login, 'call', return_value=(200, bad)):
            with self.assertRaises(SystemExit) as raised:
                login.listed_host_peer('token')
        message = str(raised.exception)
        self.assertIn('base64url', message)
        self.assertIn('id', message)
        self.assertIn('name', message)

        # No peer field at all is the same actionable exit, not a KeyError.
        missing = {'data': [{'self': True, 'name': 'desk'}]}
        with patch.object(login, 'call', return_value=(200, missing)):
            with self.assertRaises(SystemExit) as raised:
                login.listed_host_peer('token')
        message = str(raised.exception)
        self.assertIn('peer_id', message)
        self.assertIn('name', message)


class LauncherTests(unittest.TestCase):
    def test_missing_tray_never_starts_host(self):
        with patch.object(launcher.os, 'geteuid', return_value=2017), \
             patch.dict(os.environ, {'WAYLAND_DISPLAY': 'wayland-test'}), \
             patch.object(launcher.shutil, 'which', return_value='/test/tool'), \
             patch.object(launcher, 'tray_available', return_value=False), \
             patch.object(launcher, 'run') as command:
            with self.assertRaisesRegex(RuntimeError, 'No tray host'):
                launcher.start()
            command.assert_not_called()

    def test_watcher_must_have_a_host(self):
        with patch.object(launcher, 'run', return_value=subprocess.CompletedProcess([], 0, 'b false\n')):
            self.assertFalse(launcher.tray_available())
        with patch.object(launcher, 'run', side_effect=subprocess.TimeoutExpired('busctl', 1)):
            self.assertFalse(launcher.tray_available())

    def test_graphics_discovery_handles_nondefault_card_numbers(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            device = root / 'card4/device'
            (device / 'drm/renderD139').mkdir(parents=True)
            (device / 'vendor').write_text('0x8086\n')
            (device / 'device').write_text('0x1234\n')
            (root / 'card4-eDP-2').mkdir()
            (root / 'card4-eDP-2/status').write_text('connected\n')
            cards = launcher.inspect_graphics(root)
            self.assertEqual(len(cards), 1)
            self.assertEqual(cards[0]['render'], ['/dev/dri/renderD139'])
            self.assertEqual(cards[0]['outputs'], [('eDP-2', 'connected')])
            self.assertEqual(cards[0]['vendor'], '0x8086')


if __name__ == '__main__':
    unittest.main()
