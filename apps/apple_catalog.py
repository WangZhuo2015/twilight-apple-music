"""Local, fixed MusicKit operations for the X08C audio process.

The browser holds its existing authorization. The public login window never
uses this module. No port, HTTP listener, stored credentials, or arbitrary
browser operation is exposed to the desktop.
"""
import contextlib
from concurrent.futures import Future
import fcntl
import hashlib
import json
import os
from pathlib import Path
import queue
import re
import secrets
import select
import subprocess
import sys
import threading
import time
from urllib.parse import urlsplit

ORIGIN = 'https://music.apple.com'
START = ORIGIN + '/library/albums?l=zh-Hans'
SEARCH = ('find', 'findAlbums', 'findLists', 'mine')
LISTS = ('songs', 'albums', 'playlists', 'artists', 'recent', 'history', 'charts')
ITEMS = ('play', 'all', 'children')
QUEUE = ('queue', 'jump', 'mode')
PLAYBACK = ('play', 'all', 'jump')
WRITES = PLAYBACK + ('mode',)
DETAILS = ('artwork', 'lyrics')
MEDIA = ('songs', 'albums', 'playlists', 'artists')
CODES = ('ok', 'login', 'denied', 'subscription', 'limited', 'missing', 'network',
         'unavailable', 'notAllowed', 'unsupported', 'playback', 'starting', 'timeout')
MAX_PACKET = 112 * 1024
REF = re.compile('[0-9a-f]{24}')
IDENT = re.compile('[a-zA-Z0-9._-]{1,128}')
COVER = re.compile('data:image/jpeg;base64,/9j/[a-zA-Z0-9+/]{1,6460}={0,2}')
# Only the out-of-band thumbnail response can carry six gallery-size
# covers. Keep 12-item metadata pages and status events at their old limits.
TILE = re.compile('data:image/jpeg;base64,/9j/[a-zA-Z0-9+/]{1,14960}={0,2}')
JACKET = re.compile('data:image/jpeg;base64,/9j/[a-zA-Z0-9+/]{1,96000}={0,2}')
HEX = re.compile('[0-9a-fA-F]{6}')


def text(value, size):
    if not isinstance(value, str):
        return ''
    return ''.join(c for c in value[:size] if c.isprintable()).strip()


def packets(seq,request):
    # One private SOCK_SEQPACKET writer under the service I/O lock. Tag
    # fragments with the request ID so a broken transfer cannot be replayed.
    wire=json.dumps([seq,request],ensure_ascii=False).encode()
    if len(wire)<16384:
        yield b'Q'+wire
        return
    key=seq.to_bytes(8,'big')
    for i in range(0,len(wire),16000):
        yield (b'q' if i else b'PQ')+key+wire[i:i+16000]
    yield b'Q@'+key


def request(raw):
    if not isinstance(raw, dict):
        raise ValueError()
    kind = raw.get('kind')
    if kind in QUEUE:
        generation = raw.get('generation')
        if type(generation) is not int or not 0 < generation < 2**53:
            raise ValueError()
        out = dict(kind=kind,generation=generation)
        if kind=='mode':
            key,value = raw.get('key'),raw.get('value')
            if (key not in ('shuffle','repeat') or type(value) is not int or
                    not 0 <= value <= (1 if key=='shuffle' else 2)):
                raise ValueError()
            out.update(key=key,value=value)
        elif kind=='jump':
            slot,ref = raw.get('slot'),raw.get('ref')
            if (not isinstance(ref,str) or not REF.fullmatch(ref) or
                    type(slot) is not int or not 0 <= slot < 1000000):
                raise ValueError()
            out.update(slot=slot,ref=ref)
        elif 'offset' in raw:
            if type(raw['offset']) is not int or not 0 <= raw['offset'] < 1000000:
                raise ValueError()
            out['offset'] = raw['offset']
        if out.keys()!=raw.keys():
            raise ValueError()
        return out
    if kind == 'thumbs':
        refs = raw.get('refs')
        if (raw.keys() != {'kind','refs'} or not isinstance(refs,list) or
                not 1 <= len(refs) <= 6 or
                not all(isinstance(r,str) and REF.fullmatch(r) for r in refs) or
                len(set(refs)) != len(refs)):
            raise ValueError()
        return dict(kind=kind, refs=refs)
    if kind in DETAILS:
        generation = raw.get('generation')
        if kind == 'lyrics' and 'offset' in raw:
            offset = raw['offset']
            if type(offset) is not int or not 0 <= offset < 2**53:
                raise ValueError()
            raw = {k:v for k,v in raw.items() if k!='offset'}
            return dict(request(raw),offset=offset)
        if (raw.keys() != {'kind','generation'} or type(generation) is not int or
                not 0 < generation < 2**53):
            raise ValueError()
        return dict(kind=kind, generation=generation)
    if kind not in SEARCH + LISTS + ITEMS:
        raise ValueError()
    out = {'kind': kind}
    if kind in SEARCH:
        term = raw.get('term')
        term = text(term,len(term)) if isinstance(term,str) else None
        if not term or term != raw.get('term'):
            raise ValueError()
        out['term'] = term
    if kind in ITEMS:
        ref = raw.get('ref')
        if not isinstance(ref, str) or not REF.fullmatch(ref):
            raise ValueError()
        out['ref'] = ref
    if kind=='play' and 'following' in raw:
        refs = raw['following']
        # A playlist may legitimately contain the same recording twice.
        if (not isinstance(refs,list) or not 1<=len(refs)<=12 or
                not all(isinstance(r,str) and REF.fullmatch(r) for r in refs)):
            raise ValueError()
        out['following'] = refs
    if kind=='play' and 'source' in raw:
        source = raw['source']
        if (not isinstance(source,dict) or source.get('kind') not in
                ('songs','history','charts','find','mine','children') or
                'refresh' in source):
            raise ValueError()
        source = request(source)
        if not source.get('offset'):
            raise ValueError()
        out['source'] = source
    if kind not in ('play', 'all'):
        if raw.get('refresh') is True:
            out['refresh'] = True
        offset = raw.get('offset', 0)
        if type(offset) is not int or not 0 <= offset <= 1000000:
            raise ValueError()
        out['offset'] = offset
    if raw.keys() - out.keys():
        raise ValueError()
    return out


def integer(n, limit):
    return n if type(n) is int and 0 <= n <= limit else 0


def safe_result(value, detail=None):
    """Whitelist again on the Tauri side of the unprivileged boundary."""
    if not isinstance(value, dict) or value.get('code') not in CODES:
        return {'code': 'network'}
    result = {'code': value['code'], 'signed': value.get('signed') is True}
    region = value.get('region')
    if isinstance(region, str) and re.fullmatch('[a-z]{2}', region):
        result['region'] = region
    if (result['code'] == 'subscription' and result['signed'] and 'region' in result
            and type(value.get('subscriptionActive')) is bool):
        result['subscriptionActive'] = value['subscriptionActive']
    if result['code'] != 'ok':
        return result
    if detail == 'thumbs':
        covers = value.get('covers')
        if not isinstance(covers,dict) or len(covers)>6:
            return {'code':'missing'}
        result['covers'] = {k:v for k,v in covers.items() if isinstance(k,str) and
                            REF.fullmatch(k) and isinstance(v,str) and TILE.fullmatch(v)}
        return result
    if detail == 'artwork':
        if isinstance(value.get('jacket'),str) and JACKET.fullmatch(value['jacket']):
            result['jacket'] = value['jacket']
        elif value.get('retryJacket') is True:
            result['retryJacket'] = True
        tones = value.get('tones')
        if isinstance(tones,list) and len(tones)==3 and all(isinstance(v,str) and HEX.fullmatch(v) for v in tones):
            result['tones'] = tones
        if isinstance(value.get('hasLyrics'),bool):
            result['hasLyrics'] = value['hasLyrics']
        result['album'] = text(value.get('album'),110)
        return result
    if detail == 'lyrics':
        # No markup or URLs cross the playback boundary. Only a complete set
        # of timed lines or a plain transcript may reach the foreground app.
        lines = value.get('lines')
        if not result['signed'] or not isinstance(lines,list) or not lines:
            return {'code':'unavailable'}
        result['lines'] = []
        last = -1
        for line in lines:
            if not isinstance(line,list) or len(line)!=2:
                return {'code':'unavailable'}
            ms, body = line
            safe = text(body,len(body)) if isinstance(body,str) else None
            if (not safe or safe!=body or type(ms) is not int or not -1 <= ms <= 604800000 or
                    ms < last or (result['lines'] and (ms == -1) != (last == -1))):
                return {'code':'unavailable'}
            result['lines'].append([ms,safe])
            last = ms
        if type(value.get('more')) is int and 0 < value['more'] < 2**53:
            result['more'] = value['more']
        if len(json.dumps(result,ensure_ascii=False).encode()) > MAX_PACKET-2048:
            return {'code':'unavailable'}
        return result
    if 'preview' in value:
        result['preview'] = value['preview'] is True
    if 'position' in value and 'total' in value:
        position,total = value['position'], value['total']
        if type(position) is not int or type(total) is not int or not 0 <= position < total <= 1000000:
            return {'code':'missing'}
        result.update(position=position,total=total,extending=value.get('extending') is True,
                      stalled=value.get('stalled') is True)
        for mode,maximum in (('shuffle',1),('repeat',2)):
            v = value.get(mode)
            if type(v) is int and 0<=v<=maximum:
                result[mode]=v
    rows = value.get('rows')
    if not isinstance(rows, list):
        return result
    result.update(rows=[], more=integer(value.get('more'), 1000000))
    for r in rows[:12]:
        if not isinstance(r, dict) or not isinstance(r.get('ref'), str) or not REF.fullmatch(r['ref']):
            continue
        if r.get('type') not in MEDIA or not text(r.get('title'), 110):
            continue
        item = dict(ref=r['ref'], type=r['type'], title=text(r['title'], 110),
                    subtitle=text(r.get('subtitle'), 100), duration=integer(r.get('duration'), 604800),
                    available=r.get('available') is True)
        if isinstance(r.get('color'), str) and re.fullmatch('[0-9a-fA-F]{6}', r['color']):
            item['color'] = r['color']
        if isinstance(r.get('identity'),str) and re.fullmatch('[0-9a-f]{64}',r['identity']):
            item['identity']=r['identity']
        if r.get('hasCover') is True:
            item['hasCover'] = True
        if 'total' in result:
            if type(r.get('slot')) is not int or not 0<=r['slot']<result['total']:
                continue
            item['slot'] = r['slot']
        if isinstance(r.get('cover'), str) and COVER.fullmatch(r['cover']):
            item['cover'] = r['cover']
        result['rows'].append(item)
    edition = value.get('edition')
    if (result['signed'] and result.get('region') and result['rows'] and
            len(result['rows'])==len(rows) and all(r['type']=='songs' for r in result['rows']) and
            isinstance(edition,str) and re.fullmatch('[0-9a-f]{64}', edition)):
        result['edition'] = edition
    return result


# Map only the two inherited pipes in a fresh interpreter. Never use a
# preexec_fn in the multi-threaded audio process or expose a debugging port.
_LAUNCH = """import os,sys
for src,dst in zip(map(int,sys.argv[1:3]),(3,4)):
    os.dup2(src,dst)
    os.close(src)
os.execv(sys.argv[3],sys.argv[3:])
"""


class Library:
    def __init__(self):
        self.refs = {}
        self.tokens = {}
        self.art = {}
        self.cache = threading.Lock()
        self.attaching = threading.Lock()
        self.sequence = 0
        self.session = self.function = None
        self.pending = b''
        self.writing = threading.Lock()
        self.reading = threading.Lock()
        self.waiting = {}
        self.fds = contextlib.ExitStack()
        self.source = Path(__file__).with_name('apple_catalog.js').read_text()
        # Local wakeup only. A successful selection asks the seat to read
        # the actual MPRIS clock without waiting for the next periodic poll.
        self.activity, self._notify = os.pipe()
        self.fds.callback(os.close, self.activity)
        self.fds.callback(os.close, self._notify)
        os.set_blocking(self._notify, False)
        self.started = time.monotonic()
        self.closed = threading.Event()
        self.jobs = queue.Queue(1)
        self.worker = None
        self.writer = None
        self.mutating = threading.Lock()
        self.queue_reader = None
        self.queue_seq = None
        self.successor = None
        self.local_index = False
        self.reading_queue = threading.Lock()
        self.details = None
        self.thumbs = None

    def launch(self, command):
        if (command[0] != '/usr/bin/bwrap' or command[-1] != START or
                '--user-data-dir=/home/music/profile' not in command or
                any(x.startswith(('--no-sandbox','--remote-debugging','--proxy-')) for x in command)):
            raise ValueError('unexpected music launch')
        with contextlib.ExitStack() as stack:
            read, self.tx = os.pipe()
            self.fds.callback(os.close, self.tx)
            stack.callback(os.close, read)
            self.rx, write = os.pipe()
            self.fds.callback(os.close, self.rx)
            stack.callback(os.close, write)
            r = fcntl.fcntl(read, fcntl.F_DUPFD_CLOEXEC, 20)
            stack.callback(os.close, r)
            w = fcntl.fcntl(write, fcntl.F_DUPFD_CLOEXEC, 20)
            stack.callback(os.close, w)
            args = [sys.executable, '-IBc', _LAUNCH, str(r), str(w), *command[:-1],
                    '--remote-debugging-pipe', '--autoplay-policy=user-gesture-required', START]
            os.set_blocking(self.tx, False)
            self.started = time.monotonic()
            return subprocess.Popen(args, pass_fds=(r,w), start_new_session=True,
                                    stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                    stderr=subprocess.DEVNULL)

    def close(self):
        self.closed.set()
        for worker in (self.worker,self.writer,self.queue_reader,self.details,self.thumbs):
            if worker:
                worker.join(.7)
        self.fds.close()
        with self.cache:
            self.refs.clear()
            self.tokens.clear()
            self.art.clear()

    def _wait(self, writing, end):
        while not self.closed.is_set():
            left = end - time.monotonic()
            if left <= 0:
                raise TimeoutError()
            a,b,_ = select.select([] if writing else [self.rx], [self.tx] if writing else [],
                                  [], min(.18, left))
            if a or b:
                return
        raise OSError()

    def _receive_one(self, end):
        while b'\0' not in self.pending:
            self._wait(False, end)
            part = os.read(self.rx, 65536)
            if not part or len(self.pending) + len(part) > 512 * 1024:
                raise OSError()
            self.pending += part
        raw, self.pending = self.pending.split(b'\0', 1)
        reply = json.loads(raw)
        with self.writing:
            target = self.waiting.get(reply.get('id'))
        if target is not None and not target.done():
            target.set_result(reply)

    def _rpc(self, method, end, **params):
        # A catalogue read can spend seconds awaiting the network. Allow a
        # physical transport action to finish first on the same private pipe.
        # One writer per frame, one reader, never discard a colleague's reply.
        response = Future()
        ident = None
        try:
            with self.writing:
                self.sequence += 1
                ident = self.sequence
                self.waiting[ident] = response
                req = dict(id=ident, method=method, params=params)
                if self.session:
                    req['sessionId'] = self.session
                wire = memoryview(json.dumps(req, separators=(',',':')).encode() + b'\0')
                while wire:
                    self._wait(True, end)
                    n = os.write(self.tx, wire)
                    if not n:
                        raise OSError()
                    wire = wire[n:]
            while not response.done():
                if time.monotonic() >= end:
                    raise TimeoutError()
                if self.reading.acquire(timeout=.018):
                    try:
                        if not response.done():
                            self._receive_one(end)
                    finally:
                        self.reading.release()
            reply = response.result()
            if 'result' not in reply:
                raise ValueError()
            return reply['result']
        finally:
            with self.writing:
                self.waiting.pop(ident, None)

    def transport(self, action, value, current):
        # Internal only. The public request parser has no transport kind.
        # Reuse the existing function, never start a session to send a command.
        if not self.function or action not in ('seek', 'toggle', 'next', 'previous'):
            return b'unsupported'
        params = dict(kind='transport', action=action, value=value, title=current['title'],
                      duration=current['length'], playing=current['status']=='Playing')
        try:
            obj = self._rpc('Runtime.callFunctionOn', time.monotonic()+2.2, objectId=self.function,
                            functionDeclaration='function(request){return this(request)}',
                            arguments=[{'value':params}], userGesture=True, returnByValue=True,
                            awaitPromise=True, silent=True)
            code = obj['result']['value']['code']
        except (ValueError, OSError, KeyError, TypeError):
            return b'timeout'
        if code != 'ok':
            return b'changed' if code == 'missing' else b'unsupported'

    def _attach(self, end):
        if self.function:
            return True
        if not self.session:
            tabs = self._rpc('Target.getTargets', end)['targetInfos']
            targets = []
            for tab in tabs:
                if tab.get('type') != 'page':
                    continue
                parsed = urlsplit(tab['url'])
                if (parsed.scheme != 'https' or parsed.netloc != 'music.apple.com' or
                        not re.fullmatch('/(?:[a-z]{2}/)?library/albums/?', parsed.path)):
                    return False
                targets.append(tab['targetId'])
            if len(targets) != 1:
                return False
            self.session = self._rpc('Target.attachToTarget', end, targetId=targets[0],
                                     flatten=True)['sessionId']
        # Only the immutable bundled function is evaluated. The web UI
        # cannot supply a script or a browser method. Song IDs come from
        # prior responses and all parameters are passed separately by value.
        result = self._rpc('Runtime.evaluate', end, expression=self.source, silent=True)['result']
        if result.get('type') != 'function':
            return False
        self.function = result['objectId']
        return True

    def _read(self, args):
        playing = args['kind'] in PLAYBACK
        end = time.monotonic() + (32 if playing else 40)
        while not self.closed.is_set():
            now = time.monotonic()
            if now >= end:
                return {'code': 'timeout'}
            with self.attaching:
                function = self.function if self._attach(end) else None
            if not function:
                self.closed.wait(.25)
                continue
            # During cold startup MusicKit can expose a guest storefront
            # before restoring its session. Poll readiness, not the API.
            payload = dict(args, restoring=not playing and now-self.started < 17)
            try:
                obj = self._rpc('Runtime.callFunctionOn', end, objectId=function,
                                functionDeclaration='function(request){return this(request)}',
                                arguments=[{'value': payload}], userGesture=playing,
                                returnByValue=True, awaitPromise=True, silent=True)
            except ValueError:
                with self.attaching:
                    if self.function == function:
                        self.function = None
                if playing:
                    return {'code': 'playback'}
                self.closed.wait(.35)
                continue
            result = obj.get('result',{}).get('value')
            if not isinstance(result, dict):
                return {'code': 'network'}
            if result.get('code') == 'starting':
                self.closed.wait(.35)
                continue
            return result
        raise OSError()

    def run(self, raw, expected=None, queue_seq=None):
        return self._run(request(raw), expected, queue_seq)

    def _run(self, args, expected, queue_seq):
        if args['kind'] in QUEUE:
            if not expected:
                return {'code':'missing'}
            args.update(expected)
        # Freeze all handles together, including the verified playback label.
        # A refresh may replace or evict a card while MusicKit is responding.
        with self.cache:
            if self.closed.is_set() or (queue_seq is not None and queue_seq != self.queue_seq):
                return {'code':'missing'}
            card = self._resolve(args)
            if card is None:
                return {'code':'missing'}
        value = self._read(args)
        with self.cache:
            # An old queue snapshot may arrive after a new selection. Never
            # let its rows overwrite the new player's cards or cover cache.
            if self.closed.is_set() or (queue_seq is not None and queue_seq != self.queue_seq):
                return {'code':'missing'}
            return self._result(args, value, card)

    def _resolve(self, args):
        card = {}
        ref = args.pop('ref', None)
        if ref:
            if ref not in self.refs:
                return None
            args['item'] = self.refs[ref][0]
            card = dict(self.refs[ref][1], cover=self.art.get(ref))
        if 'following' in args:
            following = []
            for r in args['following']:
                entry = self.refs.get(r)
                if not entry or entry[1]['type']!='songs':
                    return None
                if entry[1]['available']:
                    following.append(entry[0])
            args['following'] = following
        source = args.get('source')
        if source and source['kind']=='children':
            parent = self.refs.get(source.pop('ref'))
            if not parent or parent[1]['type'] not in ('albums','playlists'):
                return None
            source['item'] = parent[0]
        return card

    def _result(self, args, value, card):
        if args['kind'] in ('play','jump') and value.get('code') == 'ok':
            # Only our cached, sanitized selection may label a verified play.
            # MusicKit has compared the requested and playing IDs by now.
            value['rows'] = [card]
        elif args['kind'] == 'all':
            value.pop('rows', None)
        elif isinstance(value.get('rows'), list):
            for row in value['rows'][:12]:
                if not isinstance(row, dict):
                    continue
                row.pop('ref', None)
                row.pop('identity', None)
                kind = row.get('type')
                if not isinstance(kind, str) or kind.removeprefix('library-') not in MEDIA:
                    continue
                if not all(isinstance(s, str) and (not s or (IDENT.fullmatch(s) and s not in ('.','..')))
                           for s in (row.get('id'), row.get('catalogId', ''))) or not row['id']:
                    continue
                # Reuse a handle for the same recording within this browser
                # session, including after returning from the clock.
                if self.local_index and args['kind'] not in QUEUE:
                    row['identity']=hashlib.sha256((kind+'/'+row['id']).encode()).hexdigest()
                key = (kind, row['id'])
                token = self.tokens.get(key) or secrets.token_hex(12)
                row['ref'] = token
                row['type'] = kind.removeprefix('library-')
                clean = safe_result({'code':'ok','rows':[row]})['rows']
                if not clean:
                    continue
                card = clean[0]
                if args.get('refresh') or not row.get('hasCover'):
                    self.art.pop(token,None)
                if 'cover' in card:
                    self.art.pop(token, None)
                    self.art[token] = card.pop('cover')
                    if len(self.art)>128:
                        self.art.pop(next(iter(self.art)),None)
                self.refs.pop(token, None)
                self.tokens[key] = token
                self.refs[token] = (dict(id=row['id'], type=kind, catalogId=row.get('catalogId',''),
                                         duration=card['duration']), card)
                while len(self.refs)>2048:
                    expired = next(iter(self.refs))
                    old = self.refs.pop(expired)[0]
                    self.tokens.pop((old['type'],old['id']),None)
                    self.art.pop(expired,None)
        clean = safe_result(value)
        clean.pop('edition',None)
        # A hint can suppress a stale media clock, never supply a title,
        # duration or command target. Keep it across queue pagination only.
        if args['kind']=='queue' and clean.get('code')=='ok':
            position = clean.get('position')
            if position is not None and not clean.get('shuffle') and not clean.get('repeat'):
                for row in clean.get('rows',()):
                    if row.get('slot')==position+1 and row['duration']>32:
                        self.successor = (args['generation'],row['title'],row['duration'])
                        break
            else:
                self.successor = None
        # A fresh library read must prove the entire ordered batch, including
        # different recordings with identical display metadata. The old page
        # never supplies a usable player handle or a catalog identifier.
        if (args['kind']=='songs' and not args.get('offset') and clean.get('signed') and
                clean.get('region') and clean.get('rows') and len(clean['rows'])==len(value['rows'])):
            tracks = [self.refs[r['ref']][0] for r in clean['rows']]
            if all(t['type']=='library-songs' for t in tracks):
                raw = json.dumps([clean['region'], tracks], sort_keys=True, separators=(',',':')).encode()
                clean['edition'] = hashlib.sha256(raw).hexdigest()
        return clean

    def _detail(self, channel, ident, params):
        try:
            # Use a live session only. A visible batch of thumbnails must not
            # delay catalogue reads or playback, even on a slow CDN.
            refs = params.pop('refs',None)
            if refs:
                with self.cache:
                    params['items'] = [self.refs[r][0] for r in refs]
            result = self._rpc('Runtime.callFunctionOn', time.monotonic()+12, objectId=self.function,
                               functionDeclaration='function(request){return this(request)}',
                               arguments=[{'value':params}], userGesture=False, returnByValue=True,
                               awaitPromise=True, silent=True)
            value = result['result']['value']
            if refs and isinstance(value,dict) and value.get('code')=='ok':
                images = value.get('covers')
                if not isinstance(images,list) or len(images)!=len(refs):
                    raise ValueError()
                value['covers'] = dict(zip(refs,images))
            answer = safe_result(value, params['kind'])
            if refs:
                covers = answer.get('covers',{})
                with self.cache:
                    for ref,item in zip(refs,params['items']):
                        if ref in covers and ref in self.refs and self.refs[ref][0] is item:
                            self.art[ref] = covers[ref]
                            if len(self.art)>128:
                                self.art.pop(next(iter(self.art)),None)
        except (OSError, ValueError, KeyError, TypeError, RecursionError):
            answer = {'code':'network'}
        if not self.closed.is_set():
            with contextlib.suppress(OSError):
                self._answer(channel,ident,answer)

    def fragment(self,packet):
        if packet.startswith(b'PQ'):
            self.parts=packet[2:10],bytearray(packet[10:])
        elif not getattr(self,'parts',None) or packet[1:9]!=self.parts[0]:
            raise ValueError('out of order')
        else:
            self.parts[1].extend(packet[9:])

    def submit(self, channel, packet, current=None, generation=None):
        if isinstance(packet,bytes) and packet.startswith(b'@'):
            parts,self.parts=getattr(self,'parts',None),None
            if not parts or packet[1:]!=parts[0]:
                raise ValueError('incomplete query')
            ident,raw=json.loads(parts[1])
            if ident!=int.from_bytes(parts[0],'big'):
                raise ValueError('query changed')
        else:
            ident, raw = json.loads(packet)
        if type(ident) is not int or not 0 < ident < 2**53:
            raise ValueError()
        args = request(raw)
        expected = None
        if args['kind'] in QUEUE:
            if (not self.function or args['generation']!=generation or not current or
                    current['status']=='Stopped' or not 0 < current['length'] < 604800):
                self._answer(channel,ident,{'code':'missing'})
                return
            expected = dict(title=current['title'],duration=current['length'])
        if args['kind']=='thumbs':
            with self.cache:
                known = all(r in self.refs for r in args['refs'])
            if not self.function or not known:
                self._answer(channel,ident,{'code':'missing'})
            elif self.thumbs and self.thumbs.is_alive():
                self._answer(channel,ident,{'code':'limited'})
            else:
                self.thumbs = threading.Thread(target=self._detail,args=(channel,ident,args),daemon=True)
                self.thumbs.start()
            return
        if args['kind'] in DETAILS:
            if (not self.function or args['generation'] != generation or not current or
                    current['status'] == 'Stopped' or not 0 < current['length'] < 604800):
                self._answer(channel,ident,{'code':'missing'})
            elif self.details and self.details.is_alive():
                self._answer(channel,ident,{'code':'limited'})
            else:
                params = dict(args,title=current['title'],duration=current['length'])
                self.details = threading.Thread(target=self._detail,args=(channel,ident,params),daemon=True)
                self.details.start()
            return
        if args['kind'] in WRITES or args['kind']=='queue':
            # Two bounded, on-demand operations on the same private pipe.
            # Queue snapshots never wait behind a page or hold the write lock.
            snapshot = args['kind']=='queue'
            slot = self.reading_queue if snapshot else self.mutating
            if (snapshot and self.mutating.locked()) or not slot.acquire(blocking=False):
                self._answer(channel, ident, {'code':'limited'})
                return
            with self.cache:
                self.queue_seq = ident if snapshot else None
                if not snapshot or args.get('offset') is None:
                    self.successor = None
            worker = threading.Thread(target=self._execute,
                args=(channel,ident,args,expected,slot),daemon=True)
            if snapshot:
                self.queue_reader = worker
            else:
                self.writer = worker
            try:
                worker.start()
            except RuntimeError:
                slot.release()
                if snapshot:
                    self.queue_reader = None
                else:
                    self.writer = None
                self._answer(channel,ident,{'code':'limited'})
                return
            return args['kind'] in PLAYBACK
        if not self.worker:
            self.worker = threading.Thread(target=self._serve, args=(channel,), daemon=True)
            self.worker.start()
        try:
            self.jobs.put_nowait((ident, args, expected))
        except queue.Full:
            self._answer(channel, ident, {'code': 'limited'})

    def _answer(self, channel, ident, response):
        wire = b'D' + json.dumps([ident, response], ensure_ascii=False, separators=(',',':')).encode()
        if len(wire) > MAX_PACKET:
            raise ValueError()
        channel.sendall(wire)

    def _execute(self, channel, ident, args, expected, slot=None):
        try:
            # submit already validated this private copy at the process boundary.
            result = self._run(args,expected,ident if slot is self.reading_queue else None)
        except TimeoutError:
            result = {'code': 'timeout'}
        except (OSError, ValueError, KeyError, TypeError, RecursionError):
            result = {'code': 'network'}
        finally:
            if slot is not None:
                slot.release()
        if not self.closed.is_set():
            if args['kind'] in PLAYBACK and result['code']=='ok':
                with contextlib.suppress(OSError):
                    os.write(self._notify,b'1')
            with contextlib.suppress(OSError, ValueError):
                self._answer(channel, ident, result)

    def _serve(self, channel):
        while not self.closed.is_set():
            try:
                ident, args, expected = self.jobs.get(timeout=.2)
            except queue.Empty:
                continue
            self._execute(channel,ident,args,expected)
