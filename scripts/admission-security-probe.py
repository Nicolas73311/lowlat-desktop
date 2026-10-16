#!/usr/bin/env python3
"""Test the real daemon against local signaling; no real account or desktop capture."""
import base64
import hashlib
import json
import os
from pathlib import Path
import queue
import signal
import socket
import struct
import subprocess
import tempfile
import threading
import time

ROOT = Path(__file__).resolve().parent.parent


def read_exact(sock, length):
    data = b""
    while len(data) < length:
        more = sock.recv(length - len(data))
        if not more:
            raise EOFError()
        data += more
    return data


def frame(sock, value):
    body = json.dumps(value).encode()
    sock.sendall(struct.pack('<I', len(body)) + body)


class Tray:
    def __init__(self, path):
        self.sock = socket.socket(socket.AF_UNIX)
        self.sock.connect(str(path))
        frame(self.sock, {"version": 1, "role": "tray", "can": []})
        self.states = queue.Queue()
        def reader():
            try:
                while True:
                    value = json.loads(read_exact(self.sock, struct.unpack('<I', read_exact(self.sock, 4))[0]))
                    if "state" in value:
                        self.states.put(value["state"])
            except (EOFError, OSError):
                pass
        threading.Thread(target=reader, daemon=True).start()

    def state(self, predicate, timeout=5):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            value = self.states.get(timeout=max(.01, deadline - time.monotonic()))
            if predicate(value):
                return value
        raise AssertionError('State did not arrive')

    def decide(self, request, allow):
        frame(self.sock, {"approval": {"id": request["id"], "allow": allow}})

    def close(self):
        self.sock.shutdown(socket.SHUT_RDWR)
        self.sock.close()


class Signaling:
    def __init__(self):
        self.listener = socket.socket()
        self.listener.bind(('127.0.0.1', 0))
        self.listener.listen()
        self.messages = queue.Queue()
        self.ready = threading.Event()
        def reader():
            self.sock, _ = self.listener.accept()
            header = b''
            while b'\r\n\r\n' not in header:
                header += self.sock.recv(1)
            headers = dict(line.split(': ', 1) for line in header.decode().split('\r\n')[1:] if ': ' in line)
            digest = base64.b64encode(hashlib.sha1((headers['Sec-WebSocket-Key'] + '258EAFA5-E914-47DA-95CA-C5AB0DC85B11').encode()).digest())
            self.sock.sendall(b'HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Accept: ' + digest + b'\r\n\r\n')
            self.ready.set()
            try:
                while True:
                    first, second = read_exact(self.sock, 2)
                    length = second & 127
                    if length == 126:
                        length = struct.unpack('!H', read_exact(self.sock, 2))[0]
                    elif length == 127:
                        length = struct.unpack('!Q', read_exact(self.sock, 8))[0]
                    mask = read_exact(self.sock, 4) if second & 128 else b'\0' * 4
                    data = read_exact(self.sock, length)
                    data = bytes(byte ^ mask[i % 4] for i, byte in enumerate(data))
                    if first & 15 == 1 and data.startswith(b'{'):
                        self.messages.put(json.loads(data))
            except (EOFError, OSError):
                pass
        threading.Thread(target=reader, daemon=True).start()

    def send(self, action, payload):
        data = json.dumps({"action": action, "payload": payload}).encode()
        head = bytes([0x81, len(data)]) if len(data) < 126 else b'\x81\x7e' + struct.pack('!H', len(data))
        self.sock.sendall(head + data)

    def offer(self, attempt, trusted=False, owner=False, permissions=None):
        self.send('offer_relay', {"attempt_id": attempt, "from": "fixture-peer",
            "skip_approval": trusted, "is_owner": owner,
            "permissions": permissions or {"keyboard": True, "mouse": True, "gamepad": True},
            "user": {"id": 123, "name": "Fixture guest"},
            "data": {"creds": {"ice_ufrag": "abcdefgh", "ice_pwd": "abcdefghijklmnopqrstuv"}}})

    def answer(self, attempt, approved, timeout=5):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            message = self.messages.get(timeout=max(.01, deadline - time.monotonic()))
            if message['action'] == 'answer' and message['payload']['attempt_id'] == attempt:
                assert message['payload']['approved'] is approved, message
                if not approved:
                    assert not message['payload']['data']['creds']['ice_pwd'], 'Refusal leaked credentials'
                return message
        raise AssertionError('Answer did not arrive')

    def silent(self, seconds=.3):
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            try:
                message = self.messages.get(timeout=deadline - time.monotonic())
            except queue.Empty:
                return
            assert message['action'] != 'answer', f'Unapproved offer was answered: {message}'


def main():
    binary = os.environ.get('LOWLAT_SECURITY_BINARY', str(ROOT / 'target/release/lowlatd'))
    with tempfile.TemporaryDirectory(prefix='lowlat-security-') as directory:
        folder = Path(directory)
        signaling = Signaling()
        command = ['bwrap', '--bind', '/', '/', '--dev-bind', '/dev', '/dev', '--tmpfs', '/run',
                   '--ro-bind', '/run/systemd', '/run/systemd', '--ro-bind', '/run/dbus', '/run/dbus',
                   '--bind', str(folder), '/run/lowlatd', binary, '--synth', '--stun', '127.0.0.1:9',
                   '--no-host-mute', '--max-guests', '2']
        env = dict(os.environ, KESSEL_SESSION='isolated-fixture', LOWLAT_STUN='127.0.0.1:9',
                   KESSEL_WS_SERVER=f'ws://127.0.0.1:{signaling.listener.getsockname()[1]}')
        with (folder / 'host.log').open('w') as log:
            host = subprocess.Popen(command, env=env, stdout=log, stderr=log, start_new_session=True)
            try:
                assert signaling.ready.wait(10), (folder / 'host.log').read_text()
                tray = Tray(folder / 'session')
                tray.state(lambda state: True)
                signaling.offer('waiting')
                request = tray.state(lambda s: s.get('approval'))['approval']
                signaling.silent()
                # Wrong/replayed request IDs cannot release a waiting offer.
                tray.decide({'id': request['id'] - 1}, True)
                signaling.silent()
                signaling.offer('busy')
                signaling.answer('busy', False)
                tray.decide(request, False)
                signaling.answer('waiting', False)
                print('Untrusted offers wait; stale consent and overlapping requests cannot admit a guest; rejection has no credentials', flush=True)

                signaling.offer('accepted', permissions={"keyboard": False, "mouse": True, "gamepad": False})
                current = tray.state(lambda s: s.get('approval') and s['approval']['id'] != request['id'])['approval']
                tray.decide(request, True)
                signaling.silent()
                tray.decide(current, True)
                signaling.answer('accepted', True)
                state = tray.state(lambda s: bool(s.get('guests')))
                guest = state['guests'][0]
                assert (guest['gamepad'], guest['keyboard'], guest['mouse']) == (False, False, True)
                for device, field in [(0, 'gamepad'), (1, 'keyboard'), (2, 'mouse')]:
                    frame(tray.sock, {'permission': {'guest': guest['id'], 'device': device}})
                    changed = tray.state(lambda s: s.get('guests') and s['guests'][0][field] != guest[field])
                    guest = changed['guests'][0]
                assert (guest['gamepad'], guest['keyboard'], guest['mouse']) == (True, True, False)
                signaling.send('offer_cancel_relay', {'attempt_id': 'accepted'})
                tray.state(lambda s: not s.get('guests'))
                print('Consent admits only its own request; Parsec input permissions are preserved; all three session controls update independently', flush=True)

                for attempt, trusted, owner in [('saved-trust', True, False), ('owner', False, True)]:
                    signaling.offer(attempt, trusted=trusted, owner=owner)
                    signaling.answer(attempt, True)
                    state = tray.state(lambda s: bool(s.get('guests')))
                    assert not state.get('approval')
                    signaling.send('offer_cancel_relay', {'attempt_id': attempt})
                    tray.state(lambda s: not s.get('guests'))
                print('Saved no-approval permission and machine ownership connect without a prompt', flush=True)

                signaling.offer('cancelled')
                old = tray.state(lambda s: bool(s.get('approval')))['approval']
                signaling.send('offer_cancel_relay', {'attempt_id': 'cancelled'})
                tray.state(lambda s: not s.get('approval'))
                tray.decide(old, True)
                signaling.silent()
                signaling.offer('expire')
                tray.state(lambda s: bool(s.get('approval')))
                signaling.answer('expire', False, timeout=33)
                print('Cancellation invalidates consent; unanswered requests are refused after 30 seconds', flush=True)

                signaling.offer('lost-tray')
                tray.state(lambda s: bool(s.get('approval')))
                tray.close()
                signaling.answer('lost-tray', False)
                signaling.offer('no-tray')
                signaling.answer('no-tray', False)
                print('Missing indicator refuses pending and new untrusted connections', flush=True)
            except Exception:
                print((folder / 'host.log').read_text()[-6000:])
                raise
            finally:
                os.killpg(host.pid, signal.SIGTERM)
                host.wait(timeout=10)
                signaling.listener.close()


if __name__ == '__main__':
    main()
