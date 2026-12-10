#!/usr/bin/env python3
"""Keep the relay forwarding alive and verify the actual SLON host key."""
import os
from pathlib import Path
import signal
import subprocess
import time


def ssh_options(jump=None):
    options = ['ssh', '-F', str(Path.home() / '.ssh/config'),
               '-o', 'BatchMode=yes', '-o', 'StrictHostKeyChecking=yes',
               '-o', 'ConnectTimeout=8', '-o', 'ServerAliveInterval=5',
               '-o', 'ServerAliveCountMax=3']
    if jump is None:
        jump = os.environ.get('SLON_TUNNEL_JUMP', '')
    if jump:
        options += ['-J', jump]
    return options


def matches_host_key(scan, public):
    expected = public.split()[:2]
    return len(expected) == 2 and any(
        line.split()[1:3] == expected
        for line in scan.splitlines() if not line.startswith('#')
    )


def probe(jump=None):
    public = (Path.home() / '.ssh/slon/ssh_host_ed25519_key.pub').read_text()
    result = subprocess.run(
        ssh_options(jump) + ['caravan',
                        'ssh-keyscan -T 3 -t ed25519 -p 22058 127.0.0.1 2>/dev/null'],
        capture_output=True, text=True, timeout=12,
    )
    return result.returncode == 0 and matches_host_key(result.stdout, public)


def run_tunnel(jump):
    print(f'SLON tunnel transport: {jump or "default route"}', flush=True)
    child = subprocess.Popen(
        ssh_options(jump) + ['-NT', '-o', 'ExitOnForwardFailure=yes',
                         '-R', '127.0.0.1:22058:127.0.0.1:2222', 'caravan'],
        start_new_session=True,
    )

    def stop(*_args):
        raise SystemExit(0)

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    failures = 0
    healthy = False
    try:
        while True:
            try:
                result = child.wait(timeout=10)
                return result or 1
            except subprocess.TimeoutExpired:
                pass
            try:
                ok = probe(jump)
            except (OSError, subprocess.SubprocessError):
                ok = False
            if ok:
                if not healthy:
                    print('SLON relay verified: correct laptop host key', flush=True)
                healthy = True
                failures = 0
            else:
                failures += 1
                healthy = False
                print(f'SLON relay probe failed ({failures}/2)', flush=True)
                if failures >= 2:
                    return 1
    finally:
        # Also terminate ProxyJump subprocesses; never touch other SSH sessions.
        try:
            os.killpg(child.pid, signal.SIGTERM)
        except ProcessLookupError:
            pass
        try:
            child.wait(timeout=3)
        except subprocess.TimeoutExpired:
            os.killpg(child.pid, signal.SIGKILL)
            child.wait()


def main():
    jump = os.environ.get('SLON_TUNNEL_JUMP', '')
    result = run_tunnel(jump)
    if result and jump:
        # A failed jump host must not prevent use of the original VPN route.
        time.sleep(2)
        return run_tunnel('')
    return result


if __name__ == '__main__':
    raise SystemExit(main())
