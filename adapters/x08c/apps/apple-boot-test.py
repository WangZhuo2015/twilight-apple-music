"""Exercise installed root launcher, X8, music uid, PCM, PVR and managed return.

Run as root when idle. No real touches, display writes, browser profile or audio.
Default is a disconnected local page. --public uses a disposable, empty profile
and the official landing page without any playback or account interactions.
"""
import contextlib
import fcntl
import os
from pathlib import Path
import pwd
import runpy
import socket
import subprocess
import sys
import tempfile
import time
from types import SimpleNamespace

APPS=Path('/x08/apps')
KIOSK=APPS/'apple-music'
RUNTIME=APPS/'apple_runtime.py'
SOCKET=Path('/tmp/.X11-unix/X8')


def nodes(app):
    return [(s.st_uid,s.st_gid,s.st_mode) for s in map(Path.lstat,app['SOUND'])]


def cold_start():
    """Recreate the empty tmpfs ordering without rebooting or touching host /tmp."""
    import ctypes as ct
    mount=ct.CDLL(None,use_errno=True).mount
    mount.argtypes=(ct.c_char_p,ct.c_char_p,ct.c_char_p,ct.c_ulong,ct.c_char_p)
    before=Path('/tmp').stat()
    os.chdir('/')
    os.unshare(os.CLONE_NEWNS)
    if mount(None,b'/',None,0x40000|0x4000,None):  # MS_PRIVATE | MS_REC
        raise OSError(ct.get_errno(),'private mount namespace')
    if mount(b'tmpfs',b'/tmp',b'tmpfs',2|4,b'size=64m,mode=1777'):
        raise OSError(ct.get_errno(),'temporary X11 filesystem')
    assert not os.path.samestat(before,Path('/tmp').stat())
    assert not SOCKET.parent.exists()
    proc=subprocess.run([sys.executable,'-IBu','/x08/graphics/chrome-gpu-check.py'],
                        cwd='/run/x08-ge8300',stdin=subprocess.DEVNULL,
                        stdout=subprocess.PIPE,stderr=subprocess.STDOUT,timeout=65)
    # The outer boot activator writes its own final PASS line. Check the
    # underlying runner's results here using the activator's exact criteria.
    markers=(b'GE8300',b'sandbox True',b'present True',
             b'DMA True clean True exit 0',b'image samples [144, 144]')
    missing=[m for m in markers if m not in proc.stdout]
    if proc.returncode or missing:
        raise AssertionError((proc.returncode,missing,proc.stdout[-300:]))
    assert SOCKET.parent.lstat().st_uid==0 and not list(SOCKET.parent.iterdir())
    assert SOCKET.parent.stat().st_mode&0o7777==0o1777
    print('PASS empty tmpfs, installed X97 GPU preflight, sandbox GE8300, root-owned 1777',flush=True)


def run(public):
    if not __debug__ or os.getuid()!=0:raise RuntimeError('requires root and assertions')
    app=runpy.run_path(str(KIOSK))
    runtime=runpy.run_path(str(RUNTIME))
    user=pwd.getpwnam('music')
    check=app['check']
    g=app['run'].__globals__
    with contextlib.ExitStack() as ctx:
        lock=ctx.enter_context(open('/run/x08-display','rb'))
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        assert not SOCKET.exists() and not Path('/tmp/.X8-lock').exists()
        if '--fresh' in sys.argv:cold_start()
        assert check()==0 and subprocess.run([KIOSK,'--check'],timeout=6).returncode==0
        assert SOCKET.parent.lstat().st_uid==0
        assert runtime['ready']() and runtime['graphics_ready']()
        before=nodes(app)
        if not public:
            os.unshare(os.CLONE_NEWNET)
            subprocess.run(['ip','link','set','lo','up'],check=True)
        # Retain the supervisor's real preflight, device permissions, fork,
        # uid change, Xvfb, private bus, bwrap, Pulse and managed seat.
        home=Path(ctx.enter_context(tempfile.TemporaryDirectory(dir='/tmp',prefix='x08-seat-')))
        os.chown(home,user.pw_uid,user.pw_gid)
        g['HOME']=home
        def command(run,flags,site,official):
            assert os.geteuid()==user.pw_uid and os.getegid()==user.pw_gid
            assert official and '--use-angle=gles-egl' in flags
            assert not (home/'profile').exists()
            flags=flags+['--disable-sync','--disable-component-update','--disable-background-networking',
                         '--autoplay-policy=user-gesture-required']
            if not public:site='data:text/html,<body bgcolor=purple>'
            else:assert site.startswith('https://music.apple.com/')
            return runtime['command'](run,flags,site,official,home=home/'profile')
        def modules(path):
            if Path(path)==RUNTIME:return dict(runtime,command=command)
            return runpy.run_path(path)
        g['runpy']=SimpleNamespace(run_path=modules)
        if not public:g['prepare_landing']=lambda:lambda poll:app['URL']
        rd,wr=os.pipe()
        ctx.callback(os.close,rd)
        ctx.callback(os.close,wr)
        def devices(path,*args,**kw):
            if path in ('/dev/fb0','/dev/fb1'):
                fd=os.memfd_create('x08-seat')
                os.ftruncate(fd,4096000)
                return os.fdopen(fd,'r+b',buffering=0)
            if str(path).startswith('/dev/input/event'):return os.fdopen(os.dup(rd),'rb',buffering=0)
            if str(path).startswith('/dev/input/'):raise PermissionError('unexpected device')
            return open(path,*args,**kw)
        g['open']=devices
        peer,seat=socket.socketpair(socket.AF_UNIX,socket.SOCK_SEQPACKET)
        ctx.enter_context(seat)
        ctx.enter_context(peer)
        start=time.monotonic()
        def ready(display,panel,touch,frame,ui,children,mode,font,status,gpu,official,watch,bus,rear,channel):
            assert channel is seat and gpu and official and bus and watch.client and rear is not None
            assert SOCKET.is_socket() and app['browser_visible'](display)
            view=app['Scanout'](panel,frame,ui,rear)
            assert view.native and view.layered
            # Count distinct samples only. Do not inspect titles or save pixels.
            while time.monotonic()-start<24:
                view.present(ui[0],0,watch,time.monotonic(),True)
                samples={bytes(rear[i:i+3]) for i in range(0,4096000,11524)}
                target=((1279-640)*800+400)*4
                if (len(samples)>=12 if public else rear[target:target+3]==b'\x80\x00\x80'):
                    print('PASS X8 PVR PCM dedicated uid two planes', 'public' if public else 'offline',
                          'elapsed_ms',round((time.monotonic()-start)*1000),flush=True)
                    channel.sendall(b'paint')
                    return 0
                time.sleep(.07)
            raise TimeoutError('first paint')
        g['interact']=ready
        rc=app['run'](seat)
        assert nodes(app)==before and not SOCKET.exists()
        assert rc==0,rc
        peer.settimeout(1)
        assert peer.recv(16)==b'paint'
        print('PASS managed launch and return, PCM permissions restored')


if __name__=='__main__':
    run('--public' in sys.argv)
