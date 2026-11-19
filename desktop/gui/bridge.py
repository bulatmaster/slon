#!/usr/bin/env python3
"""Local GUI metadata and existing Tabby actions, with fixed socket and targets."""
import hashlib, json, os, re, shlex, socket, subprocess, sys
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
SOCKET = os.environ.get('AGENT_GUI_SOCKET', 'agent-terminal')
SESSION = 'projects'
def tm(*args):
    return subprocess.check_output(['tmux','-L',SOCKET,*args], text=True, timeout=5).rstrip('\n')
def state():
    sep='\x1f'
    fields=['window_id','window_name','window_active','@tabby_group','@tabby_appearance_key','@agent_attention','@agent_sleeping','@tabby_name_locked','pane_id','pane_title','pane_current_command','pane_current_path','pane_start_command','pane_left','pane_width']
    rows=[]
    for line in tm('list-panes','-s','-t',SESSION,'-F',sep.join('#{'+x+'}' for x in fields)).splitlines():
        p=line.split(sep)
        if len(p)!=len(fields): continue
        rows.append(dict(zip(fields,p)))
    windows={}; aux=[]; aux_windows={}
    for p in rows:
        if 'sidebar' in p['pane_start_command'] or 'tabby' in p['pane_start_command'] or p['pane_title'].lower() in ('tabby','tabby-sidebar'):
            aux.append(p['pane_id']); aux_windows[p['window_id']]=p['pane_id']; continue
        if p['window_name'].startswith('_tabby_'): continue
        if p['window_id'] in windows: continue
        title=p['window_name']; raw=p['pane_title']
        if p['@tabby_name_locked']!='1' and p['pane_current_command'] not in ('bash','zsh','fish','sh','dash','') and raw and not re.match(r'^\S+@\S+:',raw): title=raw
        windows[p['window_id']]={'id':p['window_id'],'title':title,'group':p['@tabby_group'] or 'Default','path':p['@tabby_appearance_key'],'attention':p['@agent_attention']=='1','sleeping':p['@agent_sleeping']=='1','active':p['window_active']=='1','pane':p['pane_id'],'cwd':p['pane_current_path'],'left':int(p['pane_left']),'width':int(p['pane_width'])}
    opts={}
    for line in tm('show-options','-t',SESSION).splitlines():
        k,_,v=line.partition(' '); opts[k]=shlex.split(v)[0] if v else ''
    collapsed=[k.removeprefix('@tabby_grp_collapsed_') for k,v in opts.items() if k.startswith('@tabby_grp_collapsed_') and v=='1']
    last={g:opts.get('@agent_last_'+hashlib.sha256(g.encode()).hexdigest()[:20],'') for g in {w['group'] for w in windows.values()}}
    try: recent=json.loads(opts.get('@agent_recent_windows','[]'))
    except ValueError: recent=[]
    return {'windows':list(windows.values()),'aux':aux,'auxWindows':aux_windows,'collapsed':collapsed,'last':last,'recent':recent}
def action(data):
    snapshot=state(); ids={w['id'] for w in snapshot['windows']}; groups={w['group'] for w in snapshot['windows']}
    kind=data['kind']; target=data.get('target','')
    env=os.environ.copy(); env['TMUX']=tm('display-message','-p','#{socket_path},#{pid},0'); env['TABBY_RUNTIME_PREFIX']='agent-terminal-';env['TABBY_CONFIG_DIR']=str(Path.home()/'.config/agent-terminal/tabby');env['TABBY_STATE_DIR']=str(Path.home()/'.local/state/agent-terminal/tabby')
    if kind in ('sleep','wake'):
        targets=[w['id'] for w in snapshot['windows'] if w['group']==target] if data.get('group') else [target]
        if not targets or any(w not in ids for w in targets): raise ValueError('Вкладка уже закрыта')
        subprocess.run([str(ROOT/'memory.py'),kind,*targets],env=env,check=True,timeout=120)
    elif kind=='collapse':
        if target not in groups: raise ValueError('Группа уже закрыта')
        if SOCKET == 'agent-terminal':
            subprocess.run([str(Path.home()/'.local/share/agent-terminal/tabby/bin/tabby'),'hook','toggle-group-collapse',target,'collapse' if data.get('value') else 'expand'],env=env,check=True,timeout=5)
        else:
            tm('set-option','-t',SESSION,'@tabby_grp_collapsed_'+target.replace(' ','_'),'1' if data.get('value') else '0')
    elif kind=='reorder':
        other=data['other']; isgroup=data.get('group',False)
        if SOCKET != 'agent-terminal': raise ValueError('Перестановка требует Tabby')
        valid=groups if isgroup else ids
        if target not in valid or other not in valid: raise ValueError('Элемент уже закрыт')
        sid=tm('display-message','-p','-t',SESSION,'#{session_id}')
        message={'type':'input','target':{'kind':'sidebar-popup','window':next(iter(ids)),'instance':'gui'},'payload':{'type':'action','resolved_action':'reorder_group' if isgroup else 'reorder_window','resolved_target':target+'\x1f'+other}}
        with socket.socket(socket.AF_UNIX) as s:
            s.settimeout(3);s.connect('/tmp/agent-terminal-tabby-daemon-'+sid+'.sock');s.sendall((json.dumps(message)+'\n').encode())
    else: raise ValueError('Неизвестное действие')
    return {'ok':True}
if __name__=='__main__':
    try:
        print(json.dumps(state() if sys.argv[1]=='state' else action(json.load(sys.stdin))))
    except Exception as e:
        print(json.dumps({'error':str(e)}));sys.exit(1)
