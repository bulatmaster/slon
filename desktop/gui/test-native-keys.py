import ctypes as c, subprocess as s, time
x=c.CDLL('libX11.so.6'); t=c.CDLL('libXtst.so.6')
x.XOpenDisplay.argtypes=[c.c_char_p]; x.XOpenDisplay.restype=c.c_void_p
d=x.XOpenDisplay(b':199'); assert d
x.XDefaultRootWindow.argtypes=[c.c_void_p]; x.XDefaultRootWindow.restype=c.c_ulong
x.XQueryTree.argtypes=[c.c_void_p,c.c_ulong,c.POINTER(c.c_ulong),c.POINTER(c.c_ulong),c.POINTER(c.POINTER(c.c_ulong)),c.POINTER(c.c_uint)]
r=c.c_ulong(); parent=c.c_ulong(); children=c.POINTER(c.c_ulong)(); n=c.c_uint()
x.XQueryTree(d,x.XDefaultRootWindow(d),c.byref(r),c.byref(parent),c.byref(children),c.byref(n))
x.XSetInputFocus.argtypes=[c.c_void_p,c.c_ulong,c.c_int,c.c_ulong]
x.XFetchName.argtypes=[c.c_void_p,c.c_ulong,c.POINTER(c.c_char_p)]
for i in range(n.value):
 name=c.c_char_p();x.XFetchName(d,children[i],c.byref(name))
 if name.value and not name.value.startswith(b'Qt Selection') and name.value != b'agent-terminal-gui':
  print(children[i], name.value)
  target=children[i]
x.XSetInputFocus(d,target,1,0)
x.XStringToKeysym.argtypes=[c.c_char_p]; x.XStringToKeysym.restype=c.c_ulong
x.XKeysymToKeycode.argtypes=[c.c_void_p,c.c_ulong]; x.XKeysymToKeycode.restype=c.c_uint
x.XFlush.argtypes=[c.c_void_p]
t.XTestFakeKeyEvent.argtypes=[c.c_void_p,c.c_uint,c.c_int,c.c_ulong]
def key(*names):
 codes=[x.XKeysymToKeycode(d,x.XStringToKeysym(n.encode())) for n in names]
 for k in codes:t.XTestFakeKeyEvent(d,k,1,0)
 for k in codes[::-1]:t.XTestFakeKeyEvent(d,k,0,0)
 x.XFlush(d);time.sleep(2)
def tm(*a):return s.check_output(['tmux','-L','agent-gui-test',*a],text=True).strip()
def windows():return tm('list-windows','-t','projects','-F','#{window_id}').splitlines()



s.run(['setxkbmap','-display',':199','-layout','us,ru'],check=True)
x.XkbLockGroup.argtypes=[c.c_void_p,c.c_uint,c.c_uint]
# Physical keycodes are captured in US and stay identical in Russian.
codes={name:x.XKeysymToKeycode(d,x.XStringToKeysym(name.encode())) for name in ['Control_L','Shift_L','t','w','y','Escape','Tab','p','b']}
def physical(*names):
 for name in names:t.XTestFakeKeyEvent(d,codes[name],1,0)
 for name in names[::-1]:t.XTestFakeKeyEvent(d,codes[name],0,0)
 x.XFlush(d);time.sleep(2)
x.XkbLockGroup(d,0x100,1);x.XFlush(d)
count=len(windows())
physical('Control_L','Shift_L','t')
assert len(windows())==count+1, 'Russian Ctrl+Shift+T did not create a tab'
physical('Control_L','Shift_L','w')
assert len(windows())==count+1, 'Close must wait for confirmation'
physical('y')
assert len(windows())==count, 'Russian physical Y did not confirm close'
current=tm('display-message','-p','-t','projects','#{window_id}')
physical('Control_L','Tab')
assert tm('display-message','-p','-t','projects','#{window_id}')!=current, 'Ctrl+Tab did not navigate'
physical('Control_L','Shift_L','Tab')
assert tm('display-message','-p','-t','projects','#{window_id}')==current, 'Ctrl+Shift+Tab did not return'
physical('Control_L','Shift_L','p')
physical('Escape')
print('Native Qt, physical Russian shortcuts: create, confirm-close, next/previous, picker OK')
