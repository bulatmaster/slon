from pathlib import Path
import tempfile
import unittest
from server.session_auth import authorized, phone_route, authenticated_device
from server.devices import DeviceRegistry
from server.relay_config import DEFAULT
from test_device_relay import key, ROUTE


class SessionAuthTest(unittest.TestCase):
    def test_revoked_key_ends_only_its_session(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            first, second, keys = root / 'first', root / 'second', root / 'keys'
            first.write_text('publickey ssh-ed25519 KEY1\n')
            second.write_text('publickey ssh-ed25519 KEY2\n')
            keys.write_text('ssh-ed25519 KEY1 phone-one\nssh-ed25519 KEY2 phone-two\n')
            self.assertTrue(authorized(first, keys))
            self.assertTrue(authorized(second, keys))
            keys.write_text('ssh-ed25519 KEY2 phone-two\n')
            self.assertFalse(authorized(first, keys))
            self.assertTrue(authorized(second, keys))

    def test_missing_and_unrecognized_credentials_fail_closed(self):
        with tempfile.TemporaryDirectory() as directory:
            auth = Path(directory) / 'auth'
            auth.write_text('password\n')
            self.assertFalse(authorized(auth, Path(directory) / 'keys'))
            self.assertFalse(authorized(Path(directory) / 'missing', Path(directory) / 'keys'))

    def test_only_authenticated_device_receives_its_route(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            registry = DeviceRegistry(root / 'devices')
            first = registry.add('Phone 1', key(1))
            second = registry.add('Phone 2', key(2))
            registry.set_route(first['id'], DEFAULT, ROUTE)
            auth = root / 'auth'
            auth.write_text('publickey ' + key(1) + '\n')
            self.assertEqual(phone_route(registry, auth), ROUTE)
            self.assertEqual(authenticated_device(registry, auth)['id'], first['id'])
            auth.write_text('publickey ' + key(2) + '\n')
            self.assertIsNone(phone_route(registry, auth))
            self.assertIsNone(phone_route(registry, root / 'missing'))
            registry.add('Pending', key(3), provisional=True)
            auth.write_text('publickey ' + key(3) + '\n')
            self.assertIsNone(authenticated_device(registry, auth))


if __name__ == '__main__':
    unittest.main()
