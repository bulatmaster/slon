"""Run an installed Flutter desktop against an explicitly supplied test socket."""
import json
import os
from pathlib import Path
import subprocess
import sys
import time

root = Path(os.environ['SLON_DESKTOP_ROOT'])
home = root / 'home'
runtime = root / 'runtime'
home.mkdir(parents=True, exist_ok=True)
runtime.mkdir(mode=0o700, exist_ok=True)
version = subprocess.check_output(['gnome-shell', '--version'], text=True).split()[-1]
extension = root / 'data/gnome-shell/extensions/slon-handover-test@local'
extension.mkdir(parents=True, exist_ok=True)
(extension / 'metadata.json').write_text(json.dumps({'uuid': 'slon-handover-test@local',
    'name': 'SLON isolated handover test', 'description': 'temporary test', 'shell-version': [version.split('.')[0]]}))
(extension / 'extension.js').write_text('''
import GLib from 'gi://GLib';
import Clutter from 'gi://Clutter';
import Shell from 'gi://Shell';
import Gio from 'gi://Gio';
import {Extension} from 'resource:///org/gnome/shell/extensions/extension.js';
import * as Main from 'resource:///org/gnome/shell/ui/main.js';
export default class Test extends Extension {
 enable() {
  this.created = global.display.connect('window-created',(_display,win)=>{
   let tries=0;
   GLib.timeout_add(GLib.PRIORITY_DEFAULT,100,()=>{
    if (++tries>100) return GLib.SOURCE_REMOVE;
    if(win.get_gtk_application_id()!=='ru.bulat.slon.flutter') return GLib.SOURCE_CONTINUE;
    this.start(); return GLib.SOURCE_REMOVE;
   });
  });
 }
 start() {
  const root=GLib.getenv('SLON_DESKTOP_ROOT');
  const path=n=>GLib.build_filenamev([root,n]);
  const exists=n=>GLib.file_test(path(n),GLib.FileTest.EXISTS);
  const mark=n=>GLib.file_set_contents(path(n),'1');
  const seat=global.stage.get_context().get_backend().get_default_seat();
  this.pointer=seat.create_virtual_device(Clutter.InputDeviceType.POINTER_DEVICE);
  this.keyboard=seat.create_virtual_device(Clutter.InputDeviceType.KEYBOARD_DEVICE);
  this.pointer.notify_absolute_motion(GLib.get_monotonic_time(),640,300);
  Main.overview.hide();
  mark('window-ready');
  let capturing=false;
  let clicking=false;
  this.poll=GLib.timeout_add(GLib.PRIORITY_DEFAULT,100,()=>{
   if(exists('capture')&&!exists('captured')&&!capturing) {
    capturing=true;
    const stream=Gio.File.new_for_path(path('desktop.png')).replace(null,false,Gio.FileCreateFlags.REPLACE_DESTINATION,null);
    const shot=new Shell.Screenshot();
    shot.screenshot(false,stream,(source,result)=>{source.screenshot_finish(result);stream.close(null);mark('captured');capturing=false;});
   }
   if(exists('click')&&!exists('clicked')&&!clicking) {
    clicking=true;
    const [,bytes]=GLib.file_get_contents(path('click'));
    const [x,y]=new TextDecoder().decode(bytes).trim().split(',').map(Number);
    this.pointer.notify_absolute_motion(GLib.get_monotonic_time(),x,y);
    GLib.timeout_add(GLib.PRIORITY_DEFAULT,200,()=>{
     this.pointer.notify_absolute_motion(GLib.get_monotonic_time(),x,y);
     this.pointer.notify_button(GLib.get_monotonic_time(),1,Clutter.ButtonState.PRESSED);
     this.pointer.notify_button(GLib.get_monotonic_time()+1000,1,Clutter.ButtonState.RELEASED);
     mark('clicked'); return GLib.SOURCE_REMOVE;
    });
   }
   if(exists('enter')&&!exists('entered')) {
    this.keyboard.notify_keyval(GLib.get_monotonic_time(),Clutter.KEY_Return,Clutter.KeyState.PRESSED);
    this.keyboard.notify_keyval(GLib.get_monotonic_time()+1000,Clutter.KEY_Return,Clutter.KeyState.RELEASED);
    mark('entered');
   }
   return GLib.SOURCE_CONTINUE;
  });
 }
 disable() {global.display.disconnect(this.created); if(this.poll)GLib.source_remove(this.poll);}
}
''')
env = {**os.environ, 'HOME': str(home), 'XDG_CONFIG_HOME': str(root / 'config'),
       'XDG_DATA_HOME': str(root / 'data'), 'XDG_STATE_HOME': str(root / 'state'),
       'XDG_RUNTIME_DIR': str(runtime), 'GSETTINGS_BACKEND': 'keyfile', 'GIO_USE_VFS': 'local',
       'NO_AT_BRIDGE': '1', 'GALLIUM_DRIVER': 'llvmpipe', 'LIBGL_ALWAYS_SOFTWARE': '1',
       'SLON_SOCKET': os.environ['SLON_TEST_SOCKET'], 'SLON_SESSION': 'test',
       'SLON_REPO': os.environ['SLON_TEST_RUNTIME']}
for key in ('WAYLAND_DISPLAY', 'DISPLAY', 'DBUS_SESSION_BUS_ADDRESS', 'XAUTHORITY', 'TMUX'):
    env.pop(key, None)
if '--child' not in sys.argv:
    os.execvpe('dbus-run-session', ['dbus-run-session', '--', '/usr/bin/python3', __file__, '--child'], env)

subprocess.run(['gsettings', 'set', 'org.gnome.shell', 'enabled-extensions', "['slon-handover-test@local']"], check=True)
subprocess.run(['gsettings', 'set', 'org.gnome.shell', 'welcome-dialog-last-shown-version', version], check=True)
subprocess.run(['gsettings', 'set', 'org.gnome.desktop.interface', 'enable-hot-corners', 'false'], check=True)
shell = subprocess.Popen(['gnome-shell', '--wayland', '--headless', '--virtual-monitor', '1280x720',
                          '--no-x11', '--wayland-display', 'slon-desktop-test'],
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
app = None
try:
    deadline = time.monotonic() + 30
    while not (runtime / 'slon-desktop-test').exists():
        if shell.poll() is not None or time.monotonic() > deadline:
            raise RuntimeError('Isolated GNOME did not start')
        time.sleep(.1)
    app_env = {**os.environ, 'WAYLAND_DISPLAY': 'slon-desktop-test', 'GDK_BACKEND': 'wayland'}
    app = subprocess.Popen([os.environ['SLON_DESKTOP_BINARY']], env=app_env,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    while not (root / 'stop').exists():
        if app.poll() is not None or shell.poll() is not None:
            raise RuntimeError('Isolated desktop stopped')
        time.sleep(.1)
finally:
    if app is not None and app.poll() is None:
        app.terminate()
        app.wait(timeout=10)
    if shell.poll() is None:
        shell.terminate()
        shell.wait(timeout=10)
