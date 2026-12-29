"""X08C offline panel tests. No LCD, network, account or audio output."""
import argparse
import base64
import contextlib
import io
import math
import os
from pathlib import Path
import sys
import threading
import time
from unittest.mock import patch
from music_recovery import available, require


def covers(marker=False):
    from PIL import Image
    artwork = []
    for n in range(24):
        im = Image.new('RGB', (96, 96))
        im.putdata([((x*3+n*5)%256, (y*2+n*17)%256, (x+y+n*40)%256)
                    for y in range(96) for x in range(96)])
        if marker and n==0:
            # Only this anonymous jacket has a saturated green center line.
            im.paste((0,242,0),(0,0,96,96))
        with io.BytesIO() as stream:
            im.save(stream, 'JPEG', quality=76)
            artwork.append('data:image/jpeg;base64,' + base64.b64encode(stream.getvalue()).decode())
    return artwork


def check_lyrics(client, input_event, X, track, host, screen, arts, lines, commands):
    def tap(x,y,dy=0):
        input_event(client,X.MotionNotify,x=x,y=y)
        input_event(client,X.ButtonPress,1)
        client.flush()
        time.sleep(.07)
        if dy:
            for i in range(1,11):
                input_event(client,X.MotionNotify,x=x,y=y+round(i*dy/10))
                client.flush()
                time.sleep(.022)
        before=screen.frames
        input_event(client,X.ButtonRelease,1)
        client.flush()
        return before
    poses=[]
    def height():
        # Count the artwork at a column shared by both poses. Spinners,
        # unrelated redraws and moving labels cannot fake this transition.
        col=4*((1279-723)*800)
        data=screen.out.front
        return 4*sum(data[i+1]>171 and data[i]<85 and data[i+2]<85
                     for i in range(col,col+4*800,16))
    def ink(x,y,w,h):
        data=screen.out.front
        return sum(min(data[i:i+3])>162 for xx in range(x,x+w,3)
                   for i in range(4*((1279-xx)*800+y),4*((1279-xx)*800+y+h),12))
    transitions=[]
    def move(x,y,dy=0):
        before=tap(x,y,dy)
        start=time.monotonic()
        end=start+1.12
        changed=[]
        ready=None
        expanded=len(poses)%2==0
        last=-1
        sampled=[]
        while time.monotonic()<end:
            frame=screen.frames
            if last!=frame:
                size=height()
                if not sampled or sampled[-1]!=size:
                    changed.append((round(1000*(time.monotonic()-start)),size))
                # A full jacket alone is not an interactive player. Sample
                # the pause glyph and volume track after the cover arrives.
                if expanded and ready is None and size>=424 and ink(612,635,56,66)>10 and ink(412,711,459,63)>10:
                    ready=round(1000*(time.monotonic()-start))
                sampled.append(size)
                last=frame
            time.sleep(.008)
        transitions.append(screen.frames-before)
        poses.append(len(set(v for v in sampled if 77<v<424)))
        print('jacket ms/height',changed,flush=True)
        if expanded:
            counts=[ink(*b) for b in [(422,501,436,66),(612,635,56,66),(412,711,459,63)]]
            print('title, pause, volume ink',counts,'controls visible ms',ready,flush=True)
            require(min(counts)>10 and ready is not None,('missing controls',counts,ready))
            landed=next((ms for ms,h in changed if h>=424),None)
            print('full size to controls ms',ready-landed,flush=True)
        require((height()>405 if expanded else 50<=height()<=78),('wrong cover size',sampled))
        require(poses[-1]>=5, ('no intermediate artwork sizes',sampled))
        require(transitions[-1]>=8, ('missing player animation',transitions))

    require(arts==[1] and not lines,'initial metadata')
    # Expand and collapse by tap and by a vertical pull. Count changed
    # panel frames after release so drag frames cannot hide a missing tween.
    move(723,738)
    move(640,27)
    move(723,738,-154)
    move(640,27,156)
    require(arts==[1] and not lines and not commands, 'dock gesture leaked')
    print('dock tap open/close and pull open/close frames',transitions,'distinct intermediate heights',poses,flush=True)
    # Interrupt expansion. A rapid second tap should reverse the cover,
    # not leak into the selected row, the queue or a transport control.
    tap(723,738)
    time.sleep(.085)
    tap(723,738)
    time.sleep(.88)
    require(50<=height()<=78 and not commands,'cover reversal')
    print('rapid tap reversal',height(),flush=True)
    before=tap(1132,738)
    time.sleep(1.35)
    require(lines==[1] and screen.frames>before,'expanded lyrics')
    tap(863,317)
    time.sleep(.8)
    require(len(commands)==1 and commands[0]['action']=='seek' and
            abs(commands[0]['value']-30/198)<.0001, 'selected lyric line')
    tap(878,399)
    time.sleep(.85)
    require(len(commands)==2 and commands[-1]['action']=='seek' and
            abs(commands[-1]['value']-35/198)<.0001,'next line')
    before=screen.frames
    track.update(position=55,positionMs=55410)
    host.emit('music.status',track)
    time.sleep(.8)
    require(screen.frames>before+1, 'line animation')
    tap(640,27)
    time.sleep(1)
    tap(1132,738)
    time.sleep(1.3)
    require(lines==[1] and arts==[1],'reopen from memory')
    tap(860,317)
    time.sleep(.75)
    require(len(commands)==3 and abs(commands[-1]['value']-55/198)<.0001,'reopened at 55s')
    tap(640,27)
    time.sleep(.58)
    require(not host.handoff.is_set(),'no website takeover')
    print('cover -> timed line, next line, playback event, list, lyrics, current line',
          'seeks',[round(c['value']*198,2) for c in commands],
          'art/lyrics requests',len(arts),len(lines),'frames',screen.frames,'free',available(),flush=True)


def check_selection(client, send, X, track, host, screen, requests, failed, commands, arts):
    # Use only control pixels from the private, synthetic display. The
    # real framebuffer, profile, keys, speakers and audio bus are untouched.
    def tap(x, y):
        send(client, X.MotionNotify, x=x, y=y)
        send(client, X.ButtonPress, 1)
        client.flush()
        down = time.monotonic()
        time.sleep(.083)
        send(client, X.ButtonRelease, 1)
        client.flush()
        return down, time.monotonic()

    def wait(test, reason):
        deadline = time.monotonic()+3.5
        while not test():
            require(not failed and time.monotonic()<deadline, reason)
            time.sleep(.007)
        return time.monotonic()

    def pixel(x, y):
        offset = 4*((1279-x)*800+y)
        return sum(screen.out.front[offset:offset+3])//3

    # A selection is held until we have seen the pending fill and received
    # the request in the host. It must not claim success before the reply.
    try:
        for i in (1, 3, 2, 4):
            y = 141+80*i
            base = pixel(965,y)
            count = len(requests)
            _, up = tap(965,y)
            pending = wait(lambda:pixel(965,y)>base+28, 'no pending fill')
            wait(lambda:len(requests)>count, 'no play request')
            row, arrived, resume = requests[-1]
            require(row==i and len(requests)==count+1, 'wrong row or duplicate')
            # A transient press must settle into a real pending selection.
            time.sleep(.23)
            require(pixel(965,y)>base+26, 'premature completion')
            start = time.monotonic()
            resume.set()
            result = wait(lambda:base+4<pixel(965,y)<base+25, 'no verified selection')
            print('row',i,'release to host / highlight, ack to current ms',
                  round((arrived-up)*1000),round((pending-up)*1000),
                  round((result-start)*1000),flush=True)
            time.sleep(.45)
    finally:
        for _,_,resume in requests:
            resume.set()
    # Simulate an ack for the old clock, then a new title marked Paused
    # well before playback. Neither may re-enable Next or start artwork.
    def enabled():
        return sum(pixel(x,y)>185 for x in range(551,588,3) for y in range(717,760,3))>20

    require(enabled(), 'next control missing')
    _,up = tap(568,738)
    locked = wait(lambda:len(commands)==1 and not enabled(), 'skip feedback')
    time.sleep(.24)
    before = len(arts)
    tap(568,738)
    track.update(title='Track 6',ref=f'{5:024x}',position=0,positionMs=0,
                 status='Paused',generation=track['generation']+1,canPlay=True)
    host.emit('music.status',dict(track))
    time.sleep(.65)
    require(not enabled() and commands==['next'] and len(arts)==before, 'premature skip or cover')
    track.update(status='Playing',canPlay=False)
    start = time.monotonic()
    host.emit('music.status',dict(track))
    unlocked = wait(enabled,'next still locked')
    wait(lambda:len(arts)==before+1,'missed new artwork')
    print('skip release to lock, playing to unlock ms',round((locked-up)*1000),
          round((unlocked-start)*1000),'commands',len(commands),'art only after Playing',flush=True)
    time.sleep(.3)
    tap(723,738)
    time.sleep(.92)
    # At this resolution the full player's volume rail runs from x472
    # to x759. Measure the distance between two levels, independent of
    # the synthetic cover's palette.
    def level():
        lo,hi=pixel(744,740),pixel(483,740)
        require(hi-lo>35,'volume rail missing')
        return sum(pixel(x,740)>(lo+hi)/2 for x in range(481,751))+9
    require(abs(level()-60)<6, 'initial master level')
    track.update(volume=26,volumeAt=2)
    t=time.monotonic()
    host.emit('music.status',dict(track))
    at=wait(lambda:abs(level()-75)<6,'physical step did not reach slider')
    host.emit('music.status',dict(track,volume=21,volumeAt=1))
    time.sleep(.42)
    require(abs(level()-75)<6, 'late snapshot rolled volume back')
    _,up=tap(793,740)
    done=wait(lambda:abs(level()-89)<6 and track['volume']==31,'volume up not applied')
    tap(438,740)
    wait(lambda:abs(level()-75)<6 and track['volume']==26,'volume down not applied')
    print('volume event 21 -> 26, stale 21 ignored, buttons 31 -> 26, ms',
          round((at-t)*1000),round((done-up)*1000),'frames',screen.frames,flush=True)
    require(not host.handoff.is_set(),'website takeover')


def check_cached(client, send, X, track, host, screen, pending, requests, failed):
    """A cold page is visible and cancellable before the simulated read ends."""
    def wait(check, reason):
        deadline=time.monotonic()+4
        while not check():
            require(not failed and time.monotonic()<deadline, reason)
            time.sleep(.015)
        return time.monotonic()
    def pixel(y):
        offset=4*((1279-965)*800+y)
        return sum(screen.out.front[offset:offset+3])//3
    def touch(y):
        send(client,X.MotionNotify,x=965,y=y)
        send(client,X.ButtonPress,1)
        client.flush()
        time.sleep(.09)
        send(client,X.ButtonRelease,1)
        client.flush()
        return time.monotonic()
    try:
        at=221
        base=pixel(at)
        first=touch(at)
        shown=wait(lambda:pixel(at)>base+28,'cache cannot select')
        time.sleep(.35)
        require(pixel(at)>base+26 and not requests,'premature cold play')
        touch(at)
        wait(lambda:pixel(at)<base+5,'cache cannot cancel')
        time.sleep(.24)
        touch(301)
        wait(lambda:pixel(301)>base+28,'cannot choose new song')
        time.sleep(.31)
        require(not requests,'cache submitted a handle')
        started=time.monotonic()
        pending.set()
        wait(lambda:requests,'verified tap was lost')
        index,arrived,resume=requests[0]
        require(index==2 and len(requests)==1,'stale or duplicate cold tap')
        resume.set()
        wait(lambda:base+4<pixel(301)<base+25,'cold play never committed')
        time.sleep(.35)
        require(len(requests)==1 and not host.handoff.is_set(),'duplicate play or website')
        print('cold select / cancel / change, release to highlight ms', round((shown-first)*1000),
              'validated read to host ms',round((arrived-started)*1000),'one play',flush=True)
    finally:
        pending.set()
        for _,_,resume in requests:
            resume.set()


def bench(stack, folder=None, *, lyrics=False, playing=False, selection=False, cached=False):
    sys.path[:0] = ['/x08/twilight/service', '/x08/apps']
    import panel, supervisor, window
    from Xlib import X
    from Xlib.display import Display
    from Xlib.ext.xtest import fake_input
    artwork = covers(marker=lyrics)
    minimum = [available()]
    require(minimum[0] > 390, 'not enough free memory')
    pages, failed, frames, scan_costs = [], [], [], []
    track = dict(available=True, active=True, status='Playing', title='Track 1', artist='Album',
                 length=198, position=30, canPause=True, canNext=True, canSeek=True, volume=21,
                 ref='a'*24, cover=artwork[0])
    arts, lines, commands = [], [], []
    requests = []
    pending = threading.Event()
    tag='a'*32
    native = lyrics or playing or selection or cached
    if native:
        track.update(native=True,generation=1,positionMs=30120,volumeAt=1,ref=f'{0:024x}')

    class Client(supervisor.Backend):
        def poll(self):
            return

        def dispatch(self, op, args):
            if selection and op=='music.control' and args.get('action')=='next':
                commands.append('next')
                return dict(track)
            if selection and op=='music.control' and args.get('action') in ('volumeUp','volumeDown'):
                track.update(volume=track['volume']+(5 if args['action']=='volumeUp' else -5),
                             volumeAt=track['volumeAt']+1)
                return dict(track)
            if (selection or cached) and op=='music.collection' and args.get('kind')=='play':
                slot=int(args['ref'],16)
                resume=threading.Event()
                requests.append((slot,time.monotonic(),resume))
                require(slot in range(12) and resume.wait(5),'selection timeout')
                track.update(title='Track '+str(slot+1),artist='Album 1',cover=artwork[slot],
                             ref=args['ref'],generation=track['generation']+1)
                return dict(code='ok',signed=True,region='us',preview=False)
            if native and op=='music.collection' and args.get('kind') in ('artwork','lyrics'):
                require(args['generation']==track['generation'],'track generation')
                if args['kind']=='artwork':
                    arts.append(args['generation'])
                    return dict(code='ok',album='测试唱片',jacket=track['cover'],tones=['626187','415B63','57453E'])
                require(lyrics, 'lyrics requested outside full player')
                lines.append(args['generation'])
                return dict(code='ok',signed=True,lines=[[5000*i,'第 '+str(i)+' 行 / One line'] for i in range(39)])
            if native and op=='music.collection' and args.get('kind')=='queue':
                require(args['generation']==track['generation'],'queue generation')
                return dict(code='ok',position=0,total=5,shuffle=0,repeat=0,rows=[
                    dict(type='songs',ref=f'{i:024x}',slot=i,title='Track '+str(i+1),available=True,
                         duration=198,cover=artwork[i]) for i in range(5)])
            if lyrics and op=='music.control' and args.get('action')=='seek':
                commands.append(args)
                track.update(position=round(198*args['value']),positionMs=round(198000*args['value']))
                return dict(track)
            if op == 'music.status':
                if cached and not pending.is_set():
                    require(args==dict(landing=True),'missing cold request')
                    rows=[dict(type='songs',title='Track '+str(n+1),subtitle='Album 1',
                               available=True,duration=198,cover=artwork[n]) for n in range(8)]
                    return dict(available=True,active=False,status='Stopped',volume=21,volumeAt=1,
                                landing=dict(rows=rows,region='us',tag=tag))
                return track
            if op == 'music.collection' and args.get('kind') == 'songs':
                offset = args['offset']
                require(0 <= offset <= 120, 'unbounded paging')
                pages.append(offset)
                rows = [dict(type='songs', ref=f'{n:024x}', title='Track '+str(n+1),
                             subtitle='Album '+str(n//8+1), duration=198,
                             available=True, cover=artwork[n%24]) for n in range(offset,offset+12)]
                if cached:
                    require(pending.wait(12),'no cold gesture')
                    return dict(signed=True,region='us',code='ok',tag=tag,rows=rows[:8],more=8)
                return dict(signed=True,region='us',code='ok',rows=rows,more=offset+12)
            if op not in ('shell.page','shell.ready','shell.present','ime.close') or (
                    op == 'shell.page' and args.get('page') != 'music'):
                failed.append('tap leaked or unexpected action')
                self.exit()
                raise RuntimeError(failed[-1])
            return super().dispatch(op,args)

    runtime = window.Runtime(stack, folder=folder)
    host = Client(runtime.channel, page='music')
    stack.callback(host.close)
    # Test the candidate rotation library alongside its WebView binary.
    # The installed scan.so can otherwise hide regressions in a staged build.
    library = Path(folder)/'scan.so' if folder else None
    if library and not library.is_file():
        library = None
    screen = panel.Display(stack,runtime,host,headless=True,library=library)
    draw = screen.out.draw
    def counted(*args):
        begin=time.monotonic()
        changed = draw(*args)
        if changed:
            frames.append(time.monotonic())
            scan_costs.append((frames[-1]-begin)*1000)
        return changed
    screen.out.draw = counted
    host.start()

    def check():
        try:
            deadline = time.monotonic()+18
            while not (pages and host.visible.is_set()):
                require(time.monotonic() < deadline and not failed, 'startup')
                time.sleep(.05)
            with patch.dict(os.environ, XAUTHORITY=str(runtime.auth)):
                client = Display(runtime.display)
            stack.callback(client.close)
            time.sleep(.85)
            require(runtime.buffer is not None, 'no direct rendering')
            if cached:
                return check_cached(client,fake_input,X,track,host,screen,pending,requests,failed)
            if selection:
                return check_selection(client,fake_input,X,track,host,screen,requests,failed,commands,arts)
            if lyrics:
                return check_lyrics(client,fake_input,X,track,host,screen,arts,lines,commands)
            if playing:
                print('batches before first drag',pages,flush=True)
                def emit():
                    for step in range(1,9):
                        if host.exiting.wait(.95):
                            return
                        host.emit('music.status',dict(track,position=30+step,positionMs=30120+step*1000))
                threading.Thread(target=emit,daemon=True).start()
            windows = []
            for turn in range(4):
                minimum[0] = min(minimum[0],available())
                require(minimum[0] > 160 and not failed, 'guard')
                fake_input(client,X.MotionNotify,x=862,y=618)
                fake_input(client,X.ButtonPress,1)
                client.flush()
                start = time.monotonic()
                for n in range(1,73):
                    time.sleep(max(0, start+n/60-time.monotonic()))
                    fake_input(client,X.MotionNotify,x=862,y=618-round(444*n/72))
                    client.flush()
                fake_input(client,X.ButtonRelease,1)
                client.flush()
                windows.append((start,time.monotonic()))
                time.sleep(.65)
            # Exclude idle time after the glide stops repainting.
            coast = [1000*(y-x) for _,b in windows for x,y in zip(frames,frames[1:])
                     if b<=x<y<=b+.31]
            if coast:
                print('first 310ms of glide, samples and maximum gap ms',
                      len(coast),round(max(coast)),flush=True)
            count = [sum(a<t<b for t in frames) for a,b in windows]
            gap = sorted(1000*(y-x) for a,b in windows for x,y in zip(frames,frames[1:]) if a<x<y<b)
            require(min(count)>=4 and len(pages)>=2, 'drag not observed')
            costs=sorted(cost for t,cost in zip(frames,scan_costs) if any(a<t<b for a,b in windows))
            print('scan p50/p95/max ms',*[round(costs[math.ceil(len(costs)*p)-1],2)
                                             for p in (.5,.95,1)],flush=True)
            if playing:
                require(arts==[1] and not lines, 'per-tick detail request')
            print('4 x 444px, 60 pointer events/s, 24 JPEGs',count,
                  'changed fps',round(sum(count)/sum(b-a for a,b in windows),1),
                  'p50/p95/max ms',*[round(gap[math.ceil(len(gap)*p)-1]) for p in (.5,.95,1)],
                  'pages',pages,'min MiB',minimum[0],flush=True)
        except Exception as exc:
            failed.append(str(exc))
        finally:
            host.exit()

    worker = threading.Thread(target=check,daemon=True)
    worker.start()
    screen.run()
    worker.join(3)
    require(not worker.is_alive() and not failed,failed or 'thread did not stop')


if __name__ == '__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    modes=parser.add_mutually_exclusive_group()
    modes.add_argument('--lyrics',action='store_true')
    modes.add_argument('--selection',action='store_true')
    modes.add_argument('--cached',action='store_true')
    modes.add_argument('--playing',action='store_true')
    args=parser.parse_args()
    os.umask(0o077)
    os.unshare(os.CLONE_NEWNET)
    with contextlib.ExitStack() as stack:
        bench(stack,lyrics=args.lyrics,playing=args.playing,selection=args.selection,cached=args.cached)
