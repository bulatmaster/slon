#!/usr/bin/env python3
"""Exercise installed SLON window restoration inside an isolated headless GNOME."""
import argparse,json,os,shutil,signal,subprocess,tempfile,time
from pathlib import Path
parser=argparse.ArgumentParser(description=__doc__)
parser.add_argument('--mode',choices=('right','left','max','full','fast','drag','drag-sidebar','snap-right','snap-left','offscreen'),default='right')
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
import Meta from 'gi://Meta';
import Clutter from 'gi://Clutter';
import {Extension} from 'resource:///org/gnome/shell/extensions/extension.js';
export default class Test extends Extension {
 enable() { this.count=0; this.id=global.display.connect('window-created',(_d,w)=>{
  let attempts=0; const t=GLib.timeout_add(GLib.PRIORITY_DEFAULT,100,()=>{
   if (++attempts>100) return GLib.SOURCE_REMOVE;
   if (w.get_gtk_application_id() !== 'ru.bulat.slon.flutter') return GLib.SOURCE_CONTINUE;
   this.count++; let index=this.count;
   GLib.timeout_add(GLib.PRIORITY_DEFAULT,2000,()=>{
    if(index===1) {
     const mode=GLib.getenv('SLON_WINDOW_TEST_MODE');
     if(mode==='max') w.maximize(Meta.MaximizeFlags.BOTH);
     else if(mode==='full') w.make_fullscreen();
     else if(mode==='drag' || mode==='drag-sidebar' || mode==='snap-right' || mode==='snap-left') {
      if(w.is_maximized()) w.unmaximize(Meta.MaximizeFlags.BOTH);
      GLib.timeout_add(GLib.PRIORITY_DEFAULT,400,()=>{
       w.move_resize_frame(true,200,100,800,550);
       GLib.timeout_add(GLib.PRIORITY_DEFAULT,400,()=>{
        this.pointer=global.stage.get_context().get_backend().get_default_seat().create_virtual_device(Clutter.InputDeviceType.POINTER_DEVICE);
        const startX=(mode==='drag-sidebar' || mode==='snap-left') ? 260 : 600;
        this.pointer.notify_absolute_motion(GLib.get_monotonic_time(),startX,120);
        GLib.timeout_add(GLib.PRIORITY_DEFAULT,100,()=>{
         this.pointer.notify_absolute_motion(GLib.get_monotonic_time(),startX,120);
         GLib.timeout_add(GLib.PRIORITY_DEFAULT,150,()=>{
         this.pointer.notify_button(GLib.get_monotonic_time(),1,Clutter.ButtonState.PRESSED);
         this.pointer.notify_button(GLib.get_monotonic_time()+1000,1,Clutter.ButtonState.RELEASED);
         GLib.timeout_add(GLib.PRIORITY_DEFAULT,200,()=>{
         this.pointer.notify_button(GLib.get_monotonic_time(),1,Clutter.ButtonState.PRESSED);
         let step=0;
         GLib.timeout_add(GLib.PRIORITY_DEFAULT,80,()=>{
          step++; const x=mode==='snap-right' ? Math.min(1279,startX+step*100) : mode==='snap-left' ? Math.max(0,startX-step*100) : startX+step*30;
          this.pointer.notify_absolute_motion(GLib.get_monotonic_time(),x,120+step*20);
          if(step<(mode.startsWith('snap-') ? 7 : 6)) return GLib.SOURCE_CONTINUE;
          GLib.timeout_add(GLib.PRIORITY_DEFAULT,mode.startsWith('snap-') ? 600 : 1,()=>{
           this.pointer.notify_button(GLib.get_monotonic_time(),1,Clutter.ButtonState.RELEASED);
           return GLib.SOURCE_REMOVE;
          });
          return GLib.SOURCE_REMOVE;
         }); return GLib.SOURCE_REMOVE;
         }); return GLib.SOURCE_REMOVE;
         }); return GLib.SOURCE_REMOVE;
        }); return GLib.SOURCE_REMOVE;
       }); return GLib.SOURCE_REMOVE;
      });
     }
     else {
      if(w.is_maximized()) w.unmaximize(Meta.MaximizeFlags.BOTH);
      GLib.timeout_add(GLib.PRIORITY_DEFAULT,400,()=>{ w.move_resize_frame(true,mode==='left' ? 0 : 640,40,640,680); return GLib.SOURCE_REMOVE; });
     }
    }
    GLib.timeout_add(GLib.PRIORITY_DEFAULT,GLib.getenv('SLON_WINDOW_TEST_MODE')==='fast' ? 500 : GLib.getenv('SLON_WINDOW_TEST_MODE')?.startsWith('snap-') ? 3700 : GLib.getenv('SLON_WINDOW_TEST_MODE')?.startsWith('drag') ? 2600 : 1200,()=>{
     let r=w.get_frame_rect(); let path=GLib.build_filenamev([GLib.getenv('SLON_TEST_ROOT'), 'window'+index+'.json']);
     GLib.file_set_contents(path,JSON.stringify({x:r.x,y:r.y,width:r.width,height:r.height,max:w.is_maximized(),full:w.is_fullscreen()}));
     if(index===1) w.delete(global.get_current_time());
     return GLib.SOURCE_REMOVE;
    }); return GLib.SOURCE_REMOVE;
   }); return GLib.SOURCE_REMOVE;
  });
 }); }
 disable() { global.display.disconnect(this.id); }
}
''')
(root/'driver.py').write_text('''
import json,os,subprocess,sys,time
from pathlib import Path
root=Path(os.environ['SLON_TEST_ROOT']); env=os.environ.copy(); env['WAYLAND_DISPLAY']='slon-test'; env['GDK_BACKEND']='wayland'; env['SLON_REPO']=os.environ['SLON_TEST_RUNTIME']; env['SLON_SOCKET']='slon-gnome-'+root.name; env['SLON_SESSION']='projects'
def waitfile(path,seconds=15):
 end=time.monotonic()+seconds
 while time.monotonic()<end:
  if path.exists(): return
  time.sleep(.1)
 raise RuntimeError('Timed out waiting for '+str(path))
subprocess.run(['gsettings','set','org.gnome.shell','enabled-extensions',"['window-state@slon.local', 'slon-test@local']"],check=True)
subprocess.run(['gsettings','set','org.gnome.shell','welcome-dialog-last-shown-version',os.environ['SLON_SHELL_VERSION']],check=True)
shell=subprocess.Popen(['gnome-shell','--wayland','--headless','--virtual-monitor','1280x720','--no-x11','--wayland-display','slon-test'],stdout=subprocess.DEVNULL,stderr=open(root/'shell.log','w'))
windows=[]
try:
 waitfile(root/'runtime/slon-test')
 for _ in range(50):
  p=subprocess.run(['gdbus','call','--session','--dest','org.gnome.Shell.Extensions','--object-path','/org/gnome/Shell/Extensions','--method','org.gnome.Shell.Extensions.GetExtensionInfo','window-state@slon.local'],capture_output=True,text=True)
  if p.returncode==0 and 'state' in p.stdout and "<1.0>" in p.stdout: break
  time.sleep(.2)
 else: raise RuntimeError('Extension did not become active: '+p.stdout[:700]+' '+p.stderr[:500])
 windows.append(subprocess.Popen([os.environ['SLON_TEST_BINARY']],env=env,stdout=subprocess.DEVNULL,stderr=open(root/'flutter.log','w')))
 waitfile(root/'window1.json'); windows[0].wait(timeout=8); print('Saved state:', (root/'state/slon/gnome-window.json').read_text() if (root/'state/slon/gnome-window.json').exists() else 'missing')
 if os.environ.get('SLON_WINDOW_TEST_MODE')=='offscreen':
  state=root/'state/slon/gnome-window.json'; saved=json.loads(state.read_text()); saved.update(x=5000,y=5000,width=500,height=300); state.write_text(json.dumps(saved))
 windows.append(subprocess.Popen([os.environ['SLON_TEST_BINARY']],env=env,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL))
 waitfile(root/'window2.json')
 first=json.loads((root/'window1.json').read_text()); second=json.loads((root/'window2.json').read_text())
 print('First geometry:',first); print('Restored geometry:',second)
 if os.environ.get('SLON_WINDOW_TEST_MODE','').startswith('drag') and not (first['x']>300 and first['y']>150):
  raise RuntimeError('Dragging the SLON header did not move the window')
 if os.environ.get('SLON_WINDOW_TEST_MODE')=='snap-right' and not (first['x']>=600 and first['width']<=650):
  raise RuntimeError('Dragging the SLON header did not snap to the right half')
 if os.environ.get('SLON_WINDOW_TEST_MODE')=='snap-left' and not (first['x']<=10 and first['width']<=650):
  raise RuntimeError('Dragging the SLON header did not snap to the left half')
 if os.environ.get('SLON_WINDOW_TEST_MODE')=='offscreen':
  if second['width']!=500 or second['height']!=300 or second['x']<0 or second['y']<0 or second['x']+second['width']>1280 or second['y']+second['height']>720:
   raise RuntimeError('Window remained outside the available monitor')
 elif first != second: raise RuntimeError('Restored geometry differs')
 print('GNOME restored the same window geometry after closing and reopening')
finally:
 for p in windows:
  if p.poll() is None: p.terminate(); p.wait(timeout=5)
 if shell.poll() is None: shell.terminate(); shell.wait(timeout=10)
 subprocess.run(['tmux','-L',env['SLON_SOCKET'],'kill-server'],capture_output=True)
''')
env={**os.environ,'HOME':str(root),'XDG_CONFIG_HOME':str(root/'config'),'XDG_DATA_HOME':str(root/'data'),'XDG_STATE_HOME':str(root/'state'),'XDG_RUNTIME_DIR':str(runtime),'GSETTINGS_BACKEND':'keyfile','GIO_USE_VFS':'local','NO_AT_BRIDGE':'1','GALLIUM_DRIVER':'llvmpipe','LIBGL_ALWAYS_SOFTWARE':'1','SLON_TEST_ROOT':str(root),'SLON_WINDOW_TEST_MODE':mode,'SLON_TEST_BINARY':str(binary),'SLON_TEST_RUNTIME':str(installed/'runtime'),'SLON_SHELL_VERSION':shell_version}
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
  print(stderr[-1200:])
  print('Shell log:',(root/'shell.log').read_text()[-2500:] if (root/'shell.log').exists() else 'missing')
  print('Flutter log:',(root/'flutter.log').read_text()[-1500:] if (root/'flutter.log').exists() else 'missing')
  raise SystemExit(process.returncode)
finally:
 subprocess.run(['tmux','-L','slon-gnome-'+root.name,'kill-server'],capture_output=True)
 mount=runtime/'gvfs'
 if mount.is_mount(): subprocess.run(['fusermount3','-u',str(mount)],capture_output=True)
 shutil.rmtree(root,ignore_errors=True)
