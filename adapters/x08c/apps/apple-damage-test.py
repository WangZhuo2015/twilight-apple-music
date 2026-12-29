"""Board-only isolated X11 damage and scanout checks. No browser, audio, network or LCD."""
import contextlib, os, pwd, runpy, subprocess, tempfile, time
import statistics
from pathlib import Path
from PIL import Image, ImageFont
from Xlib import X
from Xlib.display import Display


class Counted:
    def __init__(self,frame):
        self.frame=frame
        self.seek=frame.seek
        self.count=0
    def readinto(self,buf):
        n=self.frame.readinto(buf)
        self.count+=n
        return n
    def read(self,size):
        block=self.frame.read(size)
        self.count+=len(block)
        return block


def measure_regions(app,frame,watch,window,d,ui):
    assert watch.take is not None,'no XFixes region reader'
    bar=ui[0]
    frame.seek(0)
    counted=Counted(frame)
    rear=bytearray(4096000)
    view=app['Scanout'](bytearray(len(rear)),counted,ui,rear)
    assert view.native
    watch.client.sync()
    view.present(bar,0,watch,time.monotonic(),True)
    take=watch.take
    colors=[window.create_gc(foreground=c) for c in (0x271d80,0xef450b)]
    # Change the band on every frame. Exclude the X11 drawing commands and
    # include the wait for the subtract reply in both measurements.
    for mode in ('all','region'):
        watch.take=take if mode=='region' else None
        times=[]
        for i in range(32):
            y=32*11
            window.fill_rectangle(colors[i%2],771,y,112,16)
            d.sync()
            watch.client.sync()
            counted.count=0
            start=time.monotonic()
            writes=view.present(bar,0,watch,start,False)
            ms=(time.monotonic()-start)*1000
            assert writes==112*16*4,(writes,i)
            # The current NEON scanner reads four-row aligned subranges.
            # Keep exercising the earlier full-band fallback as well.
            partial=getattr(view.native,'partial',False)
            rows=736 if mode=='all' else (16 if partial else 32)
            assert counted.count==1280*4*rows,(watch.rows,counted.count)
            pos=((1279-771)*800+64+y)*4
            assert rear[pos:pos+4]==bytes.fromhex(('801d27ff','0b45efff')[i%2])
            times.append(ms)
        print('Xvfb OVL1 memory',mode,'n',len(times),'bytes',counted.count,
              'median_ms',round(statistics.median(times),2),'p95_ms',round(sorted(times)[30],2))
    # Deliberately draw again after receipt of the first notification.
    window.fill_rectangle(colors[0],0,31,2,2)
    d.sync()
    watch.client.sync()
    assert watch.pending()
    window.fill_rectangle(colors[1],1279,735,1,1)
    d.sync()
    counted.count=0
    assert view.refresh(bar,0,rows=watch.take())==20
    # y=31 and 32 straddle two bands, and y=735 is the last row.
    assert counted.count==1280*4*(4 if partial else 32)*3
    assert view.refresh(bar,0)==0
    print('PASS disjoint bands, cross-boundary, end pixel, late change and full comparison')

def verify(run,app):
    d=Display()
    root=d.screen().root
    font=ImageFont.truetype(app['FONT'],24)
    ui=app['overlays'](font)
    panel=bytearray(4096000)
    bar=ui[0]
    with app['open_frame'](run) as frame, contextlib.closing(app['DamageWatch']()) as watch:
        view=app['Scanout'](panel,frame,ui)
        assert view.native
        assert watch.client is not None,'XDamage did not initialize'
        assert watch.due(time.monotonic(),True)
        view.refresh(bar,0)
        assert not watch.due(time.monotonic())
        window=root.create_window(0,0,1280,736,0,X.CopyFromParent,X.InputOutput,X.CopyFromParent,
                                  background_pixel=0x102030)
        window.map()
        d.sync()
        def update(kb=0,force=False):
            assert watch.due(time.monotonic(),force)
            writes=view.refresh(bar,kb)
            assert writes>0
            assert not watch.due(time.monotonic())
            return writes
        update()
        def pixel(x,y):
            pos=((1279-x)*800+y+64)*4
            return bytes(panel[pos:pos+4])
        assert pixel(100,100)==bytes.fromhex('102030ff')
        gc=window.create_gc(foreground=0xdf8511)
        for i in range(24):
            window.fill_rectangle(gc,i*10,i*5,2,2)
        d.sync()
        assert update()==24*16
        assert pixel(230,115)==bytes.fromhex('df8511ff')
        update(1,True)
        window.fill_rectangle(gc,1250,730,5,5)
        d.sync()
        assert watch.due(time.monotonic())
        assert view.refresh(bar,1)==0
        update(0,True)
        assert pixel(1250,730)==bytes.fromhex('df8511ff')
        window.fill_rectangle(gc,600,30,10,1)
        d.sync()
        watch.client.sync()
        assert watch.pending()
        assert not watch.due(time.monotonic())
        assert watch.due(watch.check_at+.01)
        assert view.refresh(bar,0)==40
        print('PASS map, drawing burst, hidden band, keyboard restore, lost event rescan')
        for mode,count,step in [('poll',9,.5),('damage',45,.1)]:
            start=time.monotonic()
            cpu=time.process_time()
            scans=0
            for i in range(count):
                time.sleep(max(0,start+(i+1)*step-time.monotonic()))
                if mode=='poll' or watch.due(time.monotonic()):
                    assert not view.refresh(bar,0)
                    scans+=1
            used=time.process_time()-cpu
            print(mode,'idle_s',round(time.monotonic()-start,2),'scans',scans,'cpu_ms',round(used*1000,2))
            if mode=='damage':assert scans<=3
        rear=bytearray(len(panel))
        for bg in (None,rear):
            frame.seek(0)
            layered=app['Scanout'](panel,frame,ui,bg)
            layered.present(bar,0,watch,time.monotonic(),True)
            samples=[]
            for i in range(12):
                layered.resume()
                start=time.monotonic()
                assert layered.present(bar,0,watch,start,True)==len(panel)
                samples.append((time.monotonic()-start)*1000)
            print('XDamage static return layers',1+int(bg is rear),'n',len(samples),
                  'median_ms',round(statistics.median(samples),2),'max_ms',round(max(samples),2))
        layered.resume()
        window.fill_rectangle(gc,3,0,1,1)
        d.sync()
        assert layered.present(bar,0,watch,time.monotonic(),True)==len(panel)+4
        def rear_pixel(x,y):
            pos=((1279-x)*800+y+64)*4
            return bytes(rear[pos:pos+4])
        assert rear_pixel(3,0)==bytes.fromhex('1185dfff')
        assert pixel(3,0)==bytes(4)
        layered.present(bar,1,watch,time.monotonic(),True)
        window.fill_rectangle(gc,1279,735,1,1)
        d.sync()
        assert not layered.present(bar,1,watch,time.monotonic(),False)
        assert rear_pixel(1279,735)==bytes.fromhex('302010ff')
        layered.resume()
        assert layered.present(bar,0,watch,time.monotonic(),True)==len(panel)+4
        assert rear_pixel(1279,735)==bytes.fromhex('1185dfff')
        print('PASS layered resume, modified web, covered damage')
        layered.present(bar,3,watch,time.monotonic(),True)
        window.fill_rectangle(gc,123,15,1,1)
        d.sync()
        assert not layered.present(bar,3,watch,time.monotonic(),False)
        assert rear_pixel(123,15)==bytes.fromhex('302010ff')
        assert pixel(123,15)[3]==255
        layered.present(bar,1,watch,time.monotonic(),True)
        assert rear_pixel(123,15)==bytes.fromhex('1185dfff') and pixel(123,15)==bytes(4)
        assert pixel(123,702)[3]==255
        window.fill_rectangle(gc,123,702,1,1)
        d.sync()
        assert not layered.present(bar,1,watch,time.monotonic(),False)
        layered.present(bar,4,watch,time.monotonic(),True)
        assert rear_pixel(123,702)==bytes.fromhex('1185dfff') and pixel(123,702)==bytes(4)
        assert pixel(123,15)[3]==255
        layered.present(bar,0,watch,time.monotonic(),True)
        assert pixel(123,15)==bytes(4)
        print('PASS upper and lower keyboard reveal covered damage, both directions')
        measure_regions(app,frame,watch,window,d,ui)
        watch.client.close()
        assert watch.due(time.monotonic()) and watch.client is None
        print('PASS watch failure fallback')
    d.close()

def main():
    user=pwd.getpwnam('music')
    assert user.pw_uid and user.pw_gid and os.getuid()==0
    path=Path(__file__).resolve().with_name('apple-music')
    os.unshare(os.CLONE_NEWNET)
    os.setgroups([])
    os.setgid(user.pw_gid)
    os.setuid(user.pw_uid)
    os.umask(0o077)
    os.chdir('/tmp')
    app=runpy.run_path(str(path))
    with tempfile.TemporaryDirectory(dir='/tmp') as tmp:
        run=Path(tmp)
        auth=run/'auth'
        auth.touch()
        sock=Path('/tmp/.X11-unix/X97')
        assert not sock.exists()
        os.environ.update(HOME=tmp,DISPLAY=':97',XAUTHORITY=str(auth),XDG_RUNTIME_DIR=tmp)
        subprocess.run(['xauth','-q','source','-'],check=True,text=True,
                       input='add :97 . '+os.urandom(16).hex()+'\n')
        proc=subprocess.Popen(['Xvfb',':97','-nolisten','tcp','-noreset','-auth',str(auth),
                '-screen','0','1280x736x24','-fbdir',tmp,'-nocursor','-extension','MIT-SHM'])
        try:
            for i in range(100):
                assert proc.poll() is None
                if sock.exists() and (run/'Xvfb_screen0').exists():break
                time.sleep(.05)
            verify(run,app)
        finally:
            proc.terminate()
            try:proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()
if __name__=='__main__':main()
