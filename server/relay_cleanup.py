"""Persist relay keys awaiting removal after an interrupted pairing."""
import fcntl
import json
import os
from pathlib import Path
import re
import shlex
import tempfile


def sync_dir(path):
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


class PendingRelayRemovals:
    def __init__(self, path=None):
        self.path = Path(path or Path.home() / '.local/state/slon/relay-removals.json')

    def _change(self, operation):
        self.path.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
        fd = os.open(self.path.with_name(self.path.name + '.lock'), os.O_CREAT | os.O_RDWR, 0o600)
        with os.fdopen(fd, 'r+') as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            ids = json.loads(self.path.read_text()) if self.path.exists() else []
            if not isinstance(ids, list):
                raise ValueError('Invalid pending relay removals')
            try:
                from .relay_config import validate
            except ImportError:
                from relay_config import validate
            for index, item in enumerate(ids):
                if isinstance(item, dict):
                    purpose = item.get('purpose', 'legacy')
                    if purpose not in ('registration', 'route-update', 'remove', 'remove-port', 'probe', 'legacy'):
                        raise ValueError('Invalid pending relay operation')
                    entry = {'id': item['id'], 'relay': validate(item['relay']), 'purpose': purpose}
                    if 'route' in item:
                        if not isinstance(item['route'], dict):
                            raise ValueError('Invalid pending phone route')
                        entry['route'] = item['route']
                    ids[index] = entry
            result = operation(ids)
            fd, temporary = tempfile.mkstemp(prefix='.relay-', dir=self.path.parent)
            try:
                with os.fdopen(fd, 'w') as stream:
                    json.dump(ids, stream)
                    stream.flush()
                    os.fsync(stream.fileno())
                os.replace(temporary, self.path)
                sync_dir(self.path.parent)
            finally:
                if os.path.exists(temporary):
                    os.unlink(temporary)
            return result

    def add(self, device_id, relay=None, *, purpose='remove', route=None):
        try:
            from .relay_config import validate, DEFAULT
        except ImportError:
            from relay_config import validate, DEFAULT
        if purpose not in ('registration', 'route-update', 'remove', 'remove-port', 'probe'):
            raise ValueError('Invalid pending relay operation')
        entry = {'id': device_id, 'relay': validate(relay or DEFAULT), 'purpose': purpose}
        if route is not None:
            if purpose != 'route-update' or not isinstance(route, dict):
                raise ValueError('Invalid pending phone route')
            entry['route'] = dict(route)
        def change(ids):
            for index, item in enumerate(ids):
                if isinstance(item, dict) and item['id'] == device_id and item['relay'] == entry['relay']:
                    ids[index] = entry
                    return
            ids.append(entry)
        self._change(change)

    def remove(self, device_id, relay=None):
        try:
            from .relay_config import validate, DEFAULT
        except ImportError:
            from relay_config import validate, DEFAULT
        relay = validate(relay or DEFAULT)
        def change(ids):
            ids[:] = [item for item in ids if not (isinstance(item, dict)
                      and item['id'] == device_id and item['relay'] == relay)]
            # Entries written before relay selection always refer to Caravan.
            if relay == DEFAULT and device_id in ids:
                ids.remove(device_id)
        self._change(change)

    def list(self):
        return self._change(lambda ids: list(ids))

    def session_lock(self):
        self.path.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
        fd = os.open(self.path.with_name('relay-session.lock'), os.O_CREAT | os.O_RDWR, 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except Exception:
            os.close(fd)
            raise
        return fd

    def intent_path(self, device_id):
        if not isinstance(device_id, str) or not re.fullmatch(r'[0-9a-f]{32}', device_id):
            raise ValueError('Invalid device ID')
        return self.path.with_name('revoke-' + device_id + '.json')

    def save_intent(self, device, relays):
        try:
            from .relay_config import validate, DEFAULT
            from .devices import parse_key
        except ImportError:
            from relay_config import validate, DEFAULT
            from devices import parse_key
        path = self.intent_path(device['id'])
        data = {'id': device['id'], 'public_key': parse_key(device['public_key'])[0],
                'relays': [validate(relay or DEFAULT) for relay in relays]}
        self.path.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
        fd, temporary = tempfile.mkstemp(prefix='.revoke-', dir=self.path.parent)
        try:
            with os.fdopen(fd, 'w') as stream:
                json.dump(data, stream)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, path)
            sync_dir(path.parent)
        finally:
            if os.path.exists(temporary):
                os.unlink(temporary)

    def clear_intent(self, device_id):
        path = self.intent_path(device_id)
        if path.exists():
            path.unlink()
            sync_dir(path.parent)


def authorization_state(device, key_file):
    """Return the durable SSH state; an unreadable file means unknown."""
    try:
        lines = Path(key_file).read_text().splitlines()
    except OSError:
        return None
    key = device['public_key'].split()
    markers = {'slon-device-' + device['id']: 'committed',
               'slon-pending-' + device['id']: 'provisional'}
    found = []
    for line in lines:
        try:
            fields = shlex.split(line, comments=True)
        except ValueError:
            if any(marker in line for marker in markers):
                return None
            continue
        present = [marker for marker in markers if marker in fields]
        if present:
            if len(fields) != 3 or len(present) != 1 or fields[2] != present[0] or fields[:2] != key:
                return None
            found.append(markers[present[0]])
    return found[0] if len(found) == 1 else 'missing' if not found else None


def recover_revocations(registry, pending, key_file):
    """Finish interrupted revocations, but only after local removal is proven.

    Caller holds the relay session lock. Unknown or conflicting state is left
    intact for a later retry; no remote authorization is changed speculatively.
    """
    try:
        from .devices import parse_key
        from .relay_config import validate
    except ImportError:
        from devices import parse_key
        from relay_config import validate
    for path in pending.path.parent.glob('revoke-*.json'):
        try:
            device_id = path.name.removeprefix('revoke-').removesuffix('.json')
            if pending.intent_path(device_id) != path or path.is_symlink():
                continue
            data = json.loads(path.read_text())
            if data['id'] != device_id or not isinstance(data['relays'], list) or not data['relays']:
                continue
            public = parse_key(data['public_key'])[0]
            relays = [validate(relay) for relay in data['relays']]
            device = next((item for item in registry.list() if item['id'] == device_id), None)
            if device is not None and device['public_key'] != public:
                continue
            state = authorization_state({'id': device_id, 'public_key': public}, key_file)
            if state == 'missing':
                for relay in relays:
                    pending.add(device_id, relay)
                if device is not None:
                    registry.remove(device_id)
                    sync_dir(registry.path.parent)
                pending.clear_intent(device_id)
        except (OSError, ValueError, KeyError, TypeError):
            continue


def retry_pending(*, registry=None, pending=None, key_file=Path('/etc/ssh/slon_phone_authorized_keys')):
    try:
        from . import relay_manager
        from .devices import DeviceRegistry
    except ImportError:
        import relay_manager
        from devices import DeviceRegistry
    pending = pending or PendingRelayRemovals()
    registry = registry or DeviceRegistry(Path.home() / '.local/state/slon/devices.json')
    try:
        fd = pending.session_lock()
    except BlockingIOError:
        return
    try:
        recover_revocations(registry, pending, key_file)
        devices = {item['id']: item for item in registry.list()}
        for item in pending.list():
            try:
                device_id = item if isinstance(item, str) else item['id']
                relay = None if isinstance(item, str) else item['relay']
                purpose = 'legacy' if isinstance(item, str) else item['purpose']
                device = devices.get(device_id)
                if device:
                    state = authorization_state(device, key_file)
                    if state is None or state == 'provisional':
                        continue
                    keep_route = False
                    if purpose == 'route-update' and device.get('public_route'):
                        try:
                            from .device_relay import same_authorization
                        except ImportError:
                            from device_relay import same_authorization
                        if device.get('relay') == relay:
                            keep_route = True
                        else:
                            # Older journals lack the public route; if it cannot
                            # be resolved, leave cleanup pending rather than risk
                            # revoking the active port.
                            proposed = item.get('route') or relay_manager.route(relay=relay)
                            keep_route = same_authorization(device['public_route'], proposed)
                    if state == 'committed' and (purpose in ('registration', 'legacy') or keep_route):
                        if device.get('provisional'):
                            registry.confirm(device_id)
                            device.pop('provisional', None)
                        pending.remove(device_id, relay)
                        continue
                action = 'remove-port' if purpose in ('route-update', 'remove-port') else 'remove'
                if purpose == 'probe':
                    try:
                        relay_manager.change_key(action, device_id, relay=relay, resolve_credentials=False)
                    except Exception:
                        relay_manager.change_key(action, device_id, relay=relay)
                else:
                    relay_manager.change_key(action, device_id, relay=relay)
                pending.remove(device_id, relay)
            except Exception:
                # Keep it for the next launch when the relay is reachable.
                continue
        for device_id, device in devices.items():
            if not device.get('provisional'):
                continue
            try:
                state = authorization_state(device, key_file)
                if state == 'committed':
                    registry.confirm(device_id)
                elif state == 'missing':
                    registry.remove(device_id)
            except (OSError, ValueError, KeyError):
                continue
    finally:
        os.close(fd)


if __name__ == '__main__':
    retry_pending()
    try:
        from relay_recovery import recover_ready_rotations
        recover_ready_rotations()
    except (OSError, ValueError):
        pass
