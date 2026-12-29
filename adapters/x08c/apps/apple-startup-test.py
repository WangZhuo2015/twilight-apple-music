"""Time the actual kiosk up to the first local page. No speaker, screen, account or WAN."""
from pathlib import Path
from types import SimpleNamespace
import os,runpy,sys,tempfile,time

HERE=Path(__file__).resolve().parent

def measure(run,env):
    assert not Path('/tmp/.X11-unix/X99').exists()
    os.environ['HOME']=str(run)
    path=HERE/'apple-music'
    code=path.read_text().replace("':8'", "':99'").replace("X8'", "X99'").replace("add :8 .", "add :99 .")
    assert "':8'" not in code and '/X8\'' not in code
    app=dict(__file__=str(path),__name__='timing')
    exec(compile(code,str(path),'exec'),app)
    runtime=env['runtime']
    assert runtime['ready']()
    hardware='--gpu' in sys.argv
    if hardware:assert runtime['graphics_ready']()
    clock=time.monotonic
    points={}
    managed='--desktop' in sys.argv
    cancel=any(s.startswith('--cancel') for s in sys.argv[1:])
    def back():
        mark('tap')
        events=[(3,0,80 if managed else 28),(3,1,1194),(1,330,1),(0,0,0),(1,330,0),(0,0,0)]
        os.write(write,b''.join(app['EVENT'].pack(0,0,*e) for e in events))
    def mark(name):
        points.setdefault(name,round(1000*(clock()-start),1))
    def local(run,flags,site,official):
        assert official
        assert ('--use-angle=gles-egl' in flags)==hardware
        flags=flags+['--disable-sync','--disable-component-update','--disable-background-networking']
        return runtime['command'](run,flags,'data:text/html,<body bgcolor=purple>',True,Path('/x08/apple-runtime'),run/'profile')
    app['runpy']=SimpleNamespace(run_path=lambda path:dict(ready=lambda:True,graphics_ready=lambda:hardware,command=local))
    app['prepare_landing']=lambda:lambda poll:app['URL']
    pulse=app['pulse_command']
    app['pulse_command']=lambda run,virtual:pulse(run,virtual=True)
    # With stdio redirected by launch(), the virtual server owns /dev/null.
    app['SOUND']=(Path('/dev/null'),)
    def trace(key,label,after=False):
        orig=app[key]
        def call(*args,**kw):
            if not after:mark(label)
            value=orig(*args,**kw)
            if after:mark(label)
            return value
        app[key]=call
    trace('show','splash',True)
    trace('start_browser','visible',True)
    if '--cancel-window' in sys.argv:
        wait=app['await_content']
        def after_window(*args):
            back()
            return wait(*args)
        app['await_content']=after_window
    trace('start_browser','launch')
    trace('overlays','controls',True)
    trace('wait_for_wm','wm',True)
    trace('select_speaker','pulse',True)
    trace('media_bus','bus',True)
    proc=app['subprocess'].Popen
    def count(*args,**kw):
        mark(Path(args[0][0]).name)
        p=proc(*args,**kw)
        if '--cancel-launch' in sys.argv and Path(args[0][0]).name=='bwrap':
            back()
        return p
    app['subprocess']=SimpleNamespace(Popen=count,run=app['subprocess'].run,DEVNULL=-3,
        check_output=app['subprocess'].check_output,SubprocessError=app['subprocess'].SubprocessError,
        TimeoutExpired=app['subprocess'].TimeoutExpired)
    def first(display,panel,touch,frame,ui,children,mode,font,status,gpu,official,watch,bus,rear,seat):
        mark('window')
        assert official and watch.client and bus and (seat is not None)==managed
        assert gpu==hardware
        assert len(ui)==3 and ui[1].size==ui[2].size==(1280,320)
        bar=ui[0]
        if '--updated' in sys.argv:assert bar.info['x08_status']==status
        elif bar.info.get('x08_status')!=status:bar=app['toolbar'](font,status)
        view=app['Scanout'](panel,frame,ui,rear)
        pos=((1279-640)*800+400)*4
        while clock()-start<15:
            view.present(bar,0,watch,clock(),True)
            if 'exposed' not in points:
                mark('exposed')
                # Only the synthetic data: page runs in this isolated test.
                points['initial']=rear[pos:pos+3].hex()
            if rear[pos:pos+4]==bytes.fromhex('800080ff'):
                mark('paint')
                print('ms',points,flush=True)
                return 0
            time.sleep(.015)
        raise TimeoutError('local paint')
    app['interact']=first
    read,write=os.pipe()
    with os.fdopen(write,'wb',0),os.fdopen(read,'rb',0) as touch,os.fdopen(os.memfd_create('front'),'w+b',0) as fb:
        fb.truncate(4096000)
        rear=bytearray(4096000)
        if '--cancel' in sys.argv and not managed:
            show=app['show']
            def tap(*args):
                show(*args)
                back()
            app['show']=tap
        start=clock()
        if '--cancel' in sys.argv and managed:back()
        assert app['kiosk'](fb,touch,run,3,rear,object() if managed else None)==0
        assert not Path('/tmp/.X11-unix/X99').exists()
        if cancel:
            assert 'tap' in points and 'window' not in points
            assert ('launch' in points)==('--cancel' not in sys.argv)
            if '--cancel-window' in sys.argv:assert 'visible' in points
            assert ('splash' in points)!=managed
            print('cancel_ms',round(1000*(clock()-start)-points['tap'],1))
        else:
            assert 'paint' in points and 'controls' in points
            if '--updated' in sys.argv:
                assert ('splash' in points)!=managed
                assert points['launch']<=points['controls']<=points['window']
                assert points['initial']=='800080'
        print('PASS', 'GPU' if hardware else 'CPU', 'desktop' if managed else 'direct',
              next((s for s in sys.argv if s.startswith('--cancel')), 'paint'))

if __name__=='__main__':
    env=runpy.run_path(str(HERE/'apple-runtime-test.py'))
    env['isolate']()
    with tempfile.TemporaryDirectory(dir='/tmp',prefix='x08-open-') as tmp:
        measure(Path(tmp),env)
