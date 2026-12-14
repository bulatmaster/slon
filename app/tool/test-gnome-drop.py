#!/usr/bin/env python3
"""Drag a real GTK file source onto SLON in a disposable GNOME session."""
import json
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import tempfile

repo = Path(__file__).resolve().parents[2]
binary = Path(os.environ.get('SLON_TEST_BINARY', str(repo / 'app/build/linux/x64/release/bundle/slon')))
installed = Path.home() / '.local/opt/slon-flutter'
if not binary.is_file():
    raise SystemExit('Build the Linux application first')
version = subprocess.check_output(['gnome-shell', '--version'], text=True).split()[-1]
root = Path(tempfile.mkdtemp(prefix='slon-drop-test-'))
runtime = root / 'runtime'
runtime.mkdir(mode=0o700)
ext = root / 'data/gnome-shell/extensions/slon-drop-test@local'
ext.mkdir(parents=True)
(ext / 'metadata.json').write_text(json.dumps({'uuid': 'slon-drop-test@local', 'name': 'Drop test',
    'description': 'Temporary isolated test', 'shell-version': [version.split('.')[0]]}))
(ext / 'extension.js').write_text('''
import GLib from 'gi://GLib';
import Clutter from 'gi://Clutter';
import {Extension} from 'resource:///org/gnome/shell/extensions/extension.js';
import * as Main from 'resource:///org/gnome/shell/ui/main.js';
export default class Test extends Extension {
 enable() {
  const root=GLib.getenv('SLON_TEST_ROOT');
  const path=n=>GLib.build_filenamev([root,n]);
  const mark=n=>GLib.file_set_contents(path(n),'1');
  const exists=n=>GLib.file_test(path(n),GLib.FileTest.EXISTS);
  this.id=global.display.connect('window-created',(_d,w)=>{
   let tries=0;
   GLib.timeout_add(GLib.PRIORITY_DEFAULT,100,()=>{
    if(++tries>100) return GLib.SOURCE_REMOVE;
    if(w.get_title()==='SLON drag source') {
     Main.overview.hide();
     w.move_resize_frame(true,30,120,240,100); w.activate(global.get_current_time());
     GLib.timeout_add(GLib.PRIORITY_DEFAULT,500,()=>{
      let r=w.get_frame_rect();GLib.file_set_contents(path('source-geometry'),JSON.stringify({x:r.x,y:r.y,width:r.width,height:r.height}));return GLib.SOURCE_REMOVE;
     });
     mark('source-ready'); return GLib.SOURCE_REMOVE;
    }
    if(w.get_gtk_application_id()==='ru.bulat.slon.flutter') {mark('slon-ready');return GLib.SOURCE_REMOVE;}
    return GLib.SOURCE_CONTINUE;
   });
  });
  this.poll=GLib.timeout_add(GLib.PRIORITY_DEFAULT,100,()=>{
   if(!exists('go')||exists('dragged')) return GLib.SOURCE_CONTINUE;
   mark('dragged');
   Main.overview.hide();
   const seat=global.stage.get_context().get_backend().get_default_seat();
   this.keyboard=seat.create_virtual_device(Clutter.InputDeviceType.KEYBOARD_DEVICE);
   this.keyboard.notify_keyval(GLib.get_monotonic_time(),Clutter.KEY_Escape,Clutter.KeyState.PRESSED);
   this.keyboard.notify_keyval(GLib.get_monotonic_time()+1000,Clutter.KEY_Escape,Clutter.KeyState.RELEASED);
   GLib.timeout_add(GLib.PRIORITY_DEFAULT,1500,()=>{
   this.pointer=seat.create_virtual_device(Clutter.InputDeviceType.POINTER_DEVICE);
   this.pointer.notify_absolute_motion(GLib.get_monotonic_time(),150,180);
   GLib.timeout_add(GLib.PRIORITY_DEFAULT,500,()=>{
    this.pointer.notify_absolute_motion(GLib.get_monotonic_time(),150,180);
    GLib.timeout_add(GLib.PRIORITY_DEFAULT,500,()=>{
    let p=global.get_pointer(); let focus=global.display.focus_window;
    let actor=global.stage.get_actor_at_pos(Clutter.PickMode.REACTIVE,150,180);
    GLib.file_set_contents(path('pointer-info'),JSON.stringify({x:p[0],y:p[1],focus:focus?.get_title(),actor:actor?.toString(),overview:Main.overview.visible,shown:Main.overview._shown,animating:Main.overview._animationInProgress,starting:Main.layoutManager._startingUp}));
    this.pointer.notify_button(GLib.get_monotonic_time(),1,Clutter.ButtonState.PRESSED);
    this.pointer.notify_button(GLib.get_monotonic_time()+1000,1,Clutter.ButtonState.RELEASED);
    GLib.timeout_add(GLib.PRIORITY_DEFAULT,350,()=>{
    this.pointer.notify_button(GLib.get_monotonic_time(),1,Clutter.ButtonState.PRESSED);
    let step=0;GLib.timeout_add(GLib.PRIORITY_DEFAULT,90,()=>{
     step++;this.pointer.notify_absolute_motion(GLib.get_monotonic_time(),150+step*65,180+step*20);
     if(step<10)return GLib.SOURCE_CONTINUE;
     GLib.timeout_add(GLib.PRIORITY_DEFAULT,400,()=>{
      this.pointer.notify_button(GLib.get_monotonic_time(),1,Clutter.ButtonState.RELEASED);
      mark('released');return GLib.SOURCE_REMOVE;
     });return GLib.SOURCE_REMOVE;
    });return GLib.SOURCE_REMOVE;
    });return GLib.SOURCE_REMOVE;
    });return GLib.SOURCE_REMOVE;
   });return GLib.SOURCE_REMOVE;
   });return GLib.SOURCE_REMOVE;
  });
 }
 disable() {global.display.disconnect(this.id); if(this.poll)GLib.source_remove(this.poll);}
}
''')
(root / 'source.py').write_text('''
import os,gi
gi.require_version('Gtk','3.0')
from gi.repository import Gtk,Gdk,GLib
window=Gtk.Window(title='SLON drag source')
window.set_default_size(240,100)
label=Gtk.Button(label='Drag file'); window.add(label)
label.add_events(Gdk.EventMask.BUTTON_PRESS_MASK | Gdk.EventMask.BUTTON_RELEASE_MASK | Gdk.EventMask.POINTER_MOTION_MASK)
label.drag_source_set(Gdk.ModifierType.BUTTON1_MASK, [Gtk.TargetEntry.new('text/uri-list',0,0)], Gdk.DragAction.COPY)
def data_get(widget,context,selection,info,time):
 open(os.environ['SLON_TEST_ROOT']+'/source-data','w').write('1')
 selection.set_uris([GLib.filename_to_uri(os.environ['SLON_DROP_PATH'],None)])
label.connect('drag-data-get',data_get)
label.connect('drag-begin',lambda *args:open(os.environ['SLON_TEST_ROOT']+'/source-begin','w').write('1'))
label.connect('drag-end',lambda *args:open(os.environ['SLON_TEST_ROOT']+'/source-end','w').write('1'))
label.connect('pressed',lambda *args:open(os.environ['SLON_TEST_ROOT']+'/source-button','w').write('1'))
label.connect('button-press-event',lambda *args:open(os.environ['SLON_TEST_ROOT']+'/source-press','w').write('1') and False)
label.connect('motion-notify-event',lambda *args:open(os.environ['SLON_TEST_ROOT']+'/source-motion','w').write('1') and False)
window.add_events(Gdk.EventMask.BUTTON_PRESS_MASK | Gdk.EventMask.POINTER_MOTION_MASK)
window.connect('button-press-event',lambda *args:open(os.environ['SLON_TEST_ROOT']+'/window-press','w').write('1') and False)
window.connect('motion-notify-event',lambda *args:open(os.environ['SLON_TEST_ROOT']+'/window-motion','w').write('1') and False)
window.connect('destroy',Gtk.main_quit);window.show_all();Gtk.main()
''')
(root / 'driver.py').write_text('''
import os,subprocess,time
from pathlib import Path
root=Path(os.environ['SLON_TEST_ROOT']); env=os.environ.copy(); env['WAYLAND_DISPLAY']='slon-test'; env['GDK_BACKEND']='wayland'; env['SLON_SOCKET']='slon-drop-'+root.name; env['SLON_SESSION']='projects'; env['SLON_REPO']=os.environ['SLON_TEST_RUNTIME']
def wait(predicate,seconds=25):
 end=time.monotonic()+seconds
 while time.monotonic()<end:
  if predicate(): return
  time.sleep(.1)
 raise RuntimeError('Timed out waiting for isolated drag test')
def tmux(*args,check=True): return subprocess.run(['tmux','-L',env['SLON_SOCKET'],*args],env=env,text=True,capture_output=True,check=check,timeout=10).stdout
subprocess.run(['gsettings','set','org.gnome.shell','enabled-extensions',"['slon-drop-test@local']"],check=True)
subprocess.run(['gsettings','set','org.gnome.shell','welcome-dialog-last-shown-version',os.environ['SLON_SHELL_VERSION']],check=True)
subprocess.run(['gsettings','set','org.gnome.desktop.interface','enable-hot-corners','false'],check=True)
shell=subprocess.Popen(['gnome-shell','--wayland','--headless','--virtual-monitor','1280x720','--no-x11','--wayland-display','slon-test'],stdout=subprocess.DEVNULL,stderr=open(root/'shell.log','w'))
app=source=None
try:
 wait(lambda:(root/'runtime/slon-test').exists())
 tmux('-f','/dev/null','new-session','-d','-s','projects','-x','100','-y','30','bash --noprofile --norc')
 app=subprocess.Popen([os.environ['SLON_TEST_BINARY']],env=env,stdout=subprocess.DEVNULL,stderr=open(root/'flutter.log','w'))
 wait(lambda:(root/'slon-ready').exists())
 wait(lambda:bool(tmux('list-clients','-t','projects',check=False).strip()))
 time.sleep(2)
 file=root/"test file's.txt";file.write_text('drag test')
 source=subprocess.Popen(['/usr/bin/python3',str(root/'source.py')],env={**env,'SLON_DROP_PATH':str(file)},stdout=subprocess.DEVNULL,stderr=open(root/'source.log','w'))
 wait(lambda:(root/'source-ready').exists())
 time.sleep(1);(root/'go').touch();wait(lambda:(root/'released').exists())
 expected="'"+str(file).replace("'","'\\\\''")+"'"
 try:
  wait(lambda:expected in tmux('capture-pane','-p','-t','projects:0',check=False),15)
 except RuntimeError:
  print('Drag stages:', {name:(root/name).exists() for name in ('source-ready','window-motion','window-press','source-motion','source-press','source-button','source-begin','source-data','source-end','released')},flush=True)
  if (root/'source-geometry').exists(): print('Source geometry:', (root/'source-geometry').read_text(), flush=True)
  if (root/'pointer-info').exists(): print('Pointer:', (root/'pointer-info').read_text(), flush=True)
  raise
 print('GNOME Wayland: GTK file drag reached the terminal with escaped path.')
finally:
 for process in (source,app,shell):
  if process and process.poll() is None:
   process.terminate();process.wait(timeout=10)
 subprocess.run(['tmux','-L',env['SLON_SOCKET'],'kill-server'],capture_output=True,env=env)
''')
env = {**os.environ, 'HOME': str(root), 'XDG_CONFIG_HOME': str(root / 'config'),
       'XDG_DATA_HOME': str(root / 'data'), 'XDG_STATE_HOME': str(root / 'state'),
       'XDG_RUNTIME_DIR': str(runtime), 'GSETTINGS_BACKEND': 'keyfile', 'GIO_USE_VFS': 'local',
       'NO_AT_BRIDGE': '1', 'GALLIUM_DRIVER': 'llvmpipe', 'LIBGL_ALWAYS_SOFTWARE': '1',
       'SLON_TEST_ROOT': str(root), 'SLON_TEST_RUNTIME': str(installed / 'runtime'),
       'SLON_TEST_BINARY': str(binary), 'SLON_SHELL_VERSION': version}
for key in ('WAYLAND_DISPLAY', 'DISPLAY', 'DBUS_SESSION_BUS_ADDRESS', 'XAUTHORITY', 'TMUX'):
    env.pop(key, None)
try:
    process = subprocess.Popen(['dbus-run-session', '--', '/usr/bin/python3', str(root / 'driver.py')],
                               env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, start_new_session=True)
    try:
        out, err = process.communicate(timeout=70)
    except subprocess.TimeoutExpired:
        os.killpg(process.pid, signal.SIGTERM)
        process.communicate(timeout=10)
        raise
    print(out)
    if process.returncode:
        print(err[-2000:])
        for name in ('shell.log', 'source.log', 'flutter.log'):
            path = root / name
            if path.exists(): print(name + ':', path.read_text()[-1500:])
        raise SystemExit(process.returncode)
finally:
    mount = runtime / 'gvfs'
    if mount.is_mount(): subprocess.run(['fusermount3', '-u', str(mount)], capture_output=True)
    shutil.rmtree(root, ignore_errors=True)
