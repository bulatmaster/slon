"""Bounded local TCP protocol for an already paired phone to prove its key.

This module provides no service entry point and is not installed yet. The
caller supplies a trusted local-subnet predicate and a policy callback that
rechecks the key under the system lock before changing the firewall.
"""
import json
import socketserver
import threading
import time

MAX_REQUEST = 2048


class RequestLimiter:
    def __init__(self, *, clock=time.monotonic, window=60, per_peer=20, total=100, peers=256):
        self.clock, self.window, self.per_peer, self.total, self.peers = clock, window, per_peer, total, peers
        self.history = {}
        self.lock = threading.Lock()

    def allow(self, peer):
        with self.lock:
            now = self.clock()
            self.history = {key: [t for t in values if now - t < self.window]
                            for key, values in self.history.items()}
            self.history = {key: values for key, values in self.history.items() if values}
            if (sum(map(len, self.history.values())) >= self.total or
                (peer not in self.history and len(self.history) >= self.peers) or
                    len(self.history.get(peer, ())) >= self.per_peer):
                return False
            self.history.setdefault(peer, []).append(now)
            return True


class AddressServer(socketserver.TCPServer):
    allow_reuse_address = True
    request_queue_size = 16

    def __init__(self, address, challenge, is_local, apply, *, limiter=None, host_identity=None):
        self.challenge, self.is_local, self.apply = challenge, is_local, apply
        self.host_identity = host_identity
        self.limiter = limiter or RequestLimiter()
        super().__init__(address, AddressHandler)


class AddressHandler(socketserver.StreamRequestHandler):
    def setup(self):
        super().setup()
        self.connection.settimeout(2)

    def handle(self):
        peer = self.client_address[0]
        try:
            if not self.server.limiter.allow(peer) or not self.server.is_local(peer):
                raise ValueError('Request denied')
            line = self.rfile.readline(MAX_REQUEST + 1)
            if len(line) > MAX_REQUEST or not line.endswith(b'\n'):
                raise ValueError('Invalid request')
            request = json.loads(line)
            if not isinstance(request, dict):
                raise ValueError('Invalid request')
            if request.get('action') == 'identity' and set(request) == {'action', 'nonce'} and self.server.host_identity:
                response = {'signature': self.server.host_identity(request['nonce'])}
            elif request.get('action') == 'challenge' and set(request) == {'action', 'key'}:
                token, message = self.server.challenge.issue(peer, request['key'])
                response = {'token': token, 'message': message}
            elif request.get('action') == 'prove' and set(request) == {'action', 'token', 'signature'}:
                verified_peer, key = self.server.challenge.prove(peer, request['token'], request['signature'])
                self.server.apply(verified_peer, key)
                response = {'ok': True}
            else:
                raise ValueError('Invalid request')
        except Exception:
            # Do not expose authorization state, commands or OS details.
            response = {'error': 'Request rejected'}
        try:
            self.wfile.write(json.dumps(response, separators=(',', ':')).encode() + b'\n')
        except OSError:
            pass
