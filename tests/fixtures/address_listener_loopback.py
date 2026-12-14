"""Disposable cross-language protocol fixture, never used in production."""
from pathlib import Path
import os
import sys

root = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(root / 'network'), str(root / 'server')]
from address_challenge import AddressChallenge, sign_host_identity, verify_signature
from address_listener import AddressServer


class LoopbackChallenge(AddressChallenge):
    @staticmethod
    def _peer(address):
        if address != '127.0.0.1':
            raise ValueError('Expected test loopback')
        return address


key = sys.argv[1]
challenge = LoopbackChallenge(lambda value: value == key, verify_signature)
host_identity = (lambda nonce: sign_host_identity(nonce, path=sys.argv[2], owner_uid=os.getuid())) if len(sys.argv) > 2 else None
with AddressServer(('127.0.0.1', 0), challenge, lambda peer: peer == '127.0.0.1',
                   lambda peer, key: None, host_identity=host_identity) as server:
    print(server.server_address[1], flush=True)
    server.serve_forever()
