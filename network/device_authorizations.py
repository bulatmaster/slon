"""Manage tagged device entries in a dedicated SSH authorized_keys file.

The caller is responsible for authorization and for ensuring that the SSH
endpoint applies its own ForceCommand and forwarding restrictions.
"""
import base64
import fcntl
import os
from pathlib import Path
import re
import shlex
import tempfile


MARKER = 'slon-device-'
PENDING_MARKER = 'slon-pending-'


def normalize_key(value):
    if not isinstance(value, str) or '\n' in value or '\r' in value:
        raise ValueError('Invalid key')
    fields = value.split()
    if len(fields) != 2 or fields[0] != 'ssh-ed25519':
        raise ValueError('Expected an Ed25519 public key')
    try:
        blob = base64.b64decode(fields[1], validate=True)
    except ValueError as exc:
        raise ValueError('Invalid key encoding') from exc
    prefix = b'\x00\x00\x00\x0bssh-ed25519\x00\x00\x00\x20'
    if len(blob) != len(prefix) + 32 or not blob.startswith(prefix):
        raise ValueError('Invalid Ed25519 key')
    return 'ssh-ed25519 ' + base64.b64encode(blob).decode()


def validate_id(device_id):
    if not isinstance(device_id, str) or not re.fullmatch(r'[0-9a-f]{32}', device_id):
        raise ValueError('Invalid device ID')
    return MARKER + device_id


def parse_entry(line):
    try:
        fields = shlex.split(line, comments=True)
    except ValueError:
        return None
    if len(fields) != 3 or fields[0] != 'ssh-ed25519' or not re.fullmatch(r'slon-(?:device|pending)-[0-9a-f]{32}', fields[2]):
        return None
    try:
        return fields[2], normalize_key(' '.join(fields[:2]))
    except ValueError:
        return None


class AuthorizedDevices:
    def __init__(self, path):
        self.path = Path(path)

    def _change(self, operation):
        lockfile = self.path.with_name(self.path.name + '.lock')
        fd = os.open(lockfile, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
        with os.fdopen(fd, 'r+') as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            if self.path.is_symlink():
                raise ValueError('Authorized keys file must not be a symlink')
            lines = self.path.read_text().splitlines() if self.path.exists() else []
            output = operation(lines)
            if output == lines:
                return
            old_stat = self.path.stat() if self.path.exists() else None
            fd, temporary = tempfile.mkstemp(prefix='.slon-keys-', dir=self.path.parent)
            try:
                if old_stat:
                    os.fchmod(fd, old_stat.st_mode & 0o777)
                    os.fchown(fd, old_stat.st_uid, old_stat.st_gid)
                else:
                    os.fchmod(fd, 0o600)
                with os.fdopen(fd, 'w') as stream:
                    stream.write('\n'.join(output) + ('\n' if output else ''))
                    stream.flush()
                    os.fsync(stream.fileno())
                os.replace(temporary, self.path)
                # The marker transition must survive a crash before the phone
                # is told that registration or revocation has completed.
                directory = os.open(self.path.parent, os.O_RDONLY | os.O_DIRECTORY)
                try:
                    os.fsync(directory)
                finally:
                    os.close(directory)
            finally:
                if os.path.exists(temporary):
                    os.unlink(temporary)

    def add(self, device_id, public_key, *, provisional=False):
        confirmed = validate_id(device_id)
        marker = (PENDING_MARKER + device_id) if provisional else confirmed
        public_key = normalize_key(public_key)
        def change(lines):
            for line in lines:
                entry = parse_entry(line)
                if entry and entry[0] in (confirmed, PENDING_MARKER + device_id):
                    if entry[1] == public_key:
                        return lines
                    raise ValueError('Device ID already exists with another key')
                try:
                    fields = shlex.split(line, comments=True)
                except ValueError:
                    continue
                if any(fields[i:i + 2] == public_key.split() for i in range(len(fields) - 1)):
                    raise ValueError('Key already authorized')
            return [*lines, public_key + ' ' + marker]
        self._change(change)

    def commit(self, device_id):
        confirmed = validate_id(device_id)
        provisional = PENDING_MARKER + device_id
        def change(lines):
            found = False
            result = []
            for line in lines:
                entry = parse_entry(line)
                if entry and entry[0] == provisional:
                    result.append(entry[1] + ' ' + confirmed)
                    found = True
                else:
                    result.append(line)
                    if entry and entry[0] == confirmed:
                        found = True
            if not found:
                raise ValueError('Provisional key not found')
            return result
        self._change(change)

    def remove(self, device_id):
        marker = validate_id(device_id)
        provisional = PENDING_MARKER + device_id
        def change(lines):
            return [line for line in lines if not ((entry := parse_entry(line)) and entry[0] in (marker, provisional))]
        self._change(change)
