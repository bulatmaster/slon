#!/usr/bin/env python3
"""Read-only service and pinned relay host-key checks. Does not claim tmux."""
from pathlib import Path
import subprocess
import sys


def run(*args):
    return subprocess.check_output(args, text=True, timeout=20).strip()


def main():
    print(run('systemctl', 'is-active', 'slon-lan-ssh.service', 'caravan-reverse-ssh.service'))
    public = Path.home() / '.ssh/slon/ssh_host_ed25519_key.pub'
    expected = run('ssh-keygen', '-lf', str(public)).split()[1]
    # The outer SSH connection authenticates Caravan with saved known_hosts.
    # Compare its loopback endpoint to the locally saved SLON public host key.
    scan = run('ssh', '-J', 'estatemarket-hetzner', '-o', 'BatchMode=yes', '-o', 'StrictHostKeyChecking=yes',
               '-o', 'ConnectTimeout=8', 'caravan',
               'ssh-keyscan -T 5 -t ed25519 -p 22058 127.0.0.1 2>/dev/null')
    result = subprocess.run(['ssh-keygen', '-lf', '-'], input=scan, text=True,
                            capture_output=True, check=True)
    if result.stdout.split()[1] != expected:
        raise RuntimeError('Relay endpoint host key does not match this laptop')
    print('Relay reaches the SLON endpoint; notebook fingerprint:', expected)
    print('Phone authentication and terminal input still require a test on the phone.')


if __name__ == '__main__':
    try:
        main()
    except (OSError, subprocess.SubprocessError, RuntimeError, IndexError) as error:
        print(f'SLON network check failed: {error}', file=sys.stderr)
        sys.exit(1)
