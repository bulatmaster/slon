"""Run the real managed pairing protocol with isolated helper and files."""
import os
from pathlib import Path
import subprocess
import sys

root = Path(os.environ['SLON_TEST_ROOT'])
runtime = Path(os.environ['SLON_TEST_RUNTIME'])
sys.path.insert(0, str(runtime / 'server'))
import pairing_manager
import pairing_server
import relay_config

original_popen = subprocess.Popen
helper = Path(__file__).with_name('android_pairing_helper.py')


def isolated_popen(args, *positional, **kwargs):
    if args and args[0] == '/usr/bin/pkexec':
        return original_popen([sys.executable, str(helper)], *positional, **kwargs)
    return original_popen(args, *positional, **kwargs)


subprocess.Popen = isolated_popen


class LocalOnlyRelay:
    def current(self):
        return dict(relay_config.DEFAULT)

    def change_key(self, action, *_args, **_kwargs):
        if action == 'add':
            raise OSError('Isolated test has no relay')


OriginalManager = pairing_manager.ManagedPairing


class FixtureManager(OriginalManager):
    def __init__(self, endpoint, _address, emit):
        if os.environ.get('SLON_ANDROID_CANCEL_FIXTURE') == '1' and os.environ.get('SLON_ANDROID_LOST_ACK_FIXTURE') == '1':
            raise ValueError('Choose one simulated failure')
        if os.environ.get('SLON_ANDROID_CANCEL_FIXTURE') == '1' or os.environ.get('SLON_ANDROID_CANCEL_FAIL_FIXTURE') == '1':
            original_request = endpoint.request
            def request(path, body, peer):
                if path == '/ack':
                    raise pairing_server.PairingError('Simulated lost confirmation')
                return original_request(path, body, peer)
            endpoint.request = request
        if os.environ.get('SLON_ANDROID_LOST_ACK_FIXTURE') == '1' or os.environ.get('SLON_ANDROID_FORGET_FIXTURE') == '1':
            original_request = endpoint.request
            lost = [False]
            def request(path, body, peer):
                result = original_request(path, body, peer)
                if path == '/ack' and not lost[0]:
                    lost[0] = True
                    raise pairing_server.PairingError('Simulated lost acknowledgement')
                return result
            endpoint.request = request
        original_finish = endpoint.finish
        def finish(profile):
            profile.update(localHost='10.0.2.2', localPort=int(os.environ['SLON_TEST_PORT']),
                           host='10.0.2.2', port=int(os.environ['SLON_TEST_PORT']))
            original_finish(profile)
        endpoint.finish = finish
        super().__init__(endpoint, '10.0.2.2', emit, relay=LocalOnlyRelay())


pairing_manager.ManagedPairing = FixtureManager
sys.argv = ['pairing_server.py', '--address', '127.0.0.1', '--managed']
pairing_server.main()
