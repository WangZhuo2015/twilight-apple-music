"""Short-lived, device-local MusicKit consent. Never reads a browser profile."""
import contextlib
import http.client
import http.server
import json
import os
import re
import secrets
import stat
import tempfile
import threading
from pathlib import Path

from catalog_pipe import credentials

HOST = '127.0.0.1'
PORT = 43921
ORIGIN = f'http://{HOST}:{PORT}'
MAX = 16384

PAGE = """<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>暮光音乐 · Apple Music 授权</title>
<style>body{background:#17151c;color:white;font:22px sans-serif;margin:12vh 9vw}
p{color:#d4cfd7;line-height:1.65}button{font:inherit;background:#c5214c;color:white;
padding:16px 32px;border-radius:32px;border:0}button:disabled{opacity:.6}</style>
<h1>连接 Apple Music</h1><p>授权后，这台音响可以直接读取你的资料库。<br>
请只在 Apple 的界面中确认账户。</p><button disabled id="connect">授权此设备</button>
<p id="status">正在加载 MusicKit…</p>
<script>
const secret=location.hash.slice(1);
history.replaceState(null,'','/');
const button=document.querySelector('#connect'), msg=document.querySelector('#status');
async function post(path,value){
 const r=await fetch(path,{method:'POST',cache:'no-store',credentials:'omit',redirect:'error',
 headers:{'Content-Type':'application/json','X-Grant':secret},body:JSON.stringify(value)});
 if(!r.ok) throw Error();
 return r.json();
}
document.addEventListener('musickitloaded',async()=>{
 try {
  const config=await post('/start',{});
  const kit=await MusicKit.configure({developerToken:config.developerToken,
    app:{name:'Twilight Music',build:'1.0'}});
  button.disabled=false; msg.textContent='准备就绪';
  button.onclick=async()=>{
   button.disabled=true;
   try {
    const result=await kit.authorize();
    const grant=typeof result==='string' ? result : kit.musicUserToken;
    if(!kit.isAuthorized || !grant) throw Error();
    await post('/finish',{musicUserToken:grant});
    msg.textContent='已验证资料库权限，请返回桌面。';
   }catch{msg.textContent='未完成授权，请核对账户或重试。';button.disabled=false;}
  };
 }catch{msg.textContent='无法初始化，请检查开发者令牌与网络。';}
},{once:true});
</script>
<script src="https://js-cdn.music.apple.com/musickit/v3/musickit.js" async></script></html>""".encode()


def token(value):
    return isinstance(value,str) and 0<len(value)<=MAX and value.isascii() and value.isprintable() and ' ' not in value


def storefront(developer,user):
    # Fixed HTTPS destination. Do not follow redirects or log responses.
    conn=http.client.HTTPSConnection('api.music.apple.com',timeout=8)
    try:
        conn.request('GET','/v1/me/storefront',headers={
            'Authorization':'Bearer '+developer,'Music-User-Token':user,'Accept':'application/json'})
        r=conn.getresponse()
        if r.status!=200:raise ValueError()
        body=r.read(65537)
        if len(body)>65536:raise ValueError()
        region=json.loads(body)['data'][0]['id']
        if not re.fullmatch('[a-z]{2}',region):raise ValueError()
        return region
    finally:
        conn.close()


def save(path,config):
    fd,name=tempfile.mkstemp(dir=path.parent,prefix='.grant-')
    try:
        with os.fdopen(fd,'w') as f:
            json.dump(config,f)
            f.flush()
            os.fsync(f.fileno())
        os.replace(name,path)
    finally:
        Path(name).unlink(missing_ok=True)


class Handler(http.server.BaseHTTPRequestHandler):
    def log_message(self,*args):
        pass

    def send(self,code,body=b'{}',mime='application/json'):
        self.send_response(code)
        self.send_header('Content-Type',mime)
        self.send_header('Content-Length',str(len(body)))
        self.send_header('Cache-Control','no-store')
        self.send_header('Referrer-Policy','no-referrer')
        self.send_header('X-Frame-Options','DENY')
        self.send_header('X-Content-Type-Options','nosniff')
        self.send_header('Content-Security-Policy',
            "default-src 'none'; script-src 'unsafe-inline' https://js-cdn.music.apple.com; "
            "style-src 'unsafe-inline'; connect-src 'self' https://*.apple.com; "
            "img-src https://*.apple.com https://*.mzstatic.com data:; "
            "frame-src https://*.apple.com; base-uri 'none'; form-action 'none'; frame-ancestors 'none'")
        self.end_headers()
        self.wfile.write(body)

    def allowed(self):
        return self.headers.get_all('Host')==[self.server.origin[7:]] and not self.server.done.is_set()

    def do_GET(self):
        if not self.allowed() or self.path!='/':return self.send(404)
        self.send(200,PAGE,'text/html; charset=utf-8')

    def do_POST(self):
        app=self.server
        if (not self.allowed() or self.headers.get_all('Origin')!=[app.origin]
            or self.headers.get('Content-Type')!='application/json' or 'Transfer-Encoding' in self.headers
            or not secrets.compare_digest(self.headers.get('X-Grant','').encode(),app.nonce.encode())):
            return self.send(403)
        try:
            length=int(self.headers['Content-Length'])
            if not 0<length<=MAX+128:raise ValueError()
            value=json.loads(self.rfile.read(length))
            if self.path=='/start' and value=={}:
                return self.send(200,json.dumps({'developerToken':app.developer}).encode())
            if self.path!='/finish' or not isinstance(value,dict) or set(value)!={'musicUserToken'}:
                raise ValueError()
            user=value['musicUserToken']
            if not token(user):raise ValueError()
            region=app.verify(app.developer,user)
            save(app.path,dict(storefront=region,developerToken=app.developer,musicUserToken=user))
            app.done.set()
        except (OSError,ValueError,TypeError,KeyError,IndexError,http.client.HTTPException):
            return self.send(400)
        self.send(200)


class Consent(http.server.HTTPServer):
    def __init__(self,path,verify=storefront,port=PORT):
        info=path.parent.lstat()
        if not stat.S_ISDIR(info.st_mode) or info.st_uid!=os.geteuid() or info.st_mode&0o077:
            raise ValueError('private configuration directory required')
        config=credentials(path)
        self.developer=config.get('developerToken')
        if not token(self.developer):raise ValueError('developer token required')
        self.path=path
        self.nonce=secrets.token_hex(32)
        self.verify=verify
        self.done=threading.Event()
        super().__init__((HOST,port),Handler)
        self.origin=f'http://{HOST}:{self.server_port}'

    def get_request(self):
        sock,addr=super().get_request()
        sock.settimeout(3)
        return sock,addr

    def handle_error(self,*args):
        pass


def authorize(music,levels,path):
    # launch.py holds the foreground lock. Only the companion's visible
    # home seat can receive this one-time request. No account data in argv.
    class GrantSeat(music.Music):
        def _acquire(self,stack):
            pass
    with Consent(path) as server, contextlib.closing(GrantSeat(levels=levels)) as seat:
        service=threading.Thread(target=server.serve_forever,args=(.1,),daemon=True)
        service.start()
        try:
            seat.grant_nonce=server.nonce
            seat.call('music.browse',dict(page='home'))
        finally:
            server.shutdown()
            service.join()
        if not server.done.is_set():
            raise ValueError('授权未完成，已保留原配置')
