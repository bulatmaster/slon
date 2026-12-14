"""Disposable Android-emulator recovery fixture; never modifies system policy.

The emulator NAT rewrites the phone's source to loopback. This fixture maps
that known test source back to the emulator's address for proof validation,
and starts an isolated sshd after a valid proof instead of changing nftables.
"""
import signal
import os
import socket
import subprocess
import sys
import time
from pathlib import Path

root = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(root / 'network'))
from address_challenge import AddressChallenge, sign_host_identity, verify_signature
from address_listener import AddressServer

public_file, config, ssh_log, marker, emulator_ip, port, ssh_port = sys.argv[1:8]
host_key = sys.argv[8] if len(sys.argv) > 8 else None
public = ' '.join(Path(public_file).read_text().split()[:2])
port, ssh_port = int(port), int(ssh_port)
child = None
stopping = False


class EmulatorChallenge(AddressChallenge):
    @staticmethod
    def _peer(address):
        if address != '127.0.0.1':
            raise ValueError('Expected emulator NAT loopback')
        return emulator_ip

    def issue(self, address, key):
        print('Fixture received challenge request.', flush=True)
        try:
            return super().issue(address, key)
        except Exception as error:
            print('Fixture challenge rejected:', type(error).__name__, flush=True)
            raise

    def prove(self, address, token, signature):
        print('Fixture received proof request.', flush=True)
        try:
            return super().prove(address, token, signature)
        except Exception as error:
            print('Fixture proof rejected:', type(error).__name__, flush=True)
            raise


def open_ssh(peer, key):
    global child
    if peer != emulator_ip or key != public or child is not None:
        raise ValueError('Unexpected recovery')
    print('Fixture accepted signed proof.', flush=True)
    with open(ssh_log, 'a') as log:
        child = subprocess.Popen(['/usr/bin/sshd', '-D', '-e', '-f', config],
                                 stdout=log, stderr=subprocess.STDOUT)
    deadline = time.monotonic() + 3
    while time.monotonic() < deadline:
        if child.poll() is not None:
            raise RuntimeError('Test sshd exited')
        with socket.socket() as probe:
            if probe.connect_ex(('127.0.0.1', ssh_port)) == 0:
                Path(marker).write_text('verified')
                return
        time.sleep(.05)
    raise TimeoutError('Test sshd did not start')


def stop(*_):
    global stopping
    stopping = True


signal.signal(signal.SIGTERM, stop)
signal.signal(signal.SIGINT, stop)
try:
    challenge = EmulatorChallenge(lambda key: key == public, verify_signature)
    def sign_identity(nonce):
        signature = sign_host_identity(nonce, path=host_key, owner_uid=os.getuid())
        Path(marker + '.identity').write_text('signed')
        return signature
    host_identity = sign_identity if host_key else None
    with AddressServer(('127.0.0.1', port), challenge,
                       lambda peer: peer == '127.0.0.1', open_ssh, host_identity=host_identity) as server:
        server.timeout = .5
        while not stopping:
            server.handle_request()
finally:
    if child is not None and child.poll() is None:
        child.terminate()
        child.wait(timeout=10)
