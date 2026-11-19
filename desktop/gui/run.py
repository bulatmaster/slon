#!/usr/bin/env python3
"""Run pinned tmuxy plus the GUI extension against the existing agent server."""
import json, os, signal, subprocess, time, urllib.request
from pathlib import Path
ROOT=Path(__file__).resolve().parent
HOME=Path.home()
SOCKET=os.environ.get('AGENT_GUI_SOCKET','agent-terminal')
BACKEND=os.environ.get('AGENT_GUI_BACKEND','9078')
BASE=HOME/'.local/state/agent-terminal/gui'
DATA=HOME/'.local/share/agent-terminal/gui-runtime'
BASE.mkdir(parents=True,exist_ok=True)
BINARY=HOME/'.local/share/agent-terminal/tmuxy-app/usr/bin/tmuxy'
WINDOW_OPTIONS=['window-size','aggressive-resize','allow-rename','allow-passthrough','pane-border-status','pane-border-format']
def tm(*args):return subprocess.check_output(['tmux','-L',SOCKET,*args],text=True,timeout=5).strip()
def windows():return tm('list-windows','-t','=projects','-F','#{window_id}').splitlines()
if subprocess.run(['tmux','-L',SOCKET,'has-session','-t','=projects'],capture_output=True).returncode:
    raise SystemExit('Открой существующий терминал «Проекты», затем GUI.')
# Keep exact local overrides, including inheritance, so closing the GUI restores sizing.
saved={}
for wid in windows():
    saved[wid]={}
    for key in WINDOW_OPTIONS:
        local=tm('show-options','-wq','-t',wid,key)
        saved[wid][key]=tm('show-options','-wqv','-t',wid,key) if local else None
(BASE/'window-options.json').write_text(json.dumps(saved))
env=os.environ.copy();env.update(TMUX_SOCKET=SOCKET,TMUXY_NO_RESTORE='1',TMUXY_NO_TRACE='1',TMUXY_NO_DESKTOP_ENTRY='1',TMUXY_DATA_DIR=str(DATA),TMUXY_STATE_DIR=str(BASE/'tmuxy'),XDG_CONFIG_HOME=str(HOME/'.config/agent-terminal/gui'),AGENT_GUI_SOCKET=SOCKET)
backend=subprocess.Popen([str(BINARY),'server','--port',BACKEND],env=env)
proxy=None;running=True;had_client=False
signal.signal(signal.SIGTERM,lambda *_:globals().update(running=False))
signal.signal(signal.SIGINT,lambda *_:globals().update(running=False))
def restore():
    for wid in windows():
        values=saved.get(wid,{key:None for key in WINDOW_OPTIONS})
        for key,value in values.items():
            try:
                if value is None:tm('set-option','-wu','-t',wid,key)
                else:tm('set-option','-w','-t',wid,key,value)
            except subprocess.SubprocessError:pass
try:
    for _ in range(100):
        if backend.poll() is not None:raise RuntimeError('tmuxy завершился при запуске')
        try:
            urllib.request.urlopen('http://127.0.0.1:'+BACKEND,timeout=.2).close();break
        except OSError:time.sleep(.1)
    else:raise RuntimeError('tmuxy не запустился')
    # v0.1.6 sources its defaults even on an existing named socket. Private generated
    # files are adjusted after startup, before the proxy can accept the first client.
    defaults=DATA/'tmuxy.defaults.conf';defaults.chmod(0o600);defaults.write_text('# Existing agent-terminal configuration is authoritative.\n')
    essentials=DATA/'tmuxy.essentials.conf';essentials.chmod(0o600)
    essentials.write_text('\n'.join(line for line in essentials.read_text().splitlines() if not line.startswith('set ') or 'command-alias[' in line)+'\n')
    proxy=subprocess.Popen(['node',str(ROOT/'server.mjs')],env=env)
    while running and backend.poll() is None and proxy.poll() is None:
        controls=tm('list-clients','-F','#{client_control_mode}').splitlines()
        attached='1' in controls
        if attached:
            had_client=True
            # The graphical sidebar replaces pane headers; retain the original
            # terminal appearance for simultaneous Alacritty/SSH clients.
            for line in tm('list-windows','-t','=projects','-F','#{window_id} #{pane-border-status}').splitlines():
                wid,_,border=line.partition(' ')
                if border!='off': tm('set-option','-w','-t',wid,'pane-border-status','off')
        elif had_client:
            restore();tm('set-option','-u','-t','=projects','@agent_preview');had_client=False
        time.sleep(2)
finally:
    for p in (proxy,backend):
        if p and p.poll() is None:p.terminate()
    for p in (proxy,backend):
        if p:
            try:p.wait(timeout=5)
            except subprocess.TimeoutExpired:p.kill()
    try:restore()
    except subprocess.SubprocessError:pass
