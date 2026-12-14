"""Exercise host-key creation as an unprivileged user in a temporary home."""
import os
from pathlib import Path
import pwd
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'network'))
import install

if os.geteuid() != 0:
    raise SystemExit('Run this isolated check with sudo')
account = pwd.getpwnam(os.environ['SUDO_USER'])
with tempfile.TemporaryDirectory(prefix='slon-key-check-') as directory:
    home = Path(directory)
    os.chown(home, account.pw_uid, account.pw_gid)
    first = install.user_host_key(account.pw_name, home)
    second = install.user_host_key(account.pw_name, home)
    key = home / '.ssh/slon/ssh_host_ed25519_key'
    public = key.with_suffix('.pub')
    if first != second or key.stat().st_uid != account.pw_uid or key.stat().st_mode & 0o777 != 0o600:
        raise RuntimeError('Host key was replaced or has unsafe ownership or permissions')
    if not public.read_text().startswith('ssh-ed25519 '):
        raise RuntimeError('Host public key was not created')
print('Fresh host key created as the user and reused with correct permissions.')
