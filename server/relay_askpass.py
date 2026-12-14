#!/usr/bin/python3
"""Read an SSH password from systemd credentials or the user's keyring."""
import os
import sys
from pathlib import Path
from relay_secret import read

try:
    credential_dir = os.environ.get('CREDENTIALS_DIRECTORY')
    password = ((Path(credential_dir) / 'slon-relay-password').read_text()
                if credential_dir else read(os.environ['SLON_RELAY_SECRET_ID']))
    if not password or '\x00' in password or '\n' in password or '\r' in password:
        raise ValueError('Invalid credential')
    print(password, flush=True)
except Exception:
    sys.exit(1)
