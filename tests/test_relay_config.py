import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from server import relay_config
from server.relay_cleanup import PendingRelayRemovals, retry_pending
from server.devices import DeviceRegistry
from server import relay_manager
import base64
import hashlib


def key(n):
    return 'ssh-ed25519 ' + base64.b64encode(b'\0\0\0\x0bssh-ed25519\0\0\0\x20' + bytes([n]) * 32).decode()


class RelayConfigurationTest(unittest.TestCase):
    def test_device_snapshot_uses_new_credentials_only_for_same_pinned_endpoint(self):
        original = {**relay_config.DEFAULT, 'target': 'root@relay.example', 'port': 22,
                    'jump': '', 'fingerprint': 'SHA256:' + 'a' * 43, 'secretId': '1' * 32}
        latest = {**original, 'secretId': '2' * 32}
        with patch.object(relay_manager, 'current', return_value=latest):
            self.assertEqual(relay_manager.current_credentials_for(original)['secretId'], '2' * 32)
            for change in ({'target': 'root@other.example'}, {'port': 23}, {'remotePort': 22059},
                           {'fingerprint': 'SHA256:' + 'b' * 43}, {'fingerprint': ''}):
                self.assertEqual(relay_manager.current_credentials_for({**original, **change})['secretId'], '1' * 32)

    def test_credentials_remain_current_after_switching_to_another_relay(self):
        original = {**relay_config.DEFAULT, 'target': 'root@relay.example', 'port': 22,
                    'jump': '', 'fingerprint': 'SHA256:' + 'a' * 43, 'secretId': '1' * 32}
        newest = {**original, 'secretId': '2' * 32, 'serviceId': 'b' * 20}
        endpoint = f"{original['target']}:{original['port']}:{original['remotePort']}:{original['fingerprint']}"
        base = hashlib.sha256(endpoint.encode()).hexdigest()[:20]
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / '.config/slon/relays'
            root.mkdir(parents=True)
            (root / (base + '.active.json')).write_text(json.dumps({'serviceId': 'b' * 20}))
            (root / ('b' * 20 + '.json')).write_text(json.dumps(newest))
            with patch('server.relay_manager.Path.home', return_value=Path(directory)), \
                 patch.object(relay_manager, 'current', return_value={**original, 'target': 'root@other.example'}):
                self.assertEqual(relay_manager.current_credentials_for(original)['secretId'], '2' * 32)

    def test_existing_installations_keep_caravan_and_invalid_targets_fail(self):
        with tempfile.TemporaryDirectory() as directory:
            with patch.object(relay_config, 'LEGACY_UNIT', Path(directory) / 'absent'):
                self.assertIsNone(relay_config.load(Path(directory) / 'missing'))
            legacy = Path(directory) / 'legacy'
            legacy.touch()
            with patch.object(relay_config, 'LEGACY_UNIT', legacy):
                config = relay_config.load(Path(directory) / 'missing')
            self.assertEqual(config['target'], 'caravan')
            self.assertEqual(config['remotePort'], 22058)
            for change in ({'target': '-oProxyCommand=bad'}, {'target': 'a\ncommand'},
                           {'port': 0}, {'remotePort': 65536}, {'jump': 'bad host'}):
                with self.assertRaises(ValueError):
                    relay_config.validate({**config, **change})

    def test_pending_removal_keeps_original_server_after_switch(self):
        with tempfile.TemporaryDirectory() as directory:
            pending = PendingRelayRemovals(Path(directory) / 'pending.json')
            first = {**relay_config.DEFAULT, 'target': 'first.example'}
            second = {**relay_config.DEFAULT, 'target': 'second.example'}
            pending.add('a'*32, first)
            pending.add('a'*32, second)
            pending.remove('a'*32, second)
            self.assertEqual(pending.list(), [{'id': 'a'*32, 'relay': first, 'purpose': 'remove'}])
            with patch('server.relay_cleanup.PendingRelayRemovals', return_value=pending), \
                 patch('server.relay_manager.change_key') as change:
                retry_pending()
            change.assert_called_once_with('remove', 'a'*32, relay=first)
            self.assertEqual(pending.list(), [])

    def test_legacy_queue_is_removed_on_caravan(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'pending.json'
            path.write_text(json.dumps(['b'*32]))
            pending = PendingRelayRemovals(path)
            pending.remove('b'*32)
            self.assertEqual(pending.list(), [])

    def test_crash_recovery_preserves_committed_device_and_removes_cancelled_one(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            registry = DeviceRegistry(root / 'devices.json')
            pending = PendingRelayRemovals(root / 'pending.json')
            keys = root / 'authorized_keys'
            committed = registry.add('Phone', key(1), provisional=True)
            cancelled = registry.add('Cancelled', key(2), provisional=True)
            in_flight = registry.add('Still closing', key(3), provisional=True)
            for device in (committed, cancelled, in_flight):
                pending.add(device['id'], purpose='registration')
            keys.write_text(f"{key(1)} slon-device-{committed['id']}\n"
                            f"{key(3)} slon-pending-{in_flight['id']}\n")
            with patch('server.relay_manager.change_key') as change:
                retry_pending(registry=registry, pending=pending, key_file=keys)
            change.assert_called_once_with('remove', cancelled['id'], relay=relay_config.DEFAULT)
            remaining = {item['id']: item for item in registry.list()}
            self.assertIn(committed['id'], remaining)
            self.assertNotIn('provisional', remaining[committed['id']])
            self.assertNotIn(cancelled['id'], remaining)
            self.assertTrue(remaining[in_flight['id']]['provisional'])
            self.assertEqual([item['id'] for item in pending.list()], [in_flight['id']])

    def test_local_only_device_does_not_keep_failed_relay_authorization(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            registry = DeviceRegistry(root / 'devices.json')
            pending = PendingRelayRemovals(root / 'pending.json')
            keys = root / 'authorized_keys'
            device = registry.add('Phone', key(5))
            keys.write_text(f"{key(5)} slon-device-{device['id']}\n")
            pending.add(device['id'], purpose='registration')
            pending.add(device['id'], purpose='remove')
            with patch('server.relay_manager.change_key') as change:
                retry_pending(registry=registry, pending=pending, key_file=keys)
            change.assert_called_once_with('remove', device['id'], relay=relay_config.DEFAULT)
            self.assertEqual(len(registry.list()), 1)
            self.assertEqual(pending.list(), [])

    def test_unreadable_local_authorizations_do_not_remove_registered_device(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            registry = DeviceRegistry(root / 'devices.json')
            pending = PendingRelayRemovals(root / 'pending.json')
            device = registry.add('Phone', key(4), provisional=True)
            pending.add(device['id'])
            with patch('server.relay_manager.change_key') as change:
                retry_pending(registry=registry, pending=pending, key_file=root / 'missing')
            change.assert_not_called()
            self.assertEqual(len(registry.list()), 1)
            self.assertEqual(len(pending.list()), 1)

    def test_crash_before_queue_creation_removes_orphaned_provisional_record(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            registry = DeviceRegistry(root / 'devices.json')
            pending = PendingRelayRemovals(root / 'pending.json')
            registry.add('Phone', key(6), provisional=True)
            keys = root / 'authorized_keys'
            keys.write_text('')
            with patch('server.relay_manager.change_key') as change:
                retry_pending(registry=registry, pending=pending, key_file=keys)
            change.assert_not_called()
            self.assertEqual(registry.list(), [])

    def test_mismatched_registered_key_is_left_for_manual_recovery(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            registry = DeviceRegistry(root / 'devices.json')
            pending = PendingRelayRemovals(root / 'pending.json')
            device = registry.add('Phone', key(7), provisional=True)
            pending.add(device['id'], purpose='registration')
            keys = root / 'authorized_keys'
            keys.write_text(f"{key(8)} slon-device-{device['id']}\n")
            with patch('server.relay_manager.change_key') as change:
                retry_pending(registry=registry, pending=pending, key_file=keys)
            change.assert_not_called()
            self.assertEqual(len(registry.list()), 1)
            self.assertEqual(len(pending.list()), 1)

    def test_password_uses_keyring_reference_without_password_in_arguments(self):
        profile = {**relay_config.DEFAULT, 'target': 'root@relay.example', 'secretId': 'c'*32}
        options = relay_config.options(profile, jump='')
        environment = relay_config.ssh_env(profile)
        self.assertIn('BatchMode=no', options)
        self.assertEqual(environment['SLON_RELAY_SECRET_ID'], 'c'*32)
        self.assertTrue(environment['SSH_ASKPASS'].endswith('/relay_askpass.py'))
        self.assertEqual(environment['SSH_ASKPASS_REQUIRE'], 'force')

    def test_candidate_key_authorization_uses_new_credentials(self):
        from server import relay_manager
        candidate = {**relay_config.DEFAULT, 'target': 'root@relay.example', 'secretId': 'c' * 32}
        old = {**candidate, 'secretId': 'd' * 32}
        result = type('Result', (), {'stdout': '{"ok": true}'})()
        with patch.object(relay_manager, 'current_credentials_for', return_value=old) as resolve, \
             patch.object(relay_manager.subprocess, 'run', return_value=result) as run:
            relay_manager.change_key('add', 'a' * 32, 'ssh-ed25519 test', relay=candidate,
                                     resolve_credentials=False)
            resolve.assert_not_called()
            self.assertEqual(run.call_args.kwargs['env']['SLON_RELAY_SECRET_ID'], 'c' * 32)
            relay_manager.change_key('remove', 'a' * 32, relay=candidate)
            resolve.assert_called_once_with(candidate)
            self.assertEqual(run.call_args.kwargs['env']['SLON_RELAY_SECRET_ID'], 'd' * 32)

    def test_interrupted_probe_cleanup_tries_candidate_credentials_first(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            registry = DeviceRegistry(root / 'devices.json')
            pending = PendingRelayRemovals(root / 'pending.json')
            candidate = {**relay_config.DEFAULT, 'target': 'root@relay.example', 'secretId': 'c' * 32}
            pending.add('a' * 32, candidate, purpose='probe')
            with patch('server.relay_manager.change_key') as change:
                retry_pending(registry=registry, pending=pending, key_file=root / 'keys')
            change.assert_called_once_with('remove', 'a' * 32, relay=candidate, resolve_credentials=False)
            self.assertEqual(pending.list(), [])


if __name__ == '__main__':
    unittest.main()
