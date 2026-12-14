import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'server'))
import relay_setup_cli


class RelayCliRollbackTest(unittest.TestCase):
    def test_setup_lock_serializes_all_relay_updates_and_releases_after_error(self):
        with tempfile.TemporaryDirectory() as directory, \
             patch('relay_setup_cli.Path.home', return_value=Path(directory)):
            with self.assertRaisesRegex(RuntimeError, 'interrupted'):
                with relay_setup_cli.setup_lock():
                    with self.assertRaisesRegex(ValueError, 'уже выполняется'):
                        with relay_setup_cli.setup_lock():
                            self.fail('second update acquired the lock')
                    raise RuntimeError('interrupted')
            with relay_setup_cli.setup_lock():
                pass

    def test_setup_lock_rejects_symlink(self):
        with tempfile.TemporaryDirectory() as directory, \
             patch('relay_setup_cli.Path.home', return_value=Path(directory)):
            root = Path(directory) / '.config/slon'
            root.mkdir(parents=True)
            (root / 'relay-setup.lock').symlink_to(root / 'other')
            with self.assertRaises(OSError):
                with relay_setup_cli.setup_lock():
                    self.fail('symlink was accepted')

    def test_blank_password_reuses_saved_credential_unless_explicitly_cleared(self):
        base_id = 'a' * 20
        config = relay_setup_cli.relay_config.validate({'version': 1, 'target': 'root@relay.example',
                                                         'jump': '', 'serviceId': base_id})
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / '.config/slon/relays' / (base_id + '.json')
            path.parent.mkdir(parents=True)
            path.write_text(json.dumps({**config, 'secretId': 'b' * 32}))
            for clear in (False, True):
                request = {'host': 'relay.example', 'port': 22, 'user': 'root',
                           'key': 'key', 'fingerprint': 'fingerprint', 'clearPassword': clear}
                stdin = type('Input', (), {'buffer': io.BytesIO((json.dumps(request) + '\n').encode())})()
                with patch.object(sys, 'argv', ['relay_setup_cli.py', 'apply', '/tmp/runtime']), \
                     patch.object(sys, 'stdin', stdin), \
                     patch('relay_setup_cli.Path.home', return_value=Path(directory)), \
                     patch.object(relay_setup_cli.relay_setup, 'candidate', return_value=(base_id, config)), \
                     patch.object(relay_setup_cli.relay_secret, 'store') as store, \
                     patch.object(relay_setup_cli.relay_setup, 'provision') as provision, \
                     patch.object(relay_setup_cli.relay_setup, 'verify_phone_route'), \
                     patch.object(relay_setup_cli.relay_setup, 'install_system_tunnel', return_value='service') as install, \
                     patch.object(relay_setup_cli.relay_setup, 'rotate_system_tunnel', return_value='new.service') as rotate, \
                     patch.object(relay_setup_cli, 'emit'):
                    relay_setup_cli.main()
                    store.assert_not_called()
                    if clear:
                        self.assertEqual(provision.call_args.args[0]['secretId'], '')
                        self.assertEqual(rotate.call_args.args[3]['secretId'], '')
                        install.assert_not_called()
                    else:
                        self.assertEqual(provision.call_args.args[0]['secretId'], 'b' * 32)
                        self.assertEqual(install.call_args.args[1]['secretId'], 'b' * 32)
                        rotate.assert_not_called()

    def test_password_change_prepares_a_separate_standby_service(self):
        request = {'host': 'relay.example', 'port': 22, 'user': 'root',
                   'key': 'key', 'fingerprint': 'fingerprint', 'password': 'new-password'}
        base_id = 'a' * 20
        config = relay_setup_cli.relay_config.validate({'version': 1, 'target': 'root@relay.example',
                                                         'jump': '', 'serviceId': base_id})
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / '.config/slon/relays' / (base_id + '.json')
            path.parent.mkdir(parents=True)
            path.write_text(json.dumps({**config, 'secretId': 'b' * 32}))
            stdin = type('Input', (), {'buffer': io.BytesIO((json.dumps(request) + '\n').encode())})()
            with patch.object(sys, 'argv', ['relay_setup_cli.py', 'apply', '/tmp/runtime']), \
                 patch.object(sys, 'stdin', stdin), \
                 patch('relay_setup_cli.Path.home', return_value=Path(directory)), \
                 patch.object(relay_setup_cli.relay_setup, 'candidate', return_value=(base_id, config)), \
                 patch.object(relay_setup_cli.relay_secret, 'read', return_value='old-password'), \
                 patch.object(relay_setup_cli.relay_secret, 'store') as store, \
                 patch.object(relay_setup_cli.relay_setup, 'provision'), \
                 patch.object(relay_setup_cli.relay_setup, 'verify_phone_route'), \
                 patch.object(relay_setup_cli.relay_setup, 'rotate_system_tunnel', return_value='new.service') as rotate, \
                 patch.object(relay_setup_cli, 'emit'):
                relay_setup_cli.main()
                self.assertEqual(rotate.call_args.args[:2], (base_id, base_id))
                self.assertNotEqual(rotate.call_args.args[2], base_id)
                self.assertEqual(rotate.call_args.args[3]['serviceId'], rotate.call_args.args[2])
                store.assert_called_once()

    def test_existing_relay_reuses_secret_instead_of_creating_a_new_one(self):
        request = {'host': 'relay.example', 'port': 22, 'user': 'root',
                   'key': 'key', 'fingerprint': 'fingerprint', 'password': 'synthetic'}
        config = relay_setup_cli.relay_config.validate({'version': 1, 'target': 'root@relay.example', 'jump': ''})
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / '.config/slon/relays' / ('a' * 20 + '.json')
            path.parent.mkdir(parents=True)
            path.write_text(json.dumps({**config, 'secretId': 'b' * 32}))
            stdin = type('Input', (), {'buffer': io.BytesIO((json.dumps(request) + '\n').encode())})()
            with patch.object(sys, 'argv', ['relay_setup_cli.py', 'apply', '/tmp/runtime']), \
                 patch.object(sys, 'stdin', stdin), \
                 patch('relay_setup_cli.Path.home', return_value=Path(directory)), \
                 patch.object(relay_setup_cli.relay_setup, 'candidate', return_value=('a' * 20, config)), \
                 patch.object(relay_setup_cli.relay_secret, 'read', return_value='synthetic'), \
                 patch.object(relay_setup_cli.relay_secret, 'store') as store, \
                 patch.object(relay_setup_cli.relay_secret, 'delete') as delete, \
                 patch.object(relay_setup_cli.relay_setup, 'provision'), \
                 patch.object(relay_setup_cli.relay_setup, 'verify_phone_route'), \
                 patch.object(relay_setup_cli.relay_setup, 'install_system_tunnel', return_value='service') as install, \
                 patch.object(relay_setup_cli, 'emit'):
                relay_setup_cli.main()
                self.assertEqual(install.call_args.args[1]['secretId'], 'b' * 32)
                store.assert_not_called()
                delete.assert_not_called()

    def test_incomplete_rollback_keeps_secret_needed_by_service(self):
        request = {'host': 'relay.example', 'port': 22, 'user': 'root',
                   'key': 'key', 'fingerprint': 'fingerprint', 'password': 'synthetic'}
        stdin = type('Input', (), {'buffer': io.BytesIO((json.dumps(request) + '\n').encode())})()
        config = {'version': 1, 'target': 'root@relay.example', 'jump': ''}
        with tempfile.TemporaryDirectory() as directory, \
             patch('relay_setup_cli.Path.home', return_value=Path(directory)), \
             patch.object(sys, 'argv', ['relay_setup_cli.py', 'apply', '/tmp/runtime']), \
             patch.object(sys, 'stdin', stdin), \
             patch.object(relay_setup_cli.relay_setup, 'candidate', return_value=('a' * 20, config)), \
             patch.object(relay_setup_cli.relay_secret, 'store'), \
             patch.object(relay_setup_cli.relay_secret, 'delete') as delete, \
             patch.object(relay_setup_cli.relay_setup, 'provision'), \
             patch.object(relay_setup_cli.relay_setup, 'verify_phone_route'), \
             patch.object(relay_setup_cli.relay_setup, 'install_system_tunnel',
                          side_effect=relay_setup_cli.relay_setup.RelayRollbackError('cleanup failed')), \
             patch.object(relay_setup_cli, 'emit'):
            with self.assertRaises(relay_setup_cli.relay_setup.RelayRollbackError):
                relay_setup_cli.main()
            delete.assert_not_called()


if __name__ == '__main__':
    unittest.main()
