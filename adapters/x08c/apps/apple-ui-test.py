"""Offline Pillow regressions for the installed Apple UI. No browser or media."""
from functools import lru_cache
from io import BytesIO
from pathlib import Path
import runpy
import unittest
from unittest.mock import patch

from PIL import Image, ImageChops, ImageFont

app=runpy.run_path(str(Path(__file__).resolve().with_name('apple-music')))
ui=app['player_module']()


@lru_cache(maxsize=12)
def face(size):
    for path in (app['FONT'],'/System/Library/Fonts/STHeiti Light.ttc'):
        if Path(path).is_file():
            return ImageFont.truetype(path,size,layout_engine=ImageFont.Layout.BASIC)
    return ImageFont.load_default(size=size)


class AppleUI(unittest.TestCase):
    def test_overlay_feedback(self):
        font=face(24)
        initial=app['toolbar'](font,'播放面板  ›')
        start,end,_=app['TOOLBAR'][1]
        # Even a very long message must leave exit and transport untouched.
        for text in ('网络已断开','Chromium · 本机运行','音量 100%','提示'*200):
            bar=app['toolbar'](font,text)
            self.assertEqual(bar.size,(1280,64))
            self.assertEqual(bar.info['x08_status'],text)
            x,y,right,bottom=ImageChops.difference(initial,bar).getbbox()
            self.assertTrue(start<=x<right<=end and 0<=y<bottom<=64)
        self.assertIs(app['_toolbar_base'](font),app['_toolbar_base'](font))
        self.assertEqual(initial.tobytes(),app['toolbar'](font,'播放面板  ›').tobytes())

    def test_options_and_loading(self):
        font=face(24)
        for layout in ('WEB_TOOLS','SEAT_TOOLS'):
            bar=app['strip']([app[layout]],font)
            for a,b,label in app[layout]:
                # Every action must have visible ink inside its touch cell.
                cell=bar.crop((a+4,6,b-4,58))
                self.assertGreater(max(cell.convert('L').getextrema()),110,label)
        a,b=[app['strip']([app['START_TOOLS']],font,label) for label in ('首页','搜索页')]
        x,_,right,_=ImageChops.difference(a,b).getbbox()
        self.assertTrue(450<=x<735<right<=1020)
        with patch.object(ui,'art',side_effect=AssertionError('loaded player during startup')):
            wait,top=app['loading_view']('正在打开…',font)
            retry,bar=app['loading_view']('浏览器没有响应，正在重新启动…',font)
        self.assertEqual(wait.size,(1280,736))
        self.assertEqual(top.tobytes(),bar.tobytes())
        self.assertEqual(len(top.crop((140,0,1280,64)).getcolors()),1)
        self.assertIsNotNone(ImageChops.difference(wait,retry).getbbox())

    def test_keyboard_targets(self):
        _,lower,upper=app['overlays'](face(24))
        for mode in (1,2,3,4):
            board=lower if mode%2 else upper
            self.assertEqual(board.size,(1280,320))
            top=app['key_top'](mode)
            for row,letters in enumerate(app['LOWER' if mode%2 else 'UPPER']):
                for col,label in enumerate(letters):
                    x=(col*1280+len(letters)-1)//len(letters)
                    y=row*64
                    self.assertEqual(app['key_at'](x,top+y,mode),label)
                    self.assertEqual(app['key_at'](x+52,top+y+32,mode),label)
                    self.assertGreater(board.crop((x+8,y+4,x+98,y+60)).convert('L').getextrema()[1],110)
        # Shift is persistent and visibly selected in both upper-case docks.
        self.assertNotEqual(lower.getpixel((30,280)),upper.getpixel((30,280)))
        self.assertEqual(lower.crop((154,256,1280,320)).tobytes(),upper.crop((154,256,1280,320)).tobytes())

    def test_visible_transport_targets(self):
        a=dict(ui.snapshot({}),status='Playing',length=100,pos=50,
               enabled={'PlayPause','Previous','Next','SetPosition'})
        diff=ImageChops.difference(ui.view(a,face,desktop=True),ui.art())
        # The entire visible control, plus padding around the glyph, must
        # stay inside its original touch target on this 1280 x 800 panel.
        targets=[('浏览',0,0,270,133),('后台播放',762,0,1015,133),
                 ('返回暮光',1016,0,1280,133)]
        for name,cx in ui.CONTROLS:
            w=70 if name=='播放 / 暂停' else 55
            targets.append((name,cx-w,495,cx+w+1,666))
        for name,x,y,right,bottom in targets:
            box=diff.crop((x,y,right,bottom)).getbbox()
            self.assertIsNotNone(box,name)
            self.assertTrue(box[0]>0 and box[2]<right-x,name)
            cx,cy=x+(box[0]+box[2])//2,y+(box[1]+box[3])//2
            for px,py in ((cx,cy),(cx-31,cy-31),(cx+32,cy+32)):
                self.assertEqual(ui.hit((px,py)),name)
        for percent in (0,50,100):
            cx=ui.METER[0]+ui._knob(dict(a,pos=percent))
            self.assertEqual(ui.hit((cx,399)),'定位')

    def test_metadata(self):
        state=dict(ui.snapshot({}),status='Playing',title='暮光 · Dawn '*24,
                   artist='演奏者'*80,album='远山'*120)
        initial=ui.metadata(state,face)
        x,y,right,bottom=ImageChops.difference(initial,ui.art().crop(ui.INFO)).getbbox()
        self.assertTrue(x>10 and y>4 and right<initial.width-12 and bottom<initial.height-4)
        # A long artist list must not push the whole album off-screen.
        self.assertNotEqual(initial.tobytes(),ui.metadata(dict(state,album='WW'*120),face).tobytes())
        self.assertEqual(ui.shorten('A · '+'W'*10,face(28),face(28).getlength('A · …')),'A…')

    def test_packaged_player(self):
        encoded=BytesIO()
        ui.draw_background().save(encoded,'JPEG',quality=93,optimize=True)
        encoded.seek(0)
        with Image.open(encoded) as jpeg:
            art=jpeg.convert('RGB')
        self.assertEqual(art.size,(1280,800))
        ui._meter_base.cache_clear()
        self.addCleanup(ui._meter_base.cache_clear)
        a=dict(ui.snapshot({}),status='Playing',title='山谷',artist='甲',album='傍晚',
               length=626,pos=0,enabled={'Previous','Next','PlayPause','SetPosition'})
        with patch.object(ui,'art',return_value=art):
            screen=ui.view(a,face,desktop=True)
            old=(a,'')
            for state,hint in ((dict(a,pos=1),''),(dict(a,pos=626),'音量 40%'),
                               (dict(a,status='Paused',pos=625,enabled={'PlayPause'}),''),
                               (dict(a,title='A'*240,album='一'*220,pos=8),'曲目已更新'),
                               (dict(a,length=0,enabled=set()),''),(None,'请先在网页播放'),(None,'')):
                for tile,x,y in ui.changes(old,state,face,hint):
                    screen.paste(tile,(x,y))
                self.assertIsNone(ImageChops.difference(screen,ui.view(state,face,hint,True)).getbbox())
                old=(state or ui.snapshot({}),hint)

    def test_tick_edges(self):
        # Exercise all positions near the rounded caps in both directions.
        x,y,_,_=ui.METER
        for enabled in ({'SetPosition'},set()):
            old=dict(ui.snapshot({}),length=626,pos=0,enabled=enabled)
            meter=ui.meter(old,face)
            positions=list(range(1,18))+list(range(610,627))
            for pos in positions+positions[::-1]+[0]:
                new=dict(old,pos=pos)
                for tile,left,top in ui.changes((old,''),new,face):
                    meter.paste(tile,(left-x,top-y))
                self.assertIsNone(ImageChops.difference(meter,ui.meter(new,face)).getbbox(),pos)
                old=new


if __name__=='__main__':
    unittest.main()
