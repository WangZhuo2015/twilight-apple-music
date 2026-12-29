"""Bounded IPC to the companion kiosk distributed with this release."""
import contextlib
import fcntl
import json
import os
from pathlib import Path
import re
import runpy
import secrets
import select
import signal
import socket
import stat
import subprocess
import tempfile
import threading
import time

DISPLAY = Path('/run/x08-display')
KIOSK = Path(__file__).resolve().parents[1]/'bin/apple-music'
if Path(__file__).name=='slint_service.py':
    KIOSK=Path(__file__).resolve().with_name('slint-kiosk')
_MODULE = KIOSK.with_name('apple_catalog.py')
if not _MODULE.is_file() and KIOSK.parent.parent != Path('/x08/twilight'):
    # The source tree is laid out differently from the signed overlay.
    _MODULE = KIOSK.parents[2]/'apps/apple_catalog.py'
    if not _MODULE.is_file():
        _MODULE = KIOSK.parents[1]/'apple_catalog.py'
_CATALOG = runpy.run_path(str(_MODULE))
PAGES = ('home', 'search', 'library', 'listen')
CAPS = ('PlayPause', 'Previous', 'Next', 'SetPosition')
IO_GRACE = .08
DRAIN_GRACE = .008
ERRORS = {11: '网络已断开，请先连接无线网络', 12: '音频设备暂不可用',
          13: '本机浏览器尚未就绪', 14: '音乐运行环境不可用', 15: '浏览器未能正常运行'}


def _idle():
    available = os.access(KIOSK, os.X_OK)
    return dict(available=available, active=False, title='', artist='', status='Stopped',
                position=0, length=0, volume=None, canPlay=False, canPause=False,
                canPrevious=False, canNext=False, canSeek=False,
                hint='' if available else '本机音乐组件尚未安装')


def _snapshot(packet):
    # Accept media fields only. A stopped browser can report the title of a
    # sign-in or search page, which must never appear in the desktop card.
    title, artist, status, flags, position, length, volume, generation, *extra = json.loads(packet)
    if not (isinstance(title, str) and isinstance(artist, str) and
            len(title) <= 240 and len(artist) <= 960 and
            status in ('Playing', 'Paused', 'Stopped') and
            isinstance(flags, list) and all(key in CAPS for key in flags) and
            type(position) is int and type(length) is int and 0 <= position <= length <= 604800 and
            (volume is None or type(volume) is int and 0 <= volume <= 100) and
            type(generation) is int and 0 <= generation < 2**53 and
            (not extra or (len(extra)==1 and type(extra[0]) is int and
                           extra[0]//1000==position and extra[0]<=length*1000))):
        raise ValueError()
    state = _idle()
    state.update(available=True, active=True, hint='')
    if status == 'Stopped':
        state['hint'] = '请在官方网页选择播放内容。'
    else:
        def clean(text):
            return re.sub(r'[\x00-\x1f\x7f\u202a-\u202e\u2066-\u2069\ud800-\udfff]', ' ', text).strip()
        state.update(title=clean(title), artist=clean(artist), status=status, position=position,
                     length=length, volume=volume, canSeek=bool(length and 'SetPosition' in flags),
                     canPause=status == 'Playing' and 'PlayPause' in flags,
                     canPlay=status == 'Paused' and 'PlayPause' in flags,
                     canPrevious='Previous' in flags, canNext='Next' in flags)
        if extra:
            state['positionMs'] = extra[0]
    return state, generation


def _spawn(page,grant=None):
    options={}
    if grant is not None:
        if (page!='home' or KIOSK.name!='slint-kiosk' or not re.fullmatch('[0-9a-f]{64}',grant)):
            raise ValueError('invalid grant')
        options['env']=dict(os.environ,TWILIGHT_GRANT=grant)
    channel, peer = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET)
    try:
        with peer:
            fd = peer.fileno()
            proc = subprocess.Popen([str(KIOSK), '--twilight', str(fd), page],
                                    pass_fds=(fd,), stdin=subprocess.DEVNULL, **options,
                                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return channel, proc
    except Exception:
        channel.close()
        raise


def _waiting(job, channel):
    # A packet can arrive immediately after send. Wait for readability
    # outside _io, then let the existing serialized drain route it by ID.
    # Retain a bounded wakeup for cancellation and concurrent readers.
    event = job['event']
    if not event.is_set():
        try:
            select.select([channel], [], [], IO_GRACE)
        except (OSError, ValueError):
            # A disconnect can finish this job and close its socket between
            # the event check and select. Never switch to a replacement fd.
            pass
    return not event.is_set()


def _evicted(before, after):
    """Return runs of pages that were resident before the browser launch."""
    start = None
    for i,(old,new) in enumerate(zip(before,after)):
        if old & 1 and not new & 1:
            if start is None:
                start = i
        elif start is not None:
            yield start, i-start
            start = None
    if start is not None:
        yield start, len(before)-start


def _warm_ui(channel, done):
    # X08C has no swap. Launching Chrome evicts parts of the UI libraries,
    # making the first scroll wait for many small, synchronous disk reads.
    # Sample only the page cache, then give a one-shot hint off the UI and
    # RPC threads. Leave reclaim, memory limits and free pages to the kernel.
    import ctypes
    import mmap
    base = Path('/x08/twilight-runtime/usr/lib/aarch64-linux-gnu')
    step = mmap.PAGESIZE
    def cached(f):
        with mmap.mmap(f.fileno(),0,access=mmap.ACCESS_COPY) as image:
            flags = bytearray((len(image)+step-1)//step)
            ptr = ctypes.c_char.from_buffer
            if ctypes.CDLL(None).mincore(ctypes.byref(ptr(image)),ctypes.c_size_t(len(image)),
                                         ctypes.byref(ptr(flags))):
                raise OSError()
            return flags
    try:
        with contextlib.ExitStack() as stack:
            files = {}
            libraries = ('libgdk-3','libgtk-3','libglib-2.0','libgio-2.0','libgobject-2.0',
                         'libX11','libcairo','libc','libstdc++','libjavascriptcoregtk-4.1',
                         'libwebkit2gtk-4.1')
            paths = [KIOSK.with_name('twilight')]
            paths.extend(p for p in base.iterdir() if p.name.partition('.so.')[0] in libraries)
            for p in paths:
                if not p.is_symlink() and p.is_file():
                    f = stack.enter_context(p.open('rb'))
                    files[f] = cached(f)
            # Wait out the initial Chrome allocation burst. On the
            # 1 GiB X08C, most UI pages are still cached until available
            # RAM falls below 400 MiB. Never delay a fast library reply.
            while not done.wait(.2):
                available = int(Path('/proc/meminfo').read_text().split('MemAvailable:')[1].split()[0])
                if channel.fileno()<0 or available<192*1024:
                    return
                if available<400*1024:
                    break
            else:
                return
            chunk = max(1,524288//step)
            credit = chunk
            for f, before in files.items():
                for start, count in _evicted(before, cached(f)):
                    while count:
                        if channel.fileno()<0 or done.is_set():
                            return
                        n = min(count,credit)
                        os.posix_fadvise(f.fileno(),start*step,n*step,os.POSIX_FADV_WILLNEED)
                        start += n
                        count -= n
                        credit -= n
                        if not credit:
                            if done.wait(.001):
                                return
                            credit = chunk
    except (AttributeError, OSError, ValueError, MemoryError, IndexError):
        return


class _Landing:
    """One private RAM-only first page, independent of the Chrome lifetime.

    Never serialise a player handle, library identifier or a search term into
    the preview. Reuse a random page tag only after the new player verifies
    the same ordered recordings. Normal status events don't carry this page.
    """
    profile = Path('/home/music/official')
    lifetime = 12 * 3600

    def __init__(self):
        self.epoch = 0
        self.clear()

    def clear(self):
        self.epoch += 1
        self.page = self.owner = self.edition = None
        self.handles = {}
        self.expires = 0

    def _owner(self):
        try:
            info = self.profile.lstat()
            if stat.S_ISDIR(info.st_mode) and stat.S_IMODE(info.st_mode)==0o700:
                return (info.st_dev, info.st_ino, info.st_uid)
        except OSError:
            pass
        return None

    def current(self):
        if self.page and (time.monotonic() >= self.expires or self._owner()!=self.owner):
            self.clear()
        if self.page:
            return dict(self.page, rows=[r.copy() for r in self.page['rows']])

    def accept(self, job, result):
        edition = result.pop('edition',None)
        code = result.get('code')
        region = result.get('region')
        if (code in ('login','denied','subscription') or
                (region and ((code=='ok' and not result.get('signed')) or
                             (self.page and region!=self.page['region'])))):
            self.clear()
            return
        if not job.get('landing') or code!='ok' or job.get('epoch')!=self.epoch:
            return
        rows = result.get('rows')
        owner = self._owner()
        if not (owner and edition and rows and region and result.get('signed')):
            self.clear()
            return
        same = (self.page and owner==self.owner and time.monotonic()<self.expires and
                self.edition==edition and len(rows)==len(self.page['rows']))
        tag = self.page['tag'] if same else secrets.token_hex(16)
        self.handles = {}
        cards = []
        for i, row in enumerate(rows):
            if same and not job.get('refresh') and row.get('hasCover') and not row.get('cover'):
                art = self.page['rows'][i].get('cover')
                if art:
                    row['cover'] = art
            card = row.copy()
            self.handles[card.pop('ref')] = card
            cards.append(card)
        self.page = dict(rows=cards, region=region, tag=tag)
        self.owner, self.edition = owner, edition
        self.expires = time.monotonic()+self.lifetime
        result['tag'] = tag

    def handoff(self, path):
        # One clean desktop restart only. The path is in root-owned tmpfs.
        # Keep the existing expiry and never retain live player references.
        page = self.current()
        if not page:
            return
        with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
            try:
                f.write(json.dumps([self.owner,self.expires,self.edition,page],
                                   ensure_ascii=False,allow_nan=False).encode())
                f.flush()
                os.replace(f.name,path)
            finally:
                Path(f.name).unlink(missing_ok=True)

    def resume(self, path):
        try:
            info = path.lstat()
            if (not stat.S_ISREG(info.st_mode) or info.st_uid!=os.geteuid() or
                    stat.S_IMODE(info.st_mode)!=0o600 or info.st_size>256*1024):
                return
            with path.open('rb') as f:
                owner,expiry,edition,page = json.load(f)
            if (self._owner()!=tuple(owner) or not time.monotonic()<expiry<=time.monotonic()+self.lifetime
                    or not re.fullmatch('[0-9a-f]{64}',edition) or not isinstance(page,dict)
                    or not re.fullmatch('[0-9a-f]{32}',page.get('tag',''))
                    or not isinstance(page.get('rows'),list) or not 1<=len(page['rows'])<=12
                    or not all(isinstance(r,dict) and r.get('type')=='songs' and 'ref' not in r
                               and 'id' not in r for r in page['rows'])):
                return
            self.page,self.owner,self.edition,self.expires = page,tuple(owner),edition,expiry
        except (ValueError,OSError,TypeError,RecursionError):
            pass
        finally:
            with contextlib.suppress(OSError):
                path.unlink(missing_ok=True)

    def covers(self, result):
        for handle, jpeg in result.get('covers',{}).items():
            card = self.handles.get(handle)
            if card and card.get('hasCover') and _CATALOG['COVER'].fullmatch(jpeg):
                card['cover'] = jpeg


class Music:
    def __init__(self, focus=contextlib.nullcontext, *, levels=None, handoff=None):
        self._landing = _Landing()
        self._handoff = handoff
        if handoff is not None:
            self._landing.resume(handoff)
        self._term = None
        self._levels = levels
        self._level_lock = threading.Lock()
        self._level = self._level_time = None
        self._focus = focus
        self._io = threading.Lock()
        self._guard = threading.Lock()
        self._closed = False
        self._cancel = None
        self._channel = self._proc = None
        self._state = _idle()
        self._generation = 0
        self._published = None
        self._native = False
        self._player_id = None
        self._serial = 0
        self._jobs = {}
        self._detail = None
        self._thumbs = None
        self._selection = None

    def _link_track(self):
        # On classical albums Chrome often reports the composer as artist.
        # Bind a successful MusicKit ID match to one MPRIS generation, never
        # to every track sharing the same title. Do not guess for playlists.
        choice = self._selection
        if not choice:
            return
        current = self._state
        if choice['generation'] is None:
            if time.monotonic() > choice['until']:
                self._selection = None
                return
            item = choice['item']
            if (current['status']=='Stopped' or not current['title'] or
                    current['title'][:110].strip().casefold()!=item['title'].casefold()):
                return
            # Wait for a finite clock before binding the selection. The first
            # MSE report can lack duration and has its own status generation.
            if item['duration'] and not choice['preview']:
                if not current['length'] or abs(current['length']-item['duration'])>2:
                    return
            choice['generation'] = self._generation
        if current['status']=='Stopped' or choice['generation']!=self._generation:
            self._selection = None
            return
        item = choice['item']
        current.update(ref=item['ref'], cover=item.get('cover',''), preview=choice['preview'],
                       artist=item['subtitle'] or current['artist'])

    def _finish(self, lane, result):
        job = self._jobs.pop(lane, None)
        if job:
            # A superseded success cannot seed a preview. A refusal still
            # revokes the old page, even if the user just left the shelf.
            if job['event'].is_set():
                self._landing.accept({},result)
                result = {'code':'cancelled'}
            else:
                self._landing.accept(job,result)
            if job['media'] and result.get('code')=='ok':
                self._selection = None
                cards = result.pop('rows',[])
                if (len(cards)==1 and cards[0]['type']=='songs' and cards[0]['ref']==job.get('pick')):
                    self._selection = dict(item=cards[0],preview=bool(result.get('preview')),
                                           generation=None,until=time.monotonic()+10)
                    self._link_track()
            job['result'] = result
            job['event'].set()
            if job['media'] and result.get('code')=='timeout':
                # Retire this exact session under the I/O lock. A late play
                # promise must not survive a timeout or stop a newer player.
                self._disconnect()

    def _end_detail(self, result):
        job, self._detail = self._detail, None
        if job:
            self._landing.accept({},result)
            job['result'] = result
            job['event'].set()

    def _end_thumbs(self, result):
        job, self._thumbs = self._thumbs, None
        if job:
            self._landing.accept({},result)
            self._landing.covers(result)
            job['result'] = result
            job['event'].set()

    def _disconnect(self):
        self._landing.handles.clear()
        self._end_thumbs({'code':'missing'})
        self._end_detail({'code':'missing'})
        self._finish('read', {'code':'network'})
        self._finish('queue', {'code':'network'})
        self._finish('write', {'code':'network'})
        self._selection = None
        self._native = False
        self._player_id = None
        if self._channel:
            self._channel.close()
            self._channel = None
        self._state = _idle()
        self._generation = 0

    def _reap(self, timeout):
        if self._proc is None:
            return 0
        try:
            code = self._proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            # The supervisor forwards SIGINT to its own music child and
            # restores the sound device permissions in its exit stack.
            self._proc.send_signal(signal.SIGINT)
            raise ValueError('音乐仍在退出，请稍后重试') from None
        self._proc = None
        return code

    def _send(self, packet):
        if self._channel.send(packet, socket.MSG_DONTWAIT) != len(packet):
            raise OSError()

    def _receive(self, timeout, *, library=False):
        if not select.select([self._channel], [], [], timeout)[0]:
            return None
        packet = self._channel.recv(_CATALOG['MAX_PACKET']+1 if self._native else 8193)
        if not packet:
            self._disconnect()
            return b'end'
        if packet in (b'ready', b'front', b'failed', b'changed', b'timeout', b'unsupported', b'cancelled', b'playing'):
            return packet
        if self._native and packet[:1] == b'D' and len(packet) <= _CATALOG['MAX_PACKET']:
            try:
                seq, result = json.loads(packet[1:])
                if type(seq) is not int:
                    raise ValueError()
                lane = next((key for key,job in self._jobs.items() if job['seq']==seq), None)
                if lane:
                    self._finish(lane, _CATALOG['safe_result'](result))
                elif self._detail and self._detail['seq'] == seq:
                    self._end_detail(_CATALOG['safe_result'](result,self._detail['kind']))
                elif self._thumbs and self._thumbs['seq'] == seq:
                    self._end_thumbs(_CATALOG['safe_result'](result,'thumbs'))
                if self._channel is None:
                    return b'end'
            except (ValueError, TypeError, RecursionError):
                raise OSError() from None
            return b'D'
        if len(packet) > 8192 or (packet[:1] not in (b'B', b'S', b'R') and
                                  not (library and packet[:1] == b'L')):
            raise OSError()
        try:
            self._state, self._generation = _snapshot(packet[1:])
        except (ValueError, TypeError, RecursionError):
            raise OSError() from None
        if self._native:
            self._state.update(native=True, playerId=self._player_id, hint='')
            queue = self._jobs.get('queue')
            if queue and (self._state['status']=='Stopped' or queue['generation'] != self._generation):
                self._finish('queue', {'code':'missing'})
            if self._detail and self._generation != self._detail['generation']:
                self._end_detail({'code':'missing'})
            if self._state['status'] != 'Stopped':
                self._state['generation'] = self._generation
            self._link_track()
        if packet[:1] == b'L' and self._state['status'] == 'Stopped':
            # A fixed flag, never the contents of a web page or an Apple error.
            self._state['libraryError'] = True
        return packet[:1]

    def _drain(self):
        for _ in range(16):
            if self._channel is None or self._receive(0) is None:
                break
        if self._proc is not None and self._proc.poll() is not None:
            self._proc = None
            self._disconnect()
        elif self._proc is None:
            self._state = _idle()

    def _view(self):
        state = self._state.copy()
        # Master volume exists before Chrome starts and while a new player
        # is replacing the old one. Do not tie hardware keys to a media clock.
        if self._levels is not None and state['available']:
            with self._level_lock:
                level = self._levels.status()
                if self._level != level:
                    self._level = level
                    self._level_time = time.monotonic_ns() // 1000
                state.update(volume=level, volumeAt=self._level_time)
        return state

    def _volume(self, action, value):
        if self._levels is None or not self._state['available']:
            raise ValueError('音乐音量暂不可用')
        # The volume module serializes physical and software key presses.
        # A relative tap must never start from the last rendered slider.
        try:
            if action == 'volume':
                self._levels.set_level(value)
            elif action == 'volumeUp':
                self._levels.increase()
            else:
                self._levels.decrease()
        except (ValueError, OSError):
            raise ValueError('音量调节失败，请重试') from None
        try:
            self._levels.save()
        except (ValueError, OSError):
            raise ValueError('音量已调节，重启后可能恢复原音量') from None
        return self._view()

    def _status(self, landing=False):
        # A query woken by select may already be draining the same media
        # packet. Give that short drain a chance to publish it, without
        # holding _guard or waiting on a browser handoff / transport RPC.
        if not self._io.acquire(timeout=DRAIN_GRACE):
            return self._view()
        try:
            with self._guard:
                try:
                    self._drain()
                except OSError:
                    self._disconnect()
                view = self._view()
                if landing and self._cancel is None and not view['active'] and view['available']:
                    cached = self._landing.current()
                    if cached:
                        view['landing'] = cached
                return view
        finally:
            self._io.release()

    def poll(self):
        if self._closed or self._cancel is not None:
            return None
        state = self._status()
        if state == self._published:
            return None
        self._published = state
        return state.copy()

    def _acquire(self, stack):
        stack.enter_context(self._focus())
        lock = stack.enter_context(DISPLAY.open('a+b'))
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise ValueError('屏幕正忙，请稍后重试') from None

    def _browse(self, page, cancel, stack):
        if self._native:
            if self._state['status']=='Playing':
                raise ValueError('请先暂停音乐，再打开账户')
            self._control('stop', None)
        # A cold kiosk renders into X11 while Tauri remains live and owns
        # the panel. Only grant it touch and display after a ready packet.
        granted = self._channel is not None
        if not granted:
            if page == 'resume':
                raise ValueError('网页已关闭，请重新打开音乐')
            self._reap(1)
            if cancel.is_set():
                return
            nonce=getattr(self,'grant_nonce',None)
            self._channel, self._proc = _spawn(page,nonce) if nonce else _spawn(page)
        elif page == 'library':
            # An existing tab can also take seconds to load the library.
            # Leave both planes with Tauri until the website is ready.
            granted = False
            self._send(b'plibrary')
        else:
            self._acquire(stack)
            self._send(b'f' + page.encode('ascii'))
        # B requires a fresh front acknowledgement. A library error (L)
        # can also finish before the browser gets either plane.
        front = sent = False
        deadline = time.monotonic() + 60
        while True:
            if cancel.is_set() and not sent:
                self._send(b'cancel')
                sent = True
                deadline = time.monotonic() + 8
            if (sent or not front) and time.monotonic() >= deadline:
                raise OSError()
            packet = self._receive(.1, library=page == 'library' and (not granted or front))
            if packet == b'ready':
                if sent:
                    continue
                if granted:
                    raise OSError()
                try:
                    self._acquire(stack)
                except ValueError:
                    self._disconnect()
                    self._reap(8)
                    raise
                if not cancel.is_set():
                    self._send(b'paint')
                    granted = True
            elif packet == b'front':
                if not granted:
                    raise OSError()
                front = True
            elif packet == b'L' or (packet == b'B' and front):
                if sent:
                    self._state.pop('libraryError', None)
                return
            elif packet == b'cancelled' and sent:
                return
            elif packet == b'playing':
                raise ValueError('请先暂停音乐，再打开资料库')
            elif packet == b'failed':
                raise ValueError('未能切换页面，请返回浏览重试')
            elif packet == b'end':
                code = self._reap(8)
                if code and not cancel.is_set():
                    raise ValueError(ERRORS.get(code, ERRORS[15]))
                return

    def _control(self, action, value):
        if action == 'stop':
            try:
                if self._channel:
                    self._send(b'x')
                if self._reap(10):
                    raise ValueError('音乐未能正常退出')
            finally:
                self._disconnect()
            return self._view()
        if self._channel is None:
            raise ValueError('请先选择歌曲')
        self._send(json.dumps([action, value, self._generation]).encode('ascii'))
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            packet = self._receive(max(0, deadline - time.monotonic()))
            if packet == b'R':
                return self._view()
            if packet == b'changed':
                raise ValueError('曲目已更新，请重试')
            if packet == b'timeout':
                raise ValueError('播放状态未确认，请先核对当前曲目')
            if packet == b'unsupported':
                raise ValueError('当前曲目不支持此操作')
            if packet == b'end':
                raise ValueError('音乐已退出')
        raise OSError()

    def _now_playing(self, clean):
        # A high resolution cover and lyrics are one-shot responses. They
        # never ride periodic status events or queue behind library paging.
        thumbs = clean['kind']=='thumbs'
        finish = self._end_thumbs if thumbs else self._end_detail
        # A reader can wake the artwork caller just before it releases I/O.
        # Let that short drain finish before issuing the follow-up lyrics
        # request. Never sleep with _guard held or wait for a network job.
        if not self._io.acquire(timeout=IO_GRACE):
            return {'code':'limited'}
        with self._guard:
            if self._closed or self._cancel is not None:
                self._io.release()
                return {'code':'limited'}
        try:
            self._drain()
            if (not self._native or self._channel is None or (not thumbs and (
                    not self._state['length'] or clean['generation'] != self._state.get('generation')))):
                return {'code':'missing'}
            if (self._thumbs if thumbs else self._detail) or 'write' in self._jobs:
                return {'code':'limited'}
            self._serial += 1
            job = dict(clean, seq=self._serial, event=threading.Event())
            if thumbs:
                self._thumbs = job
            else:
                self._detail = job
            channel = self._channel
            self._send(b'Q'+json.dumps([job['seq'],clean]).encode())
        except OSError:
            finish({'code':'network'})
            return {'code':'network'}
        finally:
            self._io.release()
        end = time.monotonic()+14
        while _waiting(job, channel):
            with self._io:
                if (self._thumbs if thumbs else self._detail) is not job:
                    break
                try:
                    self._drain()
                except OSError:
                    self._disconnect()
                if (self._thumbs if thumbs else self._detail) is job and time.monotonic() >= end:
                    finish({'code':'timeout'})
        return job.get('result',{'code':'missing'})

    def _collection(self, args):
        try:
            clean = _CATALOG['request'](args)
        except ValueError:
            raise ValueError('音乐请求参数无效') from None
        if clean['kind'] in _CATALOG['DETAILS'] or clean['kind']=='thumbs':
            return self._now_playing(clean)
        kind = clean['kind']
        # A live queue snapshot is local to MusicKit. It must not exhaust
        # its retries just because a network page is still in flight.
        lane = 'queue' if kind=='queue' else 'write' if kind in _CATALOG['WRITES'] else 'read'
        if not self._io.acquire(timeout=IO_GRACE):
            raise ValueError('音乐正在操作，请稍后重试')
        with self._guard:
            if self._closed or self._cancel is not None:
                self._io.release()
                raise ValueError('音乐正在操作，请稍后重试')
        try:
            self._drain()
            active = self._jobs.get(lane)
            if active and active['event'].is_set():
                self._finish(lane, {'code':'cancelled'})
            if lane=='queue' and ('write' in self._jobs or 'queue' in self._jobs):
                return {'code':'limited'}
            if lane in self._jobs:
                raise ValueError('请等待上一次音乐操作完成')
            if kind in _CATALOG['QUEUE'] and (not self._native or not self._channel or
                    clean['generation']!=self._state.get('generation')):
                return {'code':'missing'}
            if 'ref' in clean and not self._native:
                return {'code':'missing'}
            if lane=='write':
                self._finish('queue', {'code':'missing'})
            if self._channel and not self._native:
                if self._state['status']=='Playing':
                    raise ValueError('请先暂停网页播放，再打开资料库')
                self._control('stop', None)
            cold = not self._channel
            if cold:
                self._reap(2)
                self._channel, self._proc = _spawn('native')
                self._native = True
                self._player_id = secrets.token_hex(12)
            self._serial += 1
            job = self._jobs[lane] = dict(seq=self._serial, event=threading.Event(),
                                          epoch=self._landing.epoch, refresh=clean.get('refresh'),
                                          landing=kind=='songs' and not clean.get('offset'),
                                          generation=clean.get('generation'),
                                          pick=clean.get('ref') if kind in ('play','jump') else None,
                                          media=kind in _CATALOG['PLAYBACK'])
            channel = self._channel
            for packet in _CATALOG['packets'](self._serial,clean):
                self._send(packet)
        except (OSError, subprocess.SubprocessError):
            self._disconnect()
            raise ValueError('音乐连接已断开，请重试') from None
        finally:
            self._io.release()
        if cold and self._handoff is not None:
            with contextlib.suppress(RuntimeError):
                threading.Thread(target=_warm_ui,args=(channel,job['event']),daemon=True).start()
        # Keep MPRIS and system controls live while the library request waits
        # for the browser. Status polling can also deliver the matching reply.
        end = time.monotonic()+55
        while _waiting(job, channel):
            with self._io:
                if self._jobs.get(lane) is not job:
                    break
                try:
                    self._drain()
                except OSError:
                    self._disconnect()
                if time.monotonic() >= end and self._jobs.get(lane) is job:
                    self._finish(lane, {'code':'timeout'})
        return job.get('result', {'code':'cancelled'})

    def call(self, op, args):
        if not isinstance(args, dict):
            raise ValueError('音乐参数无效')
        with self._guard:
            if self._closed:
                raise ValueError('音乐服务已关闭')
            if op == 'music.collection' and args.get('kind')=='termPart':
                index,part=args.get('offset'),args.get('part')
                if type(index) is not int or not isinstance(part,str) or not part:
                    raise ValueError('搜索内容无效')
                if index==0:
                    self._term=secrets.token_hex(12),[]
                if (not self._term or index!=len(self._term[1]) or
                        (index and self._term[0]!=args.get('token'))):
                    raise ValueError('搜索内容已变化')
                self._term[1].append(part)
                return dict(token=self._term[0])
            if op == 'music.collection' and 'token' in args:
                if not self._term or args.get('token')!=self._term[0]:
                    raise ValueError('搜索内容已变化')
                args=dict(args)
                del args['token']
                term=''.join(self._term[1])
                self._term=None
                if args.get('term')=='':
                    args['term']=term
                elif isinstance(args.get('source'),dict) and args['source'].get('term')=='':
                    args['source']=dict(args['source'],term=term)
                else:
                    raise ValueError('搜索内容无效')
            if op == 'music.cancel' and not args:
                self._term=None
                if self._cancel is not None:
                    self._cancel.set()
                for lane in ('read','queue'):
                    job = self._jobs.get(lane)
                    if job:
                        job['event'].set()
                return {}
        if op == 'music.collection':
            return self._collection(args)
        if op == 'music.status':
            if not args:
                return self._status()
            if args.keys()=={'landing'} and args['landing'] is True:
                return self._status(landing=True)
        if op == 'music.browse' and args.keys() == {'page'} and args['page'] in (*PAGES, 'resume'):
            cancel = threading.Event()
        elif op == 'music.control':
            cancel = None
            action = args.get('action')
            value = args.get('value')
            if action in ('volume', 'seek'):
                limit = 100 if action == 'volume' else 1
                if (args.keys() != {'action', 'value'} or type(value) not in (int, float)
                        or not 0 <= value <= limit):
                    raise ValueError('音乐调节参数无效')
                if action == 'volume':
                    return self._volume(action, round(value))
            elif action in ('volumeUp', 'volumeDown') and args.keys() == {'action'}:
                return self._volume(action, None)
            elif args.keys() != {'action'} or action not in ('previous', 'next', 'toggle', 'stop'):
                raise ValueError('不支持此播放操作')
        else:
            raise ValueError('不支持此音乐操作')
        # Sample the target before waiting out a short status drain. Do not
        # hold _guard while waiting, or prevent the previous owner exiting.
        shown = self._generation
        if not self._io.acquire(timeout=IO_GRACE if cancel is None else DRAIN_GRACE):
            raise ValueError('音乐正在操作，请稍后重试')
        with self._guard:
            if self._closed:
                self._io.release()
                raise ValueError('音乐正在操作，请稍后重试')
            self._cancel = cancel
        try:
            self._drain()
            if cancel is not None:
                self._landing.clear()
                with contextlib.ExitStack() as stack:
                    try:
                        self._browse(args['page'], cancel, stack)
                    except OSError:
                        # Close the control channel while we still own the
                        # screen. The kiosk treats end-of-file as an exit.
                        self._disconnect()
                        self._reap(8)
                        raise
                return self._view()
            if shown != self._generation and action != 'stop':
                raise ValueError('曲目已更新，请重试')
            return self._control(action, value)
        except (OSError, subprocess.SubprocessError):
            self._disconnect()
            raise ValueError('音乐连接已断开，请重试') from None
        finally:
            with self._guard:
                self._cancel = None
                self._io.release()

    def close(self):
        with self._guard:
            self._closed = True
            if self._cancel is not None:
                self._cancel.set()
        with self._io:
            self._disconnect()
            if self._handoff is not None:
                with contextlib.suppress(OSError,ValueError,TypeError):
                    self._landing.handoff(self._handoff)
            try:
                self._reap(10)
            except (OSError, ValueError):
                pass
