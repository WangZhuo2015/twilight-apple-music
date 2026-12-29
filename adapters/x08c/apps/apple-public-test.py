import os,sys,runpy,time,tempfile,subprocess,signal,pwd,contextlib
from pathlib import Path
base=Path('/x08/apps') if '--installed' in sys.argv else Path(__file__).resolve().parent
runtime=runpy.run_path(str(base/'apple_runtime.py'))
app=runpy.run_path(str(base/'apple-music'))
candidate=Path(sys.argv[1]).resolve()
Load=(runpy.run_path(str(Path(__file__).with_name('apple-load-test.py')))['Load']
      if '--timing' in sys.argv else None)
u=pwd.getpwnam('music')
assert u.pw_uid and u.pw_gid
os.setgroups([])
os.setgid(u.pw_gid)
os.setuid(u.pw_uid)
os.chdir('/tmp')
os.environ.clear()
os.environ.update(PATH='/usr/bin:/bin',USER='music',LOGNAME='music',LANG='C.UTF-8')
os.umask(0o077)
gpu='--gpu' in sys.argv
landing='--landing' in sys.argv
timing=None
sample_job=None
if '--timing' in sys.argv:
    assert landing and gpu and '--scroll' not in sys.argv
    from concurrent.futures import ThreadPoolExecutor
    timing=Load()
if gpu and not runtime['graphics_ready']():raise RuntimeError('GPU not ready')
from Xlib import X
from Xlib.display import Display
with tempfile.TemporaryDirectory(prefix='apple-public-') as td:
    run=Path(td)
    if landing:
        app['prepare_landing'].__globals__['HOME']=run
        pick=app['prepare_landing']()
    children=[]
    def launch(*args):
        p=subprocess.Popen(args,start_new_session=True,stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        children.append(p)
        return p
    def check():
        for p in children:
            if p.poll() is not None:raise RuntimeError(Path(p.args[0]).name+' exited '+str(p.returncode))
    auth=run/'auth'
    auth.touch()
    sock=Path('/tmp/.X11-unix/X99')
    assert not sock.exists()
    os.environ.update(HOME=str(run),DISPLAY=':99',XAUTHORITY=str(auth),XDG_RUNTIME_DIR=str(run),
                      PULSE_SERVER='unix:'+str(run/'audio'))
    subprocess.run(['xauth','-q','source','-'],check=True,text=True,input='add :99 . '+os.urandom(16).hex()+'\n')
    try:
        launch('Xvfb',':99','-nolisten','tcp','-noreset','-auth',str(auth),'-screen','0','1280x736x24','-fbdir',str(run),'-nocursor','-extension','MIT-SHM')
        launch('pulseaudio','-n','--daemonize=no','--exit-idle-time=-1','--fail=yes',
               '-L','module-null-sink sink_name=offline rate=48000','-L','module-native-protocol-unix socket='+str(run/'audio'))
        for _ in range(100):
            check()
            if sock.exists() and (run/'audio').exists():break
            time.sleep(.08)
        display=Display(':99')
        screen=display.screen().root
        launch(*app['wm_command'](run))
        app['wait_for_wm'](display,children[-1])
        start=time.monotonic()
        app['media_bus'](run,launch)
        services=len(children)
        site=pick(check) if landing else app['URL']
        if landing:
            print('search_direct',site.endswith('/search'),'wait_ms',round((time.monotonic()-start)*1000))
            if site.endswith('/search'):
                assert app['prepare_landing']()(check)==site
                print('PASS cached storefront in isolated temporary home')
        command=runtime['command'](run,app['browser_flags'](gpu)+['--disable-sync','--autoplay-policy=user-gesture-required','--mute-audio','--enable-logging=stderr'],site,True,candidate,run/'empty')
        if timing:command.insert(-1,'--remote-debugging-pipe')
        read_fd,write_fd=os.pipe()
        def launch_checked(*args):
            if len(children)>services:children.pop()
            with (run/'browser.log').open('ab') as log:
                spawn=timing.spawn if timing else subprocess.Popen
                proc=spawn(args,start_new_session=True,stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,stderr=log)
            children.append(proc)
            return proc
        try:
            with os.fdopen(read_fd,'rb',0) as touch:
                state=app['start_browser'](display,launch_checked,command,touch,0,lambda _:print('retry-window',flush=True))
                if state!='open':raise RuntimeError('no visible browser')
        finally:os.close(write_fd)
        browser=children[-1]
        # Reading 22 metric snapshots synchronously used to hide the entire
        # initial paint from the damage counter and delay title observation.
        if timing:
            samples=ThreadPoolExecutor(max_workers=1)
            sample_job=samples.submit(timing.sample)
        windows=display.intern_atom('_NET_CLIENT_LIST')
        label=display.intern_atom('_NET_WM_NAME')
        found=ready=None
        with app['open_frame'](run) as frame:
            view=app['Scanout'](bytearray(4096000),frame,app['overlays'](__import__('PIL.ImageFont',fromlist=['truetype']).truetype(app['FONT'],24)))
            pixels=0
            while time.monotonic()-start<60:
                time.sleep(.33)
                check()
                pixels+=view.refresh(view.ui[0],0)
                prop=screen.get_full_property(windows,X.AnyPropertyType)
                if not prop:continue
                for wid in prop.value:
                    win=display.create_resource_object('window',int(wid))
                    try:title=win.get_full_property(label,X.AnyPropertyType)
                    except Exception:continue
                    if title is None:continue
                    s=title.value.decode(errors='replace')
                    category=any(k in s for k in ('音乐类型','音樂類型','Genres','音乐类别','搜索','Search'))
                    if 'Apple Music' in ' '.join(s.split()) and ('网页播放器' in s or category):
                        if not found:
                            found=time.monotonic()
                            if landing:print('category_title',category)
                            print('official-title-ms',round((found-start)*1000),flush=True)
                        if time.monotonic()-found>6 and pixels>4096000:
                            ready=True;break
                if ready:break
            if ready and '--scroll' in sys.argv:
                from Xlib.ext.xtest import fake_input
                from statistics import median
                from zlib import crc32
                if '--settle' in sys.argv:
                    for _ in range(42):
                        time.sleep(.45)
                        pixels+=view.refresh(view.ui[0],0)
                # Wheel events only. Never select an album or a play control.
                fake_input(display,X.MotionNotify,x=781,y=371)
                with contextlib.closing(app['DamageWatch']()) as watch:
                    view.present(view.ui[0],0,watch,time.monotonic(),True)
                    wheel_times=[]
                    for direction in (5,4)*(4 if '--settle' in sys.argv else 2):
                        ticks=[]
                        begin=time.monotonic()
                        previous=None
                        step=0
                        while time.monotonic()-begin<1.85:
                            now=time.monotonic()
                            if step<12 and now-begin>=step*.095:
                                fake_input(display,X.ButtonPress,direction)
                                fake_input(display,X.ButtonRelease,direction)
                                display.flush()
                                step+=1
                            if view.present(view.ui[0],0,watch,now,False):
                                column=memoryview(view.web)
                                value=0
                                for x in range(270,1210,74):
                                    value=crc32(column[(1279-x)*3200+780:(1280-x)*3200-250],value)
                                if value!=previous:ticks.append(time.monotonic())
                                previous=value
                            time.sleep(max(.001,1/30-(time.monotonic()-now)))
                        intervals=[(b-a)*1000 for a,b in zip(ticks,ticks[1:])]
                        wheel_times.extend(ticks)
                        print('wheel',direction,step,'observed',len(ticks),'gap_ms',
                              round(median(intervals),1) if intervals else None,flush=True)
                    gaps=sorted(round((b-a)*1000,1) for a,b in zip(wheel_times,wheel_times[1:]))
                    if gaps:print('changes',len(wheel_times),'p95_ms',gaps[int(.95*(len(gaps)-1))],'max_ms',gaps[-1])
                if '--settle' in sys.argv:
                    from PIL import Image
                    # Compare in memory. No screenshot or account content is saved.
                    time.sleep(2)
                    for _ in range(3):
                        view.refresh(view.ui[0],0)
                        frame.seek(view.offset)
                        raw=Image.frombytes("RGB",(1280,736),frame.read(1280*736*4),"raw",view.fmt)
                        out=Image.frombytes("RGBA",(800,1280),bytes(view.web)).transpose(Image.Transpose.ROTATE_270).crop((0,64,1280,800)).convert("RGB")
                        if out.tobytes()==raw.tobytes():break
                        time.sleep(.15)
                    else:raise RuntimeError('unstable or mismatched scanout')
                    print('match_x11 True')
        if sample_job:sample_job.result(timeout=45)
        print('official_landing' if landing else 'official_home',bool(ready),'refresh_bytes',pixels,'available_MiB',int(Path('/proc/meminfo').read_text().split('MemAvailable:')[1].split()[0])//1024)
        app['close_browser'](display,browser)
        print('window_exit',browser.poll())
        errors=(run/'browser.log').read_text(errors='replace')
        dma='X08 EGL DMA present' in errors
        failures=sum(errors.count(key) for key in ('GPU process exited unexpectedly',
            'Unable to create shared image','GL error: HIGH','X08 swap fail','Context was lost'))
        print('gpu_requested',gpu,'dma',dma,'graphics_errors',failures)
        if not ready or browser.poll()!=0 or (gpu and (not dma or failures)):raise SystemExit(1)
    finally:
        if sample_job:samples.shutdown(wait=True)
        if timing:timing.close()
        for child in reversed(children):
            if child.poll() is None:
                with contextlib.suppress(ProcessLookupError):os.killpg(child.pid,signal.SIGTERM)
                try:child.wait(3)
                except subprocess.TimeoutExpired:child.kill();child.wait()
