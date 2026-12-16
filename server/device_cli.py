#!/usr/bin/env python3
"""Local-only device administration used by the desktop UI."""
import json
import os
from pathlib import Path
import subprocess
import sys

from devices import DeviceRegistry
from relay_cleanup import PendingRelayRemovals
import relay_manager
import device_relay


def revoke_device(device_id, registry, pending):
    # Serialize the entire operation with pairing, route changes and cleanup.
    # Otherwise a concurrent route update can reauthorize a revoked device.
    try:
        lockfd = pending.session_lock()
    except BlockingIOError as error:
        raise ValueError('Другая операция с устройствами ещё выполняется. Повторите отзыв позже.') from error
    try:
        device = next((item for item in registry.list() if item['id'] == device_id), None)
        if device is None:
            raise ValueError('Device not found')
        relay = device.get('relay')
        relays = []
        for item in [*(device.get('relay_history') or []), relay]:
            if (item is not None or 'relay' not in device) and item not in relays:
                relays.append(item)
        # Persist every route before the privileged local removal. A later
        # retry checks the authoritative key file before touching any relay.
        pending.save_intent(device, relays)
        command = ['/usr/bin/pkexec', '/usr/local/lib/slon/device_admin.py']
        request = json.dumps({'action': 'revoke', 'id': device_id}) + '\n'
        response = subprocess.run(command, input=request, text=True, capture_output=True, timeout=120, check=True)
        if json.loads(response.stdout).get('ok') is not True:
            raise ValueError('Local authorization was not removed')
        for item in relays:
            pending.add(device_id, item)
        relay_removed = True
        for item in relays:
            try:
                relay_manager.change_key('remove', device_id, relay=item)
                pending.remove(device_id, item)
            except (OSError, ValueError, subprocess.SubprocessError):
                relay_removed = False
        registry.remove(device_id)
        from relay_cleanup import sync_dir
        sync_dir(registry.path.parent)
        pending.clear_intent(device_id)
        return {'local_revoked': True, 'relay_revoked': relay_removed}
    finally:
        os.close(lockfd)


def main():
    if len(sys.argv) not in (2, 3, 4):
        raise ValueError('Invalid operation')
    action = sys.argv[1]
    registry = DeviceRegistry(Path.home() / '.local/state/slon/devices.json')
    if action == 'list' and len(sys.argv) == 2:
        result = registry.list()
    elif action == 'rename' and len(sys.argv) == 4:
        result = registry.rename(sys.argv[2], sys.argv[3])
    elif action == 'enable-relay' and len(sys.argv) == 3:
        device_relay.enable(sys.argv[2], registry, PendingRelayRemovals())
        result = {'ok': True}
    elif action == 'revoke' and len(sys.argv) == 3:
        result = revoke_device(sys.argv[2], registry, PendingRelayRemovals())
    else:
        raise ValueError('Invalid operation')
    print(json.dumps(result, ensure_ascii=False))


if __name__ == '__main__':
    try:
        main()
    except (ValueError, KeyError, TypeError, OSError, subprocess.SubprocessError) as error:
        print(json.dumps({'error': str(error)}, ensure_ascii=False), file=sys.stderr)
        sys.exit(1)
