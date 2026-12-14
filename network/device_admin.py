#!/usr/bin/python3
"""Privileged, fixed-purpose manager for the dedicated SLON SSH endpoint.

Install this file and its two imports in a root-owned directory. Invoke via
pkexec and send a small JSON request on stdin. Paths are deliberately fixed.
"""
import fcntl
import ipaddress
import json
import os
from pathlib import Path
import pwd
import re
import select
import subprocess
import sys
import tempfile

from device_authorizations import AuthorizedDevices, normalize_key, validate_id, parse_entry
from ssh_policy import allow_address

SSHD = Path('/etc/ssh/sshd_config_slon')
FIREWALL = Path('/etc/ssh/slon-lan.nft')
KEYS = Path('/etc/ssh/slon_phone_authorized_keys')
LOCK = Path('/run/lock/slon-device-admin.lock')


def run_command(args, input_text=None):
    return subprocess.run(args, input=input_text, text=True, capture_output=True, check=True)


def local_peer(address, interfaces):
    peer = ipaddress.ip_address(address)
    if peer.version != 4 or peer.is_loopback or peer.is_unspecified or peer.is_multicast:
        return False
    for interface in interfaces:
        if 'UP' not in interface.get('flags', []) or 'LOOPBACK' in interface.get('flags', []):
            continue
        for entry in interface.get('addr_info', []):
            if entry.get('family') != 'inet' or entry.get('scope') != 'global':
                continue
            subnet = ipaddress.ip_interface(f"{entry['local']}/{entry['prefixlen']}").network
            if peer in subnet and peer not in (subnet.network_address, subnet.broadcast_address) and str(peer) != entry['local']:
                return True
    return False


def atomic_write(path, data):
    if path.is_symlink() or not path.is_file():
        raise ValueError(f'Unexpected file {path}')
    info = path.stat()
    fd, temporary = tempfile.mkstemp(prefix='.slon-', dir=path.parent)
    try:
        os.fchmod(fd, info.st_mode & 0o777)
        os.fchown(fd, info.st_uid, info.st_gid)
        with os.fdopen(fd, 'w') as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def nft_script(config):
    return 'delete table inet slon_lan\n' + config


class EndpointManager:
    def __init__(self, sshd=SSHD, firewall=FIREWALL, keys=KEYS, runner=run_command):
        self.sshd, self.firewall, self.keys, self.run = sshd, firewall, keys, runner
        self.pending_network = None
        self.journal = self.sshd.with_name(self.sshd.name + '.pairing-journal')

    def _sync_journal_dir(self):
        fd = os.open(self.journal.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)

    def _clear_journal(self):
        if self.journal.exists() or self.journal.is_symlink():
            self.journal.unlink()
            self._sync_journal_dir()

    def _write_journal(self, entry):
        fd = os.open(self.journal, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW, 0o600)
        try:
            with os.fdopen(fd, 'w') as stream:
                json.dump(entry, stream)
                stream.flush()
                os.fsync(stream.fileno())
            self._sync_journal_dir()
        except Exception:
            self.journal.unlink(missing_ok=True)
            raise

    def recover(self, *, reload_sshd=True):
        """Finish an interrupted provisional registration under the helper lock."""
        if not self.journal.exists() and not self.journal.is_symlink():
            return False
        if self.journal.is_symlink() or not self.journal.is_file():
            raise ValueError('Unsafe pairing recovery journal')
        info = self.journal.stat()
        if info.st_uid != os.geteuid() or info.st_mode & 0o077 or info.st_size > 262144:
            raise ValueError('Unsafe pairing recovery journal')
        entry = json.loads(self.journal.read_text())
        device_id = entry['id']
        validate_id(device_id)
        public_key = normalize_key(entry['key'])
        old_sshd, new_sshd = entry['old_sshd'], entry['new_sshd']
        old_firewall, new_firewall = entry['old_firewall'], entry['new_firewall']
        cancelled_sshd = entry['cancelled_sshd']
        if not all(isinstance(value, str) for value in
                   (old_sshd, new_sshd, old_firewall, new_firewall, cancelled_sshd)):
            raise ValueError('Invalid pairing recovery journal')
        if self.keys.is_symlink() or not self.keys.is_file():
            raise ValueError('Unsafe authorized keys during recovery')
        entries = [item for line in self.keys.read_text().splitlines() if (item := parse_entry(line))]
        matching = [item for item in entries if item[0] in ('slon-device-' + device_id, 'slon-pending-' + device_id)]
        if any(item[1] != public_key for item in matching) or len(matching) > 1:
            raise ValueError('Conflicting device key during recovery')
        if matching and matching[0][0] == 'slon-device-' + device_id:
            self._clear_journal()
            return True
        current_sshd, current_firewall = self.sshd.read_text(), self.firewall.read_text()
        if current_sshd not in (old_sshd, new_sshd, cancelled_sshd) or current_firewall not in (old_firewall, new_firewall):
            raise ValueError('SLON network configuration changed during pairing')
        AuthorizedDevices(self.keys).remove(device_id)
        fd, candidate = tempfile.mkstemp(prefix='.slon-sshd-', dir=self.sshd.parent)
        try:
            with os.fdopen(fd, 'w') as stream:
                stream.write(cancelled_sshd)
            self.run(['/usr/bin/sshd', '-t', '-f', candidate])
            self.run(['/usr/bin/nft', '--check', '-f', '-'], nft_script(old_firewall))
        finally:
            os.unlink(candidate)
        try:
            atomic_write(self.sshd, cancelled_sshd)
            atomic_write(self.firewall, old_firewall)
            self.run(['/usr/bin/nft', '-f', '-'], nft_script(old_firewall))
            if reload_sshd:
                self.run(['/usr/bin/systemctl', 'kill', '--kill-whom=main', '--signal=HUP', 'slon-lan-ssh.service'])
        except Exception:
            atomic_write(self.sshd, current_sshd)
            atomic_write(self.firewall, current_firewall)
            self.run(['/usr/bin/nft', '-f', '-'], nft_script(current_firewall))
            if reload_sshd:
                self.run(['/usr/bin/systemctl', 'kill', '--kill-whom=main', '--signal=HUP', 'slon-lan-ssh.service'])
            raise
        self._clear_journal()
        return True

    def register(self, user, device_id, public_key, address):
        validate_id(device_id)
        public_key = normalize_key(public_key)
        interfaces = json.loads(self.run(['/usr/bin/ip', '-j', '-4', 'address', 'show']).stdout)
        if not local_peer(address, interfaces):
            raise ValueError('Phone is not on an active local network')
        old_sshd, old_firewall = self.sshd.read_text(), self.firewall.read_text()
        new_sshd, new_firewall = allow_address(old_sshd, old_firewall, user, address)
        account = pwd.getpwnam(user)
        installed_server = Path(account.pw_dir) / '.local/opt/slon-flutter/runtime/server/slon.py'
        if installed_server.is_file():
            old_command = re.compile(r'^ForceCommand /usr/bin/python3 \S+/server/slon\.py[ \t]*$', re.MULTILINE)
            if len(old_command.findall(new_sshd)) != 1:
                raise ValueError('Unexpected SLON SSH command')
            new_sshd = old_command.sub(f'ForceCommand /usr/bin/python3 {installed_server}', new_sshd, count=1)
        # A cancelled invitation must undo only its temporary address. Keep
        # independent SSH migrations, such as ExposeAuthInfo and ForceCommand.
        allow_line = re.compile(r'^[ \t]*AllowUsers[ \t]+[^\n]*$', re.MULTILINE)
        previous_allow = allow_line.findall(old_sshd)
        if len(previous_allow) != 1 or len(allow_line.findall(new_sshd)) != 1:
            raise ValueError('Unexpected SSH AllowUsers configuration')
        cancelled_sshd = allow_line.sub(lambda _: previous_allow[0], new_sshd, count=1)
        # Validate before touching the active service or authorization file.
        fd, candidate = tempfile.mkstemp(prefix='.slon-sshd-', dir=self.sshd.parent)
        try:
            with os.fdopen(fd, 'w') as stream:
                stream.write(new_sshd)
            self.run(['/usr/bin/sshd', '-t', '-f', candidate])
            self.run(['/usr/bin/nft', '--check', '-f', '-'], nft_script(new_firewall))
        finally:
            os.unlink(candidate)
        self._write_journal({'id': device_id, 'key': public_key, 'old_sshd': old_sshd,
                             'new_sshd': new_sshd, 'cancelled_sshd': cancelled_sshd,
                             'old_firewall': old_firewall, 'new_firewall': new_firewall})
        auth = AuthorizedDevices(self.keys)
        authorized = False
        files_changed = False
        try:
            if new_sshd != old_sshd or new_firewall != old_firewall:
                atomic_write(self.sshd, new_sshd)
                files_changed = True
                atomic_write(self.firewall, new_firewall)
                self.run(['/usr/bin/nft', '-f', '-'], nft_script(new_firewall))
                self.run(['/usr/bin/systemctl', 'kill', '--kill-whom=main', '--signal=HUP', 'slon-lan-ssh.service'])
            auth.add(device_id, public_key, provisional=True)
            authorized = True
            self.pending_network = (device_id, new_sshd, new_firewall, cancelled_sshd, old_firewall)
        except Exception:
            if authorized:
                auth.remove(device_id)
            if files_changed:
                atomic_write(self.sshd, old_sshd)
                atomic_write(self.firewall, old_firewall)
                self.run(['/usr/bin/nft', '-f', '-'], nft_script(old_firewall))
                self.run(['/usr/bin/systemctl', 'kill', '--kill-whom=main', '--signal=HUP', 'slon-lan-ssh.service'])
            self._clear_journal()
            raise

    def revoke(self, device_id):
        validate_id(device_id)
        AuthorizedDevices(self.keys).remove(device_id)
        pending = self.pending_network
        if pending is None or pending[0] != device_id:
            return
        _, current_sshd, current_firewall, previous_sshd, previous_firewall = pending
        if current_sshd != previous_sshd or current_firewall != previous_firewall:
            if self.sshd.read_text() != current_sshd or self.firewall.read_text() != current_firewall:
                raise ValueError('SLON network configuration changed during pairing')
            try:
                atomic_write(self.sshd, previous_sshd)
                atomic_write(self.firewall, previous_firewall)
                self.run(['/usr/bin/nft', '-f', '-'], nft_script(previous_firewall))
                self.run(['/usr/bin/systemctl', 'kill', '--kill-whom=main', '--signal=HUP', 'slon-lan-ssh.service'])
            except Exception:
                atomic_write(self.sshd, current_sshd)
                atomic_write(self.firewall, current_firewall)
                self.run(['/usr/bin/nft', '-f', '-'], nft_script(current_firewall))
                self.run(['/usr/bin/systemctl', 'kill', '--kill-whom=main', '--signal=HUP', 'slon-lan-ssh.service'])
                raise
        self.pending_network = None
        self._clear_journal()

    def commit(self, device_id):
        validate_id(device_id)
        AuthorizedDevices(self.keys).commit(device_id)
        self._clear_journal()
        if self.pending_network is not None and self.pending_network[0] == device_id:
            self.pending_network = None


def address_journal(manager):
    return manager.sshd.with_name(manager.sshd.name + '.address-journal')


def recover_address(manager, *, reload_sshd=True):
    """Recover while the caller holds the shared system policy lock."""
    journal = address_journal(manager)
    if not journal.exists() and not journal.is_symlink():
        return False
    # Deferred import avoids a cycle: the policy uses this helper's fixed
    # operations and journal primitives.
    from address_policy import AddressPolicy
    policy = AddressPolicy(manager.sshd, manager.firewall, manager.keys, LOCK, manager.run)
    return policy._recover_locked(reload_sshd=reload_sshd)


def cancel_registration(manager, device_id):
    """Retry a failed cancellation using the durable transaction journal."""
    try:
        manager.revoke(device_id)
    except (OSError, subprocess.SubprocessError):
        # revoke has already removed the provisional key. The journal holds
        # the previous network configuration and validates it before repair.
        # Keep reporting failure if recovery itself fails or has no journal.
        if not manager.recover():
            raise


def try_enable_address_recovery(user, host_address, runner=run_command):
    """Best effort: failure must not prevent ordinary phone registration."""
    if not isinstance(host_address, str):
        return False
    try:
        from address_setup import bootstrap_address_recovery
        interfaces = json.loads(runner(['/usr/bin/ip', '-j', '-4', 'address', 'show']).stdout)
        bootstrap_address_recovery(user, host_address, interfaces)
        return True
    except Exception:
        return False


def main():
    if os.geteuid() != 0:
        raise PermissionError('Administrator authorization is required')
    if sys.argv[1:] in (['--recover-offline'], ['--recover-online']):
        online = sys.argv[1] == '--recover-online'
        lockfd = os.open(LOCK, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
        with os.fdopen(lockfd, 'r+') as lock:
            manager = EndpointManager()
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                if online:
                    # A live registration owns the transaction. Never repair
                    # its provisional state until it releases the lock.
                    return
                # First installation starts this service while holding the same
                # lock. It has no pairing transaction to recover yet.
                if any(path.exists() or path.is_symlink() for path in (manager.journal, address_journal(manager))):
                    raise ValueError('Network recovery is already in progress')
                return
            recover_address(manager, reload_sshd=online)
            manager.recover(reload_sshd=online)
        return
    uid = int(os.environ.get('PKEXEC_UID', '-1'))
    if uid <= 0:
        raise PermissionError('Expected an authenticated desktop user')
    account = pwd.getpwuid(uid)
    request = json.loads(sys.stdin.buffer.readline(4097))
    if not isinstance(request, dict):
        raise ValueError('Invalid request')
    lockfd = os.open(LOCK, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    with os.fdopen(lockfd, 'r+') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        manager = EndpointManager()
        # A damaged recovery journal must never block revoking an unrelated
        # device's SSH key. New registrations still require safe recovery first.
        if request.get('action') != 'revoke':
            recover_address(manager)
            manager.recover()
        if request.get('action') == 'register':
            manager.register(account.pw_name, request['id'], request['key'], request['address'])
            recovery = try_enable_address_recovery(account.pw_name, request.get('hostAddress'))
            print(json.dumps({'pending': True, 'addressRecoveryPort': 2223 if recovery else None}), flush=True)
            # The key remains provisional until the phone has tested SSH and
            # the application has persisted its record. EOF or timeout revokes it.
            committed = False
            try:
                ready, _, _ = select.select([sys.stdin], [], [], 150)
                if ready:
                    line = sys.stdin.buffer.readline(4097)
                    if line:
                        command = json.loads(line)
                        if isinstance(command, dict) and command.get('action') == 'commit':
                            manager.commit(request['id'])
                            committed = True
            finally:
                if not committed:
                    cancel_registration(manager, request['id'])
            if not committed:
                print(json.dumps({'cancelled': True}), flush=True)
                return
        elif request.get('action') == 'revoke':
            manager.revoke(request['id'])
        else:
            raise ValueError('Unknown action')
    print(json.dumps({'ok': True}), flush=True)


if __name__ == '__main__':
    try:
        main()
    except (ValueError, KeyError, TypeError, OSError, subprocess.SubprocessError) as error:
        print(json.dumps({'error': str(error)}), file=sys.stderr, flush=True)
        sys.exit(1)
