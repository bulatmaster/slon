#!/usr/bin/python3
"""Run on the relay as its administrator, with a JSON request on stdin."""
import base64
import fcntl
import json
import os
from pathlib import Path
import re
import shlex
import sys
import tempfile

path = Path('/home/slon-relay/.ssh/authorized_keys')
request = json.loads(sys.stdin.buffer.readline(4097))
device_id = request['id']
if not isinstance(device_id, str) or not re.fullmatch('[a-f0-9]{32}', device_id):
    raise ValueError('Invalid device ID')
marker = 'slon-device-' + device_id
operation = request['action']
port = request.get('port', 22058)
if isinstance(port, bool) or not isinstance(port, int) or not 1 <= port <= 65535:
    raise ValueError('Invalid relay port')
if operation not in ('add', 'remove', 'remove-port'):
    raise ValueError('Invalid operation')
key = None
if operation == 'add':
    fields = request['key'].split()
    if len(fields) != 2 or fields[0] != 'ssh-ed25519':
        raise ValueError('Invalid public key')
    data = base64.b64decode(fields[1], validate=True)
    prefix = b'\x00\x00\x00\x0bssh-ed25519\x00\x00\x00\x20'
    if len(data) != len(prefix) + 32 or not data.startswith(prefix):
        raise ValueError('Invalid public key')
    key = 'ssh-ed25519 ' + base64.b64encode(data).decode()
fd = os.open(path.with_name('authorized_keys.slon-lock'), os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
with os.fdopen(fd, 'r+') as lock:
    fcntl.flock(lock, fcntl.LOCK_EX)
    if path.is_symlink() or not path.is_file():
        raise ValueError('Unexpected authorized_keys file')
    lines = path.read_text().splitlines()
    found = []
    for line in lines:
        fields = shlex.split(line, comments=True)
        if fields and fields[-1] == marker:
            found.append(line)
        elif key and any(fields[i:i+2] == key.split() for i in range(len(fields)-1)):
            raise ValueError('Key already authorized')
    if len(found) > 1:
        raise ValueError('Duplicate device authorization')
    ports = set()
    existing_key = None
    if found:
        fields = shlex.split(found[0], comments=True)
        if len(fields) != 4 or fields[1] != 'ssh-ed25519':
            raise ValueError('Unexpected device authorization')
        existing_key = ' '.join(fields[1:3])
        options = fields[0].split(',')
        if options[:2] != ['restrict', 'port-forwarding']:
            raise ValueError('Unexpected device restrictions')
        for option in options[2:]:
            match = re.fullmatch(r'permitopen=127\.0\.0\.1:(\d{1,5})', option)
            if not match or not 1 <= int(match.group(1)) <= 65535:
                raise ValueError('Unexpected device forwarding target')
            ports.add(int(match.group(1)))
        if not ports:
            raise ValueError('Missing device forwarding target')
    if operation == 'remove':
        lines = [line for line in lines if line not in found]
    else:
        if operation == 'add':
            if existing_key and existing_key != key:
                raise ValueError('Device ID already exists')
            ports.add(port)
        else:
            ports.discard(port)
        if found:
            lines.remove(found[0])
        if ports:
            options = 'restrict,port-forwarding,' + ','.join(
                f'permitopen="127.0.0.1:{item}"' for item in sorted(ports))
            lines.append(options + ' ' + (key or existing_key) + ' ' + marker)
    info = path.stat()
    fd, temp = tempfile.mkstemp(prefix='.slon-', dir=path.parent)
    try:
        os.fchmod(fd, info.st_mode & 0o777)
        os.fchown(fd, info.st_uid, info.st_gid)
        with os.fdopen(fd, 'w') as stream:
            stream.write('\n'.join(lines) + ('\n' if lines else ''))
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp, path)
    finally:
        if os.path.exists(temp):
            os.unlink(temp)
print(json.dumps({'ok': True}), flush=True)
