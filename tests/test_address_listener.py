import json
from pathlib import Path
import socket
import sys
import threading
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'network'))
from address_listener import AddressServer, RequestLimiter


class FakeChallenge:
    def __init__(self):
        self.calls = []

    def issue(self, peer, key):
        self.calls.append((peer, key))
        return 'token', 'message'

    def prove(self, peer, token, signature):
        self.calls.append((peer, token, signature))
        return peer, 'confirmed-key'


class AddressListenerTest(unittest.TestCase):
    def test_rate_limits_per_address_globally_and_expires(self):
        clock = [0]
        limiter = RequestLimiter(clock=lambda: clock[0], window=10, per_peer=2, total=3, peers=2)
        self.assertTrue(limiter.allow('a'))
        self.assertTrue(limiter.allow('a'))
        self.assertFalse(limiter.allow('a'))
        self.assertTrue(limiter.allow('b'))
        self.assertFalse(limiter.allow('c'))
        clock[0] = 10
        self.assertTrue(limiter.allow('c'))

    def test_socket_peer_not_caller_supplied_address_controls_policy(self):
        challenge, applied = FakeChallenge(), []
        server = AddressServer(('127.0.0.1', 0), challenge, lambda _: True,
                               lambda peer, key: applied.append((peer, key)))
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        def request(data):
            with socket.create_connection(server.server_address, timeout=2) as client:
                client.sendall(data + b'\n')
                with client.makefile('rb') as stream:
                    return json.loads(stream.readline())
        data = {'action': 'prove', 'token': 't', 'signature': 's', 'peer': '192.168.1.9'}
        self.assertEqual(request(json.dumps(data).encode()), {'error': 'Request rejected'})
        self.assertEqual(applied, [])
        del data['peer']
        self.assertEqual(request(json.dumps(data).encode()), {'ok': True})
        self.assertEqual(applied, [('127.0.0.1', 'confirmed-key')])
        self.assertEqual(request(b'x' * 2049), {'error': 'Request rejected'})

    def test_nonlocal_peer_never_reaches_challenge_or_policy(self):
        challenge, applied = FakeChallenge(), []
        server = AddressServer(('127.0.0.1', 0), challenge, lambda _: False,
                               lambda peer, key: applied.append((peer, key)))
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        with socket.create_connection(server.server_address, timeout=2) as client:
            client.sendall(b'{"action":"challenge","key":"x"}\n')
            with client.makefile('rb') as stream:
                self.assertEqual(json.loads(stream.readline()), {'error': 'Request rejected'})
        self.assertEqual(challenge.calls, [])
        self.assertEqual(applied, [])
