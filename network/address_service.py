#!/usr/bin/python3
"""System-owned entry point for the local address-recovery listener.

Configuration is created by a privileged setup flow and names the chosen
network interface.
"""
import ipaddress
import json
import os
from pathlib import Path
import pwd
import re
import selectors
import socket
import stat
import subprocess
import time

from address_challenge import AddressChallenge, confirmed_key, sign_host_identity, verify_signature
from address_listener import AddressServer, RequestLimiter
from address_policy import AddressPolicy
from device_admin import FIREWALL, KEYS, LOCK, SSHD, local_peer, run_command

CONFIG = Path('/etc/ssh/slon-address-recovery.json')
PORT = 2223


def load_config(path=CONFIG):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, 'rb') as stream:
        info = os.fstat(stream.fileno())
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid()
                or info.st_mode & 0o022 or info.st_size > 4096):
            raise ValueError('Unsafe address recovery configuration')
        raw = stream.read(4097)
    if len(raw) > 4096:
        raise ValueError('Invalid address recovery configuration')
    config = json.loads(raw)
    if not isinstance(config, dict) or set(config) != {'user', 'interface'}:
        raise ValueError('Invalid address recovery configuration')
    user, interface = config['user'], config['interface']
    if not isinstance(user, str) or not re.fullmatch(r'[A-Za-z_][A-Za-z0-9_-]*', user):
        raise ValueError('Invalid account')
    account = pwd.getpwnam(user)
    if account.pw_uid <= 0:
        raise ValueError('Invalid account')
    if not isinstance(interface, str) or not re.fullmatch(r'[A-Za-z0-9_.-]{1,15}', interface) or interface in ('.', '..', 'lo'):
        raise ValueError('Invalid network interface')
    return user, interface


def active_interfaces():
    return json.loads(run_command(['/usr/bin/ip', '-j', '-4', 'address', 'show']).stdout)


def make_server(user, address, interfaces, *, sshd=SSHD, firewall=FIREWALL,
                keys=KEYS, lock=LOCK, runner=run_command, port=PORT, interface=None, limiter=None):
    active = {entry['local'] for interface in interfaces
              if 'UP' in interface.get('flags', []) and 'LOOPBACK' not in interface.get('flags', [])
              for entry in interface.get('addr_info', [])
              if entry.get('family') == 'inet' and entry.get('scope') == 'global'}
    if address not in active:
        raise ValueError('Configured address is not on an active interface')
    # The configured local account must already be authorized by the dedicated
    # SSH configuration; the phone never chooses a user or system path.
    config = Path(sshd).read_text()
    lines = re.findall(r'^\s*AllowUsers\s+([^\n#]+)', config, re.MULTILINE)
    if len(lines) != 1 or not any(item.startswith(user + '@') for item in lines[0].split()):
        raise ValueError('Account is not configured for SLON SSH')
    policy = AddressPolicy(sshd, firewall, keys, lock, runner)
    challenge = AddressChallenge(lambda key: confirmed_key(keys, key), verify_signature)
    def peer_is_local(peer):
        current = json.loads(runner(['/usr/bin/ip', '-j', '-4', 'address', 'show']).stdout)
        if interface is not None:
            current = [item for item in current if item.get('ifname') == interface]
        return local_peer(peer, current)
    return AddressServer((address, port), challenge,
        peer_is_local, lambda peer, key: policy.allow(user, peer, key), limiter=limiter,
        host_identity=sign_host_identity)


def interface_addresses(interfaces, name):
    addresses = set()
    for interface in interfaces:
        if (interface.get('ifname') != name or 'UP' not in interface.get('flags', [])
                or 'LOOPBACK' in interface.get('flags', [])):
            continue
        for entry in interface.get('addr_info', []):
            if entry.get('family') != 'inet' or entry.get('scope') != 'global':
                continue
            try:
                ip = ipaddress.ip_address(entry['local'])
                if ip.version == 4 and not (ip.is_loopback or ip.is_unspecified or ip.is_multicast):
                    addresses.add(str(ip))
            except (ValueError, KeyError, TypeError):
                continue
    return addresses


class InterfaceListeners:
    def __init__(self, user, interface, selector, *, factory=make_server):
        self.user, self.interface, self.selector, self.factory = user, interface, selector, factory
        self.servers = {}
        self.addresses = set()
        self.limiter = RequestLimiter()

    def refresh(self, interfaces):
        addresses = interface_addresses(interfaces, self.interface)
        self.addresses = addresses
        for address in set(self.servers) - addresses:
            server = self.servers.pop(address)
            self.selector.unregister(server)
            server.server_close()
        for address in addresses - set(self.servers):
            try:
                server = self.factory(self.user, address, interfaces, interface=self.interface, limiter=self.limiter)
                try:
                    self.selector.register(server, selectors.EVENT_READ, server)
                except Exception:
                    server.server_close()
                    raise
                self.servers[address] = server
            except OSError:
                # Another process may temporarily occupy the port; retry later.
                continue

    def close(self):
        for server in self.servers.values():
            self.selector.unregister(server)
            server.server_close()
        self.servers.clear()

    @property
    def ready(self):
        return bool(self.addresses) and self.addresses == set(self.servers)


def notify_ready():
    endpoint = os.environ.get('NOTIFY_SOCKET')
    if not endpoint:
        return
    if endpoint.startswith('@'):
        endpoint = '\0' + endpoint[1:]
    with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as channel:
        channel.connect(endpoint)
        channel.sendall(b'READY=1')


class NetworkRecoveryRetry:
    """Retry abandoned network transactions without blocking the listener."""
    def __init__(self, *, sshd=SSHD, clock=time.monotonic, starter=subprocess.Popen):
        self.journals = (sshd.with_name(sshd.name + '.pairing-journal'),
                         sshd.with_name(sshd.name + '.address-journal'))
        self.clock, self.starter = clock, starter
        self.next_attempt = 0
        self.process = None

    def tick(self):
        if self.process is not None:
            if self.process.poll() is None:
                return
            self.process = None
        now = self.clock()
        if now < self.next_attempt or not any(p.exists() or p.is_symlink() for p in self.journals):
            return
        self.next_attempt = now + 30
        try:
            self.process = self.starter(
                ['/usr/bin/python3', '/usr/local/lib/slon/device_admin.py', '--recover-online'],
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                close_fds=True)
        except OSError:
            # A temporary process or resource failure is retried on a later tick.
            pass


def main():
    if os.geteuid() != 0:
        raise PermissionError('Administrator service required')
    user, interface = load_config()
    with selectors.DefaultSelector() as selector:
        listeners = InterfaceListeners(user, interface, selector)
        recovery = NetworkRecoveryRetry()
        notified = False
        try:
            while True:
                recovery.tick()
                try:
                    listeners.refresh(active_interfaces())
                except (OSError, ValueError, subprocess.SubprocessError):
                    # Preserve existing listeners on a temporary ip command failure.
                    pass
                if listeners.ready and not notified:
                    notify_ready()
                    notified = True
                for event, _ in selector.select(timeout=5):
                    event.data._handle_request_noblock()
        finally:
            listeners.close()


if __name__ == '__main__':
    main()
