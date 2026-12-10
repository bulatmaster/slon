import unittest

import install


class NetworkInstallTest(unittest.TestCase):
    def test_extracts_only_forced_phone_keys(self):
        text = '''ssh-ed25519 OTHER personal
# ssh-ed25519 COMMENT ignored
restrict,pty,command="/usr/bin/python3 /old/slon/server/slon.py" ssh-ed25519 PHONE slon-phone
'''
        self.assertEqual(install.phone_keys(text), 'ssh-ed25519 PHONE slon-phone\n')

    def test_does_not_authorize_an_unrestricted_key_with_phone_comment(self):
        with self.assertRaises(ValueError):
            install.phone_keys('ssh-ed25519 OTHER slon-phone')

    def test_routes_both_connections_through_restricted_endpoint(self):
        configs = install.render('alice', '/home/alice', '/home/alice/slon')
        sshd = configs['/etc/ssh/sshd_config_slon']
        self.assertIn('AllowUsers alice@127.0.0.1', sshd)
        self.assertIn('ForceCommand /usr/bin/python3 /home/alice/slon/server/slon.py', sshd)
        self.assertIn('PasswordAuthentication no', sshd)
        unit = configs['/etc/systemd/system/caravan-reverse-ssh.service']
        self.assertIn('127.0.0.1:22058:127.0.0.1:2222', unit)
        self.assertIn('StrictHostKeyChecking=yes', unit)

    def test_rejects_configuration_injection(self):
        with self.assertRaises(ValueError):
            install.render('alice', '/home/alice', '/tmp/slon\nPermitRootLogin yes')


if __name__ == '__main__':
    unittest.main()
