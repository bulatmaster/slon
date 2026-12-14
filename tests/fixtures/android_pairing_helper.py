"""Isolated adapter for the real device helper; never changes system files."""
import json
import os
from pathlib import Path
import subprocess
import sys

root = Path(os.environ['SLON_TEST_ROOT'])
runtime = Path(os.environ['SLON_TEST_RUNTIME'])
sys.path.insert(0, str(runtime / 'network'))
import device_admin

uid = os.getuid()
os.environ['PKEXEC_UID'] = str(uid)
device_admin.os.geteuid = lambda: 0
device_admin.LOCK = root / 'helper.lock'


def runner(args, input_text=None):
    if args[0] == '/usr/bin/ip':
        interfaces = [{'flags': ['UP'], 'addr_info': [{'family': 'inet', 'scope': 'global',
                      'local': '192.168.77.2', 'prefixlen': 24}]}]
        return subprocess.CompletedProcess(args, 0, stdout=json.dumps(interfaces))
    # sshd/nft/systemctl are simulated; all config paths are temporary.
    return subprocess.CompletedProcess(args, 0, stdout='')


class FixtureEndpoint(device_admin.EndpointManager):
    def __init__(self):
        super().__init__(root / 'fixture_sshd', root / 'fixture_firewall',
                         root / 'authorized_keys', runner)

    def register(self, user, device_id, public_key, _address):
        # The emulator reaches the host through loopback NAT. Exercise the
        # real LAN policy against a simulated, isolated local address.
        super().register(user, device_id, public_key, '192.168.77.3')

    def revoke(self, device_id):
        if os.environ.get('SLON_ANDROID_CANCEL_FAIL_FIXTURE') == '1':
            raise ValueError('Simulated system rollback failure')
        super().revoke(device_id)


device_admin.EndpointManager = FixtureEndpoint
# This fixture never changes or enables host system services.
device_admin.try_enable_address_recovery = lambda *args: False
device_admin.main()
