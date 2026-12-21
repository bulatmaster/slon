#!/usr/bin/env python3
"""Merge notification settings without replacing the user's existing hooks."""
import json
from pathlib import Path
import shutil
import subprocess
import sys
import time
import tomllib

root = Path(__file__).resolve().parent
subprocess.run([sys.executable, str(root.parent / 'server/install_claude_hooks.py')], check=True)

home = Path.home()
backup = home / '.cache/agent-terminal/config-backups' / str(time.time_ns())

codex = home / '.codex/config.toml'
text = codex.read_text()
config = tomllib.loads(text)
notify = ['python3', str(root / 'notify.py'), 'codex']
if config.get('notify') not in (None, notify):
    raise SystemExit('Existing Codex notify command differs; preserve it and merge manually.')
if config.get('notify') is None:
    backup.mkdir(parents=True)
    shutil.copy2(codex, backup / 'codex-config.toml')
    text = 'notify = ' + json.dumps(notify) + '\n' + text
    tomllib.loads(text)
    codex.write_text(text)
