#!/usr/bin/env python3
"""Local relay setup invoked from the desktop settings dialog."""
import json
from contextlib import contextmanager
import fcntl
import os
from pathlib import Path
import secrets
import subprocess
import sys
import uuid

try:
    from . import relay_setup, relay_config, relay_secret
    from .relay_cleanup import PendingRelayRemovals
except ImportError:
    import relay_setup
    import relay_config
    import relay_secret
    from relay_cleanup import PendingRelayRemovals


def emit(event, **fields):
    print(json.dumps({'event': event, **fields}, ensure_ascii=False), flush=True)


@contextmanager
def setup_lock():
    # All relays share relay.json, so updates to different servers must also
    # serialize. The kernel releases this lock if the setup process dies.
    directory = Path.home() / '.config/slon'
    directory.mkdir(parents=True, mode=0o700, exist_ok=True)
    fd = os.open(directory / 'relay-setup.lock', os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as error:
            raise ValueError('Другая настройка relay уже выполняется. Дождитесь её завершения.') from error
        yield
    finally:
        os.close(fd)


def main():
    if len(sys.argv) != 3 or sys.argv[1] not in ('scan', 'apply'):
        raise ValueError('Некорректная операция')
    runtime = Path(sys.argv[2])
    request = json.loads(sys.stdin.buffer.readline(16385))
    if not isinstance(request, dict):
        raise ValueError('Некорректные настройки')
    host, port = request['host'], int(request['port'])
    if sys.argv[1] == 'scan':
        emit('scan', **relay_setup.scan(host, port))
        return
    with setup_lock():
        apply(runtime, request, host, port)


def apply(runtime, request, host, port):
    relay_id, config = relay_setup.candidate(host, port, request['user'], request.get('identity', ''),
        request['key'], request['fingerprint'], remote_port=int(request.get('remotePort', 22058)))
    config = relay_config.validate(config)
    secret_id = ''
    secret_created = False
    installed = False
    try:
        password = request.get('password', '')
        clear_password = request.get('clearPassword', False)
        if not isinstance(password, str) or not isinstance(clear_password, bool):
            raise ValueError('Некорректные данные для входа на сервер')
        if password and clear_password:
            raise ValueError('Выберите пароль или вход по SSH-ключу')
        relay_setup.recover_rotation(relay_id)
        old_id = relay_setup.active_service_id(relay_id)
        profile_path = Path.home() / '.config/slon/relays' / (old_id + '.json')
        if old_id != relay_id and not profile_path.is_file():
            raise ValueError('Не найдена сохранённая конфигурация службы relay')
        existing = relay_config.validate(json.loads(profile_path.read_text())) if profile_path.exists() else None
        if existing and not existing['serviceId']:
            existing['serviceId'] = old_id
        if existing and any(existing[field] != config[field] for field in
                            ('target', 'port', 'remotePort', 'fingerprint', 'knownHosts', 'jump')):
            raise ValueError('Сохранённая служба relay не соответствует серверу')
        reuse_password = bool(existing and existing['secretId'] and not password
                              and not clear_password and existing['identity'] == config['identity'])
        same_password = reuse_password
        if existing and existing['secretId'] and password:
            try:
                same_password = secrets.compare_digest(relay_secret.read(existing['secretId']).encode(), password.encode())
            except (OSError, ValueError, subprocess.SubprocessError):
                pass
        elif existing and not existing['secretId'] and not password:
            same_password = True
        rotate = bool(existing and (not same_password or existing['identity'] != config['identity']))
        if reuse_password:
            secret_id = existing['secretId']
            config = relay_config.validate({**config, 'secretId': secret_id})
        elif password:
            if existing and same_password:
                secret_id = existing['secretId']
            else:
                secret_id = uuid.uuid4().hex
                relay_secret.store(secret_id, password)
                secret_created = True
            config = relay_config.validate({**config, 'secretId': secret_id})
        service_id = uuid.uuid4().hex[:20] if rotate else old_id
        config = relay_config.validate({**config, 'serviceId': service_id})
        emit('progress', message='Проверяю доступ и настраиваю сервер…')
        relay_setup.provision(config, sudo_password=request.get('sudoPassword', ''))
        emit('progress', message='Проверяю подключение телефона через сервер…')
        relay_setup.verify_phone_route(config)
        emit('progress', message='Настраиваю постоянный туннель…')
        try:
            if rotate:
                unit = relay_setup.rotate_system_tunnel(relay_id, old_id, service_id, config, runtime)
            else:
                unit = relay_setup.install_system_tunnel(
                    service_id, config, runtime, activate_config=relay_setup.activate)
        except relay_setup.RelayRollbackError:
            # A service may still depend on this secret after failed cleanup.
            installed = True
            raise
        installed = True
        emit('done', service=unit)
    finally:
        if secret_created and not installed:
            try:
                pending = PendingRelayRemovals().list()
                if not any(isinstance(item, dict) and item['relay'].get('secretId') == secret_id for item in pending):
                    relay_secret.delete(secret_id)
            except (OSError, ValueError, subprocess.SubprocessError):
                pass


if __name__ == '__main__':
    try:
        main()
    except subprocess.CalledProcessError:
        emit('error', message='Не удалось войти по SSH или применить настройки. Проверьте доступ, ключ и права пользователя.')
        sys.exit(1)
    except subprocess.TimeoutExpired:
        emit('error', message='Сервер не ответил вовремя. Проверьте сеть и доступ по SSH.')
        sys.exit(1)
    except (ValueError, KeyError, TypeError, OSError, subprocess.SubprocessError) as error:
        emit('error', message=str(error))
        sys.exit(1)
