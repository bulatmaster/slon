"""Local relay configuration, including a snapshot for each paired device."""
import json
import os
from pathlib import Path
import re

CONFIG = Path(os.environ.get('SLON_RELAY_CONFIG', Path.home() / '.config/slon/relay.json'))
DEFAULT = {'version': 1, 'target': 'caravan', 'port': None, 'identity': '',
           'jump': '', 'remotePort': 22058, 'knownHosts': '',
           'fingerprint': '', 'secretId': '', 'serviceId': ''}


def validate(value):
    if not isinstance(value, dict) or value.get('version') != 1:
        raise ValueError('Некорректная конфигурация сервера')
    result = dict(DEFAULT)
    result.update(value)
    target = result['target']
    if not isinstance(target, str) or not re.fullmatch(r'[A-Za-z0-9_:][A-Za-z0-9_.@:-]{0,253}', target) or target.count('@') > 1:
        raise ValueError('Некорректный адрес сервера')
    for key in ('port', 'remotePort'):
        number = result[key]
        if key == 'port' and number is None:
            continue
        if isinstance(number, bool) or not isinstance(number, int) or not 1 <= number <= 65535:
            raise ValueError('Некорректный порт сервера')
    identity = result['identity']
    if not isinstance(identity, str) or '\x00' in identity or '\n' in identity:
        raise ValueError('Некорректный путь к ключу')
    known_hosts = result['knownHosts']
    if not isinstance(known_hosts, str) or '\x00' in known_hosts or '\n' in known_hosts:
        raise ValueError('Некорректный файл доверенных ключей сервера')
    fingerprint = result['fingerprint']
    if not isinstance(fingerprint, str) or (fingerprint and not re.fullmatch(r'SHA256:[A-Za-z0-9+/]{43}', fingerprint)):
        raise ValueError('Некорректный отпечаток ключа сервера')
    secret_id = result['secretId']
    if not isinstance(secret_id, str) or (secret_id and not re.fullmatch(r'[0-9a-f]{32}', secret_id)):
        raise ValueError('Некорректный идентификатор пароля')
    service_id = result['serviceId']
    if not isinstance(service_id, str) or (service_id and not re.fullmatch(r'[0-9a-f]{20}', service_id)):
        raise ValueError('Некорректный идентификатор службы')
    jump = result['jump']
    if not isinstance(jump, str) or (jump and not re.fullmatch(r'[A-Za-z0-9_][A-Za-z0-9_.@-]{0,253}', jump)):
        raise ValueError('Некорректный промежуточный сервер')
    return {key: result[key] for key in DEFAULT}


LEGACY_UNIT = Path('/etc/systemd/system/caravan-reverse-ssh.service')


def load(path=CONFIG):
    try:
        return validate(json.loads(Path(path).read_text()))
    except FileNotFoundError:
        return dict(DEFAULT) if LEGACY_UNIT.is_file() else None


def options(config, *, jump=None):
    config = validate(config)
    ssh_config = Path.home() / '.ssh/config'
    args = ['/usr/bin/ssh', '-F', str(ssh_config if ssh_config.exists() else '/dev/null'),
            '-o', 'BatchMode=no' if config['secretId'] else 'BatchMode=yes',
            '-o', 'NumberOfPasswordPrompts=1', '-o', 'StrictHostKeyChecking=yes',
            '-o', 'ConnectTimeout=5']
    if config['port'] is not None:
        args += ['-p', str(config['port'])]
    if config['identity']:
        args += ['-i', str(Path(config['identity']).expanduser()), '-o', 'IdentitiesOnly=yes']
    if config['knownHosts']:
        args += ['-o', f"UserKnownHostsFile={Path(config['knownHosts']).expanduser()}",
                 '-o', 'GlobalKnownHostsFile=/dev/null']
    route = config['jump'] if jump is None else jump
    if route:
        args += ['-J', route]
    return args


def ssh_env(config):
    config = validate(config)
    env = os.environ.copy()
    if config['secretId']:
        env['SLON_RELAY_SECRET_ID'] = config['secretId']
        env['SSH_ASKPASS'] = str(Path(__file__).with_name('relay_askpass.py'))
        env['SSH_ASKPASS_REQUIRE'] = 'force'
        env.setdefault('DISPLAY', ':0')
    return env
