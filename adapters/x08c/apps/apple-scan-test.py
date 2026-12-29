"""Test the packaged native Apple Music blitter without a browser or LCD."""
import io
from pathlib import Path
import runpy
import statistics
import struct
import sys
import time
from PIL import Image
root=Path(__file__).resolve().parent
app=runpy.run_path(str(root/'apple-music'))
blit=app['native_scan'](Path(sys.argv[1]) if len(sys.argv)>1 else root/'apple-scan.so')
assert blit, 'native blitter missing'
W,H,BAR=app['W'],app['H'],app['BAR']
N=W*32*4


def correctness(fmt):
    panel=bytearray(W*H*4)
    ref=bytearray(panel)
    old=None
    for y in (0,H-BAR-32):
        data=bytearray((bytes(range(256))*((N+255)//256))[:N])
        for i in range(4):
            if i==1:data[3::4]=bytes([154])*(N//4)
            if i==2:
                for j in (0,1,W*3+3,W*8,21781,W*32-1):data[4*j]^=31
            if i==3:data=bytearray([44,55,66,0])*(N//4)
            raw=bytes(data)
            expected=Image.frombytes('RGB',(W,32),raw,'raw',fmt)
            app['paint'](ref,expected,0,y+BAR)
            count=blit(panel,raw,old,y,fmt)
            assert panel==ref,(fmt,i,y)
            assert count==[N,0,24,N][i],(i,count)
            old=raw
            assert blit(panel,raw,old,y,fmt)==0
            last=raw[:-2]+bytes([raw[-2]^1,raw[-1]])
            assert blit(panel,last,old,y,fmt)==4
            assert blit(panel,raw,last,y,fmt)==4
            assert panel==ref
        old=None
    for args in [(panel,b'',None,0,fmt),(panel,raw,b'',0,fmt),(panel,raw,None,1,fmt),
                 (panel,raw,None,736,fmt),(bytearray(12),raw,None,0,fmt)]:
        try:blit(*args)
        except ValueError:pass
        else:raise AssertionError('expected rejection')
    # Dense, mixed and sparse deltas with unrelated RGB bit positions. Alpha
    # must never create a write. Exercise the reusable bytearray path as well.
    for y in range(0,H-BAR,32):
        src=bytearray(data)
        changed=0
        for i in range(0,len(src),4):
            if (i//4+y//32)%13<y//32%14:
                src[i+(i//4)%3]^=1<<(i//4%8)
                changed+=4
            src[i+3]^=255
        blit(panel,data,None,y,fmt)
        total=blit(panel,src,data,y,fmt)
        assert total==changed,(total,changed)
        expected=Image.frombytes('RGB',(W,32),bytes(src),'raw',fmt)
        app['paint'](ref,expected,0,y+BAR)
    assert panel==ref
    print('verified',fmt,'full bands, padding byte, sparse change, final column, bounds')


def bench(native):
    head=[160,7,2,24,W,H-BAR,0,0,32,0,32,32,W*4,4,0xff0000,0xff00,0xff,8,256,256,W,H-BAR,0,0,0]
    samples=[(bytes([c,26,255-c,0])*W*(H-BAR)) for c in (21,199)]
    frame=io.BytesIO(struct.pack('>25I',*head)+bytes(3232-100)+samples[0])
    panel=bytearray(W*H*4)
    bar=Image.new('RGB',(W,BAR))
    view=app['Scanout'](panel,frame,[bar])
    view.native=native
    view.refresh(bar,0)
    for scenario in ('scroll','small','idle'):
        times=[]
        for i in range(16):
            frame.seek(3232)
            if scenario=='scroll':frame.write(samples[1-i%2])
            if scenario=='small':frame.write(samples[1-i%2][:W*4*8])
            start=time.perf_counter()
            writes=view.refresh(bar,0)
            times.append((time.perf_counter()-start)*1000)
            assert writes==dict(scroll=W*(H-BAR)*4,small=W*8*4,idle=0)[scenario],writes
        print('native' if native else 'pillow',scenario,'samples',len(times),
              'p50_ms',round(statistics.median(times),2),'max_ms',round(max(times),2),flush=True)
    return panel


def partial_updates():
    """Compare actual native scanout to whole-band refresh, including recovery."""
    class Frame(io.BytesIO):
        total=0
        short=False
        def readinto(self,data):
            n=super().readinto(data[:-1] if self.short else data)
            self.total+=n
            return n
    assert blit.partial
    rect=lambda x,y,w,h:struct.pack('=hhHH',x,y,w,h)
    bands=app['dirty_bands']
    assert bands(rect(0,31,1,2)+rect(1279,735,1,1)).spans=={0:(28,32),32:(0,4),704:(28,32)}
    assert bands(rect(2,8,7,1)+rect(0,18,8,1)).spans=={0:(8,20)}
    assert not bands(rect(0,0,1,1)+rect(0,31,1,1)+rect(0,2,2,1)).spans
    assert not bands(rect(0,0,W,H-BAR)).spans
    for fmt in ('BGRX','RGBX'):
        masks=(0xff0000,0xff00,0xff) if fmt=='BGRX' else (0xff,0xff00,0xff0000)
        head=[160,7,2,24,W,H-BAR,0,0,32,0,32,32,W*4,4,*masks,8,256,256,W,H-BAR,0,0,0]
        frame=Frame(struct.pack('>25I',*head)+bytes(3232-100)+bytes(W*(H-BAR)*4))
        ui=[Image.new('RGB',(W,h),(44,i,140)) for i,h in enumerate([BAR,app['KB'],app['KB']])]
        for layered in (False,True):
            def view():
                frame.seek(0)
                s=app['Scanout'](bytearray(W*H*4),frame,ui,bytearray(W*H*4) if layered else None)
                s.native=blit
                return s
            a,b=view(),view()
            def compare(kb,rows,expected=None):
                frame.total=0
                updated=a.refresh(ui[0],kb,rows=rows)
                if expected is not None:assert frame.total==expected,(frame.total,expected)
                assert updated==b.refresh(ui[0],kb)
                assert a.panel==b.panel and a.web==b.web and a.bands==b.bands
            compare(0,bands(rect(0,0,1,1)),W*(H-BAR)*4)
            for i,y in enumerate([0,31,32,36,344,700,735]):
                frame.seek(3232+4*(W*y+((W-1) if i%2 else 0)))
                frame.write(bytes([i+1,6,2,0]))
                compare(0,bands(rect((W-1) if i%2 else 0,y,1,1)),N//8)
            for kb in (1,2,3,4,0):
                compare(kb,None)
                for y in (0,31,352,416,732):
                    frame.seek(3232+4*W*y)
                    frame.write(bytes([7,29,kb,0])*W*4)
                    compare(kb,bands(rect(0,y,W,4)))
            before=bytes(a.bands[32])
            frame.short=True
            try:a.refresh(ui[0],0,rows=bands(rect(1,39,1,1)))
            except OSError:pass
            else:raise AssertionError('short read')
            assert bytes(a.bands[32])==before
            frame.short=False
            # A missed X event must be repaired on the next full scan.
            frame.seek(3232+4*W*33)
            frame.write(bytes([255,229,65,0]))
            a.refresh(ui[0],0,rows=bands(rect(2,60,1,1)))
            assert a.web==b.web and a.bands[32]==before
            compare(0,None)
            for span in ((-4,8),(0,36),(4,4),(0,2),(3,8)):
                try:blit(a.web,a.bands[0],None,0,fmt,span)
                except ValueError:pass
                else:raise AssertionError('span bounds')
    print('PASS 4-row scanout vs full, two formats and planes, keyboard, short read, missed event, single row bytes',N//8,'vs',N)

def compare_regions():
    import random
    head=[160,7,2,24,W,736,0,0,32,0,32,32,W*4,4,0xff0000,0xff00,0xff,8,256,256,W,736,0,0,0]
    class Frame(io.BytesIO):
        total=0
        def readinto(self,dest):
            n=super().readinto(dest)
            self.total+=n
            return n
    f=Frame(struct.pack('>25I',*head)+bytes(3232-100)+bytes(W*736*4))
    bar=Image.new('RGB',(W,BAR))
    views=[]
    for i in range(2):
        f.seek(0)
        v=app['Scanout'](bytearray(W*H*4),f,[bar])
        v.native=blit
        v.refresh(bar,0)
        views.append(v)
    r=random.Random(615)
    for name in ['single','mixed']:
        times=[[],[]]
        sizes=[0,0]
        for i in range(200):
            rects=[]
            for j in range(1 if name=='single' else r.randint(1,7)):
                x,y=r.randrange(1280),r.randrange(736)
                w,h=min(1280-x,32),1 if name=='single' else min(736-y,r.randint(1,40))
                data=r.randbytes(4*w)
                for row in range(y,y+h):
                    f.seek(3232+4*(row*W+x))
                    f.write(data)
                rects.append(struct.pack('=hhHH',x,y,w,h))
            region=app['dirty_bands'](b''.join(rects))
            for k in (i%2,1-i%2):
                f.total=0
                dirty=region if k else set(region)
                t=time.monotonic_ns()
                views[k].refresh(bar,0,rows=dirty)
                times[k].append((time.monotonic_ns()-t)/1e3)
                sizes[k]+=f.total
            assert views[0].panel==views[1].panel and views[0].bands==views[1].bands
        print('PASS',name,'200 updates, 32-row vs adaptive, total bytes',*sizes,'median_us',*[round(statistics.median(v),2) for v in times])

def mapped_updates():
    """Use two views of a real file, as Xvfb would, with both native paths."""
    import mmap
    import tempfile
    import random
    if not hasattr(blit,'map_xwd'):
        print('SKIP direct scan, legacy shared library')
        return
    assert blit.map_xwd(io.BytesIO(),3232) is None
    def legacy(*args):
        return blit(*args)
    legacy.partial=blit.partial
    size=W*(H-BAR)*4
    stamp=3232
    bar=Image.new('RGB',(W,BAR))
    ui=[bar]+[Image.new('RGB',(W,app['KB']),(12,c,143)) for c in (16,119)]
    cases={k:([],[]) for k in ('scroll','list','idle','caret')}
    for layered in (False, True):
        head=[160,7,2,24,W,H-BAR,0,0,32,0,32,32,W*4,4,0xff0000,0xff00,0xff,8,256,256,W,H-BAR,0,0,0]
        with tempfile.TemporaryFile(buffering=0) as f:
            f.write(struct.pack('>25I',*head))
            f.truncate(stamp+size)
            def make(native):
                f.seek(0)
                v=app['Scanout'](bytearray(W*H*4),f,ui,bytearray(W*H*4) if layered else None)
                v.native=native
                v.refresh(bar,0)
                return v
            views=make(legacy),make(blit)
            assert views[1]._direct and views[1].spare is None
            def compare(kb,rows=None,case=None,i=0):
                updates=[None,None]
                for k in (i%2,1-i%2):
                    start=time.monotonic_ns()
                    updates[k]=views[k].refresh(bar,kb,rows=rows)
                    if case:cases[case][k].append((time.monotonic_ns()-start)/1e6)
                a,b=views
                assert updates[0]==updates[1] and a.panel==b.panel and a.web==b.web,(updates,rows,kb)
                assert a.bands==b.bands
                return updates[1]
            with mmap.mmap(f.fileno(),0,access=mmap.ACCESS_WRITE) as writer:
                rect=lambda x,y,w,h:app['dirty_bands'](struct.pack('=hhHH',x,y,w,h))
                for kb in (0,1,2,3,4,0):
                    compare(kb)
                    for y in (0,31,32,223,415,416,730,735):
                        j=stamp+4*(y*W+W-1)
                        writer[j:j+4]=bytes([60,25+kb,3,87])
                        compare(kb,rect(W-1,y,1,1))
                        writer[j+3]^=255
                        assert not compare(kb,rect(W-1,y,1,1))
                for v in views:v.resume()
                compare(0)
                r=random.Random(415)
                panels=[r.randbytes(size),r.randbytes(size)]
                # A sparse page keeps its background during vertical motion.
                lists=[bytearray(size),bytearray(size)]
                for buf in lists:
                    for y in range(0,H-BAR,3):
                        a=4*(y*W+60)
                        buf[a:a+1600]=r.randbytes(1600)
                for case in cases:
                    for i in range(24):
                        rows=None
                        if case=='scroll':writer[stamp:]=panels[i%2]
                        if case=='list':writer[stamp:]=lists[i%2]
                        if case=='caret':
                            writer[stamp+W*4+8]^=77
                            rows=rect(2,1,1,1)
                        compare(0,rows,case,i)
                for v in views:v.bands.clear()
                compare(0)
            f.truncate(stamp+size-1)
            try:views[1].refresh(bar,0)
            except OSError:pass
            else:raise AssertionError('truncated live frame not rejected')
    for case,(a,b) in cases.items():
        print('PASS',case,'readinto vs mapped ms p50',*(round(statistics.median(ts),4) for ts in (a,b)),
              'p95',*(round(sorted(ts)[int(.95*len(ts))],4) for ts in (a,b)))


for fmt in ('BGRX','RGBX'):correctness(fmt)
partial_updates()
compare_regions()
mapped_updates()
assert bench(None)==bench(blit)
