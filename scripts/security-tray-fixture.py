"""Consent dialog and live permission UI checks inside the private GNOME probe."""
import json
import queue
import socket
import struct
import threading
import time


def exact(sock, count):
    value = b''
    while len(value) < count:
        more = sock.recv(count - len(value))
        if not more:
            raise EOFError()
        value += more
    return value


class Fixture:
    def __init__(self):
        self.listener = socket.socket(socket.AF_UNIX)
        self.listener.bind('/run/lowlatd/session')
        self.listener.listen()
        self.requests = queue.Queue()
        self.ready = threading.Event()
        def reader():
            self.sock, _ = self.listener.accept()
            self.receive()
            self.ready.set()
            try:
                while True:
                    self.requests.put(self.receive())
            except (OSError, EOFError):
                pass
        threading.Thread(target=reader, daemon=True).start()

    def receive(self):
        size = struct.unpack('<I', exact(self.sock, 4))[0]
        return json.loads(exact(self.sock, size))

    def send(self, state):
        assert self.ready.wait(5)
        data = json.dumps({'state': state}).encode()
        self.sock.sendall(struct.pack('<I', len(data)) + data)

    def check(self, evaluate, icon):
        state = {'guests': [{'id': 1, 'name': 'Fixture guest', 'connected': True,
                             'gamepad': True, 'keyboard': False, 'mouse': True}]}
        evaluate(f"Main.overview.hide(); ({icon}).menu.open(false); true")
        self.send(state)
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            labels = evaluate(f"({icon}).menu._getMenuItems().map(i => i.label?.text || '')")
            if 'Guests (1)' in labels:
                break
            time.sleep(.1)
        assert 'Guests (1)' in labels, labels
        guests = f"({icon}).menu._getMenuItems().find(i => i.label?.text === 'Guests (1)')"
        controls = f"({guests}).menu._getMenuItems()[0]"
        evaluate(f"Main.overview.hide(); ({icon}).menu.open(false); true")
        evaluate(f"({guests}).menu.open(false); true")
        evaluate(f"({controls}).menu.open(false); true")
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            labels = evaluate(f"({controls}).menu._getMenuItems().map(i => i.label?.text || '')")
            if labels and labels[0] == 'Gamepad':
                break
            time.sleep(.1)
        assert labels == ['Gamepad', 'Keyboard', 'Mouse', 'Kick Guest#1 Fixture guest'], labels
        for device, field in [(0, 'gamepad'), (1, 'keyboard'), (2, 'mouse')]:
            evaluate(f"({icon}).menu.open(false); ({guests}).menu.open(false); ({controls}).menu.open(false); true")
            evaluate(f"lowlatProbeActivate(({controls}).menu._getMenuItems()[{device}]); true")
            assert self.requests.get(timeout=5) == {'permission': {'guest': 1, 'device': device}}
            state['guests'][0][field] = not state['guests'][0][field]
            self.send(state)
            time.sleep(.2)
        print('Rendered GNOME guest menu has Gamepad, Keyboard, Mouse and Kick; all three controls send the correct session action', flush=True)
        evaluate(f"({icon}).menu.close(false); true")
        for number, allow in [(9001, False), (9002, True)]:
            state['approval'] = {'id': number, 'label': 'Fixture guest #123'}
            self.send(state)
            window = "global.get_window_actors().find(a => a.meta_window.get_title() === 'Lowlat — Connection request')"
            deadline = time.monotonic() + 10
            while time.monotonic() < deadline:
                if evaluate(f"Boolean({window})"):
                    break
                time.sleep(.1)
            else:
                raise AssertionError('Consent dialog did not appear')
            evaluate(f"Main.overview.hide(); ({window}).meta_window.activate(global.get_current_time()); true")
            time.sleep(1)
            # Default is Reject; Tab selects the other explicit response.
            if allow:
                evaluate("lowlatProbeKey(0xff09); true")
                time.sleep(.15)
            evaluate("lowlatProbeKey(0xff0d); true")
            result = self.requests.get(timeout=5)
            assert result == {'approval': {'id': number, 'allow': allow}}, result
            state.pop('approval')
            self.send(state)
            time.sleep(.3)
        print('Real consent dialog defaults to Reject; explicit Allow once sends approval bound to its request', flush=True)
        # A cancelled request removes an open dialog without a decision.
        state['approval'] = {'id': 9003, 'label': 'Cancelled request'}
        self.send(state)
        time.sleep(.8)
        state.pop('approval')
        self.send(state)
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline and evaluate(f"Boolean({window})"):
            time.sleep(.1)
        assert not evaluate(f"Boolean({window})")
        assert self.requests.empty()
        print('Cancelled requests close their consent dialogs without approving', flush=True)
