#!/usr/bin/python3 -B
"""Build a private arm64 browser root. Run from a new root-owned working directory."""
import concurrent.futures, hashlib, os, tempfile, fcntl
from pathlib import Path
import json, pwd, re, shutil, subprocess, sys, tarfile, time, urllib.request
WORK=Path.cwd()
LIB=WORK/'runtime'
CHROME='google-chrome-stable_159.0.8154.112-1_arm64.deb'
CHASH='532edb79c34742f2c1a474581ac519c0bcb9fa0a9428e69aa581334e52646d5b'
CURL='https://dl.google.com/linux/chrome/deb/pool/main/g/google-chrome-stable/'
APT='https://deb.debian.org/debian/'
SEC='https://deb.debian.org/debian-security/'
def require(ok,msg):
    if not ok:raise RuntimeError(msg)
def digest(p):
    with p.open('rb') as f:return hashlib.file_digest(f,'sha256').hexdigest()
def fetch(url,path,sha=None,limit=160<<20):
    p=Path(path)
    if p.is_file() and sha and digest(p)==sha:return p
    tmp=p.with_suffix(p.suffix+'.partial')
    for attempt in range(3):
        try:
            n=0
            with urllib.request.urlopen(url,timeout=35) as src,tmp.open('wb') as out:
                require(src.url.startswith('https://'),'non-https')
                while buf:=src.read(262144):
                    n+=len(buf)
                    require(n<=limit,'unexpected file size')
                    out.write(buf)
            require(not sha or digest(tmp)==sha,'incorrect digest '+p.name)
            tmp.replace(p)
            return p
        except (OSError,RuntimeError):
            if attempt==2:raise
            time.sleep(1+attempt)
    raise RuntimeError('fetch failed')
def ar_data(f):
    require(f.read(8)==b'!<arch>\n','bad Debian archive')
    while h:=f.read(60):
        require(len(h)==60 and h[-2:]==b'`\n','archive header')
        size=int(h[48:58])
        if h.startswith(b'data.tar'):return
        f.seek(size+(size%2),1)
    raise ValueError('missing data')
def unpack(path,sha,chrome=False):
    require(digest(path)==sha,'digest mismatch before extraction')
    with path.open('rb') as f:
        ar_data(f)
        with tarfile.open(fileobj=f,mode='r|*',bufsize=262144) as tar:
            for ent in tar:
                name=ent.name.removeprefix('./')
                if not name or ent.isdir():continue
                if chrome:
                    if not name.startswith('opt/google/chrome/'):continue
                elif not name.startswith(('usr/lib/','usr/share/','etc/fonts/','lib/')):continue
                if any(name.startswith('usr/share/'+x+'/') for x in ['man','locale','lintian','bug']):continue
                if name.startswith('lib/'):name='usr/'+name
                dest=LIB/name
                require(not name.startswith('/') and '..' not in Path(name).parts,'unsafe package path')
                dest.parent.mkdir(parents=True,exist_ok=True)
                require(dest.parent.resolve().is_relative_to(LIB),'directory escape')
                if ent.issym():
                    link=ent.linkname
                    if link.startswith('/'):link=os.path.relpath(LIB/link[1:],dest.parent)
                    require((dest.parent/link).resolve().is_relative_to(LIB),'symlink escape')
                    if dest.is_symlink() and os.readlink(dest)==link:continue
                    dest.symlink_to(link)
                elif ent.isfile():
                    require(not dest.is_symlink(),'overlapping package')
                    with tar.extractfile(ent) as src, dest.open('wb') as out:
                        shutil.copyfileobj(src,out,262144)
                    dest.chmod(0o755 if ent.mode&0o111 else 0o644)
                elif ent.islnk():
                    src=LIB/ent.linkname.removeprefix('./')
                    require(src.resolve().is_relative_to(LIB) and src.is_file(),'bad hardlink')
                    if not dest.exists():os.link(src,dest)
                else:raise ValueError('special file')
def browser():
    LIB.mkdir(exist_ok=True)
    unpack(fetch(CURL+CHROME,CHROME,CHASH),CHASH,True)
    print('Chrome unpacked',flush=True)
def get_deb(pair):
    name,(row,server)=pair
    path=WORK/'pkgs'/(name+'.deb')
    for site in ['https://mirrors.aliyun.com/', 'https://mirrors.tuna.tsinghua.edu.cn/','https://deb.debian.org/']:
        try:
            url=site+('debian-security/' if server==SEC else 'debian/')+row['Filename']
            return name,fetch(url,path,row['SHA256'],int(row['Size'])),row['SHA256']
        except Exception:
            if site=='https://deb.debian.org/':raise
def libraries():
    deps=json.loads(Path('packages.json').read_text())
    with concurrent.futures.ThreadPoolExecutor(4) as pool:
        futures=[pool.submit(get_deb,pair) for pair in deps.items()]
        for i,job in enumerate(concurrent.futures.as_completed(futures)):
            name,path,sha=job.result()
            if i%10==0:print('verified',i+1,name,flush=True)
    for name in sorted(deps):
        path=WORK/'pkgs'/(name+'.deb')
        unpack(path,deps[name][0]['SHA256'])
    print('Extracted libraries',len(deps),flush=True)
def settings():
    for dst in ('etc','home/music','usr/lib','tmp','dev','proc','run','var/tmp','sys/devices/system/cpu','etc/ssl/certs','usr/share/fonts/wqy-zenhei','usr/share/X11'):
        (LIB/dst).mkdir(parents=True,exist_ok=True)
    for dst,link in [('lib','usr/lib'),('usr/lib/ld-linux-aarch64.so.1','aarch64-linux-gnu/ld-linux-aarch64.so.1')]:
        p=LIB/dst
        if not p.exists():p.symlink_to(link)
    uid=pwd.getpwnam('music')
    (LIB/'etc/passwd').write_text(f'root:x:0:0:root:/root:/bin/false\nmusic:x:{uid.pw_uid}:{uid.pw_gid}:Music:/home/music:/bin/false\n')
    (LIB/'etc/group').write_text(f'root:x:0:\nmusic:x:{uid.pw_gid}:music\n')
    (LIB/'etc/nsswitch.conf').write_text('passwd: files\ngroup: files\nhosts: files dns\n')
    (LIB/'etc/resolv.conf').touch()
    (LIB/'etc/hosts').write_text('127.0.0.1 localhost\n::1 localhost\n')
    (LIB/'etc/machine-id').write_text(os.urandom(16).hex()+'\n')
    (LIB/'etc/os-release').write_text('ID=debian\nVERSION_ID=13\n')
    (LIB/'etc/fonts/fonts.conf').write_text('<?xml version="1.0"?><!DOCTYPE fontconfig SYSTEM "urn:fontconfig:fonts.dtd"><fontconfig><dir>/usr/share/fonts</dir><cachedir prefix="xdg">fontconfig</cachedir><config><rescan><int>0</int></rescan></config></fontconfig>\n')
    (LIB/'packages.json').write_bytes(Path('packages.json').read_bytes())
    (LIB/'version').write_text(CHROME+'\n'+CHASH+'\n')
    print('Runtime prepared')

SOURCE=Path(__file__).resolve().parent
TARGET=Path('/x08/apple-runtime')

def rebuild():
    global WORK,LIB
    require(os.getuid()==0 and os.uname().machine=='aarch64','requires the X08C root console')
    require(not TARGET.exists() and not TARGET.is_symlink(),'existing runtime will not be replaced')
    require(shutil.disk_usage('/x08').free>950*1024*1024,'keep at least 950 MiB free for staging')
    require(not Path('/x08/apple-chromium').exists(),'Chromium recovery is enabled')
    require(sys.flags.optimize==0,'tests require assertions')
    manifest=(SOURCE/'apple-debian-arm64.json').read_bytes()
    require(hashlib.sha256(manifest).hexdigest()=='767a0fcb931423199cd15270afdec10306df23038b4754df41b8b832ca7c5534','unexpected package list')
    deps=json.loads(manifest)
    require(len(deps)==131,'incomplete package set')
    for k,(r,m) in deps.items():
        require(re.fullmatch('[a-zA-Z0-9+.-]+',k) and m in (APT,SEC) and r['Filename'].startswith('pool/')
                and re.fullmatch('[0-9a-f]{64}',r['SHA256']),'invalid library metadata')
    os.umask(0o022)
    with tempfile.TemporaryDirectory(dir='/x08',prefix='.web-build-') as tmp:
        WORK=Path(tmp)
        LIB=WORK/'runtime'
        os.chdir(WORK)
        try:
            (WORK/'pkgs').mkdir()
            Path('packages.json').write_bytes(manifest)
            browser()
            libraries()
            settings()
            subprocess.run(['glib-compile-schemas',str(LIB/'usr/share/glib-2.0/schemas')],check=True)
            WORK.chmod(0o711)
            # A real browser must initialize both EME configurations and a private audio sink.
            for _ in range(3):
                report=subprocess.check_output([sys.executable,'-IB',SOURCE/'apple-runtime-test.py',LIB],timeout=110,text=True)
                rows=[json.loads(line) for line in report.splitlines() if line.startswith('{"aacMSE":')]
                require(len(rows)==1 and 'window_exit 0' in report,'window test failed')
                result=rows[0]
                require(result['sha256']==CHASH and result['package']==CHROME and all(
                    result[k] is True for k in ('keys','aacMSE','cenc','cbcs','pulse')),'media test failed')
            (LIB/'approved.json').write_text(json.dumps(result,sort_keys=True))
            with open('/run/x08-display','a+b') as lock:
                fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
                require(not TARGET.exists() and not TARGET.is_symlink(),'target already present')
                LIB.rename(TARGET)
            print('Installed',TARGET)
        finally:os.chdir('/')

if __name__=='__main__':rebuild()
