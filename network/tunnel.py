#!/usr/bin/env python3
"""Keep the relay forwarding alive and verify the actual SLON host key."""
import os
from pathlib import Path
import signal
import subprocess
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / 'server'))
import relay_config


def tunnel_config():
    # The pre-existing system service must keep its original Caravan route
    # when a new relay is activated for freshly paired devices.
    if 'SLON_TUNNEL_JUMP' in os.environ and 'SLON_RELAY_CONFIG' not in os.environ:
        return dict(relay_config.DEFAULT)
    return relay_config.load()


def ssh_options(jump=None):
    if jump is None:
        jump = os.environ.get('SLON_TUNNEL_JUMP', '')
    return relay_config.options(tunnel_config(), jump=jump) + [
        '-o', 'ServerAliveInterval=5', '-o', 'ServerAliveCountMax=3']


def matches_host_key(scan, public):
    expected = public.split()[:2]
    return len(expected) == 2 and any(
        line.split()[1:3] == expected
        for line in scan.splitlines() if not line.startswith('#')
    )


def probe(jump=None):
    public = (Path.home() / '.ssh/slon/ssh_host_ed25519_key.pub').read_text()
    config = tunnel_config()
    result = subprocess.run(
        ssh_options(jump) + [config['target'],
                        f"ssh-keyscan -T 3 -t ed25519 -p {config['remotePort']} 127.0.0.1 2>/dev/null"],
        capture_output=True, text=True, timeout=12, env=relay_config.ssh_env(config),
    )
    return result.returncode == 0 and matches_host_key(result.stdout, public)


def run_tunnel(jump):
    print(f'SLON tunnel transport: {jump or "default route"}', flush=True)
    config = tunnel_config()
    child = subprocess.Popen(
        ssh_options(jump) + ['-NT', '-o', 'ExitOnForwardFailure=yes',
                         '-R', f"127.0.0.1:{config['remotePort']}:127.0.0.1:2222", config['target']],
        start_new_session=True, env=relay_config.ssh_env(config),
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
    config = tunnel_config()
    jump = config['jump'] if 'SLON_RELAY_CONFIG' in os.environ else os.environ.get('SLON_TUNNEL_JUMP', config['jump'])
    if os.environ.get('SLON_RELAY_STANDBY') == '1':
        # A previous authenticated tunnel may still serve existing phones.
        # Take over only after its listener stops presenting this host key.
        while True:
            try:
                if not probe(jump):
                    break
            except (OSError, subprocess.SubprocessError):
                break
            time.sleep(5)
    result = run_tunnel(jump)
    if result and jump:
        # A failed jump host must not prevent use of the original VPN route.
        time.sleep(2)
        return run_tunnel('')
    return result


if __name__ == '__main__':
    raise SystemExit(main())
