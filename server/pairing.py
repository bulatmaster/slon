"""Short-lived pairing state, independent of the UI and transport.

The caller authenticates the transport and installs the key only after approval.
No device is authorized by this module alone.
"""
import base64
import hashlib
import hmac
import secrets
import subprocess
import tempfile
import threading
import time
from pathlib import Path

try:
    from .devices import parse_key, valid_name
except ImportError:
    from devices import parse_key, valid_name


class PairingError(ValueError):
    pass


def verify_ed25519(public_key, message, signature):
    """Verify a raw Ed25519 signature with the system OpenSSL executable."""
    key, _ = parse_key(public_key)
    wire = base64.b64decode(key.split()[1], validate=True)
    # RFC 8410 SubjectPublicKeyInfo prefix for an Ed25519 public key.
    der = bytes.fromhex('302a300506032b6570032100') + wire[-32:]
    if len(signature) != 64:
        return False
    with tempfile.TemporaryDirectory(prefix='slon-pairing-') as directory:
        root = Path(directory)
        (root / 'public.der').write_bytes(der)
        (root / 'message').write_bytes(message)
        (root / 'signature').write_bytes(signature)
        result = subprocess.run(
            ['openssl', 'pkeyutl', '-verify', '-pubin', '-keyform', 'DER',
             '-inkey', str(root / 'public.der'), '-rawin', '-in', str(root / 'message'),
             '-sigfile', str(root / 'signature')],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=5,
            check=False,
        )
        return result.returncode == 0


class Invitation:
    def __init__(self, *, lifetime=120, clock=time.monotonic, verifier=verify_ed25519):
        if lifetime <= 0 or lifetime > 600:
            raise ValueError('Invalid invitation lifetime')
        self._clock = clock
        self._deadline = clock() + lifetime
        self._verifier = verifier
        self._secret = secrets.token_bytes(32)
        self._challenge = None
        self._key = None
        self._name = None
        self._state = 'waiting'
        self._failures = 0
        self._lock = threading.Lock()

    @property
    def secret(self):
        return base64.urlsafe_b64encode(self._secret).decode().rstrip('=')

    def _ensure_live(self):
        if self._clock() >= self._deadline:
            self._state = 'expired'
        if self._state in ('expired', 'cancelled', 'complete'):
            raise PairingError('Invitation is no longer valid')

    def _check_secret(self, secret):
        if not isinstance(secret, str) or not hmac.compare_digest(self.secret, secret):
            self._failures += 1
            if self._failures >= 5:
                self._state = 'cancelled'
            raise PairingError('Invalid invitation')

    def begin(self, secret, name, public_key):
        with self._lock:
            self._ensure_live()
            self._check_secret(secret)
            if self._state != 'waiting':
                raise PairingError('Invitation is already in use')
            try:
                self._key, fingerprint = parse_key(public_key)
                self._name = valid_name(name)
            except ValueError as exc:
                raise PairingError(str(exc)) from exc
            self._challenge = secrets.token_bytes(32)
            self._state = 'proof'
            return {'challenge': base64.urlsafe_b64encode(self._challenge).decode().rstrip('='),
                    'fingerprint': fingerprint}

    def prove(self, secret, signature):
        with self._lock:
            self._ensure_live()
            self._check_secret(secret)
            if self._state != 'proof':
                raise PairingError('Unexpected proof')
            try:
                if not isinstance(signature, str) or len(signature) > 128:
                    raise ValueError('Invalid signature')
                signed = base64.b64decode(signature + '=' * (-len(signature) % 4), altchars=b'-_', validate=True)
                valid = self._verifier(self._key, self._challenge, signed)
            except (ValueError, OSError, subprocess.SubprocessError):
                valid = False
            if not valid:
                self._state = 'cancelled'
                raise PairingError('Invalid proof of key ownership')
            digest = hashlib.sha256(self._secret + self._challenge + self._key.encode()).digest()
            code = str(int.from_bytes(digest[:8], 'big') % 1000000).zfill(6)
            self._state = 'approval'
            return {'code': code, 'name': self._name, 'public_key': self._key}

    def check_pending(self, secret):
        with self._lock:
            self._ensure_live()
            self._check_secret(secret)
            if self._state not in ('approval', 'approved'):
                raise PairingError('Device has not proved key ownership')

    def approve(self):
        with self._lock:
            self._ensure_live()
            if self._state != 'approval':
                raise PairingError('Device has not proved key ownership')
            self._state = 'approved'
            return {'name': self._name, 'public_key': self._key}

    def complete(self, secret):
        with self._lock:
            self._ensure_live()
            self._check_secret(secret)
            if self._state != 'approved':
                raise PairingError('Device has not been approved')
            self._state = 'complete'

    def ensure_approved(self):
        with self._lock:
            self._ensure_live()
            if self._state != 'approved':
                raise PairingError('Device has not been approved')

    def cancel(self):
        with self._lock:
            if self._state != 'complete':
                self._state = 'cancelled'
