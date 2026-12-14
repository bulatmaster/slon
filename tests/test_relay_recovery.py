import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from server import relay_recovery, relay_setup
from server.relay_config import DEFAULT


class RelayRecoveryTest(unittest.TestCase):
    def test_recovers_only_when_old_service_is_already_disabled(self):
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            root = home / '.config/slon/relays'
            root.mkdir(parents=True)
            journal = root / ('a' * 20 + '.rotation.json')
            config = {**DEFAULT, 'target': 'root@relay.example', 'jump': '', 'serviceId': 'c' * 20}
            journal.write_text(json.dumps({'oldId': 'b' * 20, 'newId': 'c' * 20, 'config': config,
                                           'previousPointer': None, 'previousActive': None}))
            activated = []
            old_status = ['enabled']

            def runner(args, **kwargs):
                if 'slon-relay-' in args[-1] and 'c' * 20 in args[-1]:
                    return subprocess.CompletedProcess(args, 0, stdout='enabled\n')
                return subprocess.CompletedProcess(args, 1 if old_status[0] == 'disabled' else 0,
                                                   stdout=old_status[0] + '\n')

            def recover(base_id, **kwargs):
                return relay_setup.recover_rotation(base_id, **kwargs, verify=lambda _: None,
                                                   activate_config=activated.append)

            with patch('server.relay_setup_cli.Path.home', return_value=home):
                relay_recovery.recover_ready_rotations(home=home, runner=runner, recover=recover)
                self.assertTrue(journal.exists())
                self.assertFalse(activated)
                old_status[0] = 'not-found'
                relay_recovery.recover_ready_rotations(home=home, runner=runner, recover=recover)
                self.assertTrue(journal.exists())
                old_status[0] = 'disabled'
                relay_recovery.recover_ready_rotations(home=home, runner=runner, recover=recover)
            self.assertFalse(journal.exists())
            self.assertEqual(activated, [config])
            self.assertEqual(relay_setup.active_service_id('a' * 20, home=home), 'c' * 20)


if __name__ == '__main__':
    unittest.main()
