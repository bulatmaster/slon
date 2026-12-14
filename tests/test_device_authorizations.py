import base64
from pathlib import Path
import tempfile
import unittest
from network.device_authorizations import AuthorizedDevices


def key(n):
    return 'ssh-ed25519 ' + base64.b64encode(b'\0\0\0\x0bssh-ed25519\0\0\0\x20' + bytes([n]) * 32).decode()


class AuthorizedDevicesTest(unittest.TestCase):
    def test_add_and_remove_preserves_other_entries(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'authorized_keys'
            original = '# User entry\n' + key(1) + ' existing\n'
            path.write_text(original)
            devices = AuthorizedDevices(path)
            devices.add('1' * 32, key(2))
            devices.add('2' * 32, key(3))
            devices.add('1' * 32, key(2))
            with self.assertRaises(ValueError):
                devices.add('3' * 32, key(1))
            devices.remove('1' * 32)
            self.assertEqual(path.read_text(), original + key(3) + ' slon-device-' + '2' * 32 + '\n')

    def test_bad_values_and_symlink_are_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'keys'
            devices = AuthorizedDevices(path)
            for device_id, public_key in [('bad', key(1)), ('1' * 32, key(1) + '\nextra')]:
                with self.assertRaises(ValueError):
                    devices.add(device_id, public_key)
            target = Path(directory) / 'target'
            target.write_text('safe')
            path.symlink_to(target)
            with self.assertRaises(ValueError):
                devices.add('1' * 32, key(1))
            self.assertEqual(target.read_text(), 'safe')

    def test_provisional_key_is_atomically_promoted_or_removed(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'keys'
            devices = AuthorizedDevices(path)
            device_id = '4' * 32
            devices.add(device_id, key(4), provisional=True)
            self.assertIn('slon-pending-' + device_id, path.read_text())
            devices.commit(device_id)
            devices.commit(device_id)
            self.assertIn('slon-device-' + device_id, path.read_text())
            self.assertNotIn('slon-pending-', path.read_text())
            devices.remove(device_id)
            self.assertEqual(path.read_text(), '')


if __name__ == '__main__':
    unittest.main()
