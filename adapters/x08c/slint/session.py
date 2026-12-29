"""Local Slint session. Only opaque row handles cross the UI boundary."""
import concurrent.futures as futures
import contextlib, json, socket, threading, time

KINDS=('songs','albums','artists','playlists','recent','history','charts')
SEARCH=('mine','find','findAlbums','findLists')
ERROR={'unavailable':'该项目暂不可播放，请尝试其他歌曲','notAllowed':'当前账户无法播放此项目',
       'playback':'播放未能开始，请重试','login':'请先登录音乐账户','denied':'请检查音乐授权','subscription':'请检查订阅状态',
       'limited':'服务繁忙，请稍后再试','missing':'内容已更新，请刷新','network':'网络连接失败',
       'timeout':'请求超时，请重试','unsupported':'当前内容不支持此操作','starting':'正在准备播放'}

def checked(result):
    code=result.get('code')
    if code!='ok':raise ValueError(ERROR.get(code,'音乐暂不可用，请重试'))
    return result

def play_request(page,index):
    row=page['rows'][index]
    if not row.get('available'):raise ValueError('当前项目不可用')
    if row['type']!='songs':return dict(kind='all',ref=row['ref'])
    data=dict(kind='play',ref=row['ref'])
    after=[r['ref'] for r in page['rows'][index+1:] if r.get('available') and r['type']=='songs']
    if after:data['following']=after
    if page['more'] and page['query']['kind'] in ('songs','history','charts','find','mine','children'):
        data['source']=dict(page['query'],offset=page['more'])
    return data

class Session:
    def __init__(self,wire,music,keyboard,catalog=None):
        self.data=catalog
        self.binding=None
        self.wire,self.music,self.keyboard=wire,music,keyboard
        self.write=threading.Lock()
        self.end=threading.Event()
        self.held=threading.Event()
        self.wake=threading.Event()
        self.paused=threading.Event()
        self.revision=self.page_id=self.queue_id=0
        self.track=None
        self.switch_until=0.
        self.selecting=False
        self.gap_until=0.
        self.page=None
        self.stack=[]
        self.queue={}
        self.lanes={key:futures.ThreadPoolExecutor(max_workers=1) for key in
                    ('catalog','write','detail','queue','ime','covers')}
        self.slots=threading.BoundedSemaphore(32)

    def emit(self,**data):
        if self.end.is_set():return
        try:
            with self.write:
                self.wire.sendall(json.dumps(data,ensure_ascii=False,allow_nan=False,separators=(',',':')).encode()+b'\n')
        except OSError:self.end.set()

    def schedule(self,lane,fn,*args):
        if self.end.is_set():return
        if not self.slots.acquire(False):
            self.emit(error='请等待上一项操作完成')
            return
        def run():
            try:
                if not self.end.is_set():fn(*args)
            except ValueError as e:
                if lane not in ('detail','covers','ime'):
                    self.emit(error=str(e) if str(e) in ERROR.values() else '请求未完成，请刷新重试')
            except Exception:
                if lane not in ('detail','covers','ime'):self.emit(error='音乐服务暂不可用')
            finally:self.slots.release()
        self.lanes[lane].submit(run)

    @contextlib.contextmanager
    def focus(self):
        # The launcher already owns the panel. Wait for Slint to acknowledge
        # suspension before the official account window can draw or take input.
        self.held.clear()
        self.paused.set()
        try:
            self.emit(hold=True)
            if not self.held.wait(2):raise ValueError('无法交出屏幕')
            yield
        finally:
            self.emit(hold=False)
            self.paused.clear()

    def collect(self,args):
        return checked(self.music.call('music.collection',args))

    def reset(self):
        if self.data:self.data.request(None,op='clear')
        self.binding=None
        self.page_id+=1
        self.queue_id+=1
        self.page=None
        self.stack.clear()
        self.queue={}
        self.track=None
        self.switch_until=0.
        self.selecting=False
        self.gap_until=0.
        self.emit(clear=True)

    def load(self,query,revision,push=False):
        if revision!=self.revision:return
        self.emit(busy=True)
        try:
            result=(self.data.request(self.music,op='list',query=query) if self.data
                    else self.music.call('music.collection',query))
            if revision!=self.revision:return
            if result.get('code') in ('login','denied','subscription'):
                self.reset()
            checked(result)
            query={k:v for k,v in query.items() if k!='refresh'}
            if push and self.page:self.stack.append(self.page)
            if not push and not query.get('offset') and (not self.page or query!=self.page['query']):self.stack.clear()
            self.page_id+=1
            self.page=dict(query=query,rows=result.get('rows',[]),more=result.get('more',0),id=self.page_id)
            if self.data:
                self.page.update(origin=result['origin'],data_id=result['page'])
                self.data.request(None,op='keep',pages=[p['data_id'] for p in [*self.stack,self.page]])
            # Retain navigation metadata. Evict old cover bytes independently
            # of page depth so long browsing sessions still have a back path.
            if len(self.stack)>4:
                for row in self.stack[-5]['rows']:
                    if row.pop('cover',None):row['hasCover']=True
            self.show()
        finally:
            if revision==self.revision:self.emit(busy=False)

    def show(self):
        page=self.page
        self.emit(page=page,back=bool(self.stack))
        refs=list(dict.fromkeys(r['ref'] for r in page['rows'] if r.get('hasCover') and not r.get('cover')))
        batch=2 if self.data and self.data.direct else 6
        for i in range(0,len(refs),batch):self.schedule('covers',self.thumbs,page,refs[i:i+batch])

    def thumbs(self,page,refs):
        if self.page is not page:return
        for delay in (0,.35,.75):
            if self.end.wait(delay) or self.page is not page:return
            result=(self.data.request(self.music,op='thumbs',refs=refs) if self.data
                    else self.music.call('music.collection',dict(kind='thumbs',refs=refs)))
            if result.get('code') not in ('starting','limited'):break
        covers=checked(result).get('covers',{})
        if self.page is not page or not covers:return
        for r in page['rows']:
            if r['ref'] in covers:r['cover']=covers[r['ref']]
        self.emit(thumbs=covers,id=page['id'])

    def detail(self,track,kind,**fields):
        # A valid clock can arrive before the play writer releases its slot.
        # Retry only transient contention, never wait on a replaced track.
        args=dict(kind=kind,generation=track[1],**fields)
        for delay in (0,.1,.2,.4,.8):
            if self.end.wait(delay) or self.track!=track:return None
            result=self.music.call('music.collection',args)
            if self.track!=track:return None
            if result.get('code') not in ('limited','starting'):break
        return checked(result)

    def details(self,track):
        gen=track[1]
        with contextlib.suppress(ValueError):
            data=self.detail(track,'artwork')
            if data is None:return
            self.emit(art=data,generation=gen)
        offset=0
        while self.track==track and not self.end.is_set():
            data=self.detail(track,'lyrics',offset=offset)
            if data is None:return
            self.emit(lines=data.get('lines',[]),offset=offset,generation=gen)
            more=data.get('more',0)
            if more<=offset:break
            offset=more

    def queued(self,track,offset=None):
        if not track or track!=self.track:return
        req=dict(kind='queue',generation=track[1])
        if offset is not None:req.update(offset=offset)
        for attempt in range(4):
            if self.end.is_set() or self.track!=track:return
            result=self.music.call('music.collection',req)
            if result.get('code') not in ('limited','missing','starting'):break
            # An obsolete request must not occupy the only queue worker
            # through an entire retry delay after the next song has started.
            for _ in range(5*(attempt+1)):
                if self.end.wait(.05) or self.track!=track:return
        data=checked(result)
        if self.track!=track:return
        self.queue_id+=1
        data=dict(data)
        # MusicKit uses 1 for a single track and 2 for the whole queue.
        # The client uses the Music.app order (off, all, one).
        data['repeat']={0:0,1:2,2:1}.get(data.get('repeat'),0)
        rows=data.get('rows',[])
        start=rows[0].get('slot',0) if rows else 0
        self.queue=dict(data,id=self.queue_id,generation=track[1],offset=offset if offset is not None else start)
        self.emit(queue=self.queue)

    def buffering(self,status,now):
        # Chrome can publish Paused(new title, old time) and then Stopped
        # between two live generations. Keep the transport mounted during this
        # gap, but never let an old command operate on the incoming song.
        if (self.track and status.get('active') and status.get('status')=='Playing'
                and (status.get('playerId'),status.get('generation'))==self.track
                and now<self.switch_until):
            return True
        if not self.track or not status.get('active') or status.get('status')=='Playing':
            self.gap_until=0.
            if not self.track or not status.get('active') or status.get('generation')!=self.track[1]:
                self.switch_until=0.
            return False
        if status.get('status')=='Stopped':
            if not self.gap_until:self.gap_until=now+9
            return now<self.gap_until
        self.gap_until=0.
        return now<self.switch_until and (status.get('generation')!=self.track[1] or not status.get('position'))

    def poll(self):
        previous=None
        waiting=False
        clock_deadline=0.
        while not self.end.is_set():
            near_end=False
            try:
                status=self.music.call('music.status',{})
                length=status.get('length') or 0
                near_end=(status.get('status')=='Playing' and 32<length<604800
                          and 0<=length-(status.get('position') or 0)<=3)
                # Ignore the brief MSE sample with no finite clock. A real
                # unbounded stream is still presented after the grace period.
                now=time.monotonic()
                if status.get('status')=='Playing' and not status.get('length'):
                    if not clock_deadline:clock_deadline=now+.65
                    if now<clock_deadline:
                        self.end.wait(.08)
                        continue
                else:clock_deadline=0.
                pending=self.buffering(status,now)
                if waiting!=pending:
                    waiting=pending
                    self.emit(buffering=waiting)
                if pending:
                    self.end.wait(.12)
                    continue
                track=(status.get('playerId'),status['generation']) if status.get('generation') else None
                different=self.track!=track
                if different:
                    self.track=track
                    self.queue={}
                if different or status!=previous:
                    shown={k:status.get(k) for k in ('generation','ref','title','artist','volume',
                        'status','position','positionMs','length','canSeek','canNext','canPrevious','preview')}
                    binding=self.binding
                    if binding and shown.get('ref')==binding[0]:shown['ref']=binding[1]
                    self.emit(status=shown)
                    previous=status
                if different and track:
                    self.schedule('detail',self.details,track)
                    self.schedule('queue',self.queued,track)
            except (ValueError,OSError):pass
            self.wake.wait(.08 if self.selecting or self.switch_until>time.monotonic() or near_end else .25)
            self.wake.clear()

    def prime(self,page,revision):
        # Serialize with play. No setQueue, play command, or audio request.
        if self.end.is_set() or revision!=self.revision or self.page is not page:return
        self.emit(priming=True)
        try:
            result=self.data.request(self.music,op='prime',page=page['data_id'])
            if result.get('code') in ('login','denied','subscription'):
                self.reset()
            if revision==self.revision:checked(result)
        finally:
            self.emit(priming=False)

    def catalog(self,op,value,revision):
        if revision!=self.revision:return
        if op=='prime' and self.data:
            self.load(dict(kind='songs'),revision)
            page=self.page
            if revision==self.revision and page and page.get('origin') in ('cache','api') and page['rows']:
                self.schedule('write',self.prime,page,revision)
        elif op=='tab':self.load(dict(kind=KINDS[value]),revision)
        elif op=='search':
            term=value['term'].strip()
            if term:self.load(dict(kind=SEARCH[value['scope']],term=term),revision)
        elif op=='back' and self.stack:
            self.page_id+=1
            self.page=self.stack.pop()
            self.emit(busy=False)
            self.show()
        elif self.page:
            if op=='more' and self.page['more']:
                self.load(dict(self.page['query'],offset=self.page['more']),revision,True)
            elif op=='refresh':self.load(dict(self.page['query'],refresh=True),revision)
            elif op=='child':
                self.load(dict(kind='children',ref=value),revision,True)

    def action(self,op,val,track):
        if op=='account':
            if self.music.call('music.status',{}).get('status')=='Playing':
                self.emit(error='请先暂停播放，再切换账户')
                return
            self.revision+=1
            self.music.call('music.cancel',{})
            self.emit(busy=False)
            self.reset()
            self.music.call('music.browse',dict(page='library'))
            self.reset()
            return
        if op=='play':
            if track!=self.page_id:return
            revision=self.revision
            self.selecting=True
            self.wake.set()
            self.emit(working=True)
            try:
                if self.data:
                    bound=self.data.request(self.music,op='select',ref=val['ref'])
                    if track!=self.page_id or revision!=self.revision or self.end.is_set():return
                    if bound.get('code') in ('login','denied','subscription'):
                        self.reset()
                    command=checked(bound)['command']
                    if command.get('kind') not in ('all','play'):raise ValueError()
                    self.binding=(command['ref'],val['ref'])
                    val=command
                self.collect(val)
            finally:
                self.selecting=False
                self.emit(working=False)
                self.wake.set()
            return
        if track!=self.track or not track:return
        gen=track[1]
        if op in ('next','previous','jump') and not (op=='jump' and val['slot']==self.queue.get('position')):
            self.switch_until=time.monotonic()+9
            self.wake.set()
        if op=='jump':
            try:self.collect(dict(kind='jump',slot=val['slot'],ref=val['ref'],generation=gen))
            except ValueError:
                self.switch_until=0.
                raise
        elif op in ('repeat','shuffle'):
            target={0:0,1:2,2:1}[val] if op=='repeat' else val
            data=self.collect(dict(kind='mode',key=op,value=target,generation=gen))
            if track==self.track:
                if data.get(op)==target:self.emit(modes={op:val},generation=gen)
                self.schedule('queue',self.queued,track)
        elif op in ('toggle','next','previous','seek','volume'):
            args=dict(action=op)
            if op in ('seek','volume'):args['value']=val*(100 if op=='volume' else 1)
            if op=='toggle':self.switch_until=0.
            try:
                self.music.call('music.control',args)
                self.wake.set()
            except ValueError:
                self.switch_until=0.
                raise

    def compose(self,raw):
        self.emit(raw=raw,words=self.keyboard.call('ime.query',dict(raw=raw)) if raw else [])

    def commit(self,raw,index):
        choices=self.keyboard.call('ime.query',dict(raw=raw))
        if index not in range(len(choices)):return
        count=self.keyboard.call('ime.commit',dict(raw=raw,index=index))
        self.emit(raw=raw,word=choices[index],consumed=count)

    def route(self,op,v):
        if op=='held':self.held.set()
        elif self.paused.is_set():return
        elif op=='commit':self.schedule('ime',self.commit,v['raw'],v['index'])
        elif op=='ime':self.schedule('ime',self.compose,v)
        elif op=='cancel':
            self.revision+=1
            self.music.call('music.cancel',{})
            self.emit(busy=False)
        elif op in ('tab','back','search','more','refresh','child','prime'):
            self.revision+=1
            self.schedule('catalog',self.catalog,op,v,self.revision)
        elif op in ('pick','all'):
            page=self.page
            if not page or page['id']!=v['id']:return
            index=v['index']
            row=page['rows'][index]
            if row['type']!='songs' and op=='pick':self.route('child',row['ref'])
            else:
                request=dict(ref=row['ref']) if self.data else play_request(page,index)
                self.schedule('write',self.action,'play',request,self.page_id)
        elif op=='jump':
            q=self.queue
            if q and q['id']==v['id']:self.schedule('write',self.action,op,q['rows'][v['index']],self.track)
        elif op=='queue':self.schedule('queue',self.queued,self.track,v)
        elif op in ('toggle','next','previous','seek','volume','shuffle','repeat','account'):
            if op!='account' and (not self.track or self.track[1]!=v['generation']):return
            self.schedule('write',self.action,op,v.get('value'),self.track)

    def receive(self):
        with self.wire.makefile('rb') as stream:
            while not self.end.is_set():
                line=stream.readline(16385)
                if not line or len(line)>16384:break
                try:
                    op,v=json.loads(line)
                    self.route(op,v)
                except (KeyError,TypeError,IndexError,ValueError):
                    self.emit(error='内容已更新，请重新选择')
        self.end.set()

    def start(self):
        if self.data:self.emit(canPrime=True)
        for target in (self.poll,self.receive):
            threading.Thread(target=target,daemon=True).start()

    def close(self):
        self.end.set()
        self.wake.set()
        with contextlib.suppress(OSError):self.wire.shutdown(socket.SHUT_RDWR)
        self.wire.close()
        for lane in self.lanes.values():lane.shutdown(wait=False,cancel_futures=True)
        self.music.close()
        self.keyboard.close()
