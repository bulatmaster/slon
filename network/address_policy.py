"""Transactional address authorization after a verified device proof.

Not a network listener. Callers must pass the actual socket peer and an
account selected by trusted local configuration, never by the phone.
"""
import fcntl
import json
import os
from pathlib import Path
import tempfile

from address_challenge import confirmed_key
from device_admin import EndpointManager, atomic_write, local_peer, nft_script
from ssh_policy import allow_address


class AddressPolicy:
    def __init__(self, sshd, firewall, keys, lock, runner):
        self.sshd, self.firewall, self.keys, self.lock = map(Path, (sshd, firewall, keys, lock))
        self.run = runner
        self.pairing = EndpointManager(self.sshd, self.firewall, self.keys, runner)
        self.manager = EndpointManager(self.sshd, self.firewall, self.keys, runner)
        # Reuse the protected journal machinery with a distinct transaction.
        self.manager.journal = self.sshd.with_name(self.sshd.name + '.address-journal')

    def _validate(self, sshd, firewall):
        fd, candidate = tempfile.mkstemp(prefix='.slon-address-', dir=self.sshd.parent)
        try:
            with os.fdopen(fd, 'w') as stream:
                stream.write(sshd)
            self.run(['/usr/bin/sshd', '-t', '-f', candidate])
            self.run(['/usr/bin/nft', '--check', '-f', '-'], nft_script(firewall))
        finally:
            os.unlink(candidate)

    def _sync_config_dirs(self):
        for directory in {self.sshd.parent, self.firewall.parent}:
            fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY)
            try:
                os.fsync(fd)
            finally:
                os.close(fd)

    def _apply(self, sshd, firewall, *, reload_sshd=True):
        atomic_write(self.sshd, sshd)
        atomic_write(self.firewall, firewall)
        self._sync_config_dirs()
        self.run(['/usr/bin/nft', '-f', '-'], nft_script(firewall))
        if reload_sshd:
            self.run(['/usr/bin/systemctl', 'kill', '--kill-whom=main', '--signal=HUP', 'slon-lan-ssh.service'])

    def _recover_locked(self, *, reload_sshd=True):
        journal = self.manager.journal
        if not journal.exists() and not journal.is_symlink():
            return False
        if journal.is_symlink() or not journal.is_file():
            raise ValueError('Unsafe address recovery journal')
        info = journal.stat()
        if info.st_uid != os.geteuid() or info.st_mode & 0o077 or info.st_size > 262144:
            raise ValueError('Unsafe address recovery journal')
        data = json.loads(journal.read_text())
        old_sshd, new_sshd = data['old_sshd'], data['new_sshd']
        old_firewall, new_firewall = data['old_firewall'], data['new_firewall']
        if not all(isinstance(item, str) for item in (old_sshd, new_sshd, old_firewall, new_firewall)):
            raise ValueError('Invalid address recovery journal')
        if (self.sshd.read_text() not in (old_sshd, new_sshd)
                or self.firewall.read_text() not in (old_firewall, new_firewall)):
            raise ValueError('SLON network configuration changed during address recovery')
        self._validate(old_sshd, old_firewall)
        self._apply(old_sshd, old_firewall, reload_sshd=reload_sshd)
        self.manager._clear_journal()
        return True

    def recover(self, *, reload_sshd=True):
        fd = os.open(self.lock, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
        with os.fdopen(fd, 'r+') as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            return self._recover_locked(reload_sshd=reload_sshd)

    def allow(self, user, peer, key):
        fd = os.open(self.lock, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
        with os.fdopen(fd, 'r+') as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            # Serialize with pairing/revocation and finish both interrupted
            # transactions before changing the same SSH and firewall files.
            self._recover_locked()
            self.pairing.recover()
            if not confirmed_key(self.keys, key):
                raise ValueError('Device not authorized')
            interfaces = json.loads(self.run(['/usr/bin/ip', '-j', '-4', 'address', 'show']).stdout)
            if not local_peer(peer, interfaces):
                raise ValueError('Phone is not on an active local network')
            old_sshd, old_firewall = self.sshd.read_text(), self.firewall.read_text()
            new_sshd, new_firewall = allow_address(old_sshd, old_firewall, user, peer)
            if (new_sshd, new_firewall) == (old_sshd, old_firewall):
                return False
            self._validate(new_sshd, new_firewall)
            self.manager._write_journal(dict(old_sshd=old_sshd, new_sshd=new_sshd,
                old_firewall=old_firewall, new_firewall=new_firewall))
            try:
                self._apply(new_sshd, new_firewall)
            except Exception:
                # If rollback fails the journal remains for the next recovery.
                self._recover_locked()
                raise
            self.manager._clear_journal()
            return True
