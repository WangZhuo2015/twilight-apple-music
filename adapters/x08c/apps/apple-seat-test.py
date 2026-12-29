"""Board test of the installed desktop seat and Apple Music entry point.

Invoke as root with --public while idle. No real profile, framebuffer writes,
touches, playback, debugging endpoint or saved screenshots. Only the public
landing page, vertical swipes and the native "return" target are exercised.
"""
import contextlib
import ctypes
import fcntl
import mmap
import os
from pathlib import Path
import pwd
import runpy
import statistics
import subprocess
import sys
import time
from types import SimpleNamespace
from zlib import crc32

APPS=Path('/x08/apps')
KIOSK=APPS/'apple-music'
RUNTIME=APPS/'apple_runtime.py'
HOME=Path('/home/music')
SOCKET=Path('/tmp/.X11-unix/X8')
SIZE=1280*800*4
VARIANTS={'normal':[],'snap':['--disable-smooth-scrolling'],
          'reduced':['--force-prefers-reduced-motion']}


def private_home():
    user=pwd.getpwnam('music')
    assert user.pw_uid and user.pw_gid and user.pw_dir==str(HOME)
    assert HOME.is_dir() and not HOME.is_symlink()
    original=HOME.stat()
    os.chdir('/')
    os.unshare(os.CLONE_NEWNS)
    mount=ctypes.CDLL(None,use_errno=True).mount
    mount.argtypes=(ctypes.c_char_p,ctypes.c_char_p,ctypes.c_char_p,ctypes.c_ulong,ctypes.c_char_p)
    if mount(None,b'/',None,0x40000|0x4000,None):
        raise OSError(ctypes.get_errno(),'private mount tree')
    opts=f'size=96m,mode=0700,uid={user.pw_uid},gid={user.pw_gid}'
    if mount(b'tmpfs',os.fsencode(HOME),b'tmpfs',2|4,opts.encode()):
        raise OSError(ctypes.get_errno(),'disposable music home')
    assert not os.path.samestat(original,HOME.stat()) and not list(HOME.iterdir())
    assert HOME.stat().st_uid==user.pw_uid


def measure(scope,log):
    """Log only timestamps. No titles, pixels, input coordinates or key codes."""
    feed=scope['Touch'].feed
    present=scope['Scanout'].present
    def timed_feed(*a,**k):
        event=feed(*a,**k)
        if event and event[2]:
            os.write(log,(f'input {time.monotonic()}\n'*abs(event[2])).encode())
        return event
    def timed_present(*a,**k):
        start=time.monotonic()
        count=present(*a,**k)
        if count:os.write(log,f'paint {start} {time.monotonic()}\n'.encode())
        return count
    scope['Touch'].feed=timed_feed
    scope['Scanout'].present=timed_present


def worker():
    # Run the installed __main__ with the real --desktop descriptor, account,
    # audio supervisor, X8, Xauthority, window manager and private browser.
    _,_,dev,front,rear,inputs,log,variant,*argv=sys.argv
    assert HOME.stat().st_dev==int(dev) and HOME.is_mount()
    assert argv[:2]==[str(KIOSK),'--desktop'] and len(argv)==3
    files={'/dev/fb0':int(front),'/dev/fb1':int(rear)}
    def devices(path,*args,**kw):
        key=os.fspath(path)
        if key.startswith('/dev/input/event'):return os.fdopen(os.dup(int(inputs)),*args,**kw)
        if key in files:
            return os.fdopen(os.dup(files[key]),*args,**kw)
        if key.startswith('/dev/fb') or key.startswith('/dev/input/'):
            raise PermissionError('unmapped display or touch')
        return open(path,*args,**kw)
    launch=runpy.run_path
    def modules(path,*args,**kw):
        scope=launch(path,*args,**kw)
        if Path(path)==RUNTIME:
            build=scope['command']
            def command(run,flags,site,official):
                assert official and '--use-angle=gles-egl' in flags
                assert site.startswith('https://music.apple.com/')
                os.write(int(log),f'launch {time.monotonic()} {int(site.endswith("/search"))}\n'.encode())
                measure(vars(sys.modules['__main__']),int(log))
                return build(run,flags+VARIANTS[variant]+['--mute-audio','--disable-sync','--disable-background-networking',
                                        '--autoplay-policy=user-gesture-required'],site,official)
            scope['command']=command
        return scope
    runpy.run_path=modules
    sys.argv=argv
    launch(str(KIOSK),init_globals={'open':devices},run_name='__main__')


def gesture(app,mode,sign):
    sensor=app['Touch'](mode)
    packets=[]
    def point(x,y,button=None):
        if mode&2:x=1279-x
        if mode&4:y=799-y
        if mode&1:x,y=y,x
        packet=[(3,0,x),(3,1,y)]
        if button is not None:packet.append((1,330,button))
        packets.append(packet+[(0,0,0)])
    if sign:
        y=640 if sign>0 else 176
        point(780,y,1)
        for _ in range(10):
            y-=44*sign
            point(780,y)
    else:point(68,32,1)
    packets.append([(1,330,0),(0,0,0)])
    verified=[event for packet in packets for raw in packet if (event:=sensor.feed(*raw))]
    if sign:
        assert len(verified)==10 and all(event[2]==sign for event in verified) and not sensor.horizontal
    else:assert verified==[(68,32,0)]
    return [b''.join(app['EVENT'].pack(0,0,*raw) for raw in packet) for packet in packets]


def counters():
    cpu=list(map(int,Path('/proc/stat').read_text().splitlines()[0].split()[1:9]))
    busy=sum(cpu)-cpu[3]-cpu[4]
    pvr=next(line.split() for line in Path('/proc/interrupts').read_text().splitlines()
             if line.endswith('pvrsrvkm'))
    return busy,sum(cpu),sum(map(int,pvr[1:pvr.index('MT_CIRQ')]))


def summary(log,start,issued,baseline):
    events=[s.split() for s in os.pread(log,1<<20,0).decode().splitlines()]
    handled=[float(r[1]) for r in events if r[0]=='input' and float(r[1])>=start]
    frames=[(float(r[1]),float(r[2])) for r in events if r[0]=='paint' and float(r[1])>=start]
    assert len(issued)==len(handled)==40,(len(issued),len(handled))
    def report(values):
        if not values:return None
        return [round(t*1000,1) for t in (statistics.median(values),sorted(values)[int(.95*len(values))])]
    busy,total,irq=[x-y for x,y in zip(counters(),baseline)]
    print('touches',len(issued),'queue_ms',report([b-a for a,b in zip(issued,handled)]),
          'paints',len(frames),'paint_ms',report([b-a for a,b in frames]),
          'gap_ms',report([b[0]-a[1] for a,b in zip(frames,frames[1:])]),
          'cpu_pct',round(busy*100/total,1),'gpu_irq',irq,flush=True)


def drive(panel,writer,app,mode,log,steady):
    # All gestures are screened against the installed coordinate transform.
    # No clicks, key presses or text entry on the web surface.
    back=gesture(app,mode,0)
    start=time.monotonic()
    try:
        while time.monotonic()-start<25:
            if len({panel[i:i+3] for i in range(400, SIZE, 11524)})>=24:break
            time.sleep(.05)
        else:raise TimeoutError('no varied web pixels')
        launched=next(row.split() for row in os.pread(log,1<<20,0).decode().splitlines()
                      if row.startswith('launch '))
        print('public paint_ms',round(1000*(time.monotonic()-start)),
              'launch_ms',round(1000*(float(launched[1])-start)),'search',launched[2],flush=True)
        time.sleep(4)
        def fingerprint():
            total=0
            for column in range(120,1000,71):
                total=crc32(panel[column*3200+600:column*3200+2900],total)
            return total
        issued=[]
        baseline=counters()
        begin_set=time.monotonic()
        for i,sign in enumerate([1,-1,1,-1]*(2 if steady else 1)):
            if i==4:
                summary(log,begin_set,issued,baseline)
                print('settling for 14s',flush=True)
                time.sleep(14)
                issued=[]
                baseline=counters()
                begin_set=time.monotonic()
            reports=gesture(app,mode,sign)
            previous=fingerprint()
            begin=time.monotonic()
            changes=[]
            sent=0
            while time.monotonic()-begin<1.75:
                now=time.monotonic()
                if sent<len(reports) and now-begin>=sent*.085:
                    if 0<sent<=10:issued.append(now)
                    os.write(writer,reports[sent])
                    sent+=1
                current=fingerprint()
                if current!=previous and sent>=2:changes.append(now)
                previous=current
                time.sleep(.02)
            assert sent==len(reports)
            intervals=[(b-a)*1000 for a,b in zip(changes,changes[1:])]
            print('drag',sign,'updates',len(changes),'first_ms',
                  round((changes[0]-issued[-10])*1000) if changes else None,
                  'gap_median_ms',round(statistics.median(intervals),1) if intervals else None,flush=True)
        summary(log,begin_set,issued,baseline)
    finally:
        for packet in back:os.write(writer,packet)


def exercise(music,app,phase,variant='normal',steady=False):
    assert not SOCKET.exists() and not Path('/tmp/.X8-lock').exists()
    mode=int(Path('/x08/touch-map').read_text())
    assert mode in range(8)
    print('launch',phase,variant,flush=True)
    with contextlib.ExitStack() as ctx:
        def plane():
            fd=os.memfd_create('test-plane')
            os.ftruncate(fd,SIZE)
            ctx.callback(os.close,fd)
            return fd
        front,rear=plane(),plane()
        log=os.memfd_create('timings')
        ctx.callback(os.close,log)
        reader,writer=os.pipe()
        ctx.callback(os.close,writer)
        ctx.callback(os.close,reader)
        def spawn(argv,*,pass_fds,**options):
            assert argv[:2]==[str(KIOSK),'--desktop'] and pass_fds==(int(argv[2]),)
            extra=(front,rear,reader,log)
            args=[sys.executable,'-IBu',str(Path(__file__).resolve()),'--worker',
                  str(HOME.stat().st_dev),*map(str,extra),variant,*argv]
            return subprocess.Popen(args,pass_fds=pass_fds+extra,**options)
        music.foreground.__globals__['subprocess']=SimpleNamespace(Popen=spawn,DEVNULL=subprocess.DEVNULL)
        before=[p.stat() for p in app['SOUND']]
        panel=ctx.enter_context(mmap.mmap(rear,SIZE,access=mmap.ACCESS_READ))
        driver=os.fork()
        if not driver:
            try:drive(panel,writer,app,mode,log,steady)
            except Exception:
                import traceback
                traceback.print_exc()
                os._exit(1)
            os._exit(0)
        rc=music.foreground(KIOSK)
        if rc:
            with contextlib.suppress(ProcessLookupError):os.kill(driver,15)
        _,status=os.waitpid(driver,0)
        assert rc==status==0,(rc,status)
        assert music.proc is None and music.channel is None and not SOCKET.exists()
        for a,p in zip(before,app['SOUND']):
            b=p.stat()
            assert (a.st_uid,a.st_gid,a.st_mode)==(b.st_uid,b.st_gid,b.st_mode)
        assert (HOME/'official/profile').is_dir()
        print('PASS desktop --desktop',phase,'native return, PCM restored',flush=True)


def run():
    assert sys.argv[1:2]==['--public'] and (len(sys.argv)==2 or
           (len(sys.argv)==4 and sys.argv[2]=='--timing' and sys.argv[3] in VARIANTS))
    app=runpy.run_path(str(KIOSK))
    desktop=runpy.run_path(str(APPS/'desktop.py'))
    with open('/run/x08-display','rb') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        private_home()
        music=desktop['MusicSeat']()
        if '--timing' in sys.argv:
            return exercise(music,app,'fresh',sys.argv[3],True)
        for phase in ('fresh','reopen'):
            exercise(music,app,phase)


if __name__=='__main__':
    if not __debug__ or os.getuid()!=0:raise RuntimeError('requires root and assertions')
    if sys.argv[1:2]==['--worker']:worker()
    else:run()
