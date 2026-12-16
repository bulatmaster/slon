import base64
from pathlib import Path
import tempfile
import json
import io
import os
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from server.device_relay import enable
from server.devices import DeviceRegistry
from server.relay_cleanup import PendingRelayRemovals, retry_pending
from server.relay_config import DEFAULT


def key(n):
    return 'ssh-ed25519 ' + base64.b64encode(b'\0\0\0\x0bssh-ed25519\0\0\0\x20' + bytes([n]) * 32).decode()


ROUTE = {'host': '127.0.0.1', 'port': 22058, 'jumpHost': 'relay.example',
         'jumpPort': 22, 'jumpUser': 'slon-relay', 'jumpFingerprint': 'SHA256:' + 'a' * 43}


class Relay:
    def __init__(self):
        self.calls = []
        self.fail_route = False
    def current(self):
        return {**DEFAULT, 'target': 'root@relay.example', 'jump': ''}
    def change_key(self, action, device_id, key=None, *, relay=None):
        self.calls.append(action)
    def route(self, *, relay=None):
        if self.fail_route:
            raise ValueError('route failed')
        return ROUTE


class DeviceRelayTest(unittest.TestCase):
    def test_local_only_revoke_skips_relay(self):
        with tempfile.TemporaryDirectory() as directory:
            registry = DeviceRegistry(Path(directory) / 'devices')
            pending = PendingRelayRemovals(Path(directory) / 'pending')
            device = registry.add('Phone', key(17))
            registry.set_relay(device['id'], None)
            sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'server'))
            import device_cli
            with patch.object(device_cli.subprocess, 'run', return_value=SimpleNamespace(stdout='{"ok":true}')), \
                    patch.object(device_cli.relay_manager, 'change_key') as remote:
                device_cli.revoke_device(device['id'], registry, pending)
                remote.assert_not_called()
            self.assertEqual(pending.list(), [])
            self.assertEqual(registry.list(), [])

    def test_interruption_after_local_revoke_keeps_remote_cleanup_durable(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            registry = DeviceRegistry(root / 'devices')
            pending = PendingRelayRemovals(root / 'pending')
            device = registry.add('Phone', key(13))
            keys = root / 'keys'
            keys.write_text(f"{key(13)} slon-device-{device['id']}\n")
            sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'server'))
            import device_cli
            def interrupted(*args, **kwargs):
                keys.write_text('')  # helper completed but the caller lost its response
                raise OSError('process interrupted')
            with patch.object(device_cli.subprocess, 'run', side_effect=interrupted):
                with self.assertRaises(OSError):
                    device_cli.revoke_device(device['id'], registry, pending)
            self.assertTrue(pending.intent_path(device['id']).exists())
            with patch('server.relay_manager.change_key') as remove:
                retry_pending(registry=registry, pending=pending, key_file=keys)
            remove.assert_called_once_with('remove', device['id'], relay=DEFAULT)
            self.assertEqual(registry.list(), [])
            self.assertEqual(pending.list(), [])
            self.assertFalse(pending.intent_path(device['id']).exists())

    def test_interrupted_revocation_only_finishes_after_local_removal_is_proven(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            registry = DeviceRegistry(root / 'devices')
            pending = PendingRelayRemovals(root / 'pending')
            first = registry.add('Phone', key(11))
            second = registry.add('Other phone', key(12))
            keys = root / 'keys'
            keys.write_text(f"{key(11)} slon-device-{first['id']}\n{key(12)} slon-device-{second['id']}\n")
            pending.save_intent(first, [DEFAULT])
            with patch('server.relay_manager.change_key') as change:
                retry_pending(registry=registry, pending=pending, key_file=root / 'unavailable')
                change.assert_not_called()
            self.assertTrue(pending.intent_path(first['id']).exists())
            keys.write_text(f"broken ' slon-device-{first['id']}\n")
            with patch('server.relay_manager.change_key') as change:
                retry_pending(registry=registry, pending=pending, key_file=keys)
                change.assert_not_called()
            self.assertTrue(pending.intent_path(first['id']).exists())
            keys.write_text(f"{key(11)} slon-device-{first['id']}\n{key(12)} slon-device-{second['id']}\n")
            with patch('server.relay_manager.change_key') as change:
                retry_pending(registry=registry, pending=pending, key_file=keys)
                change.assert_not_called()
            self.assertTrue(pending.intent_path(first['id']).exists())
            self.assertEqual(len(registry.list()), 2)

            pending.save_intent(first, [DEFAULT])
            keys.write_text(f"{key(12)} slon-device-{second['id']}\n")
            with patch('server.relay_manager.change_key', side_effect=OSError('offline')):
                retry_pending(registry=registry, pending=pending, key_file=keys)
            self.assertEqual([item['id'] for item in registry.list()], [second['id']])
            self.assertFalse(pending.intent_path(first['id']).exists())
            self.assertEqual([item['id'] for item in pending.list()], [first['id']])
            with patch('server.relay_manager.change_key') as change:
                retry_pending(registry=registry, pending=pending, key_file=keys)
            change.assert_called_once_with('remove', first['id'], relay=DEFAULT)
            self.assertEqual(pending.list(), [])
            self.assertEqual([item['id'] for item in registry.list()], [second['id']])

    def test_revocation_is_serialized_with_route_changes_and_releases_lock_on_failure(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            registry = DeviceRegistry(root / 'devices')
            pending = PendingRelayRemovals(root / 'pending')
            first = registry.add('Phone', key(9))
            second = registry.add('Other phone', key(10))
            sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'server'))
            import device_cli
            locked = pending.session_lock()
            try:
                with patch.object(device_cli.subprocess, 'run') as helper:
                    with self.assertRaisesRegex(ValueError, 'Другая операция'):
                        device_cli.revoke_device(first['id'], registry, pending)
                    helper.assert_not_called()
                self.assertEqual({item['id'] for item in registry.list()}, {first['id'], second['id']})
            finally:
                os.close(locked)
            with patch.object(device_cli.subprocess, 'run', side_effect=OSError('unavailable')):
                with self.assertRaises(OSError):
                    device_cli.revoke_device(first['id'], registry, pending)
            fd = pending.session_lock()
            os.close(fd)
            self.assertEqual({item['id'] for item in registry.list()}, {first['id'], second['id']})

    def test_enable_and_failed_update_preserve_existing_route(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            registry = DeviceRegistry(root / 'devices')
            pending = PendingRelayRemovals(root / 'pending')
            device = registry.add('Phone', key(1))
            relay = Relay()
            self.assertEqual(enable(device['id'], registry, pending, relay=relay), ROUTE)
            self.assertEqual(registry.list()[0]['public_route'], ROUTE)
            self.assertEqual(pending.list(), [])
            relay.fail_route = True
            with self.assertRaises(ValueError):
                enable(device['id'], registry, pending, relay=relay)
            self.assertEqual(relay.calls, ['add'])
            self.assertEqual(registry.list()[0]['public_route'], ROUTE)

    def test_failed_new_route_removes_temporary_relay_key(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            registry = DeviceRegistry(root / 'devices')
            pending = PendingRelayRemovals(root / 'pending')
            device = registry.add('Phone', key(2))
            relay = Relay()
            with patch.object(registry, 'set_route', side_effect=ValueError('save failed')):
                with self.assertRaises(ValueError):
                    enable(device['id'], registry, pending, relay=relay)
            self.assertEqual(relay.calls, ['add', 'remove-port'])
            self.assertNotIn('public_route', registry.list()[0])
            self.assertEqual(pending.list(), [])

    def test_changed_credentials_do_not_remove_an_existing_port_on_failure(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            registry = DeviceRegistry(root / 'devices')
            pending = PendingRelayRemovals(root / 'pending')
            device = registry.add('Phone', key(7))
            relay = Relay()
            previous = {**relay.current(), 'identity': '/old/key'}
            registry.set_route(device['id'], previous, ROUTE)
            with patch.object(registry, 'set_route', side_effect=ValueError('save failed')):
                with self.assertRaises(ValueError):
                    enable(device['id'], registry, pending, relay=relay)
            self.assertEqual(relay.calls, ['add'])
            self.assertEqual(registry.list()[0]['public_route'], ROUTE)
            keys = root / 'keys'
            keys.write_text(f"{key(7)} slon-device-{device['id']}\n")
            with patch('server.relay_manager.change_key') as change:
                retry_pending(registry=registry, pending=pending, key_file=keys)
            change.assert_not_called()
            self.assertEqual(pending.list(), [])

    def test_new_port_preserves_previous_route_and_cleans_failed_attempt(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            registry = DeviceRegistry(root / 'devices')
            pending = PendingRelayRemovals(root / 'pending')
            device = registry.add('Phone', key(8))
            relay = Relay()
            old_config = {**relay.current(), 'remotePort': 22059}
            old_route = {**ROUTE, 'port': 22059}
            registry.set_route(device['id'], old_config, old_route)
            with patch.object(registry, 'set_route', side_effect=ValueError('save failed')):
                with self.assertRaises(ValueError):
                    enable(device['id'], registry, pending, relay=relay)
            self.assertEqual(relay.calls, ['add', 'remove-port'])
            self.assertEqual(registry.list()[0]['public_route'], old_route)
            self.assertEqual(pending.list(), [])

    def test_new_port_is_saved_and_unfinished_update_is_recovered(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            registry = DeviceRegistry(root / 'devices')
            pending = PendingRelayRemovals(root / 'pending')
            device = registry.add('Phone', key(9))
            relay = Relay()
            old_config = {**relay.current(), 'remotePort': 22059}
            old_route = {**ROUTE, 'port': 22059}
            registry.set_route(device['id'], old_config, old_route)
            pending.add(device['id'], relay.current(), purpose='route-update', route=ROUTE)
            keys = root / 'keys'
            keys.write_text(f"{key(9)} slon-device-{device['id']}\n")
            with patch('server.relay_manager.change_key') as change:
                retry_pending(registry=registry, pending=pending, key_file=keys)
            change.assert_called_once_with('remove-port', device['id'], relay=relay.current())
            self.assertEqual(registry.list()[0]['public_route'], old_route)
            self.assertEqual(enable(device['id'], registry, pending, relay=relay), ROUTE)
            saved = registry.list()[0]
            self.assertEqual(saved['public_route'], ROUTE)
            self.assertIn(old_config, saved['relay_history'])
            self.assertEqual(pending.list(), [])

    def test_old_journal_waits_if_route_cannot_be_resolved(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            registry = DeviceRegistry(root / 'devices')
            pending = PendingRelayRemovals(root / 'pending')
            device = registry.add('Phone', key(10))
            relay = Relay()
            registry.set_route(device['id'], {**relay.current(), 'identity': '/old/key'}, ROUTE)
            pending.add(device['id'], relay.current(), purpose='route-update')
            keys = root / 'keys'
            keys.write_text(f"{key(10)} slon-device-{device['id']}\n")
            with patch('server.relay_manager.change_key') as change, \
                 patch('server.relay_manager.route', side_effect=OSError('offline')):
                retry_pending(registry=registry, pending=pending, key_file=keys)
            change.assert_not_called()
            self.assertEqual(len(pending.list()), 1)

    def test_recovery_keeps_saved_route_and_removes_unfinished_update(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            registry = DeviceRegistry(root / 'devices')
            pending = PendingRelayRemovals(root / 'pending')
            saved = registry.add('Saved', key(3))
            unsaved = registry.add('Unsaved', key(4))
            relay = Relay()
            registry.set_route(saved['id'], relay.current(), ROUTE)
            pending.add(saved['id'], relay.current(), purpose='route-update')
            pending.add(unsaved['id'], relay.current(), purpose='route-update')
            keys = root / 'keys'
            keys.write_text(f"{key(3)} slon-device-{saved['id']}\n{key(4)} slon-device-{unsaved['id']}\n")
            with patch('server.relay_manager.change_key') as change:
                retry_pending(registry=registry, pending=pending, key_file=keys)
            change.assert_called_once_with('remove-port', unsaved['id'], relay=relay.current())
            self.assertEqual(pending.list(), [])

    def test_switch_remembers_old_relay_for_later_revocation(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            registry = DeviceRegistry(root / 'devices')
            device = registry.add('Phone', key(5))
            first = {**DEFAULT, 'target': 'root@first.example', 'jump': ''}
            second = {**DEFAULT, 'target': 'root@second.example', 'jump': ''}
            registry.set_route(device['id'], first, ROUTE)
            registry.set_route(device['id'], second, ROUTE)
            self.assertEqual(registry.list()[0]['relay_history'], [first])
            sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'server'))
            import device_cli
            pending = PendingRelayRemovals(root / 'pending')
            result = SimpleNamespace(stdout=json.dumps({'ok': True}), returncode=0)
            with patch.object(device_cli, 'DeviceRegistry', return_value=registry), \
                 patch.object(device_cli, 'PendingRelayRemovals', return_value=pending), \
                 patch.object(device_cli.subprocess, 'run', return_value=result), \
                 patch.object(device_cli.relay_manager, 'change_key') as change, \
                 patch.object(sys, 'argv', ['device_cli.py', 'revoke', device['id']]), \
                 patch.object(sys, 'stdout', new_callable=io.StringIO):
                device_cli.main()
            self.assertEqual([call.kwargs['relay'] for call in change.call_args_list], [first, second])
            self.assertEqual(registry.list(), [])
            self.assertEqual(pending.list(), [])

    def test_unreachable_old_relay_is_queued_when_device_is_revoked(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            registry = DeviceRegistry(root / 'devices')
            pending = PendingRelayRemovals(root / 'pending')
            device = registry.add('Phone', key(6))
            first = {**DEFAULT, 'target': 'root@first.example', 'jump': ''}
            second = {**DEFAULT, 'target': 'root@second.example', 'jump': ''}
            registry.set_route(device['id'], first, ROUTE)
            registry.set_route(device['id'], second, ROUTE)
            sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'server'))
            import device_cli
            result = SimpleNamespace(stdout=json.dumps({'ok': True}), returncode=0)
            output = io.StringIO()
            with patch.object(device_cli, 'DeviceRegistry', return_value=registry), \
                 patch.object(device_cli, 'PendingRelayRemovals', return_value=pending), \
                 patch.object(device_cli.subprocess, 'run', return_value=result), \
                 patch.object(device_cli.relay_manager, 'change_key', side_effect=[OSError('offline'), None]), \
                 patch.object(sys, 'argv', ['device_cli.py', 'revoke', device['id']]), \
                 patch.object(sys, 'stdout', output):
                device_cli.main()
            self.assertFalse(json.loads(output.getvalue())['relay_revoked'])
            self.assertEqual(registry.list(), [])
            self.assertEqual([item['relay'] for item in pending.list()], [first])
