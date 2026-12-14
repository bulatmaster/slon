import base64
import json
import subprocess
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from server.relay_config import DEFAULT
from server import relay_setup
from server.relay_setup import (candidate, install_tunnel, install_system_tunnel, activate,
    RelayRollbackError, probe_running_tunnel, rotate_system_tunnel, recover_rotation, active_service_id)


def key(n):
    blob = b'\0\0\0\x0bssh-ed25519\0\0\0\x20' + bytes([n]) * 32
    from server.devices import parse_key
    return parse_key('ssh-ed25519 ' + base64.b64encode(blob).decode())


class RelaySetupTest(unittest.TestCase):
    def test_journal_updates_sync_the_containing_directory(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'rotation.json'
            with patch.object(relay_setup, '_sync_directory') as sync:
                relay_setup._atomic_json(path, {'state': 'pending'})
                self.assertEqual(json.loads(path.read_text()), {'state': 'pending'})
                sync.assert_called_once_with(path.parent)
                sync.reset_mock()
                relay_setup._remove_durable(path)
                self.assertFalse(path.exists())
                sync.assert_called_once_with(path.parent)

    def test_existing_tunnel_must_present_this_computers_host_key(self):
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            public, _ = key(3)
            other, _ = key(4)
            keyfile = home / '.ssh/slon/ssh_host_ed25519_key.pub'
            keyfile.parent.mkdir(parents=True)
            keyfile.write_text(public + '\n')
            with patch('server.relay_setup.Path.home', return_value=home), \
                 patch('server.relay_setup.subprocess.run') as run:
                run.return_value = subprocess.CompletedProcess([], 0, stdout='[127.0.0.1]:22058 ' + public + '\n')
                self.assertTrue(probe_running_tunnel(DEFAULT))
                run.return_value = subprocess.CompletedProcess([], 0, stdout='[127.0.0.1]:22058 ' + other + '\n')
                self.assertFalse(probe_running_tunnel(DEFAULT))
                run.return_value = subprocess.CompletedProcess([], 1, stdout='[127.0.0.1]:22058 ' + public + '\n')
                self.assertFalse(probe_running_tunnel(DEFAULT))

    def test_candidate_pins_verified_key_and_rejects_mismatch(self):
        with tempfile.TemporaryDirectory() as directory:
            public, fingerprint = key(3)
            with self.assertRaises(ValueError):
                candidate('relay.example', 2222, 'root', '', public, 'SHA256:wrong', state_dir=directory)
            relay_id, profile = candidate('relay.example', 2222, 'root', '', public, fingerprint, state_dir=directory)
            self.assertEqual(len(relay_id), 20)
            known = Path(profile['knownHosts']).read_text()
            self.assertEqual(known, '[relay.example]:2222 ' + public + '\n')
            self.assertEqual(Path(profile['knownHosts']).stat().st_mode & 0o777, 0o600)
            _, ipv6 = candidate('2001:db8::1', 2222, 'root', '', public, fingerprint, state_dir=directory)
            self.assertEqual(ipv6['target'], 'root@2001:db8::1')
            self.assertTrue(Path(ipv6['knownHosts']).read_text().startswith('[2001:db8::1]:2222 '))

    def test_new_service_rolls_back_if_tunnel_cannot_be_verified(self):
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            runtime = home / 'runtime'
            (runtime / 'network').mkdir(parents=True)
            (runtime / 'network/tunnel.py').touch()
            calls = []
            def run(args, **kwargs):
                calls.append(args)
                return subprocess.CompletedProcess(args, 0)
            def fail(_):
                raise ValueError('bad tunnel')
            with self.assertRaises(ValueError):
                install_tunnel('a'*20, DEFAULT, runtime, home=home, runner=run, verify=fail)
            self.assertFalse((home / '.config/systemd/user' / ('slon-relay-' + 'a'*20 + '.service')).exists())
            self.assertTrue(any('disable' in command for command in calls))
            self.assertFalse((home / '.config/slon/relay.json').exists())

    def test_activate_after_success_preserves_independent_snapshot(self):
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            runtime = home / 'runtime'
            (runtime / 'network').mkdir(parents=True)
            (runtime / 'network/tunnel.py').touch()
            profile = {**DEFAULT, 'target': 'root@relay.example', 'jump': ''}
            run = lambda args, **kwargs: subprocess.CompletedProcess(args, 0)
            name = install_tunnel('b'*20, profile, runtime, home=home, runner=run, verify=lambda _: None)
            self.assertTrue((home / '.config/systemd/user' / name).exists())
            path = home / '.config/slon/relay.json'
            activate(profile, path=path)
            self.assertIn('root@relay.example', path.read_text())
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)

    def test_system_service_rolls_back_without_switching_relay(self):
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            runtime = home / 'runtime'
            (runtime / 'network').mkdir(parents=True)
            (runtime / 'network/tunnel.py').touch()
            calls = []
            def request(action, relay_id, password=''):
                calls.append((action, relay_id, password))
                return {'ok': True, 'unit': 'slon-test.service', 'created': True}
            def fail(_):
                raise ValueError('bad tunnel')
            with self.assertRaises(ValueError):
                install_system_tunnel('c'*20, DEFAULT, runtime, home=home, request=request, verify=fail)
            self.assertEqual([item[0] for item in calls], ['install', 'remove'])
            self.assertFalse((home / '.config/slon/relays' / ('c'*20 + '.json')).exists())
            self.assertFalse((home / '.config/slon/relay.json').exists())

    def test_activation_failure_removes_new_service_and_profile(self):
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            runtime = home / 'runtime'
            (runtime / 'network').mkdir(parents=True)
            (runtime / 'network/tunnel.py').touch()
            calls = []
            def request(action, relay_id, password=''):
                calls.append(action)
                return {'ok': True, 'unit': 'slon-test.service', 'created': True}
            def fail(_):
                raise OSError('cannot save active configuration')
            with self.assertRaises(OSError):
                install_system_tunnel('d'*20, DEFAULT, runtime, home=home, request=request,
                                      verify=lambda _: None, activate_config=fail)
            self.assertEqual(calls, ['install', 'remove'])
            self.assertFalse((home / '.config/slon/relays' / ('d'*20 + '.json')).exists())

    def test_failed_rollback_retains_profile_for_existing_service(self):
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            runtime = home / 'runtime'
            (runtime / 'network').mkdir(parents=True)
            (runtime / 'network/tunnel.py').touch()
            def request(action, relay_id, password=''):
                if action == 'remove':
                    raise ValueError('authorization failed')
                return {'ok': True, 'unit': 'slon-test.service', 'created': True}
            def fail(_):
                raise OSError('cannot save active configuration')
            with self.assertRaises(RelayRollbackError):
                install_system_tunnel('e'*20, DEFAULT, runtime, home=home, request=request,
                                      verify=lambda _: None, activate_config=fail)
            self.assertTrue((home / '.config/slon/relays' / ('e'*20 + '.json')).exists())

    def test_existing_service_is_not_removed_if_activation_fails(self):
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            runtime = home / 'runtime'
            (runtime / 'network').mkdir(parents=True)
            (runtime / 'network/tunnel.py').touch()
            profile = home / '.config/slon/relays' / ('f'*20 + '.json')
            profile.parent.mkdir(parents=True)
            import json
            profile.write_text(json.dumps(DEFAULT))
            calls = []
            def request(action, relay_id, password=''):
                calls.append(action)
                return {'ok': True, 'unit': 'slon-test.service', 'created': False}
            def fail(_):
                raise OSError('cannot save active configuration')
            with self.assertRaises(OSError):
                install_system_tunnel('f'*20, DEFAULT, runtime, home=home, request=request,
                                      verify=lambda _: None, activate_config=fail)
            self.assertEqual(calls, ['install'])
            self.assertTrue(profile.exists())

    def test_credential_rotation_retires_old_only_after_standby_is_ready(self):
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            config = {**DEFAULT, 'target': 'root@relay.example', 'jump': '', 'serviceId': 'c' * 20}
            calls = []
            def request(action, relay_id, password=''):
                calls.append((action, relay_id))
                return {'ok': True}
            def install(relay_id, value, runtime, **kwargs):
                calls.append(('install', relay_id))
                return 'new.service'
            def activate_config(value):
                calls.append(('activate', value['serviceId']))
            result = rotate_system_tunnel('a'*20, 'b'*20, 'c'*20, config, home / 'runtime',
                                          home=home, request=request, install=install, activate_config=activate_config)
            self.assertEqual(result, 'new.service')
            self.assertEqual(calls, [('install', 'c'*20), ('retire', 'b'*20), ('activate', 'c'*20)])
            self.assertEqual(active_service_id('a'*20, home=home), 'c'*20)
            self.assertFalse((home / '.config/slon/relays' / ('a'*20 + '.rotation.json')).exists())

    def test_failed_rotation_restores_old_service_and_pointer(self):
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            config = {**DEFAULT, 'target': 'root@relay.example', 'jump': '', 'serviceId': 'c' * 20}
            calls = []
            def request(action, relay_id, password=''):
                calls.append((action, relay_id))
                return {'ok': True}
            def fail(_):
                raise OSError('activation failed')
            with self.assertRaises(OSError):
                rotate_system_tunnel('a'*20, 'b'*20, 'c'*20, config, home / 'runtime', home=home,
                    request=request, install=lambda *a, **k: 'new.service', activate_config=fail)
            self.assertEqual(calls, [('retire', 'b'*20), ('unretire', 'b'*20), ('remove', 'c'*20)])
            self.assertEqual(active_service_id('a'*20, home=home), 'a'*20)

    def test_interrupted_rotation_finishes_only_after_standby_verifies(self):
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            root = home / '.config/slon/relays'
            root.mkdir(parents=True)
            config = {**DEFAULT, 'target': 'root@relay.example', 'jump': '', 'serviceId': 'c' * 20}
            journal = root / ('a'*20 + '.rotation.json')
            import json
            journal.write_text(json.dumps({'oldId': 'b'*20, 'newId': 'c'*20, 'config': config,
                                           'previousPointer': None}))
            calls = []
            def request(action, relay_id, password=''):
                calls.append((action, relay_id))
            runner = lambda args, **kwargs: subprocess.CompletedProcess(args, 0, stdout='enabled\n')
            def failed_verify(_):
                raise ValueError('offline')
            with self.assertRaises(ValueError):
                recover_rotation('a'*20, home=home, request=request, runner=runner, verify=failed_verify)
            self.assertTrue(journal.exists())
            self.assertEqual(calls, [])
            self.assertTrue(recover_rotation('a'*20, home=home, request=request, runner=runner,
                                            verify=lambda _: None, activate_config=lambda _: None))
            self.assertEqual(calls, [('retire', 'b'*20)])
            self.assertEqual(active_service_id('a'*20, home=home), 'c'*20)
            self.assertFalse(journal.exists())

    def test_interrupted_rotation_preserves_services_if_systemd_state_is_unknown(self):
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            root = home / '.config/slon/relays'
            root.mkdir(parents=True)
            config = {**DEFAULT, 'target': 'root@relay.example', 'jump': '', 'serviceId': 'c' * 20}
            journal = root / ('a' * 20 + '.rotation.json')
            journal.write_text(json.dumps({'oldId': 'b' * 20, 'newId': 'c' * 20, 'config': config,
                                           'previousPointer': None, 'previousActive': None}))
            calls = []
            for code, output in ((1, ''), (4, ''), (0, 'static\n'), (1, 'masked\n')):
                runner = lambda args, **kwargs: subprocess.CompletedProcess(args, code, stdout=output)
                with self.assertRaisesRegex(ValueError, 'состояние'):
                    recover_rotation('a' * 20, home=home, request=lambda *args: calls.append(args),
                                     runner=runner, verify=lambda _: None, activate_config=lambda _: None)
                self.assertTrue(journal.exists())
                self.assertEqual(calls, [])

    def test_interrupted_rotation_rolls_back_only_for_known_absent_or_disabled_unit(self):
        for code, output in ((1, 'disabled\n'), (4, 'not-found\n')):
            with self.subTest(state=output.strip()), tempfile.TemporaryDirectory() as directory:
                home = Path(directory)
                root = home / '.config/slon/relays'
                root.mkdir(parents=True)
                config = {**DEFAULT, 'target': 'root@relay.example', 'jump': '', 'serviceId': 'c' * 20}
                journal = root / ('a' * 20 + '.rotation.json')
                journal.write_text(json.dumps({'oldId': 'b' * 20, 'newId': 'c' * 20, 'config': config,
                                               'previousPointer': None, 'previousActive': None}))
                calls = []
                runner = lambda args, **kwargs: subprocess.CompletedProcess(args, code, stdout=output)
                self.assertTrue(recover_rotation('a' * 20, home=home,
                    request=lambda action, service_id: calls.append((action, service_id)),
                    runner=runner, verify=lambda _: self.fail('unexpected tunnel check'),
                    activate_config=lambda _: self.fail('unexpected activation')))
                self.assertEqual(calls, [('unretire', 'b' * 20), ('remove', 'c' * 20)])
                self.assertFalse(journal.exists())


if __name__ == '__main__':
    unittest.main()
