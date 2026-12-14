import base64
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
from server.devices import DeviceRegistry
from server.pairing_manager import ManagedPairing
from server.relay_cleanup import PendingRelayRemovals


def key():
    return 'ssh-ed25519 ' + base64.b64encode(b'\0\0\0\x0bssh-ed25519\0\0\0\x20' + b'x' * 32).decode()


class FakeEndpoint:
    peer = '192.168.1.12'
    def approve(self):
        return {'name': 'Phone', 'public_key': key()}
    def finish(self, profile):
        self.profile = profile


class FakeRelay:
    def current(self):
        from server.relay_config import DEFAULT
        return dict(DEFAULT)
    def change_key(self, action, device_id, key=None, *, relay=None):
        pass
    def route(self, *, relay=None):
        return {'host': '127.0.0.1', 'port': 22058, 'jumpHost': 'relay.example',
                'jumpPort': 22, 'jumpUser': 'slon-relay', 'jumpFingerprint': 'SHA256:' + 'a' * 43}


class ManagerTest(unittest.TestCase):
    def test_profile_announces_recovery_only_when_helper_confirms_it(self):
        with tempfile.TemporaryDirectory() as directory:
            registry = DeviceRegistry(Path(directory) / 'devices.json')
            pending = PendingRelayRemovals(Path(directory) / 'pending.json')
            real_popen = subprocess.Popen
            def fake_popen(*args, **kwargs):
                script = ("import sys,json\nrequest=json.loads(sys.stdin.readline())\n"
                          "assert request['hostAddress'] == '192.168.1.2'\n"
                          "print(json.dumps({'pending':True,'addressRecoveryPort':2223}),flush=True)\n"
                          "sys.stdin.readline()\nprint(json.dumps({'ok':True}),flush=True)\n")
                return real_popen([sys.executable, '-u', '-c', script], **kwargs)
            endpoint = FakeEndpoint()
            with patch('server.pairing_manager.subprocess.Popen', side_effect=fake_popen), \
                 patch('server.pairing_manager.host_fingerprint', return_value='SHA256:test'), \
                 patch('server.local_route.local_hostname', return_value='laptop.local'):
                manager = ManagedPairing(endpoint, '192.168.1.2', lambda _: None,
                                         registry=registry, relay=FakeRelay(), pending=pending)
                manager.prepare()
                self.assertEqual(endpoint.profile['addressRecoveryPort'], 2223)
                self.assertEqual(endpoint.profile['localHostname'], 'laptop.local')
                manager.commit()
                manager.close()

    def test_failed_privileged_rollback_keeps_registration_for_recovery(self):
        with tempfile.TemporaryDirectory() as directory:
            registry = DeviceRegistry(Path(directory) / 'devices.json')
            pending = PendingRelayRemovals(Path(directory) / 'pending.json')
            real_popen = subprocess.Popen
            def fake_popen(*args, **kwargs):
                script = ("import sys,json\njson.loads(sys.stdin.readline())\n"
                          "print(json.dumps({'pending': True}),flush=True)\n"
                          "sys.stdin.readline()\nsys.exit(1)\n")
                return real_popen([sys.executable, '-u', '-c', script], **kwargs)
            with patch('server.pairing_manager.subprocess.Popen', side_effect=fake_popen), \
                 patch('server.pairing_manager.host_fingerprint', return_value='SHA256:test'):
                manager = ManagedPairing(FakeEndpoint(), '192.168.1.2', lambda _: None,
                                         registry=registry, relay=FakeRelay(), pending=pending)
                manager.prepare()
                with self.assertRaisesRegex(ValueError, 'откат'):
                    manager.cancel()
                self.assertFalse(manager.cancelled)
                self.assertEqual(len(registry.list()), 1)
                self.assertEqual(pending.list()[0]['purpose'], 'registration')
                with self.assertRaises(ValueError):
                    manager.close()
                manager.process.wait(timeout=3)
                manager.process.stdout.close()
                manager.process.stderr.close()

    def test_cancel_retries_queue_after_helper_confirms_local_rollback(self):
        with tempfile.TemporaryDirectory() as directory:
            registry = DeviceRegistry(Path(directory) / 'devices.json')
            pending = PendingRelayRemovals(Path(directory) / 'pending.json')
            real_popen = subprocess.Popen
            def fake_popen(*args, **kwargs):
                script = ("import sys,json\njson.loads(sys.stdin.readline())\n"
                          "print(json.dumps({'pending': True}),flush=True)\n"
                          "sys.stdin.readline()\nprint(json.dumps({'cancelled': True}),flush=True)\n")
                return real_popen([sys.executable, '-u', '-c', script], **kwargs)
            with patch('server.pairing_manager.subprocess.Popen', side_effect=fake_popen), \
                 patch('server.pairing_manager.host_fingerprint', return_value='SHA256:test'):
                manager = ManagedPairing(FakeEndpoint(), '192.168.1.2', lambda _: None,
                                         registry=registry, relay=FakeRelay(), pending=pending)
                manager.prepare()
                with patch.object(pending, 'add', side_effect=OSError('disk unavailable')):
                    with self.assertRaises(OSError):
                        manager.cancel()
                self.assertFalse(manager.cancelled)
                self.assertTrue(manager.helper_cancelled)
                self.assertEqual(len(registry.list()), 1)
                manager.cancel()
                self.assertTrue(manager.cancelled)
                self.assertEqual(registry.list(), [])
                self.assertEqual(pending.list()[0]['purpose'], 'remove')
                manager.close()

    def test_cancel_removes_pending_device_and_relay_permission(self):
        with tempfile.TemporaryDirectory() as directory:
            registry = DeviceRegistry(Path(directory) / 'devices.json')
            pending = PendingRelayRemovals(Path(directory) / 'pending.json')
            calls = []
            relay = FakeRelay()
            relay.change_key = lambda action, device_id, key=None, **kwargs: calls.append(action)
            real_popen = subprocess.Popen
            def fake_popen(*args, **kwargs):
                script = ("import sys,json\n"
                    "json.loads(sys.stdin.readline())\n"
                    "print(json.dumps({'pending': True}), flush=True)\n"
                    "sys.stdin.readline()\n"
                    "print(json.dumps({'cancelled': True}), flush=True)\n")
                return real_popen([sys.executable, '-u', '-c', script], **kwargs)
            with patch('server.pairing_manager.subprocess.Popen', side_effect=fake_popen), \
                 patch('server.pairing_manager.host_fingerprint', return_value='SHA256:test'):
                manager = ManagedPairing(FakeEndpoint(), '192.168.1.2', lambda _: None,
                                         registry=registry, relay=relay, pending=pending)
                manager.prepare()
                self.assertEqual(len(registry.list()), 1)
                manager.cancel()
                self.assertEqual(registry.list(), [])
                self.assertEqual(calls, ['add'])
                self.assertEqual(pending.list()[0]['purpose'], 'remove')
                manager.process.wait(timeout=3)
                manager.process.stdout.close()
                manager.process.stderr.close()
                manager.close()

    def test_prepare_and_commit(self):
        with tempfile.TemporaryDirectory() as directory:
            registry = DeviceRegistry(Path(directory) / 'devices.json')
            endpoint, events = FakeEndpoint(), []
            real_popen = subprocess.Popen
            def fake_popen(*args, **kwargs):
                script = ("import sys,json\n"
                    "json.loads(sys.stdin.readline())\n"
                    "print(json.dumps({'pending': True}), flush=True)\n"
                    "x=json.loads(sys.stdin.readline())\n"
                    "if x['action']=='commit': print(json.dumps({'ok':True}),flush=True)\n")
                return real_popen([sys.executable, '-u', '-c', script], **kwargs)
            with patch('server.pairing_manager.subprocess.Popen', side_effect=fake_popen), \
                 patch('server.pairing_manager.host_fingerprint', return_value='SHA256:test'):
                manager = ManagedPairing(endpoint, '192.168.1.2', events.append, registry=registry,
                    relay=FakeRelay(), pending=PendingRelayRemovals(Path(directory) / 'pending.json'))
                manager.prepare()
                self.assertEqual(events[-1]['event'], 'ready_for_device')
                self.assertEqual(endpoint.profile['hostFingerprint'], 'SHA256:test')
                self.assertEqual(len(registry.list()), 1)
                manager.commit()
                manager.close()
                self.assertEqual(len(registry.list()), 1)

    def test_failed_privileged_helper_cleans_registry(self):
        with tempfile.TemporaryDirectory() as directory:
            registry = DeviceRegistry(Path(directory) / 'devices.json')
            events = []
            with patch('server.pairing_manager.subprocess.Popen', side_effect=OSError('unavailable')):
                manager = ManagedPairing(FakeEndpoint(), '192.168.1.2', events.append, registry=registry,
                    pending=PendingRelayRemovals(Path(directory) / 'pending.json'))
                manager.prepare()
                self.assertEqual(registry.list(), [])
                self.assertEqual(events[-1]['event'], 'error')
                manager.close()


if __name__ == '__main__':
    unittest.main()
