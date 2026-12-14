"""Check whether a dedicated SSH session's public key remains authorized."""
import os
from pathlib import Path
import shlex


def authenticated_keys(auth_file=None):
    auth_file = auth_file if auth_file is not None else os.environ.get('SSH_USER_AUTH')
    if not auth_file:
        return set()
    try:
        keys = set()
        for line in Path(auth_file).read_text().splitlines():
            fields = line.split()
            if len(fields) >= 3 and fields[0] == 'publickey' and fields[1] == 'ssh-ed25519':
                keys.add(' '.join(fields[1:3]))
        return keys
    except OSError:
        return set()


def authenticated_device(registry, auth_file=None):
    """Identify a single confirmed device from the authenticated SSH key."""
    keys = authenticated_keys(auth_file)
    if not keys:
        return None
    matches = [device for device in registry.list()
               if device.get('public_key') in keys and not device.get('provisional')]
    if len(matches) != 1:
        return None
    return matches[0]


def phone_route(registry, auth_file=None):
    """Return only the public route belonging to this authenticated key."""
    device = authenticated_device(registry, auth_file)
    route = device.get('public_route') if device else None
    return dict(route) if isinstance(route, dict) else None


def authorized(auth_file=None, key_file=Path('/etc/ssh/slon_phone_authorized_keys')):
    auth_file = auth_file if auth_file is not None else os.environ.get('SSH_USER_AUTH')
    if not auth_file:
        # Old SSH endpoints do not expose identity information.
        return True
    try:
        credentials = Path(auth_file).read_text().splitlines()
        keys = set()
        for line in credentials:
            fields = line.split()
            if len(fields) >= 3 and fields[0] == 'publickey' and fields[1] == 'ssh-ed25519':
                keys.add((fields[1], fields[2]))
        if not keys:
            return False
        for line in key_file.read_text().splitlines():
            fields = shlex.split(line, comments=True)
            if any(tuple(fields[index:index + 2]) in keys for index in range(len(fields) - 1)):
                return True
        return False
    except (OSError, ValueError):
        return False
