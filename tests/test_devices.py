import base64
import concurrent.futures
import os
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from server.devices import DeviceRegistry, parse_key


def key(byte):
    blob = b'\x00\x00\x00\x0bssh-ed25519\x00\x00\x00\x20' + bytes([byte]) * 32
    return 'ssh-ed25519 ' + base64.b64encode(blob).decode()


class RegistryTest(unittest.TestCase):
    def test_registration_rename_and_independent_removal(self):
        with tempfile.TemporaryDirectory() as directory:
            registry = DeviceRegistry(Path(directory) / 'devices.json')
            first = registry.add('Phone', key(1))
            second = registry.add('Tablet', key(2))
            self.assertTrue(first['fingerprint'].startswith('SHA256:'))
            with self.assertRaises(ValueError):
                registry.add('Duplicate', key(1))
            registry.rename(first['id'], 'iPhone')
            registry.remove(second['id'])
            self.assertEqual([x['name'] for x in registry.list()], ['iPhone'])
            self.assertEqual(os.stat(registry.path).st_mode & 0o777, 0o600)

    def test_concurrent_additions_are_preserved(self):
        with tempfile.TemporaryDirectory() as directory:
            registry = DeviceRegistry(Path(directory) / 'devices.json')
            with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
                list(pool.map(lambda n: registry.add(str(n), key(n)), range(1, 21)))
            self.assertEqual(len(registry.list()), 20)

    def test_invalid_key_rejected(self):
        for value in ('ssh-ed25519 AAAA', 'command=bad ' + key(1), key(1) + '\nssh-ed25519 AAAA'):
            with self.assertRaises(ValueError):
                parse_key(value)

    def test_device_cli_renames_only_the_selected_device(self):
        with tempfile.TemporaryDirectory() as directory:
            registry = DeviceRegistry(Path(directory) / '.local/state/slon/devices.json')
            phone = registry.add('Phone', key(1))
            registry.add('Tablet', key(2))
            cli = Path(__file__).resolve().parents[1] / 'server/device_cli.py'
            env = {**os.environ, 'HOME': directory}
            result = subprocess.run([sys.executable, str(cli), 'rename', phone['id'], 'iPhone'],
                                    capture_output=True, text=True, env=env, check=True)
            self.assertEqual(json.loads(result.stdout)['name'], 'iPhone')
            self.assertEqual([item['name'] for item in registry.list()], ['iPhone', 'Tablet'])
            result = subprocess.run([sys.executable, str(cli), 'rename', phone['id'], '   '],
                                    capture_output=True, text=True, env=env)
            self.assertNotEqual(result.returncode, 0)
            self.assertEqual(registry.list()[0]['name'], 'iPhone')


if __name__ == '__main__':
    unittest.main()
