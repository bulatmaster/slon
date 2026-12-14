import unittest
import shutil
import subprocess
import tempfile
import os
from pathlib import Path
from unittest.mock import patch
from server import relay_provision_remote as relay
from server.relay_provision_remote import render_config, effective_is_restricted


class RelayProvisionTest(unittest.TestCase):
    def test_isolated_full_provision_and_real_ssh_forwarding(self):
        if not all(shutil.which(name) for name in ('unshare', 'mount', 'ip', 'useradd', 'sshd', 'ssh', 'openssl')):
            self.skipTest('Namespace or OpenSSH tools are unavailable')
        probe = subprocess.run(['unshare', '-Urnm', '--map-auto', 'sh', '-c',
                                'test "$(cat /proc/self/setgroups)" = allow'], capture_output=True)
        if probe.returncode:
            self.skipTest('User namespaces with subordinate UID/GID mappings are unavailable')
        env = {**os.environ, 'SLON_TEST_OUTER_NAMESPACES': '|'.join(
            os.readlink('/proc/self/ns/' + name) for name in ('user', 'mnt', 'net'))}
        fixture = Path(__file__).parent / 'fixtures/isolated_relay_provision.py'
        result = subprocess.run(['unshare', '-Urnm', '--map-auto', '/usr/bin/python3', str(fixture)],
                                capture_output=True, text=True, timeout=60, env=env)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('restricted SSH forwarding passed', result.stdout)

    def test_validate_before_replacement_and_restore_on_reload_failure(self):
        sshd, keygen = shutil.which('sshd'), shutil.which('ssh-keygen')
        if not sshd or not keygen:
            self.skipTest('OpenSSH is unavailable')
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            host_key = root / 'host'
            subprocess.run([keygen, '-q', '-t', 'ed25519', '-N', '', '-f', str(host_key)], check=True)
            config = root / 'sshd_config'
            original = 'HostKey ' + str(host_key) + '\n'
            updated = render_config(original, 22058)
            config.write_text(original)
            def validate(*args):
                self.assertEqual(config.read_text(), original)
                return subprocess.run(args, text=True, capture_output=True, check=True, timeout=10)
            with patch.object(relay, 'run', side_effect=validate), \
                 patch.object(relay, 'install_admin_helper', return_value=lambda: None), \
                 patch.object(relay.subprocess, 'run', wraps=subprocess.run) as runner:
                # Only systemctl is faked; sshd validates the real staged file.
                real_run = runner._mock_wraps
                def run_command(args, *a, **kw):
                    if args[0] == 'systemctl':
                        return subprocess.CompletedProcess(args, 1)
                    return real_run(args, *a, **kw)
                runner.side_effect = run_command
                with self.assertRaisesRegex(ValueError, 'применить SSH'):
                    relay.apply_sshd_config(config, original, updated, 22058, sshd, {})
            self.assertEqual(config.read_text(), original)
            self.assertEqual(list(root.glob('.slon-sshd-*')), [])
            invalid = updated + '\nInvalidSlonTestDirective yes\n'
            with self.assertRaises(subprocess.CalledProcessError):
                relay.apply_sshd_config(config, original, invalid, 22058, sshd, {})
            self.assertEqual(config.read_text(), original)
            self.assertEqual(list(root.glob('.slon-sshd-*')), [])

    def test_config_changed_during_validation_is_not_overwritten(self):
        with tempfile.TemporaryDirectory() as directory:
            config = Path(directory) / 'sshd_config'
            original = 'Port 22\n'
            config.write_text(original)
            updated = render_config(original, 22058)
            def validate(*args):
                if '-T' in args:
                    return subprocess.CompletedProcess(args, 0, stdout=(
                        'allowtcpforwarding local\nallowstreamlocalforwarding no\npermittunnel no\n'
                        'permitopen 127.0.0.1:22058\npermittty no\nx11forwarding no\n'
                        'passwordauthentication no\nkbdinteractiveauthentication no\n'
                        'authenticationmethods publickey\npermituserrc no\n'))
                return subprocess.CompletedProcess(args, 0, stdout='')
            def helper(*args):
                config.write_text('Port 2222\n')
                return lambda: None
            with patch.object(relay, 'run', side_effect=validate), patch.object(relay, 'install_admin_helper', side_effect=helper):
                with self.assertRaisesRegex(ValueError, 'изменилась'):
                    relay.apply_sshd_config(config, original, updated, 22058, '/usr/bin/sshd', {})
            self.assertEqual(config.read_text(), 'Port 2222\n')

    def test_real_sshd_rejects_earlier_match_overriding_tunnel_restrictions(self):
        sshd, keygen = shutil.which('sshd'), shutil.which('ssh-keygen')
        if not sshd or not keygen:
            self.skipTest('OpenSSH is unavailable')
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            host_key = root / 'host'
            subprocess.run([keygen, '-q', '-t', 'ed25519', '-N', '', '-f', str(host_key)], check=True)
            config = root / 'sshd_config'
            def effective(original):
                config.write_text(render_config('HostKey ' + str(host_key) + '\n' + original, 22058))
                return subprocess.run([sshd, '-T', '-f', str(config), '-C',
                    'user=slon-relay,addr=127.0.0.1,host=localhost'], text=True, capture_output=True, check=True).stdout
            self.assertTrue(effective_is_restricted(effective(''), 22058))
            for directive in ('AllowStreamLocalForwarding yes', 'PermitTunnel yes'):
                output = effective('Match User slon-relay\n    ' + directive + '\n')
                self.assertFalse(effective_is_restricted(output, 22058), directive)

    def test_existing_configuration_preserved_and_update_is_idempotent(self):
        source = 'Port 22\nPasswordAuthentication no\nMatch User other\n  PermitTTY yes\n'
        result = render_config(source, 22058)
        self.assertIn(source.rstrip(), result)
        self.assertEqual(render_config(result, 22058), result)
        changed = render_config(result, 22059)
        self.assertEqual(changed.count('# BEGIN SLON RELAY'), 1)
        self.assertIn('PermitOpen 127.0.0.1:22058 127.0.0.1:22059', changed)
        self.assertIn('Match User other', changed)

    def test_invalid_or_unrestricted_configs_rejected(self):
        with self.assertRaises(ValueError):
            render_config('# BEGIN SLON RELAY\n', 1)
        with self.assertRaises(ValueError):
            render_config('', 65536)
        safe = ('allowtcpforwarding local\npermitopen 127.0.0.1:22058\npermittty no\n'
                'x11forwarding no\npermituserrc no\npasswordauthentication no\n'
                'kbdinteractiveauthentication no\nauthenticationmethods publickey\n'
                'allowstreamlocalforwarding no\npermittunnel no\n')
        self.assertTrue(effective_is_restricted(safe, 22058))
        self.assertFalse(effective_is_restricted(safe, 22058, ['127.0.0.1:22058', '127.0.0.1:22059']))
        self.assertFalse(effective_is_restricted(safe.replace('permittty no', 'permittty yes'), 22058))
        self.assertFalse(effective_is_restricted(safe.replace('allowstreamlocalforwarding no', 'allowstreamlocalforwarding yes'), 22058))
        self.assertFalse(effective_is_restricted(safe.replace('permittunnel no', 'permittunnel yes'), 22058))
        self.assertFalse(effective_is_restricted(safe.replace('permittunnel no\n', ''), 22058))
        self.assertFalse(effective_is_restricted(safe.replace('127.0.0.1:22058', 'any'), 22058))
        with self.assertRaises(ValueError):
            render_config('# BEGIN SLON RELAY\nPermitOpen any\n# END SLON RELAY\n', 22058)


if __name__ == '__main__':
    unittest.main()
