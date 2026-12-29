"""Paired Chrome drag/cadence test. RAM planes, isolated local page, no real session."""
from pathlib import Path
from statistics import median
import contextlib,os,runpy,sys,tempfile,threading,time,zlib

HERE=Path(__file__).resolve().parent
PAGE="""<!doctype html><meta charset=utf-8>
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'">
<style>*{margin:0;box-sizing:border-box}html{overflow-y:scroll}body{background:#132033}
article{height:117px;display:flex;align-items:center;gap:24px;font:28px sans-serif;color:white;padding:10px 32px}
b{width:96px;height:96px;border-radius:18px}i{font:21px sans-serif;color:#d0e5ee}
aside{position:fixed;top:4px;left:8px;width:24px;height:24px;background:#47e085}
</style><aside></aside><script>
for(let i=0;i<120;i++){
 const row=document.createElement('article')
 row.style.background='hsl('+i*13+',36%,18%)'
 row.innerHTML='<b style="background:linear-gradient(40deg,hsl('+i*9+',50%,50%),#5241b9)"></b><span>Section '+i+'<br><i>Local scroll timing</i></span>'
 document.body.append(row)
}
document.onclick=()=>document.querySelector('aside').style.background='#ff0000'
</script>"""

def exercise(app,display,run,children,bus):
    from PIL import ImageFont
    if '--installed' in sys.argv:
        app=runpy.run_path('/x08/apps/apple-music')
    clock=time.monotonic
    bar=ImageFont.truetype(app['FONT'],24)
    ui=app['overlays'](bar)
    front=bytearray(4096000)
    rear=bytearray(len(front))
    pos=((1279-76)*800+64)*4
    mark=((1279-18)*800+80)*4
    reader,writer=os.pipe()
    reset=bytes.fromhex('85e047ff')
    shown=threading.Event()
    errors=[]
    times=[]
    work=[]
    samples=[]
    issued=[]
    handled=[]
    gaps=[]
    old_feed=app['Touch'].feed
    def timed_feed(touch,*args,**kwargs):
        event=old_feed(touch,*args,**kwargs)
        if event and event[2]:
            handled.extend([clock()]*abs(event[2]))
        return event
    app['Touch'].feed=timed_feed
    def event(*events):
        os.write(writer,b''.join(app['EVENT'].pack(0,0,*e) for e in events))
    def down(x,y):
        event((3,0,y),(3,1,1279-x),(1,330,1),(0,0,0))
    def lift():event((1,330,0),(0,0,0))
    def gesture(up):
        y=690 if up else 148
        down(604,y)
        start=clock()
        # 60 reports/s, 12 wheel steps. The first step is due after 4 reports.
        for k in range(1,49):
            time.sleep(max(0,start+k/60-clock()))
            if k%4==0:issued.append(clock())
            event((3,0,y+(-11 if up else 11)*k),(0,0,0))
        lift()
        limit=clock()+3
        while len(handled)<len(issued) or clock()-times[-1]<.42:
            assert clock()<limit,'gesture did not settle'
            time.sleep(.025)
        ticks=[t for t in times if t>=issued[-12]]
        gaps.extend(1000*(b-a) for a,b in zip(ticks,ticks[1:]))
        assert ticks,'no visible scroll'
        samples.append((len(ticks),1000*(ticks[0]-issued[-12]),1000*(ticks[-1]-issued[-1])))
    def contacts():
        try:
            assert shown.wait(15),'initial load'
            time.sleep(.65)
            for phase in range(4):
                gesture(True)
                gesture(False)
            assert rear[mark:mark+4]==reset,'unexpected click'
        except BaseException as exc:errors.append(exc)
        finally:
            down(65,28)
            lift()
    with os.fdopen(reader,'rb',buffering=0) as touch,app['open_frame'](run) as frame,contextlib.closing(app['DamageWatch']()) as watch:
        assert watch.client and watch.take
        cls=app['Scanout']
        original=cls.present
        last=None
        def observe(view,*args):
            nonlocal last
            begin=clock()
            count=original(view,*args)
            end=clock()
            if count and rear[mark:mark+4]==reset:
                key=zlib.crc32(rear[pos:pos+736*4])
                if key!=last:
                    times.append(end)
                    work.append(1000*(end-begin))
                    last=key
                shown.set()
            return count
        cls.present=observe
        thread=threading.Thread(target=contacts,daemon=True)
        try:
            thread.start()
            t0=time.process_time()
            result=app['browse'](display,front,touch,frame,ui,children,3,bar,'',True,watch,None,rear)
            cpu=time.process_time()-t0
            thread.join(2)
            if errors:raise errors[0]
            assert not thread.is_alive() and result==0
        finally:
            cls.present=original
            app['Touch'].feed=old_feed
            os.close(writer)
    assert len(issued)==len(handled)==96
    assert len(samples)==8 and gaps
    def report(nums):
        return [round(x,1) for x in (median(nums),sorted(nums)[int(.95*len(nums))])]
    print('drag updates, first, tail',[(n,round(a),round(b)) for n,a,b in samples],flush=True)
    print('updates',sum(x[0] for x in samples),'first_ms',report([x[1] for x in samples]),
          'queue_ms',report([1000*(b-a) for a,b in zip(issued,handled)]),
          'tail_ms',report([x[2] for x in samples]),'gaps_ms',report(gaps),'present_ms',report(work[1:]),'ui_cpu_s',round(cpu,2),flush=True)

if __name__=='__main__':
    import argparse
    parser=argparse.ArgumentParser()
    parser.add_argument('--gpu',action='store_true',help='Require a successful Chrome GPU check for this boot')
    parser.add_argument('--installed',action='store_true',help='Read the installed scanout code')
    args=parser.parse_args()
    env=runpy.run_path(str(HERE/'apple-runtime-test.py'))
    env['isolate']()
    print('requested', 'ANGLE GLES' if args.gpu else 'software',flush=True)
    with tempfile.TemporaryDirectory(dir='/tmp',prefix='x08-drag-') as tmp:
        env['test'](Path('/x08/apple-runtime'),Path(tmp),exercise,PAGE,gpu=args.gpu)

