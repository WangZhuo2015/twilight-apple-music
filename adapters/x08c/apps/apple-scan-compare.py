"""Compare X08C native blitters on synthetic memory only.

python3 -B apple-scan-compare.py [--bench] before.so candidate.so [...]
--bench skips the scalar oracle, checks the first frame pair and times 8 samples.
No Pillow, browser, account, audio, X server or frame buffer device required.
"""
import ctypes as c
from pathlib import Path
import random
import statistics
import sys
import time

W,H,BAR,ROWS = 1280,800,64,32
STRIDE = W*4
SIZE,OUT,BAND = STRIDE*(H-BAR),STRIDE*H,STRIDE*ROWS


def pointer(buf):
    return c.addressof(c.c_ubyte.from_buffer(buf))


class Kernel:
    def __init__(self, path):
        self.lib = c.CDLL(str(Path(path).resolve()))
        self.label = Path(path).name
        args = (c.c_void_p,c.c_size_t,c.c_void_p,c.c_void_p,c.c_size_t,c.c_int,c.c_int)
        self.band = self.lib.x08_band
        self.band.argtypes = args
        self.rows = self.lib.x08_rows
        self.rows.argtypes = args + (c.c_int, c.c_int)
        self.mapped = self.lib.x08_mapped
        self.mapped.argtypes = (c.c_void_p,c.c_size_t,c.c_void_p,c.c_size_t,c.c_void_p,c.c_size_t,
                                c.c_int,c.c_int,c.c_int,c.c_int,c.c_int)


def check(k):
    # A hand-built oracle leaves all unchanged LCD pixels at sentinel values,
    # so even an uncounted overdraw of a same-colour pixel is visible.
    rng = random.Random(8167)
    src = bytearray(SIZE)
    panel = bytearray([149])*OUT
    expected = panel[:]
    p,srcp = pointer(panel),pointer(src)
    for case in range(48):
        y = (0,H-BAR-ROWS,rng.randrange((H-BAR)//ROWS)*ROWS)[case%3]
        first = (case%8)*4
        last = min(32,first+4*(1+(case//8)%5))
        if case%4==0:
            first,last = 0,32
        old = rng.randbytes(BAND)
        fresh = case%16==0
        start = y*STRIDE
        src[start:start+BAND] = old
        # Dirty bytes outside the selected span must stay invisible.
        if first:src[start] ^= 1
        if last<32:src[start+BAND-3] ^= 1
        edits = set()
        bgr = (case//3)%2
        for row in range(first,last):
            if case%4==2 and row!=first:continue
            for x in (0,1,31,32,33,63,64,1279,*[rng.randrange(W) for _ in range(7)]):
                edits.add((row,x))
        count = 0
        for row,x in edits:
            off = start+row*STRIDE+x*4
            channel=rng.randrange(4)
            src[off+channel] ^= 1<<rng.randrange(8)
            if channel!=3:count+=4
        if fresh:
            count=BAND
            edits=((row,x) for row in range(ROWS) for x in range(W))
        for row,x in edits:
            i = row*STRIDE+x*4
            if not fresh and old[i:i+3]==src[start+i:start+i+3]:continue
            pixel = src[start+i:start+i+3]
            j = ((W-1-x)*H+BAR+y+row)*4
            expected[j:j+4] = (pixel[::-1] if bgr else pixel)+b'\xff'
        snapshot=bytearray(old)
        saved=bytearray(old)
        lo,hi=first*STRIDE,last*STRIDE
        saved[lo:hi]=src[start+lo:start+hi]
        calls = [(k.mapped,(p,OUT,srcp,SIZE,pointer(snapshot),BAND,y,bgr,first,last,int(fresh))),
                 (k.rows,(p,OUT,srcp+start,None if fresh else old,BAND,y,bgr,first,last))]
        if first==0 and last==32:
            calls.append((k.band,(p,OUT,srcp+start,None if fresh else old,BAND,y,bgr)))
        for fn,args in calls:
            # Restore only this band's destination, keeping arbitrary canaries elsewhere.
            for x in range(W):
                off=((W-1-x)*H+BAR+y)*4
                panel[off:off+ROWS*4]=b'\x95'*(ROWS*4)
            got=fn(*args)
            assert got==count and panel==expected and snapshot==saved,(k.label,fn.__name__,case,got,count)
        for x in range(W):
            off=((W-1-x)*H+BAR+y)*4
            expected[off:off+ROWS*4]=panel[off:off+ROWS*4]=b'\x95'*(ROWS*4)
    for first,last,fresh in [(-4,8,0),(0,17,0),(4,4,0),(0,36,0),(4,32,1)]:
        assert k.mapped(p,OUT,srcp,SIZE,pointer(snapshot),BAND,0,0,first,last,fresh)==-1
    assert k.mapped(p,OUT,srcp,SIZE-4,pointer(snapshot),BAND,0,0,0,32,0)==-1
    assert panel==expected and saved==snapshot
    print('PASS',k.label,'scalar oracle, 3 ABIs, partial, sparse, padding, canary and bounds',flush=True)


def changed_bytes(a,b):
    # OR each pixel's RGB differences into one byte, ignoring XWD padding.
    # Keep the million-pixel loop inside Python's native primitives on A35.
    dirty=0
    for k in range(3):
        dirty |= int.from_bytes(a[k::4],'little') ^ int.from_bytes(b[k::4],'little')
    return SIZE-4*dirty.to_bytes(SIZE//4,'little').count(0)


def benchmark(kernels,quick):
    rng = random.Random(20261226)
    a,b = rng.randbytes(SIZE),rng.randbytes(SIZE)
    # All kernels see the same page on a given iteration, in shuffled order.
    panels=[bytearray(OUT) for _ in kernels]
    history=[bytearray(SIZE) for _ in kernels]
    ptrs=[(pointer(p),pointer(s)) for p,s in zip(panels,history)]
    warmup,samples=(2,8) if quick else (4,16)
    for case in ('dense','list','mixed','idle'):
        second=bytearray(a)
        if case=='dense':
            second[:]=b
        if case=='list':
            for y in range(0,H-BAR,3):
                start=y*STRIDE+240
                second[start:start+1600]=b[start:start+1600]
        if case=='mixed':
            # Preserve the original deterministic glyph pattern. Expand
            # eight masked byte changes at once instead of looping over bits.
            lut=[bytes(115 if mask&(1<<i) else 0 for i in range(8)) for mask in range(256)]
            delta=b''.join(map(lut.__getitem__,b[::64]))
            changed=int.from_bytes(a[::8],'little') ^ int.from_bytes(delta,'little')
            second[::8]=changed.to_bytes(len(delta),'little')
        frames=a,bytes(second)
        # Match the Xvfb mask used by the mapped integration test (BGRX).
        # The first sample of each case also checks the forced redraw.
        expected=0 if case=='idle' else changed_bytes(a,second)
        elapsed=[[] for _ in kernels]
        cpu=[[] for _ in kernels]
        for i in range(warmup+samples):
            src=frames[i%2]
            order=list(range(len(kernels)))
            rng.shuffle(order)
            totals=[]
            for index in order:
                k=kernels[index]
                p,s=ptrs[index]
                start=time.monotonic_ns()
                before=time.process_time_ns()
                total=0
                for y in range(0,H-BAR,ROWS):
                    total+=k.mapped(p,OUT,src,SIZE,s+y*STRIDE,BAND,y,1,0,ROWS,int(i==0))
                cost=time.process_time_ns()-before
                delay=time.monotonic_ns()-start
                if i>=warmup:
                    elapsed[index].append(delay/1e6)
                    cpu[index].append(cost/1e6)
                totals.append(total)
            assert min(totals)==max(totals)==(SIZE if not i else expected)
            if not quick or i<warmup:
                assert all(s==src for s in history) and all(p==panels[0] for p in panels)
        for k,t,u in zip(kernels,elapsed,cpu):
            print(case,k.label,'n',len(t),'p50_ms',round(statistics.median(t),3),
                  'max_ms',round(max(t),3),'cpu_ms',round(statistics.median(u),3),flush=True)


if __name__=='__main__':
    quick=sys.argv[1:2]==['--bench']
    paths=sys.argv[2:] if quick else sys.argv[1:]
    if not __debug__ or not 1<=len(paths)<=4:
        raise SystemExit('python3 -B apple-scan-compare.py [--bench] baseline.so [candidate.so ...]')
    kernels=[Kernel(p) for p in paths]
    if not quick:
        for k in kernels:check(k)
    benchmark(kernels,quick)
