#!/usr/bin/env python3
"""Merge notification settings without replacing the user's existing hooks."""
import json
from pathlib import Path
import shutil
import time
import tomllib

root = Path(__file__).resolve().parent
home = Path.home()
backup = home / '.cache/agent-terminal/config-backups' / str(time.time_ns())
backup.mkdir(parents=True)

codex = home / '.codex/config.toml'
text = codex.read_text()
config = tomllib.loads(text)
notify = ['python3', str(root / 'notify.py'), 'codex']
if config.get('notify') not in (None, notify):
    raise SystemExit('Existing Codex notify command differs; preserve it and merge manually.')
if config.get('notify') is None:
    shutil.copy2(codex, backup / 'codex-config.toml')
    text = 'notify = ' + json.dumps(notify) + '\n' + text
    tomllib.loads(text)
    codex.write_text(text)

claude = home / '.claude/settings.json'
config = json.loads(claude.read_text())
hooks = config.setdefault('hooks', {})
command = f'python3 {root / "notify.py"} claude'
changed = False
for event, matcher in [('Stop', None), ('Notification', 'permission_prompt|elicitation_dialog|elicitation_url_dialog|agent_needs_input')]:
    entries = hooks.setdefault(event, [])
    if any(h.get('command') == command for e in entries for h in e.get('hooks', [])):
        continue
    entry = {'hooks': [{'type': 'command', 'command': command, 'timeout': 8}]}
    if matcher:
        entry['matcher'] = matcher
    entries.append(entry)
    changed = True
if changed:
    shutil.copy2(claude, backup / 'claude-settings.json')
    claude.write_text(json.dumps(config, ensure_ascii=False, indent=2) + '\n')
print('Codex notify and Claude Stop/Notification hooks installed.')
