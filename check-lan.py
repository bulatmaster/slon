#!/usr/bin/env python3
"""Read-only SSH test through the phone's TCP stack (no tmux attach)."""
import base64
import json
import pathlib
import socket
import subprocess
import sys

serial = sys.argv[1]
known = pathlib.Path.home() / '.cache/slon/lan-known-hosts'
known.write_text('slon-lan-test ' + pathlib.Path('/etc/ssh/ssh_host_ed25519_key.pub').read_text())
command = [
    'ssh', '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=6',
    '-o', 'StrictHostKeyChecking=yes', '-o', 'HostKeyAlias=slon-lan-test',
    '-o', 'UserKnownHostsFile=' + str(known), '-o', 'IdentitiesOnly=yes',
    '-o', f'ProxyCommand=adb -s {serial} shell -T toybox nc 192.168.0.100 2222',
    '-i', str(pathlib.Path.home() / 'keys/slon_phone_ed25519'),
    '-p', '2222', 'bulat@192.168.0.100',
]
request = base64.urlsafe_b64encode(b'{"action":"list"}').decode()
p = subprocess.run(command + ['api ' + request], capture_output=True, text=True, timeout=15)
if p.returncode:
    raise SystemExit(p.stderr)
print('Phone LAN + host pin + device key:', len(json.loads(p.stdout)['result']['windows']), 'windows')
p = subprocess.run(command + ['id'], capture_output=True, text=True, timeout=15)
assert p.returncode != 0 and 'uid=' not in p.stdout, 'Unrestricted shell was accepted'
print('Unrestricted shell denied')
try:
    s = socket.create_connection(('192.168.0.100', 2222), 1)
except TimeoutError:
    print('Non-phone source blocked by firewall')
else:
    s.close()
    raise SystemExit('Non-phone source was accepted')
