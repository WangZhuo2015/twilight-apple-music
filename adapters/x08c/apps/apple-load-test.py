"""Timing metrics for apple-public-test.py, on a new muted profile only.

An inherited anonymous pipe is private to the public page test. No port,
browser profile outside the test, login, request log or playback operation.
"""
import contextlib
import fcntl
import json
import os
import select
import subprocess
import time


# Read aggregate counters only. No changes to the document.
COUNTERS="""(() => {
 const nav=performance.getEntriesByType('navigation')[0];
 const assets=performance.getEntriesByType('resource');
 return [Math.round(performance.now()), Math.round(nav?.domContentLoadedEventEnd||0),
         Math.round(nav?.loadEventEnd||0), assets.length,
         assets.filter(r=>r.initiatorType==='script').length,
         document.images.length, Array.from(document.images).filter(x=>x.complete && x.naturalWidth).length,
         Math.round(assets.reduce((n,r)=>n+r.transferSize,0)/1024),
         document.getAnimations().filter(x=>x.playState==='running').length];
})()"""


class Load:
    def __init__(self):
        self.incoming=b''
        self.seq=0
        self.session=None
        self.fds=contextlib.ExitStack()

    def close(self):
        self.fds.close()

    def spawn(self,args,**opts):
        assert '--mute-audio' in args and '--autoplay-policy=user-gesture-required' in args
        assert args[-1].startswith('https://music.apple.com/') and '--remote-debugging-pipe' in args
        assert self.seq==0
        self.close()
        read,self.tx=os.pipe()
        self.rx,write=os.pipe()
        self.fds.callback(os.close,self.rx)
        self.fds.callback(os.close,self.tx)
        with contextlib.ExitStack() as tmp:
            tmp.callback(os.close,read)
            tmp.callback(os.close,write)
            r=fcntl.fcntl(read,fcntl.F_DUPFD_CLOEXEC,20)
            w=fcntl.fcntl(write,fcntl.F_DUPFD_CLOEXEC,20)
            tmp.callback(os.close,r)
            tmp.callback(os.close,w)
            def setup():
                os.dup2(r,3)
                os.dup2(w,4)
                os.close(r)
                os.close(w)
            self.started=time.monotonic()
            return subprocess.Popen(args,preexec_fn=setup,pass_fds=(3,4,r,w),**opts)

    def call(self,method,**params):
        self.seq+=1
        request=dict(id=self.seq,method=method,params=params)
        if self.session:request['sessionId']=self.session
        blob=json.dumps(request).encode()+b'\0'
        assert os.write(self.tx,blob)==len(blob)
        deadline=time.monotonic()+12
        while time.monotonic()<deadline:
            if not b'\0' in self.incoming:
                if not select.select([self.rx],[],[],max(0,deadline-time.monotonic()))[0]:break
                chunk=os.read(self.rx,65536)
                if not chunk:raise EOFError(method)
                self.incoming+=chunk
                if len(self.incoming)>1<<20:raise ValueError('oversized timing response')
                continue
            record,self.incoming=self.incoming.split(b'\0',1)
            msg=json.loads(record)
            if msg.get('id')==self.seq:
                if 'result' not in msg:raise ValueError(method)
                return msg['result']
        raise TimeoutError(method)

    def sample(self,seconds=34):
        deadline=self.started+seconds
        while time.monotonic()<deadline:
            pages=[t for t in self.call('Target.getTargets')['targetInfos']
                   if t['type']=='page' and t['url'].startswith('https://music.apple.com/')]
            if pages:break
            time.sleep(.15)
        else:raise TimeoutError('public page')
        assert len(pages)==1
        self.session=self.call('Target.attachToTarget',targetId=pages[0]['targetId'],flatten=True)['sessionId']
        self.call('Performance.enable')
        names=('TaskDuration','ScriptDuration','LayoutDuration','RecalcStyleDuration','ThreadTime')
        print('time_s task_script_layout_style_thread_ms nodes heap_MiB nav_dom_load_ms resources scripts images ready KiB animations sample_ms')
        count=0
        while time.monotonic()<deadline:
            start=time.monotonic()
            m={x['name']:x['value'] for x in self.call('Performance.getMetrics')['metrics']}
            data=self.call('Runtime.evaluate',expression=COUNTERS,returnByValue=True)['result'].get('value')
            if isinstance(data,list) and len(data)==9 and all(type(n) is int for n in data):
                print(round(start-self.started,2),*(round(1000*m[n]) for n in names),
                      int(m['Nodes']),round(m['JSHeapUsedSize']/1048576),*data,
                      round(1000*(time.monotonic()-start)),flush=True)
                count+=1
            time.sleep(max(.1,start+1.5-time.monotonic()))
        assert count>=4
        print('PASS aggregate public page timings',count,flush=True)
