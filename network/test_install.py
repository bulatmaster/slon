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

    def test_existing_device_keys_survive_reinstallation(self):
        existing = '# Managed phones\nssh-ed25519 DEVICE second-phone\nssh-ed25519 PHONE original\n'
        merged = install.merge_phone_keys(existing, 'ssh-ed25519 PHONE slon-phone\n')
        self.assertEqual(merged, existing)
        self.assertEqual(install.merge_phone_keys(merged, 'ssh-ed25519 NEW slon-phone\n'),
                         existing + 'ssh-ed25519 NEW slon-phone\n')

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

    def test_fresh_endpoint_starts_without_phone_addresses_or_caravan(self):
        configs = install.render_fresh_endpoint('alice', '/home/alice', '/home/alice/slon')
        sshd = configs['/etc/ssh/sshd_config_slon']
        firewall = configs['/etc/ssh/slon-lan.nft']
        self.assertIn('AllowUsers alice@127.0.0.1\n', sshd)
        self.assertNotIn('192.168.0.', sshd)
        self.assertNotIn('192.168.0.', firewall)
        self.assertIn('ip saddr != { 127.0.0.1 } drop', firewall)
        self.assertIn('ExposeAuthInfo yes', sshd)
        self.assertNotIn('/etc/systemd/system/caravan-reverse-ssh.service', configs)

    def test_fresh_endpoint_can_add_only_the_confirmed_lan_address(self):
        from ssh_policy import allow_address
        configs = install.render_fresh_endpoint('alice', '/home/alice', '/home/alice/slon')
        sshd, firewall = allow_address(configs['/etc/ssh/sshd_config_slon'],
                                       configs['/etc/ssh/slon-lan.nft'], 'alice', '192.168.7.23')
        self.assertIn('alice@192.168.7.23', sshd)
        self.assertIn('127.0.0.1, 192.168.7.23', firewall)

    def test_reinstall_preserves_existing_phone_addresses(self):
        configs = install.render('alice', '/home/alice', '/home/alice/slon')
        old_sshd = 'AllowUsers alice@127.0.0.1 alice@192.168.0.115\n'
        old_firewall = 'tcp dport 2222 ip saddr != { 192.168.0.115 } drop\n'
        install.preserve_phone_addresses(configs, 'alice', old_sshd, old_firewall)
        self.assertIn('alice@192.168.0.115', configs['/etc/ssh/sshd_config_slon'])
        self.assertIn('192.168.0.115', configs['/etc/ssh/slon-lan.nft'])

    def test_probe_rejects_another_hosts_key(self):
        self.assertTrue(tunnel.matches_host_key('[127.0.0.1]:22058 ssh-ed25519 AAA', 'ssh-ed25519 AAA laptop'))
        self.assertFalse(tunnel.matches_host_key('[127.0.0.1]:22058 ssh-ed25519 BBB', 'ssh-ed25519 AAA laptop'))
        self.assertFalse(tunnel.matches_host_key('', 'ssh-ed25519 AAA laptop'))

    def test_standby_waits_for_matching_existing_tunnel_to_disappear(self):
        with patch.dict(tunnel.os.environ, {'SLON_RELAY_STANDBY': '1'}, clear=False), \
             patch.object(tunnel, 'tunnel_config', return_value={'jump': ''}), \
             patch.object(tunnel, 'probe', side_effect=[True, True, False]) as probe, \
             patch.object(tunnel, 'run_tunnel', return_value=0) as run, \
             patch.object(tunnel.time, 'sleep') as sleep:
            self.assertEqual(tunnel.main(), 0)
            self.assertEqual(probe.call_count, 3)
            self.assertEqual(sleep.call_count, 2)
            run.assert_called_once_with('')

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
