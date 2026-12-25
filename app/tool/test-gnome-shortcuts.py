#!/usr/bin/env python3
"""Exercise installed SLON keyboard shortcuts inside an isolated headless GNOME."""
import argparse,json,os,shutil,signal,subprocess,tempfile,time
from pathlib import Path
parser=argparse.ArgumentParser(description=__doc__)
parser.add_argument('--mode',choices=('picker','picker-terminal','picker-ru-terminal','picker-ru','settings','close','order','order-reverse','order-activity','order-migrate','preview','context','context-inactive','context-click','paste','paste-image','copy','copy-multiline','copy-program','copy-shift','open-program','open-file','open-real-file','open-real-command','open-xdg-wrapper','open-xdg-stale','open-codex-label','open-codex-file','open-codex-real-file','open-file-link','open-file-osc','open-file-html','open-link','open-link-long','terminal-controls','interrupt'),default='picker')
mode=parser.parse_args().mode
repo=Path(__file__).resolve().parents[2]
installed=Path.home()/'.local/opt/slon-flutter'
binary=Path(os.environ.get('SLON_TEST_BINARY',str(installed/'slon')))
if not binary.is_file(): raise SystemExit('Build or install the Linux SLON application before running this check')
shell_version=subprocess.check_output(['gnome-shell','--version'],text=True).split()[-1]
version=shell_version.split('.')[0]
root=Path(tempfile.mkdtemp(prefix='slon-gnome-check-')); runtime=root/'runtime'; runtime.mkdir(mode=0o700)
ext=root/'data/gnome-shell/extensions'; ext.mkdir(parents=True)
shutil.copytree(repo/'desktop/gnome-extension',ext/'window-state@slon.local')
tester=ext/'slon-test@local'; tester.mkdir()
(tester/'metadata.json').write_text(json.dumps({'uuid':'slon-test@local','name':'SLON test','description':'isolated test','shell-version':[version]}))
(tester/'extension.js').write_text('''
import GLib from 'gi://GLib';
import Clutter from 'gi://Clutter';
import Shell from 'gi://Shell';
import Gio from 'gi://Gio';
import {Extension} from 'resource:///org/gnome/shell/extensions/extension.js';
import * as Main from 'resource:///org/gnome/shell/ui/main.js';
export default class Test extends Extension {
 enable() {
  this.id=global.display.connect('window-created',(_d,w)=>{
   let attempts=0;
   GLib.timeout_add(GLib.PRIORITY_DEFAULT,100,()=>{
    if (++attempts>100) return GLib.SOURCE_REMOVE;
    if(['org.gnome.Loupe','org.gnome.Papers'].includes(w.get_gtk_application_id())) {
     GLib.file_set_contents(GLib.build_filenamev([GLib.getenv('SLON_TEST_ROOT'),'real-viewer']),'1');
     if(w.get_gtk_application_id()==='org.gnome.Papers') {
      let n=0;GLib.timeout_add(GLib.PRIORITY_DEFAULT,200,()=>{
       GLib.file_set_contents(GLib.build_filenamev([GLib.getenv('SLON_TEST_ROOT'),'viewer-title']),w.get_title()||'');
       return ++n<25 ? GLib.SOURCE_CONTINUE : GLib.SOURCE_REMOVE;
      });
     }
     return GLib.SOURCE_REMOVE;
    }
    if(w.get_gtk_application_id()!=='ru.bulat.slon.flutter') return GLib.SOURCE_CONTINUE;
    this.start(); return GLib.SOURCE_REMOVE;
   });
  });
 }
 start() {
  const root=GLib.getenv('SLON_TEST_ROOT'), mode=GLib.getenv('SLON_SHORTCUT_MODE');
  const file=n=>GLib.build_filenamev([root,n]);
  const mark=n=>GLib.file_set_contents(file(n),'1');
  const later=(ms,fn)=>GLib.timeout_add(GLib.PRIORITY_DEFAULT,ms,()=>{fn();return GLib.SOURCE_REMOVE;});
  const wait=(n,f)=>GLib.timeout_add(GLib.PRIORITY_DEFAULT,100,()=>{
   if(!GLib.file_test(file(n),GLib.FileTest.EXISTS)) return GLib.SOURCE_CONTINUE;
   f(); return GLib.SOURCE_REMOVE;
  });
  const screenshot=(name,done)=>{
   const stream=Gio.File.new_for_path(file('screenshot-'+name+'.png')).replace(null,false,Gio.FileCreateFlags.REPLACE_DESTINATION,null);
   const shot=new Shell.Screenshot();
   shot.screenshot(false,stream,(source,result)=>{source.screenshot_finish(result);stream.close(null);done();});
  };
  const seat=global.stage.get_context().get_backend().get_default_seat();
  this.pointer=seat.create_virtual_device(Clutter.InputDeviceType.POINTER_DEVICE);
  this.keyboard=seat.create_virtual_device(Clutter.InputDeviceType.KEYBOARD_DEVICE);
  const move=(x,y)=>this.pointer.notify_absolute_motion(GLib.get_monotonic_time(),x,y);
  const click=(button=1)=>{this.pointer.notify_button(GLib.get_monotonic_time(),button,Clutter.ButtonState.PRESSED);this.pointer.notify_button(GLib.get_monotonic_time()+1000,button,Clutter.ButtonState.RELEASED);};
  const focus=(x,y,done)=>{move(x,y);later(150,()=>{move(x,y);later(150,()=>{click();later(400,done);});});};
  const send=(events,done,physical=false)=>{
   let i=0;
   GLib.timeout_add(GLib.PRIORITY_DEFAULT,80,()=>{
    const [key,state]=events[i++];
    if(physical) this.keyboard.notify_key(GLib.get_monotonic_time(),key,state);
    else this.keyboard.notify_keyval(GLib.get_monotonic_time(),key,state);
    if(i<events.length)return GLib.SOURCE_CONTINUE;
    later(500,done);return GLib.SOURCE_REMOVE;
   });
  };
  const down=Clutter.KeyState.PRESSED,up=Clutter.KeyState.RELEASED;
  const combo=(key,shift=false)=>[[Clutter.KEY_Control_L,down],...(shift?[[Clutter.KEY_Shift_L,down]]:[]),[key,down],[key,up],...(shift?[[Clutter.KEY_Shift_L,up]]:[]),[Clutter.KEY_Control_L,up]];
  const tap=key=>[[key,down],[key,up]];
  const ready=()=>{
   mark('clicked');
   wait('shot-before',()=>screenshot('before',()=>mark('shot-before-done')));
   const first=mode.startsWith('picker-ru')?[[29,down],[42,down],[18,down],[18,up],[42,up],[29,up]]:(mode==='terminal-controls'||mode==='interrupt')?combo(Clutter.KEY_c):mode.startsWith('copy')?combo(Clutter.KEY_c,true):mode.startsWith('paste')?combo(Clutter.KEY_v):mode==='close'?combo(Clutter.KEY_w,true):mode.startsWith('order')?combo(Clutter.KEY_Tab,mode==='order-reverse'):combo(Clutter.KEY_e,true);
   const firstDone=()=>{
    mark('opened');wait('shot-opened',()=>screenshot('opened',()=>mark('shot-opened-done')));
    const second=mode==='terminal-controls'?combo(Clutter.KEY_d):mode==='close'?tap(Clutter.KEY_Return):mode.startsWith('order')?combo(Clutter.KEY_Tab,mode==='order-reverse'):mode==='preview'?tap(Clutter.KEY_Down):tap(Clutter.KEY_Escape);
    if(mode==='context-click'){
     wait('go2',()=>focus(370,436,()=>{
      mark('second');wait('shot-second',()=>screenshot('second',()=>mark('shot-second-done')));
     }));
     return;
    }
    wait('go2',()=>send(second,()=>{
     mark('second');wait('shot-second',()=>screenshot('second',()=>mark('shot-second-done')));
     if(mode==='preview')wait('go3',()=>send(tap(Clutter.KEY_Escape),()=>mark('restored')));
    }));
   };
   wait('go1',()=>{
    if(mode.startsWith('context')) {move(mode==='context-click'?240:110,mode==='context'?180:260);later(150,()=>{click(3);later(500,firstDone);});}
    else send(first,firstDone,mode.startsWith('picker-ru'));
   });
  };
  later(3500,()=>{
   Main.overview.hide();
   later(900,()=>{
   if(mode==='settings') {
    move(50,695);later(300,()=>{move(50,695);later(300,()=>{click();later(800,()=>{
      mark('clicked');wait('shot-before',()=>screenshot('before',()=>mark('shot-before-done')));
    });});});
   } else if(mode==='order-activity'&&!GLib.file_test(file('restore-check'),GLib.FileTest.EXISTS)) {
    move(254,53);later(150,()=>{click();later(400,()=>focus(120,110,ready));});
   } else if(mode.startsWith('picker-ru')) {
    focus(600,200,()=>send([[18,down],[18,up]],()=>{
     mark('ru-typed');wait('go-back',()=>send([[14,down],[14,up]],()=>focus(mode==='picker-ru'?120:600,mode==='picker-ru'?110:200,ready),true));
    },true));
   } else if(mode.startsWith('copy')) {
    mark('clicked');
    const begin=()=>focus(600,200,()=>{move(320,110);later(150,()=>{move(320,110);later(150,()=>{
     if(mode==='copy-shift') this.keyboard.notify_keyval(GLib.get_monotonic_time(),Clutter.KEY_Shift_L,down);
     later(120,()=>{this.pointer.notify_button(GLib.get_monotonic_time(),1,Clutter.ButtonState.PRESSED);
     let step=0;GLib.timeout_add(GLib.PRIORITY_DEFAULT,80,()=>{
      step++;move(320+step*20,110+(mode==='copy-multiline'?step*3:0));if(step<6)return GLib.SOURCE_CONTINUE;
      this.pointer.notify_button(GLib.get_monotonic_time(),1,Clutter.ButtonState.RELEASED);
      if(mode==='copy-shift') later(100,()=>this.keyboard.notify_keyval(GLib.get_monotonic_time(),Clutter.KEY_Shift_L,up));
      mark('drag-done');
      later(400,ready);return GLib.SOURCE_REMOVE;
     });});
    });});});
    wait('go-drag',begin);
  } else if(mode.startsWith('open-link') || mode.startsWith('open-file-')) {
     // Match GNOME Terminal. A plain click belongs to the terminal program.
     focus(600,200,()=>{move(350,mode==='open-link-long'&&!GLib.getenv('SLON_TEST_FIRST_LINE')?128:110);
     later(300,()=>{
       this.keyboard.notify_keyval(GLib.get_monotonic_time(),Clutter.KEY_Control_L,down);
       later(120,()=>{click();later(100,()=>this.keyboard.notify_keyval(GLib.get_monotonic_time(),Clutter.KEY_Control_L,up));later(400,ready);});
     });});
  } else if(mode.startsWith('open-codex-')) {
   move(350,91);later(150,()=>{click();later(400,ready);});
  } else focus((mode==='picker-terminal'||mode==='terminal-controls'||mode==='interrupt'||mode.startsWith('paste'))?600:120,(mode==='picker-terminal'||mode==='terminal-controls'||mode==='interrupt'||mode.startsWith('paste'))?200:110,ready);
   });
  });
 }
 disable() {global.display.disconnect(this.id);}
}
''')
(root/'driver.py').write_text('''
import base64,json,os,shlex,struct,subprocess,time,zlib
from pathlib import Path
import gi
gi.require_version('GdkPixbuf','2.0')
from gi.repository import GdkPixbuf
root=Path(os.environ['SLON_TEST_ROOT']); mode=os.environ['SLON_SHORTCUT_MODE']
env=os.environ.copy(); env['WAYLAND_DISPLAY']='slon-test'; env['GDK_BACKEND']='wayland'; env['SLON_REPO']=os.environ['SLON_TEST_RUNTIME']; env['SLON_SOCKET']='slon-gnome-'+root.name; env['SLON_SESSION']='projects'
if mode=='order-migrate':
 subprocess.run(['gnome-keyring-daemon','--unlock','--daemonize','--components=secrets'],
                input='fixture-password\\n',text=True,capture_output=True,check=True,timeout=10)
 gi.require_version('Secret','1')
 from gi.repository import Secret
 # The installed Linux plugin's legacy schema name is '*' on this build.
 schema=Secret.Schema.new('*',Secret.SchemaFlags.NONE,
                          {'account':Secret.SchemaAttributeType.STRING})
 Secret.password_store_sync(schema,{'account':'ru.bulat.slon.flutter.secureStorage'},Secret.COLLECTION_DEFAULT,
                            'SLON test',json.dumps({'sidebar-grouping':'activity'}),None)
 assert json.loads(Secret.password_lookup_sync(schema,{'account':'ru.bulat.slon.flutter.secureStorage'},None))['sidebar-grouping']=='activity'
def waitfile(path,seconds=20):
 end=time.monotonic()+seconds
 while time.monotonic()<end:
  if path.exists(): return
  time.sleep(.1)
 raise RuntimeError('Timed out waiting for '+str(path))
def tmux(*args): return subprocess.check_output(['tmux','-L',env['SLON_SOCKET'],*args],text=True).strip()
def active(): return tmux('display-message','-p','-t','projects','#{window_name}')
def shot(name):
 (root/('shot-'+name)).touch();waitfile(root/('shot-'+name+'-done'))
import functools
@functools.lru_cache(maxsize=3)
def pixels(name):
 pix=GdkPixbuf.Pixbuf.new_from_file(str(root/('screenshot-'+name+'.png')))
 return pix,pix.get_pixels()
def pixel(name,x,y):
 pix,raw=pixels(name);offset=y*pix.get_rowstride()+x*pix.get_n_channels()
 return tuple(raw[offset:offset+3])
def distance(a,b): return sum(abs(x-y) for x,y in zip(a,b))
subprocess.run(['gsettings','set','org.gnome.shell','enabled-extensions',"['window-state@slon.local', 'slon-test@local']"],check=True)
subprocess.run(['gsettings','set','org.gnome.shell','welcome-dialog-last-shown-version',os.environ['SLON_SHELL_VERSION']],check=True)
subprocess.run(['gsettings','set','org.gnome.desktop.interface','enable-hot-corners','false'],check=True)
if mode.startswith('picker-ru'):
 subprocess.run(['gsettings','set','org.gnome.desktop.input-sources','sources',"[('xkb', 'ru')]"],check=True)
shell=subprocess.Popen(['gnome-shell','--wayland','--headless','--virtual-monitor','1280x720','--no-x11','--wayland-display','slon-test'],stdout=subprocess.DEVNULL,stderr=open(root/'shell.log','w'))
window=None; clipboard=None
try:
 waitfile(root/'runtime/slon-test')
 subprocess.run(['tmux','-L',env['SLON_SOCKET'],'-f','/dev/null','new-session','-d','-s','projects','-n','alpha','bash --noprofile --norc'],check=True,env=env)
 for title in ('middle','omega'):
  subprocess.run(['tmux','-L',env['SLON_SOCKET'],'new-window','-d','-n',title,'-t','projects:','bash --noprofile --norc'],check=True)
 for i,(group,path) in enumerate((('Alpha','/a'),('Default','/b'),('Omega','/c'))):
  for option,value in (('@tabby_group',group),('@tabby_appearance_key',path)):
   subprocess.run(['tmux','-L',env['SLON_SOCKET'],'set-option','-w','-t','projects:'+str(i),option,value],check=True)
  if mode in ('order-activity','order-migrate'):
   subprocess.run(['tmux','-L',env['SLON_SOCKET'],'set-option','-w','-t','projects:'+str(i),'@slon_input_activity',str(int(time.time())+[1000,800,900][i])],check=True)
 file_link=mode in ('open-file-link','open-file-osc','open-file-html')
 browser_file=file_link or mode in ('open-file','open-codex-file')
 test_browser=browser_file or mode in ('open-program','open-codex-label') or mode.startswith('open-link')
 if test_browser:
  apps=root/'data/applications';apps.mkdir(parents=True,exist_ok=True)
  launcher=root/'browser.py'
  launcher.write_text("import pathlib,sys; pathlib.Path(%r).write_text(sys.argv[1])" % str(root/'browser-url'))
  (apps/'slon-test-browser.desktop').write_text('[Desktop Entry]\\nType=Application\\nName=SLON test browser\\nExec=/usr/bin/python3 '+str(launcher)+' %u\\nMimeType=application/pdf;image/png;text/html;x-scheme-handler/http;x-scheme-handler/https;\\nNoDisplay=true\\n')
  config=root/'config/mimeapps.list';config.parent.mkdir(parents=True,exist_ok=True)
  config.write_text('[Default Applications]\\nx-scheme-handler/http=slon-test-browser.desktop;\\nx-scheme-handler/https=slon-test-browser.desktop;\\nimage/png=slon-test-browser.desktop;\\ntext/html=slon-test-browser.desktop;\\napplication/pdf=slon-test-browser.desktop;\\n')
 if mode in ('open-real-file','open-real-command','open-xdg-wrapper','open-xdg-stale'):
  config=root/'config/mimeapps.list';config.parent.mkdir(parents=True,exist_ok=True)
  config.write_text('[Default Applications]\\nimage/png=org.gnome.Loupe.desktop;\\n')
 if mode=='open-codex-real-file':
  config=root/'config/mimeapps.list';config.parent.mkdir(parents=True,exist_ok=True)
  config.write_text('[Default Applications]\\napplication/pdf=org.gnome.Papers.desktop;\\n')
 if mode in ('open-codex-label','open-codex-file','open-codex-real-file'):
  import sqlite3
  project=root/'project';project.mkdir()
  codex=root/'.codex';codex.mkdir()
  with sqlite3.connect(codex/'state_5.sqlite') as db:
   db.execute('create table threads (id text, cwd text, title text, name text, archived integer)')
   db.execute('insert into threads values (?, ?, ?, ?, 0)',('thread1',str(project),'Chat',None))
  target=root/'contract with spaces.pdf'
  if mode=='open-codex-file': target.write_bytes(b'%PDF-1.4\\n%%EOF\\n')
  if mode=='open-codex-real-file':
   subprocess.run(['/usr/bin/ps2pdf','-',str(target)],input='%!PS\\n/Helvetica findfont 24 scalefont setfont 72 700 moveto (SLON test) show showpage\\n',text=True,check=True)
  destination='<'+str(target)+'>' if mode in ('open-codex-file','open-codex-real-file') else 'https://example.invalid/synthetic'
  with sqlite3.connect(codex/'thread_history_1.sqlite') as db:
   db.execute('create table thread_items (thread_id text, item_type text, rollout_ordinal integer, item_json text)')
   db.execute('insert into thread_items values (?, ?, ?, ?)',('thread1','agentMessage',1,json.dumps({'text':'[SLON_LINK_TEST]('+destination+')'})))
  program=root/'fake_codex.py'
  program.write_text("import ctypes,sys,time\\nctypes.CDLL(None).prctl(15,b'codex',0,0,0)\\nsys.stdout.write('\\\\x1b]2;Chat | project\\\\x07\\\\x1b[2J\\\\x1b[H\\\\x1b[4mSLON_LINK_TEST\\\\x1b[0m');sys.stdout.flush()\\ntime.sleep(90)\\n")
  command='cd '+shlex.quote(str(project))+' && exec -a codex /usr/bin/python3 '+shlex.quote(str(program))
  subprocess.run(['tmux','-L',env['SLON_SOCKET'],'send-keys','-t','projects:0',command,'Enter'],check=True)
  for _ in range(50):
   if tmux('display-message','-p','-t','projects:0','#{pane_current_command}|#{pane_title}')=='codex|Chat | project': break
   time.sleep(.1)
  else: raise RuntimeError('Synthetic Codex terminal did not start: '+tmux('display-message','-p','-t','projects:0','#{pane_current_command}|#{pane_title}')+' / '+tmux('capture-pane','-p','-t','projects:0')[-800:])
 if mode == 'copy-program':
  # Simulate Tabby's override before applying the production SLON binding.
  tmux('bind-key','-T','root','MouseDrag1Pane','copy-mode','-M')
  config=(Path(os.environ['SLON_TEST_REPO'])/'desktop/tmux.conf').read_text()
  drag=next(line for line in config.split('tabby.tmux',1)[1].splitlines()
            if line.startswith('bind -T root MouseDrag1Pane '))
  subprocess.run(['tmux','-L',env['SLON_SOCKET'],'source-file','-'],input=drag+'\\n',text=True,check=True)
  program=Path(os.environ['SLON_TEST_REPO'])/'tests/fixtures/mouse_selection_program.py'
  subprocess.run(['tmux','-L',env['SLON_SOCKET'],'set-option','-g','mouse','on'],check=True)
  subprocess.run(['tmux','-L',env['SLON_SOCKET'],'set-option','-g','set-clipboard','on'],check=True)
  subprocess.run(['tmux','-L',env['SLON_SOCKET'],'send-keys','-t','projects:0',
                  '/usr/bin/python3 '+shlex.quote(str(program)),'Enter'],check=True)
  for _ in range(50):
   if 'SLON_COPY_ABC' in tmux('capture-pane','-p','-t','projects:0'): break
   time.sleep(.1)
  else: raise RuntimeError('Mouse program did not start')
 if mode.startswith('open-link') or mode in ('copy','copy-multiline','copy-shift'):
  value=('https://example.invalid/'+('a'*160) if mode=='open-link-long' else 'https://example.invalid/slon-test') if mode.startswith('open-link') else 'SLON_COPY_ABC'
  if mode=='copy-multiline': value+='\\\\nSECOND_LINE_X'
  if mode=='open-link-long':
   link_file=root/'link.txt';link_file.write_text(value+'\\n');command='cat '+shlex.quote(str(link_file))
  else: command="printf '"+value+"\\\\n'"
  subprocess.run(['tmux','-L',env['SLON_SOCKET'],'send-keys','-t','projects:0',command,'Enter'],check=True)
  for _ in range(50):
   if ('SECOND_LINE_X' if mode=='copy-multiline' else value) in tmux('capture-pane','-p','-J','-t','projects:0').splitlines(): break
   time.sleep(.1)
  else: raise RuntimeError('Test link was not printed in the terminal')
 def png_chunk(kind,data):
  return struct.pack('>I',len(data))+kind+data+struct.pack('>I',zlib.crc32(kind+data)&0xffffffff)
 image=(bytes.fromhex('89504e470d0a1a0a')+
        png_chunk(b'IHDR',struct.pack('>IIBBBBB',1,1,8,2,0,0,0))+
        png_chunk(b'IDAT',zlib.compress(bytes([0,255,0,0])))+png_chunk(b'IEND',b''))
 if file_link:
  if mode=='open-file-html':
   import socket
   target=root/'идеи 40%.html';target.write_text('<!doctype html><title>Report</title>')
   uri=target.as_uri().replace('file://','file://'+socket.gethostname(),1)
  else:
   target=root/('test image.png' if mode=='open-file-osc' else 'test-image.png');target.write_bytes(image)
   uri=target.as_uri()
  label='SLON_FILE_OPEN' if mode!='open-file-link' else str(target)
  pathfile=root/'path.txt'
  pathfile.write_text(('\x1b]8;;'+uri+'\x07'+label+'\x1b]8;;\x07' if mode!='open-file-link' else label)+'\\n')
  command='cat '+shlex.quote(str(pathfile))
  subprocess.run(['tmux','-L',env['SLON_SOCKET'],'send-keys','-t','projects:0',command,'Enter'],check=True)
  for _ in range(50):
   if label in tmux('capture-pane','-p','-J','-t','projects:0').splitlines(): break
   time.sleep(.1)
  else: raise RuntimeError('Test file path was not printed in the terminal')
 if mode=='interrupt':
  subprocess.run(['tmux','-L',env['SLON_SOCKET'],'send-keys','-t','projects:0','sleep 120','Enter'],check=True)
  for _ in range(50):
   if tmux('display-message','-p','-t','projects:0','#{pane_current_command}')=='sleep': break
   time.sleep(.1)
  else: raise RuntimeError('Test command did not start')
 if mode=='terminal-controls':
  program="""import json,os,sys,termios,tty,pathlib
fd=sys.stdin.fileno(); old=termios.tcgetattr(fd)
try:
 tty.setraw(fd); pathlib.Path(%r).write_text('ready'); data=os.read(fd,1)+os.read(fd,1)
 pathlib.Path(%r).write_text(json.dumps(list(data)))
finally: termios.tcsetattr(fd,termios.TCSADRAIN,old)
""" % (str(root/'program-ready'),str(root/'program-result'))
  script=root/'terminal-program.py';script.write_text(program)
  subprocess.run(['tmux','-L',env['SLON_SOCKET'],'send-keys','-t','projects:0',
                  '/usr/bin/python3 '+shlex.quote(str(script)),'Enter'],check=True)
  waitfile(root/'program-ready')
 if mode=='paste-image':
  program="""import json,os,sys,termios,tty,subprocess,pathlib
fd=sys.stdin.fileno(); old=termios.tcgetattr(fd)
try:
 tty.setraw(fd); pathlib.Path(%r).write_text('ready'); key=os.read(fd,1)
 data=subprocess.run(['wl-paste','--type','image/png'],capture_output=True,timeout=5).stdout
 pathlib.Path(%r).write_text(json.dumps({'key':list(key),'matches':data==bytes.fromhex(%r)}))
finally: termios.tcsetattr(fd,termios.TCSADRAIN,old)
""" % (str(root/'program-ready'),str(root/'program-result'),image.hex())
  script=root/'terminal-program.py';script.write_text(program)
  subprocess.run(['tmux','-L',env['SLON_SOCKET'],'send-keys','-t','projects:0',
                  '/usr/bin/python3 '+shlex.quote(str(script)),'Enter'],check=True)
  waitfile(root/'program-ready')
 window=subprocess.Popen([os.environ['SLON_TEST_BINARY']],env=env,stdout=subprocess.DEVNULL,stderr=open(root/'flutter.log','w'))
 if mode.startswith('picker-ru'):
  waitfile(root/'ru-typed')
  typed=tmux('capture-pane','-p','-t','projects:0')
  if 'у' not in typed: raise RuntimeError('Russian keyboard input was not observed in the test terminal')
  (root/'go-back').touch()
 waitfile(root/'clicked')
 if mode=='order-migrate':
  preferences=root/'.config/slon/desktop.json'
  if not preferences.exists():
   status=subprocess.run(['gdbus','call','--session','--dest','org.freedesktop.secrets','--object-path',
    '/org/freedesktop/secrets/aliases/default','--method','org.freedesktop.DBus.Properties.Get',
    'org.freedesktop.Secret.Collection','Locked'],capture_output=True,text=True,timeout=5)
   raise RuntimeError('Legacy preference was not migrated; keyring status: '+status.stdout+status.stderr)
 if mode=='open-codex-real-file':
  waitfile(root/'real-viewer')
  for _ in range(50):
   if (root/'viewer-title').exists() and 'contract with spaces' in (root/'viewer-title').read_text(): break
   time.sleep(.1)
  else: raise RuntimeError('PDF viewer did not show the requested file')
  print('Codex label opened a real PDF viewer.')
  raise SystemExit(0)
 if mode=='settings':
  shot('before')
  if distance(pixel('before',640,140), pixel('before',1100,140)) < 30:
   raise RuntimeError('Settings dialog did not open')
  import shutil
  if os.environ.get('SLON_TEST_SCREENSHOT'): shutil.copyfile(root/'screenshot-before.png',os.environ['SLON_TEST_SCREENSHOT'])
  print('GNOME settings screenshot captured.')
  raise SystemExit(0)
 if mode in ('open-real-file','open-real-command','open-xdg-wrapper','open-xdg-stale'):
  target=root/'test image.png';target.write_bytes(image)
  GdkPixbuf.Pixbuf.new_from_file(str(target))
  if mode in ('open-xdg-wrapper','open-xdg-stale'):
   import shutil
   private=root/'.local/opt/slon-flutter/runtime/bin';private.mkdir(parents=True,exist_ok=True)
   shutil.copy2(Path(os.environ['SLON_TEST_RUNTIME'])/'bin/xdg-open',private/'xdg-open')
   if mode=='open-xdg-stale':
    fakebin=root/'fake-bin';fakebin.mkdir()
    fake=fakebin/'systemctl'
    restored={key:env[key] for key in ('WAYLAND_DISPLAY','DBUS_SESSION_BUS_ADDRESS','XDG_RUNTIME_DIR')}
    restored.update({'XDG_CURRENT_DESKTOP':'GNOME','XDG_SESSION_TYPE':'wayland'})
    fake.write_text("#!/bin/sh\\nprintf '%s\\\\n' "+ ' '.join(shlex.quote(k+'='+v) for k,v in restored.items()) +"\\n")
    fake.chmod(0o755)
    # Establish that the obsolete environment really prevents opening here.
    negative='WAYLAND_DISPLAY=stale-wayland DBUS_SESSION_BUS_ADDRESS=unix:path=/missing /usr/bin/xdg-open '+shlex.quote(str(target))+' >/dev/null 2>&1 &'
    subprocess.run(['tmux','-L',env['SLON_SOCKET'],'send-keys','-t','projects:0',negative,'Enter'],check=True)
    time.sleep(2)
    if (root/'real-viewer').exists(): raise RuntimeError('Stale environment unexpectedly opened the viewer')
    command='TMUX=/tmp/slon/agent-terminal,1,0 WAYLAND_DISPLAY=stale-wayland DBUS_SESSION_BUS_ADDRESS=unix:path=/missing PATH='+shlex.quote(str(private)+':'+str(fakebin))+':"$PATH" xdg-open '
   else:
    command='PATH='+shlex.quote(str(private))+':"$PATH" xdg-open '
  else:
   command='open ' if mode=='open-real-command' else 'xdg-open '
  subprocess.run(['tmux','-L',env['SLON_SOCKET'],'send-keys','-t','projects:0',
                  command+shlex.quote(str(target)),'Enter'],check=True)
  waitfile(root/'real-viewer')
  print('Terminal started the real GNOME image viewer.')
  raise SystemExit(0)
 if test_browser:
  if mode=='open-program':
   subprocess.run(['tmux','-L',env['SLON_SOCKET'],'send-keys','-t','projects:0',
                   'xdg-open https://example.invalid/slon-test','Enter'],check=True)
  elif mode=='open-file':
   target=root/'test image.png';target.write_bytes(image)
   subprocess.run(['tmux','-L',env['SLON_SOCKET'],'send-keys','-t','projects:0',
                   'xdg-open '+shlex.quote(str(target)),'Enter'],check=True)
  if os.environ.get('SLON_TEST_CAPTURE')=='1':
   shot('before');import shutil;shutil.copyfile(root/'screenshot-before.png','/tmp/slon-link-debug.png')
  waitfile(root/'browser-url')
  expected='https://example.invalid/synthetic' if mode=='open-codex-label' else value if mode.startswith('open-link') else str(target) if browser_file else 'https://example.invalid/slon-test'
  actual=(root/'browser-url').read_text()
  if browser_file and actual.startswith('file://'):
   from urllib.parse import unquote,urlparse
   assert not urlparse(actual).netloc, f'Expected a local file: {actual!r}'
   actual=unquote(urlparse(actual).path)
  assert actual==expected, f'Opened URL differs: {actual!r}'
  print('Terminal browser integration passed:',mode)
  raise SystemExit(0)
 if mode.startswith('paste') or mode.startswith('copy'):
  mime='image/png' if mode=='paste-image' else 'text/plain;charset=utf-8'
  data=image if mode=='paste-image' else 'SLON_PASTE_тест_123'.encode()
  clipboard=subprocess.Popen(['wl-copy','--foreground','--type',mime],env=env,stdin=subprocess.PIPE,stdout=subprocess.DEVNULL,stderr=subprocess.PIPE)
  clipboard.stdin.write(data);clipboard.stdin.close()
  time.sleep(.5)
  if clipboard.poll() is not None: raise RuntimeError('Test clipboard could not start: '+clipboard.stderr.read().decode())
  verify=subprocess.run(['wl-paste','--no-newline','--type',mime],env=env,capture_output=True,timeout=5)
  if verify.returncode or verify.stdout!=data: raise RuntimeError('Test clipboard could not be read: '+verify.stderr.decode())
 if mode.startswith('copy'):
  (root/'go-drag').touch()
  waitfile(root/'drag-done')
  time.sleep(.5)
 shot('before'); initial=tmux('capture-pane','-p','-t','projects:0')
 if os.environ.get('SLON_TEST_CAPTURE')=='1':
  import shutil;shutil.copyfile(root/'screenshot-before.png','/tmp/slon-copy-debug.png')
 (root/'go1').touch(); waitfile(root/'opened'); shot('opened')
 if mode in ('picker-terminal','picker-ru-terminal'):
  # Keyboard tests alone cannot detect an opaque Flutter surface above VTE.
  bg=pixel('before',600,200)
  assert any(distance(pixel('before',x,y),bg)>50 for x in range(312,550) for y in range(78,105)), 'Terminal text is invisible'
 if mode=='close' and os.environ.get('SLON_TEST_DIALOG_CAPTURE'):
  import shutil;shutil.copyfile(root/'screenshot-opened.png',os.environ['SLON_TEST_DIALOG_CAPTURE'])
 if mode=='interrupt':
  for _ in range(50):
   if tmux('display-message','-p','-t','projects:0','#{pane_current_command}')!='sleep': break
   time.sleep(.1)
  else: raise RuntimeError('Ctrl+C did not interrupt the terminal process')
 elif mode=='terminal-controls':
  if (root/'program-result').exists(): raise RuntimeError('Unexpected extra control input')
 elif mode.startswith('order'):
  assert active()==('omega' if mode in ('order-reverse','order-activity','order-migrate') else 'middle'),active()
 elif mode=='paste':
  pasted=tmux('capture-pane','-p','-t','projects:0')
  assert 'SLON_PASTE_тест_123' in pasted,'Clipboard text did not reach the terminal: '+repr(pasted)
 elif mode=='paste-image':
  waitfile(root/'program-result');result=json.loads((root/'program-result').read_text())
  assert result=={'key':[22],'matches':True},result
 elif mode.startswith('copy'):
  copied=subprocess.run(['wl-paste','--no-newline'],env=env,capture_output=True,text=True,timeout=5)
  expected='SLON_COPY_ABC\\nSECOND_LINE_X' if mode=='copy-multiline' else 'SLON_COPY_ABC'
  assert copied.returncode==0 and copied.stdout==expected,repr(copied.stdout)
 elif mode.startswith('context'):
  menu_y=220 if mode=='context' else 300
  menu_x=260 if mode=='context-click' else 120
  if distance(pixel('before',menu_x,menu_y),pixel('opened',menu_x,menu_y))<10:
   raise RuntimeError('Right-click did not open the tab menu')
  assert active()=='alpha', 'Right-click changed the active tab'
 else:
  if distance(pixel('before',400,300),pixel('opened',400,300))<10:
   raise RuntimeError('Expected Flutter dialog did not appear')
 (root/'go2').touch(); waitfile(root/'second'); shot('second')
 if mode=='interrupt':
  assert active()=='alpha',active()
 elif mode=='terminal-controls':
  waitfile(root/'program-result')
  assert json.loads((root/'program-result').read_text())==[3,4], 'Control keys did not reach the terminal'
 elif mode=='close':
  rows=tmux('list-windows','-t','projects','-F','#{window_name}:#{window_active}').splitlines()
  assert rows==['middle:1','omega:0'],rows
 elif mode.startswith('order'):
  assert active()==('middle' if mode in ('order-reverse','order-activity','order-migrate') else 'omega'),active()
  if mode in ('order-activity','order-migrate'):
   preferences=root/'.config/slon/desktop.json'
   waitfile(preferences)
   assert json.loads(preferences.read_text())['grouping']=='activity'
   import shutil
   shutil.copyfile(root/'screenshot-before.png',root/'screenshot-first.png')
   window.terminate();window.wait(timeout=5);window=None
   for marker in ('clicked','go1','opened','shot-before','shot-before-done','shot-opened','shot-opened-done',
                  'go2','second','shot-second','shot-second-done'):
    (root/marker).unlink(missing_ok=True)
   (root/'restore-check').touch()
   window=subprocess.Popen([os.environ['SLON_TEST_BINARY']],env=env,stdout=subprocess.DEVNULL,stderr=open(root/'flutter-restarted.log','w'))
   waitfile(root/'clicked');shot('before')
   if distance(pixel('first',254,53),pixel('before',254,53))>15:
    raise RuntimeError('Activity grouping did not survive application restart')
   # From the last selected tab, activity order leads back to alpha, while
   # project order leads to omega. This checks restored behaviour, not just pixels.
   (root/'go1').touch();waitfile(root/'opened')
   assert active()=='alpha', 'Restored grouping order was not used: '+active()
 elif mode=='preview':
  assert active()=='middle',active()
  (root/'go3').touch();waitfile(root/'restored');assert active()=='alpha',active()
 elif mode=='context-click':
  assert distance(pixel('opened',600,300),pixel('second',600,300))>10, 'Click over VTE did not open rename dialog'
  assert active()=='alpha'
 elif mode.startswith('context'):
  if distance(pixel('before',120,menu_y),pixel('second',120,menu_y))>20:
   raise RuntimeError('Tab menu remained visible after Escape')
 elif not mode.startswith('paste') and not mode.startswith('copy'):
  assert active()=='alpha',active()
  if distance(pixel('before',400,300),pixel('second',400,300))>20:
   raise RuntimeError('Picker remained visible after Escape')
  assert tmux('capture-pane','-p','-t','projects:0')==initial,'Shortcut leaked input into terminal'
 print('GNOME shortcut scenario passed:',mode)
except Exception as error:
 print('Shortcut test failure:',repr(error),flush=True)
 raise
finally:
 if window is not None and window.poll() is None: window.terminate();window.wait(timeout=5)
 if clipboard is not None and clipboard.poll() is None: clipboard.terminate();clipboard.wait(timeout=5)
 if clipboard is not None and clipboard.stderr is not None: clipboard.stderr.close()
 if shell.poll() is None: shell.terminate();shell.wait(timeout=10)
 subprocess.run(['tmux','-L',env['SLON_SOCKET'],'kill-server'],capture_output=True)
''')
env={**os.environ,'HOME':str(root),'XDG_CONFIG_HOME':str(root/'config'),'XDG_DATA_HOME':str(root/'data'),'XDG_STATE_HOME':str(root/'state'),'XDG_RUNTIME_DIR':str(runtime),'GSETTINGS_BACKEND':'keyfile','GIO_USE_VFS':'local','NO_AT_BRIDGE':'1','GALLIUM_DRIVER':'llvmpipe','LIBGL_ALWAYS_SOFTWARE':'1','SLON_TEST_REPO':str(repo),'SLON_TEST_ROOT':str(root),'SLON_SHORTCUT_MODE':mode,'SLON_TEST_BINARY':str(binary),'SLON_TEST_RUNTIME':str(installed/'runtime'),'SLON_SHELL_VERSION':shell_version}
for key in ('WAYLAND_DISPLAY','DISPLAY','DBUS_SESSION_BUS_ADDRESS','XAUTHORITY'): env.pop(key,None)
try:
 process=subprocess.Popen(['dbus-run-session','--','/usr/bin/python3',str(root/'driver.py')],env=env,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True,start_new_session=True)
 try:
  stdout,stderr=process.communicate(timeout=60)
 except subprocess.TimeoutExpired:
  os.killpg(process.pid,signal.SIGTERM); process.communicate(timeout=10)
  raise
 print(stdout)
 if process.returncode:
  print(stderr[-6000:])
  print('Shell log:',(root/'shell.log').read_text()[-2500:] if (root/'shell.log').exists() else 'missing')
  print('Flutter log:',(root/'flutter.log').read_text()[-1500:] if (root/'flutter.log').exists() else 'missing')
  raise SystemExit(process.returncode)
finally:
 subprocess.run(['tmux','-L','slon-gnome-'+root.name,'kill-server'],capture_output=True)
 mount=runtime/'gvfs'
 if mount.is_mount(): subprocess.run(['fusermount3','-u',str(mount)],capture_output=True)
 shutil.rmtree(root,ignore_errors=True)
