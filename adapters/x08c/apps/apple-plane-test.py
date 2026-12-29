"""On X08C check the actual BGRA plane with the existing wallpaper. No browser."""
import contextlib
import fcntl
import io
import os
from pathlib import Path
import runpy
import statistics
import struct
import time
from PIL import Image

W,H,BAR = 1280,800,64
SIZE = W*H*4
app = runpy.run_path(str(Path(__file__).resolve().with_name('apple-music')))


def xwd(page):
    header=[160,7,2,24,W,H-BAR,0,0,32,0,32,32,W*4,4,0xff0000,0xff00,0xff,8,256,256,W,H-BAR,0,0,0]
    return io.BytesIO(struct.pack('>25I',*header)+bytes(3232-100)+page.tobytes('raw','BGRX'))


def bench(page):
    bar=Image.new('RGB',(W,BAR))
    for layered in (False,True):
        front=bytearray(SIZE)
        rear=bytearray(SIZE) if layered else None
        view=app['Scanout'](front,xwd(page),[bar],rear)
        assert view.native
        view.refresh(bar,0)
        times=[]
        for i in range(12):
            view.resume()
            start=time.monotonic()
            writes=view.refresh(bar,0)
            times.append((time.monotonic()-start)*1000)
            assert writes==SIZE
        print('RAM return layers',1+layered,'ms median',round(statistics.median(times),2),
              'max',round(max(times),2),'n',len(times))


def verify():
    with open('/run/x08-display','r+b') as lock, open('/dev/fb1','rb',buffering=0) as fb:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        before=os.pread(fb.fileno(),SIZE,0)
        assert len(before)==SIZE and before[3::4]==bytes([255])*(W*H)
        page=Image.frombytes('RGBA',(H,W),before,'raw','BGRA').transpose(
            Image.Transpose.ROTATE_270).crop((0,BAR,W,H)).convert('RGB')
        with contextlib.ExitStack() as stack:
            rear=app['rear_plane'](stack)
            assert rear is not None
            # Exact same background to hardware. Leave /dev/fb0 untouched.
            bar=Image.new('RGB',(W,BAR))
            front=bytearray([255])*SIZE
            view=app['Scanout'](front,xwd(page),[bar],rear)
            assert view.native
            view.refresh(bar,0)
            assert os.pread(fb.fileno(),SIZE,0)==before
            assert front[BAR*4:H*4]==bytes((H-BAR)*4)
            print('PASS live OVL1 wallpaper unchanged, top window transparent in RAM')
        assert os.pread(fb.fileno(),SIZE,0)==before
        print('PASS real rear plane restored')
    bench(page)


if __name__=='__main__':
    if not __debug__ or os.getuid()!=0:
        raise SystemExit(2)
    verify()
