import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch
from server.local_route import local_route, local_hostname


class LocalRouteTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.config = self.root / 'config'
        self.config.write_text(json.dumps({'user': 'alice', 'interface': 'wlan0'}))
        self.active = True
        self.interfaces = [{'ifname': 'wlan0', 'flags': ['UP'], 'addr_info': [
            {'family': 'inet', 'scope': 'global', 'local': '192.168.1.2', 'prefixlen': 24}]},
            {'ifname': 'eth0', 'flags': ['UP'], 'addr_info': [
                {'family': 'inet', 'scope': 'global', 'local': '10.0.0.2', 'prefixlen': 24}]}]

    def runner(self, command, **kwargs):
        if command[0] == '/usr/bin/systemctl':
            return subprocess.CompletedProcess(command, 0 if self.active else 3, stdout=b'')
        return subprocess.CompletedProcess(command, 0, stdout=json.dumps(self.interfaces).encode())

    def route(self):
        with patch('server.local_route.socket.gethostname', return_value='laptop'):
            return local_route(self.config, owner_uid=os.getuid(), user='alice', runner=self.runner)

    def test_only_active_configured_interface_is_returned_and_address_can_change(self):
        self.assertEqual(self.route(), {'addresses': ['192.168.1.2'], 'port': 2223, 'hostname': 'laptop.local'})
        self.interfaces[0]['addr_info'][0]['local'] = '192.168.2.5'
        self.assertEqual(self.route(), {'addresses': ['192.168.2.5'], 'port': 2223, 'hostname': 'laptop.local'})
        self.active = False
        self.assertIsNone(self.route())

    def test_hostname_is_a_bounded_single_mdns_label(self):
        for value in ('host.example', '-host', 'host-', 'a' * 64, 'name with space'):
            with patch('server.local_route.socket.gethostname', return_value=value):
                self.assertIsNone(local_hostname())
        with patch('server.local_route.socket.gethostname', return_value='My-Laptop'):
            self.assertEqual(local_hostname(), 'my-laptop.local')

    def test_untrusted_or_invalid_configuration_fails_closed(self):
        self.assertIsNone(local_route(self.config, owner_uid=os.getuid(), user='other', runner=self.runner))
        self.config.chmod(0o666)
        self.assertIsNone(self.route())
        self.config.chmod(0o644)
        self.config.unlink()
        self.config.symlink_to(self.root / 'missing')
        self.assertIsNone(self.route())
