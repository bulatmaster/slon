import unittest
from unittest.mock import patch, call

import install
import tunnel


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
        self.assertIn('/home/alice/slon/network/tunnel.py', unit)
        self.assertIn('SLON_TUNNEL_JUMP=estatemarket-hetzner', unit)
        self.assertIn('StrictHostKeyChecking=yes', tunnel.ssh_options())

    def test_probe_rejects_another_hosts_key(self):
        self.assertTrue(tunnel.matches_host_key('[127.0.0.1]:22058 ssh-ed25519 AAA', 'ssh-ed25519 AAA laptop'))
        self.assertFalse(tunnel.matches_host_key('[127.0.0.1]:22058 ssh-ed25519 BBB', 'ssh-ed25519 AAA laptop'))
        self.assertFalse(tunnel.matches_host_key('', 'ssh-ed25519 AAA laptop'))

    def test_failed_jump_tries_original_route(self):
        with patch.dict(tunnel.os.environ, {'SLON_TUNNEL_JUMP': 'backup-host'}), \
             patch.object(tunnel, 'run_tunnel', side_effect=[1, 0]) as run, \
             patch.object(tunnel.time, 'sleep'):
            self.assertEqual(tunnel.main(), 0)
        self.assertEqual(run.call_args_list, [call('backup-host'), call('')])

    def test_rejects_configuration_injection(self):
        with self.assertRaises(ValueError):
            install.render('alice', '/home/alice', '/tmp/slon\nPermitRootLogin yes')


if __name__ == '__main__':
    unittest.main()
