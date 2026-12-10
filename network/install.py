#!/usr/bin/env python3
"""Restore laptop networking from this checkout and the user's saved .ssh."""
import argparse
import os
from pathlib import Path
import pwd
import re
import shlex
import shutil
import subprocess
import time

HERE = Path(__file__).resolve().parent


def phone_keys(text):
    """Extract only keys explicitly authorized for the SLON forced command."""
    keys = []
    for line in text.splitlines():
        if not line.strip() or line.lstrip().startswith('#'):
            continue
        fields = shlex.split(line)
        if not fields or not re.search(r'(?:^|,)command=[^,]*server/slon\.py(?:,|$)', fields[0]):
            continue
        for i, field in enumerate(fields[:-1]):
            if field == 'ssh-ed25519':
                # The dedicated sshd enforces the command and restrictions itself.
                keys.append(f'{field} {fields[i + 1]} slon-phone\n')
                break
    if not keys:
        raise ValueError('No SLON phone key found in ~/.ssh/authorized_keys')
    return ''.join(dict.fromkeys(keys))


def render(user, home, repo):
    # Keep generated sshd/systemd commands unambiguous.
    for value in (user, str(home), str(repo)):
        if not re.fullmatch(r'[A-Za-z0-9_./-]+', value):
            raise ValueError('User and installation paths must use simple ASCII names without spaces')
    variables = dict(user=user, home=home, repo=repo)
    return {
        '/etc/ssh/sshd_config_slon': (HERE / 'sshd_config.in').read_text().format(**variables),
        '/etc/ssh/slon-lan.nft': (HERE / 'slon-lan.nft').read_text(),
        '/etc/systemd/system/slon-lan-ssh.service': (HERE / 'slon-lan-ssh.service').read_text(),
        '/etc/systemd/system/caravan-reverse-ssh.service':
            (HERE / 'caravan-reverse-ssh.service.in').read_text().format(**variables),
    }


def run(*args):
    subprocess.run(args, check=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--user', default=os.environ.get('SUDO_USER'))
    args = parser.parse_args()
    if os.geteuid() != 0 or not args.user or args.user == 'root':
        parser.error('Run with sudo: sudo python3 network/install.py --user YOUR_USER')
    account = pwd.getpwnam(args.user)
    home = Path(account.pw_dir)
    repo = HERE.parent
    for binary in ('ssh', 'ssh-keygen', 'sshd', 'nft', 'systemctl', 'tmux'):
        if not shutil.which(binary):
            raise SystemExit(f'Missing dependency: {binary}')
    keys = phone_keys((home / '.ssh/authorized_keys').read_text())
    configs = render(args.user, home, repo)
    if not (home / '.ssh/config').is_file():
        raise SystemExit('Restore ~/.ssh/config with the caravan host first')
    # Keep a portable, private copy inside the directory the user already backs up.
    saved = home / '.ssh/slon'
    saved.mkdir(mode=0o700, exist_ok=True)
    saved.chmod(0o700)
    os.chown(saved, account.pw_uid, account.pw_gid)
    key = saved / 'ssh_host_ed25519_key'
    if not key.exists():
        original = Path('/etc/ssh/ssh_host_ed25519_key')
        if original.exists():
            shutil.copyfile(original, key)
        else:
            run('ssh-keygen', '-q', '-t', 'ed25519', '-N', '', '-f', str(key))
    key.chmod(0o600)
    os.chown(key, account.pw_uid, account.pw_gid)
    public = subprocess.check_output(['ssh-keygen', '-y', '-f', str(key)], text=True)
    pub = key.with_suffix('.pub')
    pub.write_text(public)
    pub.chmod(0o644)
    os.chown(pub, account.pw_uid, account.pw_gid)
    configs['/etc/ssh/slon_phone_authorized_keys'] = keys
    stamp = time.strftime('%Y%m%d-%H%M%S')
    host_target = Path('/etc/ssh/slon_host_ed25519_key')
    if host_target.exists() and host_target.read_bytes() != key.read_bytes():
        raise SystemExit('Installed SLON host key differs from ~/.ssh/slon; refusing to replace it')
    shutil.copyfile(key, host_target)
    host_target.chmod(0o600)
    for name, content in configs.items():
        target = Path(name)
        if target.exists() and target.read_text() != content:
            shutil.copy2(target, str(target) + '.bak-' + stamp)
        target.write_text(content)
        target.chmod(0o644)
    run('/usr/bin/sshd', '-t', '-f', '/etc/ssh/sshd_config_slon')
    run('systemd-analyze', 'verify', '/etc/systemd/system/slon-lan-ssh.service',
        '/etc/systemd/system/caravan-reverse-ssh.service')
    run('systemctl', 'daemon-reload')
    run('systemctl', 'enable', 'slon-lan-ssh.service', 'caravan-reverse-ssh.service')
    run('systemctl', 'restart', 'slon-lan-ssh.service', 'caravan-reverse-ssh.service')
    run('systemctl', 'is-active', 'slon-lan-ssh.service', 'caravan-reverse-ssh.service')
    print('Phone setting: Отпечаток ноутбука')
    run('ssh-keygen', '-lf', str(pub))
    print('Back up the entire ~/.ssh directory, including .ssh/slon. Never add it to Git.')


if __name__ == '__main__':
    main()
