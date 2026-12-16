"""Manage individual restricted phone keys on the configured SSH relay."""
import json
import hashlib
from pathlib import Path
import re
import shlex
import subprocess

try:
    from . import relay_config
except ImportError:
    import relay_config


def current():
    return relay_config.load()


def current_credentials_for(relay):
    """Use newer credentials only for the exact same pinned relay endpoint."""
    original = relay_config.validate(relay)
    identity = ('target', 'port', 'remotePort', 'fingerprint')
    if not original['fingerprint']:
        return original
    endpoint = f"{original['target']}:{original['port']}:{original['remotePort']}:{original['fingerprint']}"
    base = hashlib.sha256(endpoint.encode()).hexdigest()[:20]
    root = Path.home() / '.config/slon/relays'
    try:
        service_id = json.loads((root / (base + '.active.json')).read_text())['serviceId']
        if not isinstance(service_id, str) or not re.fullmatch(r'[0-9a-f]{20}', service_id):
            raise ValueError('Invalid relay service identifier')
        latest = relay_config.validate(json.loads((root / (service_id + '.json')).read_text()))
        if latest and all(original[field] == latest[field] for field in identity):
            return latest
    except (OSError, ValueError, KeyError, TypeError):
        pass
    try:
        latest = current()
        if latest and all(original[field] == latest[field] for field in identity):
            return latest
    except (OSError, ValueError):
        pass
    return original


def change_key(action, device_id, key=None, *, relay=None, resolve_credentials=True):
    if relay is None:
        config = current()
    elif resolve_credentials:
        config = current_credentials_for(relay)
    else:
        config = relay_config.validate(relay)
    if not config:
        raise ValueError('Сначала настройте сервер для подключения')
    script = (Path(__file__).with_name('relay_authorize.py')).read_text()
    is_nonroot = '@' in config['target'] and not config['target'].startswith('root@')
    command = ('sudo -n /usr/local/lib/slon/relay_authorize.py' if is_nonroot
               else 'python3 -c ' + shlex.quote(script))
    # The administrative route may work directly even if a configured jump fails.
    args = relay_config.options(config, jump='') + [config['target'], command]
    request = {'action': action, 'id': device_id, 'key': key, 'port': config['remotePort']}
    result = subprocess.run(args, input=json.dumps(request) + '\n', text=True,
                            capture_output=True, timeout=15, check=True,
                            env=relay_config.ssh_env(config))
    if json.loads(result.stdout).get('ok') is not True:
        raise ValueError('Relay did not confirm the change')


def route(*, relay=None):
    config = relay_config.validate(relay) if relay is not None else current()
    if not config:
        raise ValueError('Сначала настройте сервер для подключения')
    args = relay_config.options(config, jump='') + ['-G', config['target']]
    result = subprocess.run(args, text=True, capture_output=True, timeout=5, check=True)
    settings = {}
    for line in result.stdout.splitlines():
        fields = line.split(' ', 1)
        if len(fields) == 2 and fields[0] not in settings:
            settings[fields[0]] = fields[1]
    host = settings.get('hostname', '')
    port = int(settings.get('port', '22'))
    if not host or not 1 <= port <= 65535:
        raise ValueError('Relay SSH configuration is incomplete')
    fingerprint = config['fingerprint']
    if not fingerprint:
        result = subprocess.run(relay_config.options(config, jump='') + [config['target'],
            'ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub -E sha256'],
            text=True, capture_output=True, timeout=10, check=True,
            env=relay_config.ssh_env(config))
        fields = result.stdout.split()
        if len(fields) < 2 or not fields[1].startswith('SHA256:'):
            raise ValueError('Relay host key is unavailable')
        fingerprint = fields[1]
    return {'host': '127.0.0.1', 'port': config['remotePort'], 'jumpHost': host,
            'jumpPort': port, 'jumpUser': 'slon-relay', 'jumpFingerprint': fingerprint}
