"""One-use proof for a paired device requesting a new local address.

This module does not listen on a network or change the SSH/firewall policy.
The caller must use the transport's actual peer address, check membership in
an active local subnet, rate-limit requests, and recheck authorization while
holding the system policy lock before applying changes.
"""
import base64
import ipaddress
import os
import secrets
import re
import stat
import subprocess
import tempfile
import threading
import time

from device_authorizations import MARKER, normalize_key, parse_entry

_DOMAIN = b'SLON local address recovery v1\0'
_HOST_DOMAIN = b'SLON host identity v1\0'
_HOST_NAMESPACE = 'slon-host-identity-v1'


def sign_host_identity(nonce, *, path='/etc/ssh/slon_host_ed25519_key', owner_uid=0):
    """Sign only a fixed-domain, random challenge with the protected SSH host key."""
    from pathlib import Path
    key = Path(path)
    if not isinstance(nonce, str) or not re.fullmatch(r'[A-Za-z0-9_-]{43}', nonce):
        raise ValueError('Invalid host identity challenge')
    raw = base64.b64decode(nonce + '=', altchars=b'-_', validate=True)
    if len(raw) != 32 or base64.urlsafe_b64encode(raw).decode().rstrip('=') != nonce:
        raise ValueError('Invalid host identity challenge')
    parent = key.parent.lstat()
    info = key.lstat()
    if (key.is_symlink() or not stat.S_ISREG(info.st_mode) or info.st_uid != owner_uid
            or info.st_mode & 0o077 or not stat.S_ISDIR(parent.st_mode)
            or parent.st_uid != owner_uid or parent.st_mode & 0o022):
        raise ValueError('Unsafe host key')
    with tempfile.TemporaryDirectory(prefix='slon-host-proof-') as directory:
        message = Path(directory) / 'message'
        message.write_bytes(_HOST_DOMAIN + raw)
        subprocess.run(['/usr/bin/ssh-keygen', '-Y', 'sign', '-f', str(key), '-n', _HOST_NAMESPACE,
                        str(message)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                       check=True, timeout=5)
        signature = message.with_suffix('.sig').read_text()
        if len(signature) > 2048 or not signature.startswith('-----BEGIN SSH SIGNATURE-----\n'):
            raise ValueError('Invalid host signature')
        return signature


def verify_signature(key, message, signature):
    """Verify Ed25519 using the system OpenSSL, without user-owned modules."""
    key = normalize_key(key)
    if not isinstance(message, bytes) or len(message) > 256 or len(signature) != 64:
        return False
    wire = base64.b64decode(key.split()[1], validate=True)
    public = bytes.fromhex('302a300506032b6570032100') + wire[-32:]
    try:
        with tempfile.TemporaryDirectory(prefix='slon-address-proof-') as directory:
            from pathlib import Path
            root = Path(directory)
            (root / 'public.der').write_bytes(public)
            (root / 'message').write_bytes(message)
            (root / 'signature').write_bytes(signature)
            result = subprocess.run(['/usr/bin/openssl', 'pkeyutl', '-verify', '-pubin',
                '-keyform', 'DER', '-inkey', str(root / 'public.der'), '-rawin',
                '-in', str(root / 'message'), '-sigfile', str(root / 'signature')],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=5, check=False)
            return result.returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def confirmed_key(path, key):
    """Accept only a unique confirmed entry from the protected key file."""
    key = normalize_key(key)
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, 'rb') as stream:
        info = os.fstat(stream.fileno())
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid()
                or info.st_mode & 0o022 or info.st_size > 1024 * 1024):
            raise ValueError('Unsafe authorized keys file')
        data = stream.read(1024 * 1024 + 1)
    if len(data) > 1024 * 1024:
        raise ValueError('Unsafe authorized keys file')
    entries = [item for line in data.decode('utf-8').splitlines()
               if (item := parse_entry(line)) and item[1] == key]
    return len(entries) == 1 and entries[0][0].startswith(MARKER)


class AddressChallenge:
    def __init__(self, authorized, verifier, *, clock=time.monotonic,
                 lifetime=20, capacity=64):
        if not 0 < lifetime <= 60 or not 1 <= capacity <= 1024:
            raise ValueError('Invalid challenge limits')
        self.authorized = authorized
        self.verifier = verifier
        self.clock = clock
        self.lifetime = lifetime
        self.capacity = capacity
        self.pending = {}
        self.lock = threading.Lock()

    @staticmethod
    def _peer(address):
        peer = ipaddress.ip_address(address)
        if peer.version != 4 or peer.is_loopback or peer.is_multicast or peer.is_unspecified:
            raise ValueError('Invalid peer address')
        return str(peer)

    def issue(self, address, key):
        peer = self._peer(address)
        key = normalize_key(key)
        with self.lock:
            now = self.clock()
            self.pending = {token: item for token, item in self.pending.items() if item[0] > now}
            if not self.authorized(key):
                raise ValueError('Device not authorized')
            if len(self.pending) >= self.capacity:
                raise ValueError('Too many challenges')
            nonce = secrets.token_bytes(32)
            token = base64.urlsafe_b64encode(nonce).decode().rstrip('=')
            message = _DOMAIN + ipaddress.ip_address(peer).packed + nonce
            self.pending[token] = (now + self.lifetime, peer, key, message)
            return token, base64.urlsafe_b64encode(message).decode().rstrip('=')

    def prove(self, address, token, signature):
        peer = self._peer(address)
        if not isinstance(token, str) or len(token) != 43:
            raise ValueError('Invalid challenge')
        with self.lock:
            item = self.pending.pop(token, None)
            if item is None or item[0] <= self.clock() or item[1] != peer:
                raise ValueError('Invalid challenge')
            if not self.authorized(item[2]):
                raise ValueError('Device not authorized')
            if not isinstance(signature, str) or len(signature) != 86:
                raise ValueError('Invalid signature')
            try:
                raw = base64.b64decode(signature + '==', altchars=b'-_', validate=True)
                valid = len(raw) == 64 and self.verifier(item[2], item[3], raw)
            except (ValueError, OSError):
                valid = False
            if not valid:
                raise ValueError('Invalid signature')
            return peer, item[2]
