import base64
import hashlib
import http.client
import json
from pathlib import Path
import ssl
import subprocess
import tempfile
import unittest
from server.pairing_server import PairingEndpoint


def encoded(data):
    return base64.urlsafe_b64encode(data).decode().rstrip('=')


class PairingEndpointTest(unittest.TestCase):
    def test_tls_pairing_and_approval(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)
            cert, key = path / 'cert.pem', path / 'cert.key'
            subprocess.run(['openssl', 'req', '-x509', '-newkey', 'ed25519', '-nodes', '-days', '1',
                            '-keyout', str(key), '-out', str(cert), '-subj', '/CN=SLON'],
                           check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            subprocess.run(['openssl', 'genpkey', '-algorithm', 'ED25519', '-out', str(path / 'device')], check=True)
            pub = subprocess.check_output(['openssl', 'pkey', '-in', str(path / 'device'), '-pubout', '-outform', 'DER'])
            wire = b'\0\0\0\x0bssh-ed25519\0\0\0\x20' + pub[-32:]
            public_key = 'ssh-ed25519 ' + base64.b64encode(wire).decode()
            events = []
            endpoint = PairingEndpoint('127.0.0.1', str(cert), str(key), events=events.append)
            port = endpoint.start()
            expected = hashlib.sha256(ssl.PEM_cert_to_DER_cert(cert.read_text())).digest()
            def post(url, payload):
                ctx = ssl._create_unverified_context()
                connection = http.client.HTTPSConnection('127.0.0.1', port, context=ctx, timeout=3)
                connection.connect()
                self.assertEqual(hashlib.sha256(connection.sock.getpeercert(binary_form=True)).digest(), expected)
                connection.request('POST', url, json.dumps(payload), {'Content-Type': 'application/json'})
                response = connection.getresponse()
                data = json.loads(response.read())
                connection.close()
                return response.status, data
            try:
                secret = endpoint.invitation.secret
                status, result = post('/begin', {'secret': secret, 'name': 'phone', 'public_key': public_key})
                self.assertEqual(status, 200)
                challenge = result['challenge']
                (path / 'challenge').write_bytes(base64.urlsafe_b64decode(challenge + '=' * (-len(challenge) % 4)))
                signature = subprocess.check_output(['openssl', 'pkeyutl', '-sign', '-inkey', str(path / 'device'), '-rawin', '-in', str(path / 'challenge')])
                status, proof = post('/prove', {'secret': secret, 'signature': encoded(signature)})
                self.assertEqual(status, 200)
                self.assertEqual(proof['code'], events[0]['code'])
                self.assertEqual(post('/result', {'secret': secret})[1], {'pending': True})
                endpoint.approve()
                endpoint.finish({'host': '127.0.0.1'})
                self.assertEqual(post('/result', {'secret': secret})[1]['profile']['host'], '127.0.0.1')
                self.assertEqual(post('/result', {'secret': secret})[1]['profile']['host'], '127.0.0.1')
                self.assertEqual(post('/ack', {'secret': secret})[1], {'ok': True})
                self.assertEqual(post('/cancel', {'secret': secret})[1], {'cancelled': False, 'committed': True})
                self.assertEqual(post('/result', {'secret': secret})[0], 400)
            finally:
                endpoint.close()

    def test_cancel_is_authenticated_idempotent_and_blocks_ack(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)
            cert, key = path / 'cert.pem', path / 'cert.key'
            subprocess.run(['openssl', 'req', '-x509', '-newkey', 'ed25519', '-nodes', '-days', '1',
                            '-keyout', str(key), '-out', str(cert), '-subj', '/CN=SLON'],
                           check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            events = []
            endpoint = PairingEndpoint('127.0.0.1', str(cert), str(key), events=events.append)
            try:
                secret = endpoint.invitation.secret
                public = 'ssh-ed25519 ' + base64.b64encode(b'\0\0\0\x0bssh-ed25519\0\0\0\x20' + b'x'*32).decode()
                endpoint.invitation._verifier = lambda *_: True
                endpoint.request('/begin', {'secret': secret, 'name': 'phone', 'public_key': public}, '127.0.0.1')
                endpoint.request('/prove', {'secret': secret, 'signature': encoded(b'x'*64)}, '127.0.0.1')
                with self.assertRaises(ValueError):
                    endpoint.request('/cancel', {'secret': 'bad'}, '127.0.0.1')
                result = endpoint.request('/cancel', {'secret': secret}, '127.0.0.1')
                self.assertEqual(result, {'cancelled': True, 'committed': False})
                self.assertEqual(endpoint.request('/cancel', {'secret': secret}, '127.0.0.1'), result)
                self.assertEqual([event['event'] for event in events], ['approval', 'cancelled'])
                with self.assertRaises(ValueError):
                    endpoint.request('/ack', {'secret': secret}, '127.0.0.1')
            finally:
                endpoint.server.server_close()

    def test_failed_cleanup_never_acknowledges_cancellation(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)
            cert, key = path / 'cert.pem', path / 'cert.key'
            subprocess.run(['openssl', 'req', '-x509', '-newkey', 'ed25519', '-nodes', '-days', '1',
                            '-keyout', str(key), '-out', str(cert), '-subj', '/CN=SLON'],
                           check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            failures = [True]
            def on_event(event):
                if event['event'] == 'cancelled' and failures.pop(0):
                    raise ValueError('cleanup failed')
            endpoint = PairingEndpoint('127.0.0.1', str(cert), str(key), events=on_event)
            try:
                secret = endpoint.invitation.secret
                public = 'ssh-ed25519 ' + base64.b64encode(b'\0\0\0\x0bssh-ed25519\0\0\0\x20' + b'x'*32).decode()
                endpoint.invitation._verifier = lambda *_: True
                endpoint.request('/begin', {'secret': secret, 'name': 'phone', 'public_key': public}, '127.0.0.1')
                endpoint.request('/prove', {'secret': secret, 'signature': encoded(b'x'*64)}, '127.0.0.1')
                with self.assertRaisesRegex(ValueError, 'cleanup failed'):
                    endpoint.request('/cancel', {'secret': secret}, '127.0.0.1')
                self.assertFalse(endpoint.cancelled)
                failures.append(False)
                self.assertEqual(endpoint.request('/cancel', {'secret': secret}, '127.0.0.1'),
                                 {'cancelled': True, 'committed': False})
            finally:
                endpoint.server.server_close()


if __name__ == '__main__':
    unittest.main()
