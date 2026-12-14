import base64
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'network'), str(ROOT / 'server')]
from address_challenge import AddressChallenge, confirmed_key, sign_host_identity, verify_signature


class AddressChallengeTest(unittest.TestCase):
    def test_host_identity_signs_fixed_challenge_with_real_ssh_host_key(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            private = root / 'host'
            subprocess.run(['ssh-keygen', '-q', '-t', 'ed25519', '-N', '', '-f', str(private)],
                           check=True, capture_output=True)
            nonce = base64.urlsafe_b64encode(bytes(range(32))).decode().rstrip('=')
            armored = sign_host_identity(nonce, path=private, owner_uid=os.getuid())
            signature = root / 'proof.sig'
            signature.write_text(armored)
            allowed = root / 'allowed'
            allowed.write_text('host ' + private.with_suffix('.pub').read_text())
            verify = ['ssh-keygen', '-Y', 'verify', '-f', str(allowed), '-I', 'host',
                      '-n', 'slon-host-identity-v1', '-s', str(signature)]
            payload = b'SLON host identity v1\0' + bytes(range(32))
            self.assertEqual(subprocess.run(verify, input=payload, capture_output=True).returncode, 0)
            self.assertNotEqual(subprocess.run(verify, input=payload + b'x', capture_output=True).returncode, 0)
            for bad in ('A' * 42, 'A' * 42 + '!', 'B' * 43):
                with self.assertRaises(ValueError):
                    sign_host_identity(bad, path=private, owner_uid=os.getuid())
            private.chmod(0o644)
            with self.assertRaisesRegex(ValueError, 'Unsafe host key'):
                sign_host_identity(nonce, path=private, owner_uid=os.getuid())
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.private = self.root / 'private.pem'
        subprocess.run(['openssl', 'genpkey', '-algorithm', 'ED25519', '-out', str(self.private)],
                       check=True, capture_output=True)
        der = subprocess.run(['openssl', 'pkey', '-in', str(self.private), '-pubout', '-outform', 'DER'],
                             check=True, capture_output=True).stdout
        wire = b'\0\0\0\x0bssh-ed25519\0\0\0\x20' + der[-32:]
        self.key = 'ssh-ed25519 ' + base64.b64encode(wire).decode()
        self.allowed = {self.key}
        self.now = 100
        self.challenge = AddressChallenge(self.allowed.__contains__, verify_signature, clock=lambda: self.now)

    def sign(self, encoded):
        message = base64.urlsafe_b64decode(encoded + '=' * (-len(encoded) % 4))
        path = self.root / 'message'
        path.write_bytes(message)
        signature = subprocess.run(['openssl', 'pkeyutl', '-sign', '-inkey', str(self.private),
                                    '-rawin', '-in', str(path)], check=True, capture_output=True).stdout
        return base64.urlsafe_b64encode(signature).decode().rstrip('=')

    def test_real_signature_is_bound_to_peer_and_single_use(self):
        token, message = self.challenge.issue('192.168.1.4', self.key)
        signature = self.sign(message)
        self.assertEqual(self.challenge.prove('192.168.1.4', token, signature), ('192.168.1.4', self.key))
        with self.assertRaises(ValueError):
            self.challenge.prove('192.168.1.4', token, signature)
        token, message = self.challenge.issue('192.168.1.4', self.key)
        with self.assertRaises(ValueError):
            self.challenge.prove('192.168.1.5', token, self.sign(message))
        with self.assertRaises(ValueError):
            self.challenge.prove('192.168.1.4', token, self.sign(message))

    def test_revocation_expiration_and_bad_signature_fail_closed(self):
        token, message = self.challenge.issue('192.168.1.4', self.key)
        self.allowed.clear()
        with self.assertRaises(ValueError):
            self.challenge.prove('192.168.1.4', token, self.sign(message))
        self.allowed.add(self.key)
        token, message = self.challenge.issue('192.168.1.4', self.key)
        self.now += 20
        with self.assertRaises(ValueError):
            self.challenge.prove('192.168.1.4', token, self.sign(message))
        token, message = self.challenge.issue('192.168.1.4', self.key)
        with self.assertRaises(ValueError):
            self.challenge.prove('192.168.1.4', token, 'A' * 86)

    def test_pending_challenges_are_bounded_and_invalid_peers_rejected(self):
        challenge = AddressChallenge(self.allowed.__contains__, verify_signature,
                                     clock=lambda: self.now, capacity=1)
        challenge.issue('192.168.1.4', self.key)
        with self.assertRaises(ValueError):
            challenge.issue('192.168.1.5', self.key)
        self.now += 21
        challenge.issue('192.168.1.5', self.key)
        for peer in ('127.0.0.1', '0.0.0.0', '::1', '224.0.0.1'):
            with self.assertRaises(ValueError):
                challenge.issue(peer, self.key)

    def test_only_unique_confirmed_keys_in_a_protected_file_are_accepted(self):
        path = self.root / 'authorized'
        path.write_text(self.key + ' slon-pending-' + 'a' * 32 + '\n')
        self.assertFalse(confirmed_key(path, self.key))
        path.write_text(self.key + ' slon-device-' + 'a' * 32 + '\n')
        self.assertTrue(confirmed_key(path, self.key))
        with path.open('a') as stream:
            stream.write(self.key + ' slon-device-' + 'b' * 32 + '\n')
        self.assertFalse(confirmed_key(path, self.key))
        os.chmod(path, 0o666)
        with self.assertRaises(ValueError):
            confirmed_key(path, self.key)
        link = self.root / 'link'
        link.symlink_to(path)
        with self.assertRaises(OSError):
            confirmed_key(link, self.key)


if __name__ == '__main__':
    unittest.main()
