"""Temporary foreground client. Never replace or stop the installed desktop."""
from pathlib import Path
import socket, argparse, contextlib, fcntl, os, select, signal, stat, subprocess, sys, time

def require(ok,reason):
    if not ok: raise RuntimeError(reason)

def retain_ui(stack,binary):
    # The browser competes with file-backed UI code for the page cache.
    # Keep only this bounded, verified executable resident for this display
    # lease. Never change system limits. Unmapping releases the lock on exit.
    import ctypes, mmap
    size=os.fstat(binary.fileno()).st_size
    if not 0<size<=24*1024*1024:return False
    try:
        available=int(Path('/proc/meminfo').read_text().split('MemAvailable:')[1].split()[0])
        if available<192*1024:return False
        # A writable private mapping would fault in a separate copy. Use
        # a read-only mapping so the child's executable shares these pages.
        libc=ctypes.CDLL(None)
        libc.mmap.restype=ctypes.c_void_p
        length=ctypes.c_size_t(size)
        addr=libc.mmap(None,length,mmap.PROT_READ,mmap.MAP_SHARED,binary.fileno(),ctypes.c_long(0))
        if addr==ctypes.c_void_p(-1).value:return False
        ptr=ctypes.c_void_p(addr)
        if libc.mlock(ptr,length):
            libc.munmap(ptr,length)
            return False
        stack.callback(libc.munmap,ptr,length)
        return True
    except (AttributeError,ValueError,IndexError,OSError,MemoryError):
        return False

def run(args):
    sys.path[:0]=['/x08/twilight/service','/x08/apps']
    import panel, panel_layers
    def home():
        status=panel.STATE.read_text().split()
        return status[1]=='home' and 0<=time.monotonic()-int(status[-1])<6
    require(home(),'desktop busy')
    require(panel_layers.verified(0,panel_layers.MAIN,'a8b8g8r8'),'panel format')
    executable=Path(args.binary).resolve(strict=True)
    st=executable.stat()
    require(st.st_uid==0 and stat.S_ISREG(st.st_mode) and not st.st_mode&0o022,'untrusted binary')
    require(not args.record or args.trace,'record requires trace')
    touch=panel.Touch(int(Path('/x08/touch-map').read_text()))
    with contextlib.ExitStack() as stack:
        def fd(path,mode):
            return stack.enter_context(open(path,mode,buffering=0))
        lock=fd('/run/x08-display','a+b')
        try:
            fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError:
            # An animated portrait keeps the home lock. Let its owner close
            # the input stream and release both planes as on screen sleep.
            import key_service as keys
            require(home() and not keys.FAULT.exists(),'display busy')
            chip=keys.pwm_device()/'pwm0'
            period=int((chip/'period').read_text())
            duty=int((chip/'duty_cycle').read_text())
            require(0<duty<=period,'screen off')
            with open(keys.FAULT,'xb',buffering=0) as marker:
                try:
                    marker.write(f'{period} {duty}\n'.encode())
                    for _ in range(35):
                        time.sleep(.03)
                        try:
                            fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
                            break
                        except BlockingIOError:pass
                    else:raise RuntimeError('display busy')
                finally:
                    if keys.FAULT.exists() and os.path.samefile(keys.FAULT,marker.fileno()):
                        keys.FAULT.unlink()
            for _ in range(32):
                time.sleep(.1)
                if home():break
        time.sleep(.24)
        require(home(),'desktop changed')
        input_file=fd(panel_layers.touch_path(),'rb')
        os.set_blocking(input_file.fileno(),False)
        fb=fd('/dev/fb0','r+b')
        prior=os.pread(fb.fileno(),panel.SIZE,0)
        require(len(prior)==panel.SIZE,'short frame')
        grant=getattr(args,'authorize_api',None)
        if grant:
            require(not (args.trace or args.review or args.record or args.api_credentials),'exclusive authorization')
            sys.path.insert(0,str(Path(__file__).resolve().parent))
            import slint_service as music, volume_control, music_grant
            companion=executable.with_name('slint-kiosk')
            info=companion.lstat()
            require(companion==music.KIOSK and info.st_uid==0 and not info.st_mode&0o022
                    and stat.S_ISREG(info.st_mode) and os.access(companion,os.X_OK),'untrusted kiosk')
            require(not list(Path('/tmp').glob('music-*/audio')),'another player is active')
            stack.callback(os.pwrite,fb.fileno(),prior,0)
            music_grant.authorize(music,volume_control,grant)
            return
        binary=fd(executable,'rb')
        if not (args.review or args.trace):retain_ui(stack,binary)
        env={'PATH':'/usr/bin:/bin','LANG':'C','TWILIGHT_PLANE':str(fb.fileno())}
        inherited=[fb.fileno(),binary.fileno()]
        cmd=['twilight-music','--surface']
        if args.review or args.trace:cmd.append('--review')
        session=None
        if not args.review and not args.trace:
            # No browser, account or service channel is available in capture mode.
            sys.path.insert(0,str(Path(__file__).resolve().parent))
            import keyboard, volume_control
            catalog=None
            if executable.with_name('twilight-data').exists():
                import slint_service as music
                from catalog_pipe import start
                catalog=start(executable,getattr(args,'api_credentials',None),
                              Path('/run/x08-slint-catalog'))
                stack.callback(catalog.close)
            else:
                import music
            from session import Session
            companion=executable.with_name('slint-kiosk')
            if companion.exists():
                info=companion.lstat()
                require(info.st_uid==0 and stat.S_ISREG(info.st_mode) and not info.st_mode&0o022
                        and os.access(companion,os.X_OK),'untrusted kiosk')
                music.KIOSK=companion
            require(not list(Path('/tmp').glob('music-*/audio')),'another player is active')
            class ForegroundMusic(music.Music):
                def _acquire(self,contexts):
                    # The outer display lock remains held until Slint exits.
                    contexts.enter_context(self._focus())
            parent,peer=socket.socketpair()
            stack.callback(peer.close)
            inherited.append(peer.fileno())
            env['TWILIGHT_MUSIC']=str(peer.fileno())
            session=Session(parent,ForegroundMusic(lambda:session.focus(),levels=volume_control),keyboard.Keyboard(),catalog)
            stack.callback(session.close)
        if args.trace:
            log=fd(args.trace,'xb')
            inherited.append(log.fileno())
            env['TWILIGHT_TRACE']=str(log.fileno())
            cmd.append('--trace')
        if args.record:cmd.append('--record')
        def restore():
            require(os.pwrite(fb.fileno(),prior,0)==panel.SIZE,'desktop restore failed')
        stack.callback(restore)
        child=subprocess.Popen(cmd,executable='/proc/self/fd/'+str(binary.fileno()),
           pass_fds=inherited,stdin=subprocess.PIPE,env=env,user=panel.UID,group=panel.UID,
           extra_groups=[],cwd='/',start_new_session=True)
        if session:
            peer.close()
            session.start()
        last=(0,0)
        try:
            end=time.monotonic()+args.seconds
            while child.poll() is None and (args.seconds==0 or time.monotonic()<end) and home():
                if session and session.end.is_set():break
                if not select.select([input_file],[],[],.1)[0]:continue
                packet=input_file.read(panel.EVENT.size*64)
                if not packet:break
                if session and session.paused.is_set():
                    touch.reset(cancel=True)
                    continue
                for _,_,kind,code,value in panel.EVENT.iter_unpack(packet):
                    event=touch.event(kind,code,value)
                    if not event:continue
                    op,x,y=event
                    if args.trace or op=='cancel':return
                    if op=='release':x,y=last
                    last=(x,y)
                    child.stdin.write(('%d %d %d\n'%({'press':0,'move':1,'release':2}[op],x,y)).encode())
                child.stdin.flush()
            require(child.poll() in (0,None),'window failed')
        finally:
            if child.poll() is None:
                try:
                    child.stdin.write(b'quit\n');child.stdin.flush();child.wait(timeout=.6)
                except (BrokenPipeError,subprocess.TimeoutExpired):
                    child.kill();child.wait()
            child.stdin.close()
    print('restored',flush=True)

if __name__=='__main__':
    os.umask(0o077)
    def stop(*_):raise KeyboardInterrupt
    for sig in (signal.SIGHUP,signal.SIGTERM):signal.signal(sig,stop)
    cli=argparse.ArgumentParser()
    cli.add_argument('binary')
    cli.add_argument('--trace')
    cli.add_argument('--record',action='store_true')
    cli.add_argument('--review',action='store_true')
    cli.add_argument('--api-credentials',type=Path)
    if Path(__file__).with_name('music_grant.py').is_file():
        cli.add_argument('--authorize-api',type=Path)
    cli.add_argument('--seconds',type=int,default=0)
    run(cli.parse_args())
