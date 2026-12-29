"""X08C touch-to-rotated-pixel timing on local Chrome. No network or real panel."""
from pathlib import Path
from statistics import median
import contextlib,mmap,os,runpy,subprocess,sys,tempfile,threading,time

HERE=Path(__file__).resolve().parent
PAGE="""<!doctype html><meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'">
<style>body{background:#102030;margin:0}div{position:absolute;left:340px;top:340px;width:600px;height:24px;background:#195c91}</style>
<div></div><script>
let state=false;
document.onclick=()=>{document.querySelector('div').style.background=(state=!state)?'#6ae7bc':'#195c91'};
</script>"""


class Counted:
    def __init__(self,f):
        self.f,self.seek,self.total=f,f.seek,0
    def readinto(self,buf):
        n=self.f.readinto(buf)
        self.total+=n
        return n
    def read(self,n):
        b=self.f.read(n)
        self.total+=len(b)
        return b


def exercise(app,display,run,children,bus,*,plane=None):
    from PIL import ImageFont
    if '--baseline' in sys.argv:
        app=runpy.run_path('/x08/apps/apple-music')
    clock=time.monotonic
    bar=ImageFont.truetype(app['FONT'],24)
    ui=app['overlays'](bar)
    front=bytearray(4096000)
    rear=bytearray(len(front)) if plane is None else plane
    start=((1279-630)*800+64+352)*4
    colors=[bytes.fromhex(s) for s in ('915c19ff','bce76aff')]
    reader,writer=os.pipe()
    errors=[]
    ready=threading.Event()
    target=colors[0]
    arrived=0
    def tap(x,y):
        for e in ((3,0,y),(3,1,1279-x),(1,330,1),(0,0,0),(1,330,0),(0,0,0)):
            os.write(writer,app['EVENT'].pack(0,0,*e))
    def contacts():
        nonlocal target
        try:
            assert ready.wait(15),'page did not appear'
            time.sleep(.6)
            timings=[]
            totals=[]
            for i in range(24):
                time.sleep(.09)
                ready.clear()
                target=colors[(i+1)%2]
                before=frame.total
                begin=clock()
                tap(650,415)
                assert ready.wait(3),('contact',i)
                assert front[start:start+4]==bytes(4)
                timings.append((arrived-begin)*1000)
                totals.append(frame.total-before)
            print('Chrome',('OVL1' if plane is not None else 'RAM'),'contact to rotated pixel n',len(timings),'median_ms',round(median(timings),2),
                  'p95_ms',round(sorted(timings)[22],2),'read_median',int(median(totals)),
                  'read_total',sum(totals),'max_ms',round(max(timings),2),flush=True)
        except BaseException as exc:errors.append(exc)
        finally:tap(60,32)
    with os.fdopen(reader,'rb',buffering=0) as touch,app['open_frame'](run) as source,contextlib.closing(app['DamageWatch']()) as watch:
        frame=Counted(source)
        assert watch.client and ('--baseline' in sys.argv or watch.take)
        original=app['Scanout'].present
        def observe(view,*args):
            nonlocal arrived
            res=original(view,*args)
            if not ready.is_set() and rear[start:start+4]==target:
                arrived=clock()
                ready.set()
            return res
        thread=threading.Thread(target=contacts,daemon=True)
        app['Scanout'].present=observe
        try:
            thread.start()
            result=app['browse'](display,front,touch,frame,ui,children,3,bar,'',True,watch,None,rear)
            thread.join(2)
            if errors:raise errors[0]
            assert not thread.is_alive() and result==0
        finally:
            app['Scanout'].present=original
            os.close(writer)


def main(plane=None):
    runtime=runpy.run_path(str(HERE/'apple-runtime-test.py'))
    runtime['isolate']()
    with tempfile.TemporaryDirectory(dir='/tmp',prefix='x08-chrome-region-') as tmp:
        runtime['test'](Path('/x08/apple-runtime'),Path(tmp),lambda *args:exercise(*args,plane=plane),PAGE)


if __name__=='__main__':
    if '--covered' in sys.argv:
        import desktop,panel_layers
        covered=runpy.run_path(str(HERE/'camera-ovl-test.py'))['covered']
        with covered(),open('/dev/fb1','r+b',buffering=0) as rear:
            # The parent keeps the desktop lock and restores both planes on
            # every exit. The browser never receives the descriptor.
            args=[sys.executable,'-IBu',__file__,'--plane',str(rear.fileno())]
            if '--baseline' in sys.argv:args.append('--baseline')
            subprocess.run(args,check=True,pass_fds=(rear.fileno(),))
        desk=desktop.Desk()
        assert Path('/dev/fb1').read_bytes()==panel_layers.pixels(desktop.wallpaper(desk.night),'BGRA')
        print('PASS OVL1 under opaque desktop, wallpaper restored')
    elif sys.argv[1:2]==['--plane']:
        fd=int(sys.argv[2])
        assert os.fstat(fd).st_rdev==os.stat('/dev/fb1').st_rdev
        os.set_inheritable(fd,False)
        with mmap.mmap(fd,4096000,access=mmap.ACCESS_WRITE) as rear:
            os.close(fd)
            main(rear)
    else:main()
