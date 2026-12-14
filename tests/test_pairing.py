import base64
import subprocess
import tempfile
import threading
import unittest
from pathlib import Path

from server.pairing import Invitation, PairingError, verify_ed25519


def encoded(data):
    return base64.urlsafe_b64encode(data).decode().rstrip('=')


class PairingTest(unittest.TestCase):
    def test_real_signature_approval_and_single_use(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)
            subprocess.run(['openssl', 'genpkey', '-algorithm', 'ED25519', '-out', str(path / 'private')], check=True)
            public = subprocess.check_output(['openssl', 'pkey', '-in', str(path / 'private'), '-pubout', '-outform', 'DER'])
            wire = b'\0\0\0\x0bssh-ed25519\0\0\0\x20' + public[-32:]
            key = 'ssh-ed25519 ' + base64.b64encode(wire).decode()
            invitation = Invitation()
            challenge = invitation.begin(invitation.secret, 'iPhone', key)['challenge']
            (path / 'challenge').write_bytes(base64.urlsafe_b64decode(challenge + '=' * (-len(challenge) % 4)))
            signature = subprocess.check_output(['openssl', 'pkeyutl', '-sign', '-inkey', str(path / 'private'), '-rawin', '-in', str(path / 'challenge')])
            self.assertTrue(verify_ed25519(key, (path / 'challenge').read_bytes(), signature))
            with self.assertRaises(PairingError):
                invitation.complete(invitation.secret)
            proof = invitation.prove(invitation.secret, encoded(signature))
            self.assertRegex(proof['code'], r'^\d{6}$')
            self.assertEqual(invitation.approve()['public_key'], key)
            invitation.complete(invitation.secret)
            with self.assertRaises(PairingError):
                invitation.complete(invitation.secret)

    def test_expiry_bad_secret_and_invalid_proof(self):
        now = [0]
        key = 'ssh-ed25519 ' + base64.b64encode(b'\0\0\0\x0bssh-ed25519\0\0\0\x20' + b'x' * 32).decode()
        invitation = Invitation(clock=lambda: now[0], verifier=lambda *_: False)
        with self.assertRaises(PairingError):
            invitation.begin('wrong', 'Phone', key)
        invitation.begin(invitation.secret, 'Phone', key)
        with self.assertRaises(PairingError):
            invitation.prove(invitation.secret, encoded(b'x' * 64))
        with self.assertRaises(PairingError):
            invitation.approve()
        expired = Invitation(clock=lambda: now[0])
        now[0] = 121
        with self.assertRaises(PairingError):
            expired.begin(expired.secret, 'Phone', key)

    def test_two_devices_cannot_claim_same_invitation(self):
        key = 'ssh-ed25519 ' + base64.b64encode(b'\0\0\0\x0bssh-ed25519\0\0\0\x20' + b'x' * 32).decode()
        invitation = Invitation()
        outcomes = []
        def claim():
            try:
                invitation.begin(invitation.secret, 'Phone', key)
                outcomes.append('success')
            except PairingError:
                outcomes.append('rejected')
        threads = [threading.Thread(target=claim) for _ in range(2)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertCountEqual(outcomes, ['success', 'rejected'])


if __name__ == '__main__':
    unittest.main()
