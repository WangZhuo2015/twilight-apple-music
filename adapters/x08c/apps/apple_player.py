"""Touch transport and transient, local-only now playing view for the X08C."""
import math
import re
import unicodedata
from functools import lru_cache
from pathlib import Path
from PIL import Image, ImageDraw, ImageFont

PLAYER='org.mpris.MediaPlayer2.Player'
OBJECT='/org/mpris/MediaPlayer2'
ACTIONS={'上一首':'Previous','播放 / 暂停':'PlayPause','下一首':'Next'}
STATUS={'Playing':'播放中','Paused':'已暂停','Stopped':'尚未播放'}
CAPS={'Previous':'CanGoPrevious','Next':'CanGoNext','SetPosition':'CanSeek'}
SEEK=(571,376,1211,468)
METER=(568,377,1216,465)
CONTROLS=(('音量-',599),('上一首',727),('播放 / 暂停',891),('下一首',1055),('音量+',1183))
# The kiosk runs python -I as the music user. Keep the Twilight palette
# local so neither a working-directory import nor a sys.path change is needed.
BG, SURFACE, RAISED, DIVIDER = '#080F1D', '#101B2D', '#1B2B43', '#293D55'
WHITE, MUTED, MINT, ICE = '#F5F8FF', '#A1B4CD', '#91E6D2', '#A9CFFF'
PEACH, INK, PINK = '#FFC298', '#0A1A28', '#FF929E'

@lru_cache(maxsize=6)
def latin(size):
    path='/usr/share/fonts/opensans/OpenSans-SemiBold.ttf'
    if not Path(path).is_file():return None
    try:
        return ImageFont.truetype(path,size,layout_engine=ImageFont.Layout.BASIC)
    except OSError:
        return None


def plain(value):
    if not isinstance(value,str):return ''
    return ' '.join(''.join(c for c in value[:240] if not unicodedata.category(c).startswith('C')).split())

def snapshot(props):
    meta=props.get('Metadata') or {}
    artists=meta.get('xesam:artist') or []
    length=max(0,min(86400*7,int(meta.get('mpris:length',0))//1000000))
    pos=max(0,min(length,int(props.get('Position',0))//1000000))
    playback=props.get('PlaybackStatus')
    if playback not in STATUS:playback='Stopped'
    track=str(meta.get('mpris:trackid',''))
    if not re.fullmatch(r'/[A-Za-z0-9_]+(?:/[A-Za-z0-9_]+)*',track) or track.endswith('/NoTrack'):track=''
    caps=dict(CAPS,PlayPause='CanPause' if playback=='Playing' else 'CanPlay')
    enabled=frozenset(k for k,v in caps.items() if props.get('CanControl') and props.get(v)
                      and (k!='SetPosition' or (track and length)))
    return dict(title=plain(meta.get('xesam:title')),album=plain(meta.get('xesam:album')),
                artist=' · '.join(filter(None,map(plain,artists[:4]))) if isinstance(artists,(tuple,list)) else '',
                status=str(playback),length=length,pos=pos,track=track,enabled=enabled)

def same_track(a,b):
    return bool(a and b and all(a.get(k)==b.get(k) for k in ('track','service','title','artist','length')))

class Player:
    def __init__(self,path):
        self.path=path
        self.bus=self.name=None
    def close(self):
        bus,self.bus,self.name=self.bus,None,None
        if bus:
            try:bus.close()
            except Exception:pass

    def rpc(self,iface,method,signature='',args=()):
        return self.bus.call_blocking(self.name,OBJECT,iface,method,signature,args,timeout=.4)

    def read(self):
        try:
            if self.bus is None:
                import dbus
                self.bus=dbus.bus.BusConnection('unix:path='+str(self.path))
            if self.name is None:
                names=self.bus.call_blocking('org.freedesktop.DBus','/org/freedesktop/DBus',
                    'org.freedesktop.DBus','ListNames','',(),timeout=.4)
                players=[n for n in names if n.startswith('org.mpris.MediaPlayer2.')]
                if len(players)!=1:return None
                self.name=players[0]
            state=snapshot(self.rpc('org.freedesktop.DBus.Properties','GetAll','s',(PLAYER,)))
            state['service']=self.name
            return state
        except Exception:
            self.close()
            return None

    def send(self,title,shown=None,fraction=None):
        state=self.read()
        if not state:return '请先在网页播放'
        method='SetPosition' if fraction is not None else ACTIONS[title]
        if method not in state['enabled']:return '当前无法操作'
        if shown and any(shown[k]!=state[k] for k in ('track','service')):return '曲目已更新'
        if fraction is not None and shown and not same_track(shown,state):return '曲目已更新'
        try:
            if method=='SetPosition':
                target=round(max(0,min(1,fraction))*state['length']*1000000)
                self.rpc(PLAYER,method,'ox',(state['track'],target))
            else:
                self.rpc(PLAYER,method)
        except Exception:
            self.close()
            return '请用网页控制'
        return ''

def hit(point):
    x,y=point
    if y<133:
        if x<270:return '浏览'
        if x>1015:return '返回暮光'
        if 762<=x<1015:return '后台播放'
    if SEEK[0]<=x<=SEEK[2] and SEEK[1]<=y<=SEEK[3]:return '定位'
    if 495<=y<=665:
        for name,center in CONTROLS:
            if abs(center-x)<=(70 if center==891 else 55):return name
    return ''

@lru_cache(maxsize=1)
def art():
    try:
        with Image.open(Path(__file__).with_name('player-bg.jpg')) as source:
            if source.size==(1280,800):return source.convert('RGB')
    except OSError:pass
    return draw_background()

def sky(width,height,center):
    # Sample a small field once. The splash also uses it without decoding
    # the full player background during browser startup.
    field=Image.new('RGB',(80,50))
    def pixel(x,y):
        def glow(cx,cy,w,h):
            return math.exp(-((x-cx)/w)**2-((y-cy)/h)**2)
        blue=glow(center-13,21-.32*(x-center),21,11)
        rose=glow(center,31,21,11)
        horizon=glow(center,36+.04*(x-center),32,2.4)
        sea=glow(66,52,26,15)
        return (int(8+14*blue+72*rose+29*horizon+8*sea),
                int(15+51*blue+20*rose+15*horizon+15*sea),
                int(29+68*blue+32*rose+12*horizon+30*sea))
    field.putdata([pixel(x,y) for y in range(50) for x in range(80)])
    return field.resize((width,height),Image.Resampling.BICUBIC)


def _label():
    # A sunset reflected on water, printed on the centre of the record.
    label=Image.new('RGB',(320,320))
    d=ImageDraw.Draw(label)
    stops=[(0,(68,92,147)),(91,(227,130,151)),(153,(255,200,151)),
           (173,(251,144,135)),(220,(110,80,120)),(320,(26,44,73))]
    for (a,c),(b,k) in zip(stops,stops[1:]):
        for y in range(a,b):
            d.line((0,y,320,y),tuple(round(i+(j-i)*(y-a)/(b-a)) for i,j in zip(c,k)))
    d.ellipse((163,77,241,155),'#fff0c9')
    d.polygon([(0,169),(0,105),(41,123),(62,118),(99,143),(137,149),
               (179,162),(221,147),(261,150),(320,109),(320,169)],'#ac647c')
    d.polygon([(0,176),(0,123),(33,132),(71,159),(97,155),(142,169),
               (188,174),(242,162),(276,142),(320,135),(320,176)],'#513f67')
    for i,w in enumerate((38,24,33,17,21,12,17,8,6,9,4)):
        x=202+int(6*math.sin(i*2))
        d.line((x-w,178+i*5,x+w,178+i*5),'#ffce9d',2)
    d.polygon([(0,184),(55,195),(83,212),(119,218),(167,241),(226,245),
               (291,225),(320,205),(320,320),(0,320)],'#293654')
    d.polygon([(0,258),(98,261),(154,252),(199,254),(280,221),(320,216),
               (320,320),(0,320)],'#15243e')
    d.ellipse((144,144,176,176),INK,'#ffd1b5',3)
    return label


def draw_background():
    # pack.py bakes this into player-bg.jpg. Drawing the fallback is needed
    # only when the installed asset is missing. Never fetch mpris:artUrl.
    im=sky(1280,800,17)
    disc=Image.new('RGB',(940,940))
    d=ImageDraw.Draw(disc)
    def box(r):
        return (470-r,470-r,470+r,470+r)
    # Two diffuse reflections across the vinyl with fine concentric grooves.
    for angle in range(360):
        def highlight(deg,width):
            return math.exp(-(((angle-deg+180)%360-180)/width)**2)
        blue=highlight(226,19)+.35*highlight(74,11)
        red=highlight(39,20)+.4*highlight(259,8)
        light=(int(12+47*blue+85*red),int(18+70*blue+45*red),int(32+86*blue+50*red))
        d.pieslice(box(458),angle,angle+1,light)
    d=ImageDraw.Draw(disc,'RGBA')
    d.ellipse(box(457),outline=(169,207,255,98),width=4)
    for r in range(444,182,-5):
        opacity=int(39+13*math.sin(r/23))
        d.ellipse(box(r),outline=(148,175,213,opacity),width=2)
        d.ellipse(box(r-2),outline=(0,0,0,65),width=2)
    for r in (450,386,331,278,216,174,167):
        d.ellipse(box(r),outline=(0,8,23,135),width=5)
        d.ellipse(box(r-5),outline=(182,201,255,53),width=2)
    mask=Image.new('L',(320,320))
    ImageDraw.Draw(mask).ellipse((0,0,319,319),255)
    disc.paste(_label(),(310,310),mask)
    mask=Image.new('L',disc.size)
    ImageDraw.Draw(mask).ellipse(box(458),255)
    disc.putalpha(mask)
    icon=disc.resize((470,470),Image.Resampling.LANCZOS)
    im.paste(icon,(60,184),icon)
    return im


class Scrub:
    """Preview locally. Only the release may commit, for the original track."""
    def __init__(self):
        self.start=None

    def feed(self,sensor,report,x,y,state):
        if sensor.ignore:
            active=self.start is not None
            self.start=None
            return ('cancel',None) if active else None
        if report!=(0,0):return None
        if self.start and not same_track(self.start,state):self.start={}
        if sensor.down:
            if self.start is None and sensor.start and hit(sensor.start)=='定位':
                self.start=state or {}
            if self.start is not None:
                if not 0<=x<1280 or abs(y-399)>110:self.start={}
                if 'SetPosition' in self.start.get('enabled',()):
                    self.fraction=max(0,min(1,(x-578)/626))
                    return 'preview',dict(self.start,pos=int(self.start['length']*self.fraction))
        elif self.start is not None:
            shown,self.start=self.start,None
            if 'SetPosition' in shown.get('enabled',()):return 'commit',(shown,self.fraction)
            return 'cancel',None
        return None

def stamp(seconds):
    h,r=divmod(seconds,3600)
    m,s=divmod(r,60)
    return f'{h}:{m:02d}:{s:02d}' if h else f'{m}:{s:02d}'

@lru_cache(maxsize=2)
def _meter_base(length,face):
    # The track and duration remain unchanged throughout a drag. No song
    # titles, artwork, account data or playback history enter this cache.
    im=art().crop(METER)
    d=ImageDraw.Draw(im)
    d.rounded_rectangle((10,18,636,25),4,'#455670')
    if length:
        d.text((636,58),stamp(length),font=latin(23) or face(23),fill=MUTED,anchor='rm')
    else:
        d.text((10,58),'时长不可用',font=face(22),fill=MUTED,anchor='lm')
    return im

def _knob(state):
    return 10+round(state['pos']*626/state['length'])

def _fill(im,state,left=0,top=0):
    d=ImageDraw.Draw(im)
    x=_knob(state)
    if x>14:d.rounded_rectangle((10-left,18-top,x-left,25-top),4,PINK)
    if 'SetPosition' in state['enabled']:surface(im,x-left,22-top,20,20,WHITE)

def meter(state,face):
    im=_meter_base(state['length'],face).copy()
    if state['length']:
        _fill(im,state)
        ImageDraw.Draw(im).text((10,58),stamp(state['pos']),font=latin(23) or face(23),fill=WHITE,anchor='lm')
    return im

def _tick(previous,state,face):
    # A normal playback tick dirties only the elapsed timestamp and the
    # moving tip, including both round caps and the old/new seek handle.
    base=_meter_base(state['length'],face)
    x,y=METER[:2]
    a,b=_knob(previous),_knob(state)
    if a!=b:
        left=max(0,min(a,b)-10)
        im=base.crop((left,10,max(a,b)+11,32))
        _fill(im,state,left,10)
        yield im,x+left,y+10
    # Longest allowed timestamp is 168:00:00 at 23px. Keep the duration
    # outside this patch even on hour and minute boundaries.
    im=base.crop((0,35,164,base.height))
    ImageDraw.Draw(im).text((10,23),stamp(state['pos']),font=latin(23) or face(23),fill=WHITE,anchor='lm')
    yield im,x,y+35

def shorten(text,font,width):
    if font.getlength(text)<=width:return text
    # Long artist lists may contain up to four 240-character strings.
    # Avoid repeatedly measuring the whole list for a single-line label.
    lo,hi=0,min(32,len(text))
    while hi<len(text) and font.getlength(text[:hi]+'…')<=width:
        lo,hi=hi,min(hi*2,len(text))
    while hi>lo+1:
        mid=(lo+hi)//2
        if font.getlength(text[:mid]+'…')>width:hi=mid
        else:lo=mid
    return text[:lo].rstrip(' ·•、，,。:：–—-/（([')+'…'

@lru_cache(maxsize=24)
def _shape(w,h,r):
    # Reuse keycaps, pills and the seek thumb at native resolution.
    mask=Image.new('L',(w*3,h*3))
    d=ImageDraw.Draw(mask)
    bounds=(0,0,mask.width-1,mask.height-1)
    if w==h==r*2:d.ellipse(bounds,255)
    else:d.rounded_rectangle(bounds,r*3,255)
    return mask.resize((w,h),Image.Resampling.LANCZOS)


def surface(im,x,y,w,h,color,r=None):
    mask=_shape(w,h,h//2 if r is None else r)
    x,y=x-w//2,y-h//2
    im.paste(color,(x,y,x+w,y+h),mask)


@lru_cache(maxsize=48)
def symbol(name,size):
    """Small static masks shared by the browser and the full transport."""
    mask=Image.new('L',(192,192))
    d=ImageDraw.Draw(mask)
    def points(coords):
        return tuple(3*v for v in coords)
    def line(*coords,w=4):
        d.line(points(coords),255,3*w,joint='curve')
        for x,y in (coords[:2],coords[-2:]):
            r=3*w//2
            d.ellipse((3*x-r,3*y-r,3*x+r,3*y+r),255)
    def triangle(x,y,z):
        d.polygon(points((x,32-y,z,32,x,32+y)),255)
        line(x,32-y,z,32,x,32+y,x,32-y,w=5)
    if name in ('上一首','下一首'):
        triangle(12,18,43)
        line(51,14,51,50,w=7)
        if name=='上一首':mask=mask.transpose(Image.Transpose.FLIP_LEFT_RIGHT)
    elif name=='play':
        triangle(18,23,54)
    elif name=='pause':
        for x in (13,39):d.rounded_rectangle(points((x,9,x+12,55)),11,255)
    elif name=='播放 / 暂停':
        triangle(5,16,30)
        for x in (43,56):line(x,16,x,48,w=6)
    elif name in ('音量-','音量+'):
        d.polygon(points((5,24,16,24,32,11,32,53,16,40,5,40)),255)
        line(41,32,59,32)
        if name=='音量+':line(50,23,50,41)
    elif name in ('后退','前进'):
        line(39,12,19,32,39,52,w=5)
        if name=='前进':mask=mask.transpose(Image.Transpose.FLIP_LEFT_RIGHT)
    elif name=='刷新':
        d.arc(points((12,12,52,52)),0,315,255,14)
        line(49,8,49,20,37,20)
    elif name=='后台播放':
        d.rounded_rectangle(points((6,11,58,53)),23,outline=255,width=12)
        d.rounded_rectangle(points((30,29,50,45)),9,255)
    elif name=='退出音乐':
        line(31,9,14,9,14,55,31,55)
        line(28,32,56,32)
        line(45,21,56,32,45,43)
    elif name=='note':
        d.polygon(points((19,14,53,7,53,41,49,41,49,20,23,26,23,48,19,48)),255)
        for x,y in ((21,48),(51,41)):
            d.ellipse(points((x-16,y-7,x+2,y+7)),255)
    elif name=='keyboard':
        d.rounded_rectangle(points((4,12,60,52)),20,outline=255,width=11)
        for y in (23,32):
            for x in (15,26,37,48):
                d.rounded_rectangle(points((x-2,y-2,x+2,y+2)),2,255)
        line(21,42,43,42,w=3)
    elif name=='check':
        line(10,33,25,47,54,17,w=6)
    elif name in STATUS:
        heights={'Playing':(14,34,50,22,38,14),'Paused':(10,10,34,34,10,10),
                 'Stopped':(6,6,6,6,6,6)}
        for i,h in enumerate(heights[name]):
            line(7+i*10,32-h//2,7+i*10,32+h//2,w=6)
    else:raise ValueError(name)
    return mask.resize((size,size),Image.Resampling.LANCZOS)


def icon(im,x,y,name,size,color):
    mask=symbol(name,size)
    x,y=x-size//2,y-size//2
    im.paste(color,(x,y,x+size,y+size),mask)


def view(state,face,hint='',desktop=False):
    im=art().copy()
    d=ImageDraw.Draw(im)
    icon(im,69,69,'后退',38,WHITE)
    d.text((100,69),'返回浏览',font=face(27),fill=WHITE,anchor='lm')
    cx=510 if desktop else 640
    brand=latin(30) or face(30)
    x=cx-round((brand.getlength('Apple Music')+46)/2)
    icon(im,x+18,69,'note',40,PINK)
    d.text((x+46,69),'Apple Music',font=brand,fill=WHITE,anchor='lm')
    if desktop:
        surface(im,888,69,220,74,RAISED)
        icon(im,819,69,'后台播放',36,MINT)
        d.text((850,69),'后台播放',font=face(26),fill=MINT,anchor='lm')
    icon(im,1068,69,'退出音乐',35,MUTED)
    d.text((1100,69),'退出音乐',font=face(26),fill=WHITE,anchor='lm')
    for tile,x,y in changes(None,state,face,hint):
        im.paste(tile,(x,y))
    return im


# Each rectangle includes its own pristine background. In particular a shorter
# title, expired hint or missing media service must erase the preceding text.
BADGE=(560,158,826,224)
INFO=(550,224,1250,372)
BUTTONS=(544,480,1248,673)
HINT=(544,674,1236,751)

def changes(previous,current,face,hint='',*,preview=False,restore=False):
    old,old_hint=previous or (None,None)
    state=current or snapshot({})
    def changed(*keys):
        return old is None or any(old[k]!=state[k] for k in keys)
    if changed('status'):
        yield badge(state,face),*BADGE[:2]
    if changed('title','artist','album') or (old['status']=='Stopped')!=(state['status']=='Stopped'):
        yield metadata(state,face),*INFO[:2]
    if not preview:
        if restore or changed('length') or ('SetPosition' in old['enabled'])!=('SetPosition' in state['enabled']):
            yield meter(state,face),*METER[:2]
        elif state['length'] and changed('pos'):
            yield from _tick(old,state,face)
    if changed('status','enabled'):
        yield buttons(state,face),*BUTTONS[:2]
    if hint!=old_hint and (hint or old_hint):
        im=art().crop(HINT)
        if hint:
            f=face(26)
            color=MINT if hint.startswith('音量 ') else PEACH
            ImageDraw.Draw(im).text((347,34),shorten(hint,f,646),font=f,fill=color,anchor='mm')
        yield im,*HINT[:2]

def badge(state,face):
    im=art().crop(BADGE)
    status=state['status']
    color={'Playing':PINK,'Paused':PEACH,'Stopped':MUTED}[status]
    icon(im,39,38,status,46,color)
    ImageDraw.Draw(im).text((75,38),STATUS[status],font=face(23),fill=color,anchor='lm')
    return im


def metadata(state,face):
    im=art().crop(INFO)
    d=ImageDraw.Draw(im)
    stopped=state['status']=='Stopped'
    title=state['title'] or ('还没有选择歌曲' if stopped else 'Apple Music')
    f=face(44)
    if f.getlength(title)>630:f=face(36)
    d.text((26,39),shorten(title,f,630),font=f,fill=WHITE,anchor='lm',stroke_width=1)
    artist,album=state['artist'],state['album']
    f=face(28)
    # Reserve room for both fields, even if the artist list alone overflows.
    if artist and album:
        sep='  ·  '
        width=626-f.getlength(sep)
        left=max(width*.54,width-f.getlength(album))
        artist=shorten(artist,f,left)
        detail=artist+sep+shorten(album,f,width-f.getlength(artist))
    else:
        detail=shorten(artist or album,f,630)
        if not detail and stopped:detail='点「返回浏览」，在网页中选择歌曲'
    d.text((28,104),detail,font=f,fill=MUTED,anchor='lm')
    return im


def buttons(state,face):
    im=art().crop(BUTTONS)
    playing=state['status']=='Playing'
    y=90
    for label,center in CONTROLS:
        x=center-BUTTONS[0]
        enabled=label not in ACTIONS or ACTIONS[label] in state['enabled']
        ink=WHITE if enabled else '#64748A'
        if label=='播放 / 暂停':
            surface(im,x,y,132,132,PINK if enabled else DIVIDER)
            icon(im,x,y,'pause' if playing else 'play',68,INK if enabled else '#8291A7')
        elif label in ACTIONS:
            icon(im,x,y,label,60,ink)
        else:
            surface(im,x,y,82,82,RAISED)
            icon(im,x,y,label,46,ICE)
    return im


def update_key(state,hint):
    return tuple((k,v) for k,v in (state or {}).items() if k!='pos'),hint
