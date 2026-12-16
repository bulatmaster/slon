"""Local registry of explicitly paired SSH devices.

This registry does not itself grant or revoke SSH access. The privileged endpoint
manager must apply the corresponding authorization before reporting success.
"""
import base64
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import struct
import tempfile
import time
import uuid


def parse_key(value):
    if not isinstance(value, str) or '\n' in value or '\r' in value:
        raise ValueError('Invalid public key')
    fields = value.split()
    if len(fields) != 2 or fields[0] != 'ssh-ed25519':
        raise ValueError('Expected an Ed25519 public key without options')
    try:
        data = base64.b64decode(fields[1], validate=True)
    except (ValueError, TypeError) as exc:
        raise ValueError('Invalid public key encoding') from exc
    prefix = struct.pack('>I', 11) + b'ssh-ed25519' + struct.pack('>I', 32)
    if len(data) != len(prefix) + 32 or not data.startswith(prefix):
        raise ValueError('Invalid Ed25519 public key')
    return 'ssh-ed25519 ' + base64.b64encode(data).decode(), 'SHA256:' + base64.b64encode(hashlib.sha256(data).digest()).decode().rstrip('=')


def valid_name(name):
    if not isinstance(name, str) or not name.strip() or len(name) > 80 or any(ord(c) < 32 for c in name):
        raise ValueError('Invalid device name')
    return name.strip()


class DeviceRegistry:
    def __init__(self, path):
        self.path = Path(path)

    def _transaction(self, operation):
        self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        lock_path = self.path.with_name(self.path.name + '.lock')
        fd = os.open(lock_path, os.O_CREAT | os.O_RDWR, 0o600)
        with os.fdopen(fd, 'r+') as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            if self.path.exists():
                document = json.loads(self.path.read_text())
                if document.get('version') != 1 or not isinstance(document.get('devices'), list):
                    raise ValueError('Unsupported device registry')
            else:
                document = {'version': 1, 'devices': []}
            result, changed = operation(document['devices'])
            if changed:
                fd, temporary = tempfile.mkstemp(prefix='.devices-', dir=self.path.parent)
                try:
                    with os.fdopen(fd, 'w') as stream:
                        json.dump(document, stream, ensure_ascii=False)
                        stream.write('\n')
                        stream.flush()
                        os.fsync(stream.fileno())
                    os.replace(temporary, self.path)
                finally:
                    if os.path.exists(temporary):
                        os.unlink(temporary)
            return result

    def list(self):
        return self._transaction(lambda devices: ([dict(item) for item in devices], False))

    def add(self, name, key, *, provisional=False):
        name = valid_name(name)
        key, fingerprint = parse_key(key)
        def apply(devices):
            if any(item['public_key'] == key for item in devices):
                raise ValueError('Device key is already registered')
            item = {'id': uuid.uuid4().hex, 'name': name, 'public_key': key,
                    'fingerprint': fingerprint, 'added_at': int(time.time())}
            if provisional:
                item['provisional'] = True
            devices.append(item)
            return dict(item), True
        return self._transaction(apply)

    def confirm(self, device_id):
        def apply(devices):
            item = next((item for item in devices if item['id'] == device_id), None)
            if item is None:
                raise KeyError(device_id)
            changed = item.pop('provisional', None) is not None
            return dict(item), changed
        return self._transaction(apply)

    def rename(self, device_id, name):
        name = valid_name(name)
        def apply(devices):
            item = next((item for item in devices if item['id'] == device_id), None)
            if item is None:
                raise KeyError(device_id)
            item['name'] = name
            return dict(item), True
        return self._transaction(apply)

    def set_relay(self, device_id, relay):
        try:
            from .relay_config import validate
        except ImportError:
            from relay_config import validate
        relay = validate(relay) if relay is not None else None
        def apply(devices):
            item = next((item for item in devices if item['id'] == device_id), None)
            if item is None:
                raise KeyError(device_id)
            item['relay'] = relay
            return dict(item), True
        return self._transaction(apply)

    def set_route(self, device_id, relay, route):
        try:
            from .relay_config import validate
        except ImportError:
            from relay_config import validate
        relay = validate(relay)
        fields = ('host', 'port', 'jumpHost', 'jumpPort', 'jumpUser', 'jumpFingerprint')
        if not isinstance(route, dict) or any(field not in route for field in fields):
            raise ValueError('Invalid phone relay route')
        route = {field: route[field] for field in fields}
        if (route['host'] != '127.0.0.1' or route['jumpUser'] != 'slon-relay'
                or not isinstance(route['jumpHost'], str) or not re.fullmatch(r'[A-Za-z0-9_:][A-Za-z0-9_.:%-]{0,252}', route['jumpHost'])
                or not isinstance(route['jumpFingerprint'], str)
                or not re.fullmatch(r'SHA256:[A-Za-z0-9+/]{43}', route['jumpFingerprint'])
                or any(isinstance(route[field], bool) or not isinstance(route[field], int)
                       or not 1 <= route[field] <= 65535 for field in ('port', 'jumpPort'))):
            raise ValueError('Invalid phone relay route')
        def apply(devices):
            item = next((item for item in devices if item['id'] == device_id), None)
            if item is None:
                raise KeyError(device_id)
            old = item.get('relay')
            if old and item.get('public_route') and old != relay:
                previous = item.setdefault('relay_history', [])
                if not isinstance(previous, list):
                    raise ValueError('Invalid relay history')
                if old not in previous:
                    previous.append(old)
            item['relay'] = relay
            item['public_route'] = route
            return dict(item), True
        return self._transaction(apply)

    def remove(self, device_id):
        def apply(devices):
            for index, item in enumerate(devices):
                if item['id'] == device_id:
                    return devices.pop(index), True
            raise KeyError(device_id)
        return self._transaction(apply)
