"""Offline synthetic input and rendering checks for apple-music, no browser, files, or account."""
from pathlib import Path
from unittest.mock import patch
from types import SimpleNamespace
import io
import runpy
import struct
import unittest
from PIL import Image, ImageFont

app = runpy.run_path(str(Path(__file__).with_name('apple-music')))
W, H, BAR = app['W'], app['H'], app['BAR']


class TestKiosk(unittest.TestCase):
    def test_graphics_selection(self):
        rt=runpy.run_path(str(Path(__file__).with_name('apple_runtime.py')))
        for accelerated in (False,True):
            flags=app['browser_flags'](accelerated)
            self.assertEqual('--disable-gpu' in flags,not accelerated)
            self.assertEqual('--enable-gpu-rasterization' in flags,accelerated)
            self.assertEqual('--use-gl=angle' in flags,accelerated)
            self.assertTrue({'--no-sandbox','--disable-gpu-sandbox'}.isdisjoint(flags))
            home=Path('/home/music/official')
            with patch.object(Path,'mkdir'),patch.dict(rt['command'].__globals__,wrapped=lambda *args:list(args)):
                command=rt['command'](None,flags,'about:blank',True)
            self.assertEqual(command[:4],[rt['ROOT'],home,None,accelerated])

    def test_graphics_mounts(self):
        rt=runpy.run_path(str(Path(__file__).with_name('apple_runtime.py')))
        mounts=rt['graphics_mounts']
        base=rt['GRAPHICS']
        with patch.dict(mounts.__globals__,trusted=lambda p,k:True):
            args=mounts(base,False)
        self.assertNotIn('--dev-bind',args)
        self.assertNotIn('--bind',args)
        targets={args[i+2]:args[i+1] for i,arg in enumerate(args) if arg=='--ro-bind'}
        self.assertTrue(all(n.startswith('/run/gpu/') for n in targets))
        self.assertEqual(targets['/run/gpu/libEGL.so.1'],str(base/'chrome-gbm.so'))
        self.assertEqual(targets['/run/gpu/private/libxgb.so.1'],str(base/'libxgb.so.1'))
        self.assertNotIn('/run/gpu/libgbm.so.1',targets)
        with patch.dict(mounts.__globals__,trusted=lambda p,k:p.name!='chrome-gbm.so'):
            with self.assertRaises(PermissionError):mounts(base,False)

    def test_graphics_requires_boot_acceptance(self):
        rt=runpy.run_path(str(Path(__file__).with_name('apple_runtime.py')))
        ready=rt['graphics_ready']
        for missing in ['chrome.enabled','chrome-gbm.so']:
            with patch.dict(ready.__globals__,trusted=lambda p,k:p.name!=missing), \
                 patch.object(Path,'is_char_device',side_effect=AssertionError('premature device access')):
                self.assertFalse(ready())

    def test_player_data(self):
        p=app['player_module']()
        meta={'xesam:title':'One\nTwo\u202e','xesam:artist':['甲','乙'],'xesam:album':'记录',
              'mpris:trackid':'/test/1','mpris:length':40000000,'mpris:artUrl':'file:///discard'}
        data=dict(Metadata=meta,PlaybackStatus='Playing',Position=3000000,
                  CanControl=True,CanPause=True,CanGoNext=True,CanSeek=True)
        state=p.snapshot(data)
        self.assertEqual(state['artist'],'甲 · 乙')
        self.assertEqual((state['title'],state['length'],state['pos']),('OneTwo',40,3))
        self.assertNotIn('discard',str(state))
        self.assertEqual(state['enabled'],{'PlayPause','Next','SetPosition'})
        self.assertFalse(p.snapshot(dict(data,CanControl=False))['enabled'])
        self.assertNotIn('SetPosition',p.snapshot(dict(data,Metadata={}))['enabled'])
        self.assertEqual(p.snapshot(dict(data,Position=49000000))['pos'],40)
        self.assertEqual(p.stamp(3703),'1:01:43')
        self.assertEqual(p.update_key(state,''),p.update_key(dict(state,pos=35),''))
        self.assertNotEqual(p.update_key(state,''),p.update_key(dict(state,status='Paused'),''))

    def test_target_and_seek(self):
        from unittest.mock import Mock
        p=app['player_module']()
        client=p.Player(None)
        old=dict(track='/test/1',length=40,service='active',
                 enabled={'PlayPause','Next','SetPosition'})
        client.rpc=Mock()
        client.read=Mock(return_value=old)
        self.assertEqual(client.send('定位',old,.25),'')
        client.rpc.assert_called_once_with(p.PLAYER,'SetPosition','ox',('/test/1',10000000))
        client.rpc.reset_mock()
        self.assertTrue(client.send('上一首',old))
        self.assertTrue(client.send('定位',dict(old,track='/test/2'),.99))
        self.assertTrue(client.send('定位',dict(old,title='new'),.7))
        self.assertTrue(client.send('下一首',dict(old,service='expired')))
        client.rpc.assert_not_called()
        client.rpc.side_effect=TimeoutError
        self.assertTrue(client.send('播放 / 暂停',old))
        self.assertEqual(client.rpc.call_count,1)

    def test_scrub_cancel(self):
        p=app['player_module']()
        state=dict(track='/test/1',length=120,enabled={'SetPosition'})
        sensor=SimpleNamespace(start=(699,400),down=True,ignore=False)
        scrub=p.Scrub()
        self.assertEqual(scrub.feed(sensor,(0,0),891,405,state)[1]['pos'],60)
        sensor.ignore=True
        self.assertEqual(scrub.feed(sensor,(0,3),891,405,state),('cancel',None))
        sensor.ignore=False
        sensor.down=False
        self.assertIsNone(scrub.feed(sensor,(0,0),891,405,state))
        sensor.down=True
        scrub.feed(sensor,(0,0),891,405,state)
        scrub.feed(sensor,(0,0),891,630,state)
        sensor.down=False
        self.assertEqual(scrub.feed(sensor,(0,0),891,405,state),('cancel',None))

    def test_paint(self):
        screen=Image.new('RGBA',(W,H))
        panel=bytearray(W*H*4)
        for w,h,x,y,mode in [(W,H,0,0,'RGB'),(693,105,423,89,'RGBA'),(5,3,1275,797,'RGB')]:
            tile=Image.new(mode,(w,h),'#8a793c')
            tile.putpixel((0,0),(1,2,3,4) if mode=='RGBA' else (1,2,3))
            screen.paste(tile,(x,y))
            self.assertEqual(app['paint'](panel,tile,x,y),4*w*h)
            self.assertTrue(panel==screen.transpose(Image.Transpose.ROTATE_90).tobytes())

    def test_player_damage(self):
        p=app['player_module']()
        face=lambda n:(ImageFont.truetype(app['FONT'],n) if Path(app['FONT']).is_file()
                       else ImageFont.load_default(size=n))
        a=dict(p.snapshot({}),title='新曲'*52,artist='甲、乙',status='Playing',
               length=270,pos=7,enabled={'SetPosition','PlayPause'})
        before=(p.snapshot({}),'')
        screen=p.view(None,face,desktop=True)
        for state,hint in [(a,''),(a,'音量 35%'),(a,''),(dict(a,pos=59),''),
                           (dict(a,status='Paused'),'音量 45%'),(dict(a,title='短',enabled=set()),''),
                           (dict(a,length=0,pos=0),''),(None,''),(None,'')]:
            tiles=list(p.changes(before,state,face,hint))
            for im,x,y in tiles:screen.paste(im,(x,y))
            self.assertTrue(screen.tobytes()==p.view(state,face,hint,True).tobytes())
            if state==before[0] and hint!=before[1]:
                self.assertEqual([q[1:] for q in tiles],[p.HINT[:2]])
            before=(state or p.snapshot({}),hint)
        self.assertFalse(tiles)
        self.assertFalse(list(p.changes((a,''),dict(a,pos=9),face,preview=True)))
        self.assertEqual([q[1:] for q in p.changes((a,''),a,face,restore=True)],[p.METER[:2]])

    def test_meter_ticks(self):
        from functools import lru_cache
        p=app['player_module']()
        @lru_cache(maxsize=4)
        def face(n):
            return ImageFont.truetype(app['FONT'],n) if Path(app['FONT']).is_file() else ImageFont.load_default(size=n)
        # A one-second update should not repaint the static length label.
        # Cross minute/hour boundaries in both directions and jump to endpoints.
        left,top,_,_=p.METER
        for enabled in (set(),{'SetPosition'}):
            for length in (600,86400*7):
                state=dict(p.snapshot({}),length=length,pos=0,enabled=enabled)
                image=p.meter(state,face)
                for pos in (1,2,59,60,3599,3600,length-1,length,0,1,0):
                    if pos>length:continue
                    new=dict(state,pos=pos)
                    writes=0
                    for tile,x,y in p.changes((state,''),new,face):
                        image.paste(tile,(x-left,y-top))
                        writes+=tile.width*tile.height*4
                    self.assertEqual(image.tobytes(),p.meter(new,face).tobytes())
                    if abs(pos-state['pos'])==1:
                        self.assertLess(writes,52000)
                    state=new

    def test_player_pixels(self):
        p=app['player_module']()
        face=lambda n:(ImageFont.truetype(app['FONT'],n) if Path(app['FONT']).is_file()
                       else ImageFont.load_default(size=n))
        current=p.snapshot(dict(PlaybackStatus='Playing',Metadata={
            'xesam:title':'触屏播放器'*48,'mpris:length':3700000000,'mpris:trackid':'/track/1'},
            Position=5000000,CanControl=True,CanSeek=True))
        self.assertEqual(p.view(None,face).size,(1280,800))
        before=p.view(current,face)
        next_state=dict(current,pos=120)
        before.paste(p.meter(next_state,face),p.METER[:2])
        self.assertEqual(before.tobytes(),p.view(next_state,face).tobytes())
        for title,x in p.CONTROLS:self.assertEqual(p.hit((x,570)),title)
        self.assertEqual(p.hit((80,70)),'浏览')
        self.assertEqual(p.hit((1100,70)),'返回暮光')
        self.assertEqual(p.hit((882,65)),'后台播放')
        mini=p.view(current,face,desktop=True)
        self.assertNotEqual(mini.tobytes(),before.tobytes())
        self.assertEqual(p.hit((600,401)),'定位')

    def test_window_recovery(self):
        from unittest.mock import Mock
        start=app['start_browser']
        launch=Mock()
        child=launch.return_value
        child.poll.return_value=None
        notify=Mock()
        for steps in (['open'],['back'],['missing','open'],['missing','missing']):
            launch.reset_mock()
            notify.reset_mock()
            with patch.dict(start.__globals__,await_window=Mock(side_effect=steps),
                            browser_visible=Mock(return_value=False)),patch('os.killpg') as stop,patch('time.sleep'):
                self.assertEqual(start(None,launch,['browser'],None,3,notify),steps[-1])
                self.assertEqual(launch.call_count,len(steps))
                self.assertEqual(stop.call_count,len(steps)-1)
                self.assertEqual(notify.call_count,len(steps)-1)

    def test_back_while_loading(self):
        from unittest.mock import Mock
        child=Mock()
        child.poll.return_value=None
        events=[(3,0,50),(3,1,33),(1,330,1),(0,0,0),(1,330,0),(0,0,0)]
        source=io.BytesIO(b''.join(app['EVENT'].pack(0,0,*e) for e in events))
        with patch('select.select',return_value=([source],[],[])):
            self.assertEqual(app['await_window'](None,child,source,0),'back')

    def test_startup_contact_across_launch(self):
        import os
        from unittest.mock import Mock
        reader,writer=os.pipe()
        sensor=app['Touch'](3)
        def send(*events):
            os.write(writer,b''.join(app['EVENT'].pack(0,0,*e) for e in events))
        with os.fdopen(writer,'wb',0),os.fdopen(reader,'rb',0) as source:
            back=app['loading_back']
            send((3,0,28),(3,1,1214),(1,330,1),(0,0,0))
            self.assertFalse(back(source,sensor))
            send((3,1,900),(0,0,0),(1,330,0),(0,0,0))
            self.assertFalse(back(source,sensor))  # drag across bar
            send((3,1,1214),(1,330,1),(0,0,0))
            self.assertFalse(back(source,sensor))
            send((1,330,0),(0,0,0))
            child=Mock()
            child.poll.return_value=None
            self.assertEqual(app['await_window'](None,child,source,3,sensor=sensor),'back')

    def test_isolated_browser(self):
        from tempfile import TemporaryDirectory
        import os
        runtime=runpy.run_path(str(Path(__file__).with_name('apple_runtime.py')))
        with TemporaryDirectory() as tmp:
            home=Path(tmp)
            command=runtime['command']
            flags=app['browser_flags'](False)
            self.assertEqual(command(home,flags,app['URL'],False)[2],'chromium')
            self.assertFalse(runtime['ready'](home))
            with patch.dict(os.environ,DISPLAY=':8'),patch.object(os,'getuid',return_value=0):
                with self.assertRaises(PermissionError):command(home,flags,app['URL'],True,home,home)
            with patch.dict(os.environ,DISPLAY=':8'),patch.object(os,'getgid',return_value=500):
                if os.getuid():
                    args=command(home,flags,app['URL'],True,home,home)
                    self.assertIn('/opt/google/chrome/chrome',args)
                    self.assertIn('--unshare-pid',args)
                    self.assertNotIn('--no-sandbox',args)
                    self.assertNotIn('/x08/muse',args)
                    self.assertNotIn('/dev/snd',args)
                    self.assertIn('/tmp/.X11-unix/X8',args)
                    (home/'linked').symlink_to(home)
                    with self.assertRaises(PermissionError):command(home,flags,app['URL'],True,home,home/'linked')

    def test_network(self):
        self.assertTrue(app['online']('wlan0 00000000 01000000 0003 0 0 0 00000000'))
        for name, flags, dest in [('lo', 1, 0), ('wlan0', 0, 0), ('wlan0', 3, 1)]:
            self.assertFalse(app['online'](f'{name} {dest:08X} 01000000 {flags} 0 0 0 00000000'))

    def test_screen(self):
        font = (ImageFont.truetype(app['FONT'], 25) if Path(app['FONT']).is_file() else ImageFont.load_default())
        ui = app['overlays'](font)
        page = Image.new('RGB', (W, H - BAR), 'black')
        page.putpixel((0, 0), (221, 33, 55))
        page.putpixel((W - 1, H - BAR - 1), (22, 66, 33))
        buf = app['compose'](page, ui, 0)
        self.assertEqual(len(buf), W * H * 4)
        pos = ((W - 1) * H + BAR) * 4
        self.assertEqual(buf[pos:pos+4], bytes([221, 33, 55, 255]))
        self.assertEqual(buf[4*(H-1):4*H], bytes([22, 66, 33, 255]))
        self.assertNotEqual(buf, app['compose'](page, ui, 1))

    def test_wait_for_content(self):
        from tempfile import TemporaryFile
        from unittest.mock import Mock
        import os
        head = [160,7,2,24,W,H-BAR,0,0,32,0,32,32,W*4,4,
                0xff0000,0xff00,0xff,8,256,256,W,H-BAR,0,0,0]
        reader,writer=os.pipe()
        child=Mock()
        child.poll.return_value=None
        sensor=app['Touch'](3)
        wait=app['await_content']
        with TemporaryFile() as frame,os.fdopen(reader,'rb',0) as touch,os.fdopen(writer,'wb',0) as emit:
            frame.write(struct.pack('>25I',*head))
            frame.seek(3232)
            frame.write(b'\xff'*((H-BAR)*W*4))
            frame.seek(0)
            # A genuine white page still opens after the bounded wait.
            with patch('time.monotonic',side_effect=[0,0.5,1.2]),patch('select.select',return_value=([],[],[])):
                self.assertTrue(wait(frame,touch,sensor,child))
            # On a white background the off-centre content must also count.
            frame.seek(3232+((H-BAR)//8*W+W//8)*4)
            frame.write(bytes((10,26,91,0)))
            frame.seek(0)
            with patch('time.monotonic',side_effect=[0,0.1]):
                self.assertTrue(wait(frame,touch,sensor,child))
            self.assertEqual(frame.tell(),0)
            sensor.desktop_loading=True
            down=[(3,0,80),(3,1,1194),(1,330,1),(0,0,0)]
            up=[(1,330,0),(0,0,0)]
            def send(events):
                emit.write(b''.join(app['EVENT'].pack(0,0,*event) for event in events))
            send(down)
            self.assertFalse(app['loading_back'](touch,sensor))
            send(up)
            self.assertFalse(wait(frame,touch,sensor,child))
            # The standalone splash has the smaller, 64 px toolbar.
            sensor.desktop_loading=False
            send(down+up)
            self.assertTrue(wait(frame,touch,sensor,child))
            child.poll.return_value=1
            with self.assertRaises(RuntimeError):wait(frame,touch,sensor,child)
            child.poll.return_value=None
            frame.truncate(3232)
            with self.assertRaises(OSError):wait(frame,touch,sensor,child)

    def test_xwd(self):
        head = [160, 7, 2, 24, W, H - BAR, 0, 0, 32, 0, 32, 32, W * 4, 4,
                0xff0000, 0xff00, 0xff, 8, 256, 256, W, H - BAR, 0, 0, 0]
        self.assertEqual(app['xwd_layout'](struct.pack('>25I', *head)), (3232, 'BGRX'))
        head[12] = W * 3
        with self.assertRaises(ValueError):
            app['xwd_layout'](struct.pack('>25I', *head))

    def test_touch(self):
        touch = app['Touch'](3)
        for a, b in [(0, 0), (799, 1279), (400, 640)]:
            touch.feed(3, 0, a)
            touch.feed(3, 1, b)
            touch.feed(1, 330, 1)
            self.assertIsNone(touch.feed(0, 0, 0))
            self.assertIsNone(touch.feed(0, 0, 0))
            touch.feed(1, 330, 0)
            self.assertEqual(touch.feed(0, 0, 0), (1279 - b, a, 0))
            self.assertIsNone(touch.feed(0, 0, 0))

    def test_handoff_keeps_axes_when_evdev_omits_unchanged_values(self):
        with patch('fcntl.ioctl',side_effect=[struct.pack('=6i',v,0,0,0,0,0)
                                             for v in (31,1013)]+[bytes(96)]):
            touch=app['Touch'](3,SimpleNamespace(fileno=lambda:8))
        def tap():
            touch.feed(1,330,1)
            self.assertIsNone(touch.feed(0,0,0))
            touch.feed(1,330,0)
            return touch.feed(0,0,0)
        self.assertEqual(tap(),(266,31,0))
        touch.feed(3,1,799)
        self.assertEqual(tap(),(480,31,0))
        touch.feed(3,0,370)
        self.assertEqual(tap(),(480,370,0))
        touch.feed(0,3,0)
        self.assertIsNone(tap())
        self.assertIsNone(tap())

    def test_handoff_never_replays_a_finger_or_projects_missing_axes(self):
        keys=bytearray(96)
        keys[330//8]|=1<<(330%8)
        device=SimpleNamespace(fileno=lambda:8)
        with patch('fcntl.ioctl',side_effect=[struct.pack('=6i',v,0,0,0,0,0)
                                             for v in (31,1013)]+[bytes(keys)]):
            touch=app['Touch'](3,device)
        for ev in ((1,330,1),(0,0,0),(1,330,0),(0,0,0)):
            self.assertIsNone(touch.feed(*ev))
        with patch('fcntl.ioctl',side_effect=OSError):
            touch=app['Touch'](3,device)
        for ev in ((1,330,1),(0,0,0),(1,330,0),(0,0,0),
                   (3,0,31),(1,330,1),(0,0,0),(1,330,0),(0,0,0)):
            self.assertIsNone(touch.feed(*ev))
        for ev in ((3,1,1013),(1,330,1),(0,0,0),(1,330,0)):
            self.assertIsNone(touch.feed(*ev))
        self.assertEqual(touch.feed(0,0,0),(266,31,0))

    def test_buttons(self):
        actions = []
        def tap(x, y, kb=0):
            return app['dispatch'](x, y, kb, lambda *a: actions.append(a), actions.append, actions.append)
        self.assertEqual(tap(1279, 799), 0)
        self.assertEqual(tap(1240, 31), 1)
        self.assertEqual(tap(10, 750, 1), 2)
        self.assertEqual(tap(36, 550, 2), 2)
        self.assertEqual(tap(1200, 750, 2), 0)
        self.assertEqual(tap(50, 30, 2), -1)
        self.assertEqual(tap(560, 30), 0)
        self.assertEqual(tap(850, 30), 0)
        self.assertEqual(tap(1070, 40), 0)
        self.assertEqual(actions, [(1279, 735, 1), 'Q', '播放 / 暂停', '音量-', '刷新'])
        self.assertEqual(set(''.join(app['LOWER'] + app['UPPER'])), set(map(chr, range(33, 127))))


    def test_pinyin(self):
        actions=[]
        self.assertEqual(app['dispatch'](260,760,1,None,None,actions.append),0)
        self.assertEqual(actions,['中文'])

    def test_keyboard_dock(self):
        actions=[]
        def tap(x,y,kb):
            return app['dispatch'](x,y,kb,lambda *p:actions.append(p),actions.append,
                                   actions.append,prefer_top=True)
        self.assertEqual(tap(1220,34,0),3)
        self.assertEqual(tap(50,150,3),3)
        self.assertEqual(tap(55,356,3),4)
        self.assertEqual(tap(50,150,4),4)
        self.assertEqual(tap(1113,356,4),2)
        self.assertEqual(tap(50,570,2),2)
        self.assertEqual(tap(1113,755,2),4)
        self.assertEqual(tap(55,575,4),4)
        self.assertEqual(tap(795,356,4),4)
        self.assertEqual(tap(1210,356,4),0)
        self.assertEqual(actions,['q','Q','Q',(55,511,1),'BackSpace'])
        for kb in (1,2,3,4):
            y=app['key_top'](kb)
            self.assertFalse(app['over_keys'](kb,y-1))
            self.assertTrue(app['over_keys'](kb,y))
            self.assertTrue(app['over_keys'](kb,y+319))
            self.assertFalse(app['over_keys'](kb,y+320))

    def test_touch_burst(self):
        import os
        sensor=app['Touch'](3)
        events=[]
        def send(*data):
            os.write(w,b''.join(app['EVENT'].pack(0,0,*p) for p in data))
        def down(x,y):
            send((3,0,y),(3,1,1279-x),(1,330,1),(0,0,0))
        def up():
            send((1,330,0),(0,0,0))
        def read(kb=0):
            return app['read_gesture'](dev,sensor,kb,lambda *args:events.append(args))
        r,w=os.pipe()
        with os.fdopen(r,'rb',0) as dev,os.fdopen(w,'wb',0):
            down(410,565)
            send((3,0,420),(0,0,0),(3,0,518),(0,0,0))
            up()
            down(442,330)
            send((3,1,1279-552),(0,0,0))
            up()
            down(1172,28)
            up()
            down(78,708)
            up()
            self.assertEqual(read(),(True,(1172,28)))
            self.assertEqual(events,[(410,501,5,3),(410,501,4,1),(442,266,6,2)])
            self.assertEqual(read(1),(False,(78,708)))
            # Preserve input order and ensure a saturated queue yields to paint.
            send(*([(3,0,55)]*64))
            down(79,333)
            up()
            self.assertEqual(read(),(False,None))
            self.assertEqual(read(),(False,(79,333)))
            down(400,272)
            send((0,3,0))
            up()
            self.assertEqual(read(),(False,None))
            os.write(w,b'bad')
            with self.assertRaises(OSError):read()

    def test_reusable_bands(self):
        header=[160,7,2,24,W,H-BAR,0,0,32,0,32,32,W*4,4,0xff0000,0xff00,0xff,8,256,256,W,H-BAR,0,0,0]
        n=W*32*4
        frame=io.BytesIO(struct.pack('>25I',*header)+bytes(3232-100)+bytes((H-BAR)*W*4))
        ui=app['overlays'](ImageFont.load_default())
        view=app['Scanout'](bytearray(H*W*4),frame,ui)
        def check(panel,raw,old,y,fmt):
            self.assertIsInstance(raw,bytearray)
            self.assertIsNot(raw,old)
            self.assertEqual(len(raw),n)
            return 4 if old!=raw else 0
        view.native=check
        for i in range(2):view.refresh(ui[0],0)
        def ids():
            return {id(view.spare),*(id(b) for b in view.bands.values())}
        pool=ids()
        self.assertEqual(len(pool),24)
        for y in (32,32,64,704,0,224):
            frame.seek(3232+W*4*y)
            frame.write(bytes([y//32+1]))
            view.refresh(ui[0],0,rows={y})
            self.assertEqual(view.bands[y][0],y//32+1)
            self.assertEqual(view.refresh(ui[0],0),0)
            self.assertEqual(pool,ids())
        frame.truncate(3232+n+1)
        previous=view.bands[32][:]
        with self.assertRaises(OSError):view.refresh(ui[0],0,rows={32})
        self.assertEqual(previous,view.bands[32])

    def test_swipe(self):
        touch = app['Touch'](3)
        def move(y, kb=False):
            touch.feed(3, 0, y)
            touch.feed(3, 1, 800)
            return touch.feed(0, 0, 0, kb)
        def lift():
            touch.feed(1, 330, 0)
            return touch.feed(0, 0, 0)
        touch.feed(1, 330, 1)
        self.assertIsNone(move(600))
        self.assertEqual(move(510), (479, 600, 2))
        self.assertEqual(move(560), (479, 600, -1))
        self.assertIsNone(lift())
        for start, kb in [(600, True), (15, False)]:
            touch.feed(1, 330, 1)
            self.assertIsNone(move(start, kb))
            self.assertIsNone(move(200, kb))
            self.assertIsNone(lift())
        touch.feed(1, 330, 1)
        move(100)
        touch.feed(0, 3, 0)
        self.assertIsNone(lift())

    def test_web_controls(self):
        for tools,layout in ((False,app['TOOLBAR']),(True,app['WEB_TOOLS']),(True,app['SEAT_TOOLS'])):
            edge=0
            for left,right,name in layout:
                self.assertEqual(left,edge)
                self.assertGreaterEqual(right-left,78)
                edge=right
                for x in (left,right-1):
                    actions=[]
                    kb=app['dispatch'](x,32,0,None,None,actions.append,tools,web_tools=layout)
                    if name=='返回暮光':self.assertEqual(kb,-1)
                    elif name=='键盘':self.assertEqual(kb,1)
                    else:self.assertEqual(actions,[name])
            self.assertEqual(edge,W)
        self.assertEqual({s for _,_,s in app['WEB_TOOLS']}-
                         {'返回暮光','键盘','完成','刷新','启动页'},app['WEB_KEYS'].keys())
        self.assertEqual([s for _,_,s in app['SEAT_TOOLS'] if s!='暂回桌面'],
                         [s for _,_,s in app['WEB_TOOLS']])
        self.assertEqual(app['START_TOOLS'][0],app['TOOLBAR'][0])
        edge=0
        for left,right,name in app['START_TOOLS']:
            self.assertEqual(left,edge)
            edge=right
            actions=[]
            kb=app['dispatch'](left,32,0,None,None,actions.append,'start')
            self.assertEqual(kb,-1 if not left else 0)
            self.assertEqual(actions,[] if not left or name.startswith('下次') else [name])
        self.assertEqual(edge,W)

    def test_parked_web_session(self):
        import json,os,select,socket
        from unittest.mock import Mock,call
        background=app['background']
        player=Mock()
        for state in (None,dict(status='Stopped',title='private page',artist='private account',
                                enabled={'PlayPause'},length=49,pos=6)):
            player.read.return_value=state
            reader,writer=os.pipe()
            # Datagram pairs preserve message boundaries on hosts without SEQPACKET.
            desk,seat=socket.socketpair(type=socket.SOCK_DGRAM)
            with desk,seat,os.fdopen(reader,'rb',0) as touch,os.fdopen(writer,'wb',0) as output, \
                    patch.dict(background.__globals__,suspend_audio=Mock(return_value=True)):
                desk.settimeout(1)
                output.write(app['EVENT'].pack(0,0,1,330,1))
                for command in (b'q',b'p',b'f'):desk.send(command)
                self.assertTrue(background(player,seat,touch,[],web=True))
                self.assertEqual(json.loads(desk.recv(2048)),
                                 ['网页已保留','','Stopped',[],'轻点这里继续浏览',0,0])
                self.assertEqual([desk.recv(16),desk.recv(16)],[b'quiet',b'front'])
                self.assertEqual(background.__globals__['suspend_audio'].call_args_list,
                                 [call(True),call(False)])
                self.assertFalse(select.select([touch],[],[],0)[0])
                player.send.assert_not_called()
                desk.send(b'x')
                self.assertFalse(background(player,seat,touch,[],web=True))

    def test_park_and_repaint(self):
        import os,sys
        from unittest.mock import Mock
        browse=app['browse']
        font=ImageFont.load_default()
        ui=app['overlays'](font)
        page=Image.new('RGB',(W,H-BAR),(32,97,133))
        head=[160,7,2,24,W,H-BAR,0,0,32,0,32,32,W*4,4,0xff0000,0xff00,0xff,8,256,256,W,H-BAR,0,0,0]
        fake=Mock()
        xlib={'Xlib':Mock(),'Xlib.ext':Mock(),'Xlib.ext.xtest':SimpleNamespace(fake_input=fake)}
        watch=SimpleNamespace(client=None,unchanged=lambda:True,due=lambda now,force:True)
        for layered in (False,True):
            front=bytearray(W*H*4)
            rear=bytearray(len(front)) if layered else None
            frame=io.BytesIO(struct.pack('>25I',*head)+bytes(3232-100)+page.tobytes('raw','BGRX'))
            def parked(*args,web):
                self.assertTrue(web)
                front[:]=bytes([56])*len(front)
                if layered:rear[:]=front
                return True
            park=Mock(side_effect=parked)
            reader,writer=os.pipe()
            with os.fdopen(reader,'rb',0) as touch,os.fdopen(writer,'wb',0) as output, \
                    patch.dict(sys.modules,xlib),patch.object(Path,'read_text',return_value='eth0 00000000 0 1 0 0 0 00000000'), \
                    patch.dict(browse.__globals__,background=park):
                # Open the keyboard, park, then dismiss the keyboard. Even
                # the previously hidden rows must be rescanned before exit.
                for x in (1210,1130,887,1210,50):
                    for ev in ((3,0,x),(3,1,32),(1,330,1),(0,0,0),(1,330,0),(0,0,0)):
                        output.write(app['EVENT'].pack(0,0,*ev))
                self.assertEqual(browse(None,front,touch,frame,ui,[],0,font,'Apple Music',True,
                                        watch,Mock(),rear,object()),0)
            park.assert_called_once()
            fake.assert_not_called()
            if layered:
                top=Image.frombytes('RGBA',(H,W),bytes(front))
                back=Image.frombytes('RGBA',(H,W),bytes(rear),'raw','BGRA')
                front=Image.alpha_composite(back,top).tobytes()
            self.assertEqual(front,app['compose'](page,ui,0))

    def test_storefront(self):
        landing=app['search_landing']
        with patch('http.client.HTTPSConnection') as conn:
            handle=conn.return_value
            reply=handle.getresponse.return_value
            reply.status=302
            for location,region in (('/cn','cn'),('/gb/','gb'),('https://music.apple.com/us/new','us'),
                 ('/jp/browse','jp'),('https://music.apple.com.invalid/us',None),
                 ('//untrusted.invalid/cn',None),('/cn?user=forbidden',None),
                 ('/cn/new#a',None),('/cn/search',None),('/CN',None),('/../',None),
                 ('/xyz',None),('http://music.apple.com/cn',None),(None,None)):
                handle.reset_mock()
                reply.getheader.return_value=location
                self.assertEqual(landing(),app['URL']+(region+'/search' if region else ''))
                conn.assert_called_with('music.apple.com',timeout=1.5)
                handle.request.assert_called_once_with('HEAD','/',headers={'Accept-Language':'zh-CN,zh;q=0.9'})
                handle.close.assert_called_once()
            reply.status=200
            reply.getheader.return_value='/cn'
            self.assertEqual(landing(),app['URL'])

    def test_choose_start(self):
        from tempfile import TemporaryDirectory
        from unittest.mock import Mock
        import os,threading
        prepare=app['prepare_landing']
        site=app['URL']+'de/search'
        get=Mock(return_value=site)
        with TemporaryDirectory() as d, patch.dict(prepare.__globals__,HOME=Path(d),search_landing=get):
            self.assertEqual(prepare()(lambda:None),site)
            cache=Path(d)/'.music-storefront'
            self.assertEqual(cache.read_bytes(),b'de')
            self.assertEqual(prepare()(lambda:None),site)
            self.assertEqual(app['remember_start'](True),'下次打开首页')
            self.assertEqual(prepare()(lambda:None),app['URL'])
            get.assert_called_once_with()
            self.assertTrue(app['prefers_home']())
            self.assertEqual(app['remember_start'](False),'下次打开搜索')
            self.assertEqual(list(Path(d).iterdir()),[cache])
            os.utime(cache,(1,1))
            get.return_value=app['URL']+'jp/search'
            self.assertEqual(prepare()(lambda:None),get.return_value)
            self.assertEqual(cache.read_bytes(),b'jp')
            cache.write_bytes(b'..')
            get.side_effect=TimeoutError
            self.assertEqual(prepare()(lambda:None),app['URL'])
            gate=threading.Event()
            get.side_effect=lambda:gate.wait(3)
            try:
                with self.assertRaises(InterruptedError):
                    prepare()(Mock(side_effect=InterruptedError))
                self.assertEqual(prepare()(lambda:None),app['URL'])
            finally:gate.set()

    def test_locked_scroll(self):
        touch=app['Touch'](3)
        def move(x,y):
            touch.feed(3,0,y)
            touch.feed(3,1,1279-x)
            return touch.feed(0,0,0,True)
        def begin(x,y):
            touch.feed(1,330,1)
            self.assertIsNone(move(x,y))
        def end():
            touch.feed(1,330,0)
            self.assertIsNone(touch.feed(0,0,0,True))
        begin(742,151)
        self.assertEqual(move(609,161),(742,151,3))
        self.assertTrue(touch.horizontal)
        self.assertIsNone(move(607,370))
        self.assertEqual(move(701,371),(742,151,-2))
        end()
        begin(461,180)
        self.assertEqual(move(459,225),(461,180,-1))
        self.assertFalse(touch.horizontal)
        self.assertIsNone(move(1030,221))
        end()
        for y in (33,580):
            begin(762,y)
            self.assertIsNone(move(180,y))
            end()
        begin(350,160)
        self.assertIsNone(move(320,160))
        end()

    def test_capabilities(self):
        report = dict(browser='HeadlessChrome/159.0', aacCanPlay='probably', aacMSE=True,
                      widevineAAC='NotSupportedError')
        self.assertEqual(app['capability'](report, '159'), '订阅播放可能受限')
        self.assertEqual(app['capability'](report, '160'), '订阅播放未验证')
        self.assertEqual(app['capability']({}, '159'), '订阅播放未验证')
        report['aacMSE'] = False
        self.assertEqual(app['capability'](report, '159'), '缺少 AAC 支持')

    def test_stream_volume(self):
        sample = '[{"index":1,"client":null},{"index":7,"client":"3","volume":{"mono":{"value":65536}}}]'
        with patch('subprocess.run', return_value=SimpleNamespace(stdout=sample)) as run:
            self.assertEqual(app['software_volume'](5), '音量 100%')
            self.assertEqual(run.call_args.args[0], ['pactl', 'set-sink-input-volume', '7', '100%'])
        with patch('subprocess.run', return_value=SimpleNamespace(stdout='[]')):
            self.assertEqual(app['software_volume'](-5), '尚无播放音轨')
        with patch('subprocess.run', return_value=SimpleNamespace(stdout='[{"index":1,"client":null}]')):
            self.assertEqual(app['software_volume'](-5), '尚无播放音轨')
        with patch('subprocess.run', side_effect=FileNotFoundError()):
            self.assertEqual(app['software_volume'](5), '请用网页音量')

    def test_live_header(self):
        from tempfile import TemporaryDirectory
        with TemporaryDirectory() as temp:
            folder=Path(temp)
            file=folder/'Xvfb_screen0'
            file.write_bytes(bytes(131072))
            with app['open_frame'](folder) as frame:
                self.assertEqual(frame.read(100),bytes(100))
                with file.open('r+b',buffering=0) as writer:
                    writer.seek(3232)
                    writer.write(b'live')
                frame.seek(3232)
                self.assertEqual(frame.read(4),b'live')

    def test_rear_plane_unavailable(self):
        import contextlib
        with contextlib.ExitStack() as stack:
            with patch('runpy.run_path',return_value={'available':lambda:False}):
                self.assertIsNone(app['rear_plane'](stack))
            with patch('runpy.run_path',side_effect=FileNotFoundError()):
                self.assertIsNone(app['rear_plane'](stack))

    def test_two_planes(self):
        ui=app['overlays'](ImageFont.load_default())
        for fmt in ('BGRX','RGBX'):
            masks=(0xff0000,0xff00,0xff) if fmt=='BGRX' else (0xff,0xff00,0xff0000)
            head=[160,7,2,24,W,H-BAR,0,0,32,0,32,32,W*4,4,*masks,8,256,256,W,H-BAR,0,0,0]
            expected=Image.new('RGB',(W,H-BAR),(33,60,198))
            frame=io.BytesIO(struct.pack('>25I',*head)+bytes(3232-100)+expected.tobytes('raw',fmt))
            front=bytearray([255])*(W*H*4)
            rear=bytearray(W*H*4)
            view=app['Scanout'](front,frame,ui,rear)
            def check(kb):
                writes=view.refresh(ui[0],kb)
                top=Image.frombytes('RGBA',(H,W),bytes(front))
                back=Image.frombytes('RGBA',(H,W),bytes(rear),'raw','BGRA')
                self.assertEqual(Image.alpha_composite(back,top).tobytes(),app['compose'](expected,ui,kb))
                return writes
            check(0)
            self.assertEqual(check(0),0)
            self.assertEqual(check(1),W*app['KB']*4)
            y=H-BAR-1
            frame.seek(3232+4*W*y)
            frame.write(bytes((5,66,123,0)))
            expected.putpixel((0,y),(123,66,5) if fmt=='BGRX' else (5,66,123))
            self.assertEqual(check(2),W*app['KB']*4)
            self.assertEqual(check(0),W*app['KB']*4+4)
            for kb in (0,1,3,4):
                front[:]=bytes([221])*len(front)
                view.resume()
                self.assertEqual(check(kb),W*H*4)
                self.assertEqual(check(kb),0)

    def test_unchanged_web_plane(self):
        head=[160,7,2,24,W,H-BAR,0,0,32,0,32,32,W*4,4,0xff0000,0xff00,0xff,8,256,256,W,H-BAR,0,0,0]
        frame=io.BytesIO(struct.pack('>25I',*head)+bytes(3232-100)+bytes((H-BAR)*W*4))
        front=bytearray(W*H*4)
        rear=bytearray(len(front))
        ui=app['overlays'](ImageFont.load_default())
        watch=SimpleNamespace(unchanged=lambda:True,due=lambda now,force:True)
        view=app['Scanout'](front,frame,ui,rear)
        view.present(ui[0],0,watch,0,True)
        frame.seek(0)
        view.resume()
        self.assertEqual(view.present(ui[0],0,watch,1,True),len(front))
        self.assertEqual(frame.tell(),0)
        view.present(ui[0],1,watch,2,True)
        self.assertEqual(frame.tell(),0)
        view.present(ui[0],1,watch,3,False)
        self.assertLess(frame.tell(),len(frame.getbuffer()))
        view.present(ui[0],0,watch,4,True)
        self.assertEqual(frame.tell(),len(frame.getbuffer()))

    def test_regions(self):
        bands=app['dirty_bands']
        def rect(x,y,w,h):
            return struct.pack('=hhHH',x,y,w,h)
        self.assertEqual(bands(rect(0,31,1,2)+rect(1279,735,1,1)),{0,32,704})
        self.assertEqual(bands(rect(0,0,1280,736)),set(range(0,736,32)))
        for invalid in (b'',b'a',rect(-1,0,1,2),rect(0,735,1,2),rect(1280,0,1,1),
                        rect(0,9,0,3),rect(0,0,1,1)*1025):
            self.assertIsNone(bands(invalid))

    def test_region_recovery(self):
        watch=app['DamageWatch'].__new__(app['DamageWatch'])
        events=[]
        watch.client=SimpleNamespace(damage_subtract=lambda h:events.append(h),sync=lambda:None)
        watch.handle=4
        watch.pending=lambda:True
        watch.take=lambda:{0}
        watch.check_at=12
        for stamp in [10,10.25,10.75,11.9]:
            self.assertTrue(watch.due(stamp))
            self.assertEqual(watch.rows,{0})
        self.assertTrue(watch.due(12))
        self.assertIsNone(watch.rows)
        self.assertEqual(events,[4])
        self.assertEqual(watch.check_at,14)
        def fail():raise OSError()
        watch.take=fail
        self.assertTrue(watch.due(12.25))
        self.assertIsNone(watch.rows)
        self.assertIsNone(watch.take)
        self.assertEqual(events,[4,4])

    def test_scanout(self):
        head = [160, 7, 2, 24, W, H - BAR, 0, 0, 32, 0, 32, 32, W * 4, 4,
                0xff0000, 0xff00, 0xff, 8, 256, 256, W, H - BAR, 0, 0, 0]
        frame = io.BytesIO(struct.pack('>25I', *head)+bytes(3232-100)+bytes((H-BAR)*W*4))
        screen = bytearray(W*H*4)
        ui = app['overlays'](ImageFont.load_default())
        expected = Image.new('RGB', (W,H-BAR), 'black')
        view = app['Scanout'](screen, frame, ui)
        self.assertEqual(view.refresh(ui[0], 0), W*H*4)
        self.assertEqual(screen, app['compose'](expected, ui, 0))
        self.assertEqual(view.refresh(ui[0], 0), 0)
        for x,y in [(0,0), (640,31), (1279,32), (343,200), (1279,H-BAR-1)]:
            frame.seek(3232 + 4*(W*y+x))
            frame.write(bytes((10,201,77,0)))
            expected.putpixel((x,y),(77,201,10))
            self.assertEqual(view.refresh(ui[0], 0), 4)
        self.assertEqual(screen, app['compose'](expected, ui, 0))
        for kb,tiles in [(1,1),(2,1),(4,2),(3,1),(1,2),(0,1),(3,1),(0,1)]:
            self.assertEqual(view.refresh(ui[0], kb), W*app['KB']*4*tiles)
            self.assertEqual(screen, app['compose'](expected, ui, kb))
        frame.truncate(3240)
        with self.assertRaises(OSError):
            view.refresh(ui[0],0)


if __name__ == '__main__':
    unittest.main()
