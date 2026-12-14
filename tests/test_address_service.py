import json
import os
from pathlib import Path
import socket
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'network'))
import address_service


class AddressServiceTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.config = self.root / 'config'
        self.config.write_text(json.dumps({'user': 'alice', 'interface': 'wlan0'}))
        self.account = patch.object(address_service.pwd, 'getpwnam', return_value=SimpleNamespace(pw_uid=1000))
        self.account.start()
        self.addCleanup(self.account.stop)

    def test_journal_recovery_is_bounded_and_does_not_start_concurrent_workers(self):
        now = [0.0]
        children = []
        class Child:
            done = False
            def poll(self): return 1 if self.done else None
        def start(args, **kwargs):
            self.assertEqual(args[-1], '--recover-online')
            child = Child()
            children.append(child)
            return child
        sshd = self.root / 'sshd'
        retry = address_service.NetworkRecoveryRetry(sshd=sshd, clock=lambda: now[0], starter=start)
        retry.tick()
        self.assertEqual(children, [])
        journal = sshd.with_name('sshd.pairing-journal')
        journal.touch()
        retry.tick()
        self.assertEqual(len(children), 1)
        now[0] = 60
        retry.tick()
        self.assertEqual(len(children), 1)
        children[0].done = True
        retry.tick()
        self.assertEqual(len(children), 2)
        children[1].done = True
        now[0] = 61
        retry.tick()
        self.assertEqual(len(children), 2)
        journal.unlink()
        now[0] = 91
        retry.tick()
        self.assertEqual(len(children), 2)

    def test_only_protected_explicit_config_and_nonroot_user_are_accepted(self):
        self.assertEqual(address_service.load_config(self.config), ('alice', 'wlan0'))
        for data in ({'user': 'alice', 'interface': 'lo'},
                     {'user': 'alice', 'interface': 123},
                     {'user': 'root@other', 'interface': 'wlan0'},
                     {'user': 'alice', 'interface': 'wlan0', 'port': 22}):
            self.config.write_text(json.dumps(data))
            with self.assertRaises(ValueError):
                address_service.load_config(self.config)
        self.config.write_text(json.dumps({'user': 'alice', 'interface': 'wlan0'}))
        with patch.object(address_service.pwd, 'getpwnam', return_value=SimpleNamespace(pw_uid=0)):
            with self.assertRaises(ValueError):
                address_service.load_config(self.config)
        os.chmod(self.config, 0o666)
        with self.assertRaises(ValueError):
            address_service.load_config(self.config)
        link = self.root / 'link'
        link.symlink_to(self.config)
        with self.assertRaises(OSError):
            address_service.load_config(link)

    def test_listener_binds_only_configured_active_address_and_ssh_account(self):
        sshd = self.root / 'sshd'
        sshd.write_text('AllowUsers alice@127.0.0.1 alice@192.168.1.3\n')
        interfaces = [{'flags': ['UP'], 'addr_info': [{'family': 'inet', 'scope': 'global',
                       'local': '192.168.1.2', 'prefixlen': 24}]}]
        with patch.object(address_service, 'AddressServer') as server:
            address_service.make_server('alice', '192.168.1.2', interfaces, sshd=sshd)
            self.assertEqual(server.call_args.args[0], ('192.168.1.2', 2223))
        with self.assertRaisesRegex(ValueError, 'active interface'):
            address_service.make_server('alice', '192.168.1.5', interfaces, sshd=sshd)
        with self.assertRaisesRegex(ValueError, 'not configured'):
            address_service.make_server('bob', '192.168.1.2', interfaces, sshd=sshd)

    def test_interface_address_changes_close_old_listener_and_open_new(self):
        class FakeSelector:
            def __init__(self): self.registered = []
            def register(self, server, events, data): self.registered.append(server)
            def unregister(self, server): self.registered.remove(server)
        class FakeServer:
            def __init__(self, address): self.address, self.closed = address, False
            def server_close(self): self.closed = True
        made = []
        def factory(user, address, interfaces, **kwargs):
            self.assertEqual(kwargs['interface'], 'wlan0')
            server = FakeServer(address)
            made.append(server)
            return server
        selector = FakeSelector()
        listeners = address_service.InterfaceListeners('alice', 'wlan0', selector, factory=factory)
        def interfaces(address):
            return [{'ifname': 'wlan0', 'flags': ['UP'], 'addr_info': [
                {'family': 'inet', 'scope': 'global', 'local': address, 'prefixlen': 24}]},
                {'ifname': 'eth0', 'flags': ['UP'], 'addr_info': [
                {'family': 'inet', 'scope': 'global', 'local': '10.0.0.2', 'prefixlen': 24}]}]
        listeners.refresh(interfaces('192.168.1.2'))
        self.assertEqual(list(listeners.servers), ['192.168.1.2'])
        self.assertTrue(listeners.ready)
        listeners.refresh(interfaces('192.168.2.2'))
        self.assertTrue(made[0].closed)
        self.assertEqual(list(listeners.servers), ['192.168.2.2'])
        listeners.refresh([])
        self.assertTrue(made[1].closed)
        self.assertEqual(selector.registered, [])
        self.assertFalse(listeners.ready)
        listeners.close()

    def test_busy_address_prevents_readiness_until_all_listeners_bind(self):
        class FakeSelector:
            def register(self, *args): pass
            def unregister(self, *args): pass
        class FakeServer:
            def server_close(self): pass
        busy = {'192.168.1.3'}
        def factory(user, address, interfaces, **kwargs):
            if address in busy:
                raise OSError('port occupied')
            return FakeServer()
        listeners = address_service.InterfaceListeners('alice', 'wlan0', FakeSelector(), factory=factory)
        interfaces = [{'ifname': 'wlan0', 'flags': ['UP'], 'addr_info': [
            {'family': 'inet', 'scope': 'global', 'local': address, 'prefixlen': 24}
            for address in ('192.168.1.2', '192.168.1.3')]}]
        listeners.refresh(interfaces)
        self.assertFalse(listeners.ready)
        busy.clear()
        listeners.refresh(interfaces)
        self.assertTrue(listeners.ready)
        listeners.close()

    def test_systemd_notification_uses_actual_unix_socket(self):
        path = str(self.root / 'notify.sock')
        with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as receiver:
            receiver.bind(path)
            receiver.settimeout(1)
            with patch.dict(os.environ, {'NOTIFY_SOCKET': path}):
                address_service.notify_ready()
            self.assertEqual(receiver.recv(256), b'READY=1')
