"""Read the system-owned local recovery endpoint for authenticated phones."""
import ipaddress
import json
import os
from pathlib import Path
import pwd
import re
import socket
import stat
import subprocess

CONFIG = Path('/etc/ssh/slon-address-recovery.json')


def local_hostname():
    """Return the system's single-label mDNS name, if it is well formed."""
    try:
        name = socket.gethostname().lower()
        if re.fullmatch(r'[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?', name):
            return name + '.local'
    except OSError:
        pass
    return None


def local_route(config=CONFIG, *, owner_uid=0, user=None, runner=subprocess.run):
    """Return public addresses only when the configured service is active."""
    try:
        fd = os.open(config, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, 'rb') as stream:
            info = os.fstat(stream.fileno())
            if (not stat.S_ISREG(info.st_mode) or info.st_uid != owner_uid
                    or info.st_mode & 0o022 or info.st_size > 4096):
                return None
            data = stream.read(4097)
        if len(data) > 4096:
            return None
        settings = json.loads(data)
        if not isinstance(settings, dict) or set(settings) != {'user', 'interface'}:
            return None
        user = user if user is not None else pwd.getpwuid(os.getuid()).pw_name
        interface = settings['interface']
        if (settings['user'] != user or not isinstance(interface, str)
                or not re.fullmatch(r'[A-Za-z0-9_.-]{1,15}', interface)
                or interface in ('.', '..', 'lo')):
            return None
        active = runner(['/usr/bin/systemctl', 'is-active', '--quiet', 'slon-address-recovery.service'],
                        capture_output=True, timeout=2)
        if active.returncode != 0:
            return None
        result = runner(['/usr/bin/ip', '-j', '-4', 'address', 'show'],
                        capture_output=True, check=True, timeout=2)
        interfaces = json.loads(result.stdout)
        addresses = set()
        for item in interfaces:
            if (item.get('ifname') != interface or 'UP' not in item.get('flags', [])
                    or 'LOOPBACK' in item.get('flags', [])):
                continue
            for entry in item.get('addr_info', []):
                if entry.get('family') != 'inet' or entry.get('scope') != 'global':
                    continue
                ip = ipaddress.ip_address(entry['local'])
                if ip.version == 4 and not (ip.is_loopback or ip.is_unspecified or ip.is_multicast):
                    addresses.add(str(ip))
        if not addresses or len(addresses) > 16:
            return None
        result = {'addresses': sorted(addresses), 'port': 2223}
        name = local_hostname()
        if name:
            result['hostname'] = name
        return result
    except (OSError, ValueError, KeyError, TypeError, AttributeError, subprocess.SubprocessError):
        return None
