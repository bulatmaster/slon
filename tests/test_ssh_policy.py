from pathlib import Path
import unittest
from network.ssh_policy import allow_address


class PolicyTest(unittest.TestCase):
    def test_existing_phones_remain_and_new_address_is_idempotent(self):
        root = Path(__file__).resolve().parents[1]
        sshd = (root / 'network/sshd_config.in').read_text().format(user='alice', server='/tmp/repo/server/slon.py')
        firewall = (root / 'network/slon-lan.nft').read_text()
        updated, rules = allow_address(sshd, firewall, 'alice', '192.168.0.105')
        self.assertIn('alice@192.168.0.102', updated)
        self.assertIn('alice@192.168.0.105', updated)
        self.assertIn('192.168.0.104, 192.168.0.105', rules)
        self.assertEqual(allow_address(updated, rules, 'alice', '192.168.0.105'), (updated, rules))

    def test_rejects_unexpected_config_and_injection(self):
        for arguments in [('AllowUsers alice@127.0.0.1\n', 'unexpected', 'alice', '192.168.0.5'),
                          ('', '', 'alice\nPort 22', '192.168.0.5'), ('', '', 'alice', '127.0.0.1')]:
            with self.assertRaises(ValueError):
                allow_address(*arguments)


if __name__ == '__main__':
    unittest.main()
