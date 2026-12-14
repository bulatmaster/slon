"""Store SSH passwords in the desktop Secret Service, never in relay profiles."""
import re
import subprocess


def _id(secret_id):
    if not isinstance(secret_id, str) or not re.fullmatch(r'[0-9a-f]{32}', secret_id):
        raise ValueError('Некорректный идентификатор секрета')
    return secret_id


def store(secret_id, password):
    _id(secret_id)
    if not isinstance(password, str) or not password or '\x00' in password or '\n' in password or '\r' in password:
        raise ValueError('Некорректный пароль')
    subprocess.run(['/usr/bin/secret-tool', 'store', '--label=SLON relay', 'slon-relay', secret_id],
                   input=password, text=True, capture_output=True, check=True, timeout=20)


def read(secret_id):
    _id(secret_id)
    result = subprocess.run(['/usr/bin/secret-tool', 'lookup', 'slon-relay', secret_id],
                            text=True, capture_output=True, check=True, timeout=10)
    password = result.stdout.rstrip('\n')
    if not password:
        raise ValueError('Пароль сервера недоступен в системном хранилище')
    return password


def delete(secret_id):
    _id(secret_id)
    subprocess.run(['/usr/bin/secret-tool', 'clear', 'slon-relay', secret_id],
                   text=True, capture_output=True, check=True, timeout=10)
