"""Launch a complete Chrome build in its own read-only arm64 runtime."""
import json
import stat

from pathlib import Path
import os
GRAPHICS=Path('/run/x08-ge8300')
RENDER=Path('/dev/dri/renderD128')
CHROME_LIBS=('libGLESv2.so.2','libGLESv2_PVR_MESA.so','libGLESv1_CM_PVR_MESA.so',
    'libglapi.so.0','libglslcompiler.so','libpvr_dri_support.so','libsrv_um.so',
    'libusc.so','pvr_dri.so','libxcb-dri2.so.0','libxcb-dri3.so.0',
    'libxcb-present.so.0','libxcb-sync.so.1','libxcb-xfixes.so.0','libxshmfence.so.1')

def graphics_ready():
    try:
        return (trusted(GRAPHICS,stat.S_ISDIR)
            and trusted(GRAPHICS/'chrome.enabled',stat.S_ISREG)
            and trusted(GRAPHICS/'chrome-gbm.so',stat.S_ISREG)
            and RENDER.is_char_device() and not RENDER.is_symlink()
            and RENDER.stat().st_rdev==os.makedev(226,128)
            and os.access(RENDER,os.R_OK|os.W_OK)
            and Path('/sys/dev/char/226:128/device/driver').resolve()==Path('/sys/bus/platform/drivers/pvrsrvkm'))
    except OSError:
        return False

def graphics_mounts(base, devices=True):
    # Keep the newer Chrome libc, libdrm, libgbm and C++ runtime. Only
    # Eagle uses the private GBM soname from its matching vendor stack.
    pvr=base/'pvr'
    args=[]
    for source,target in [(base/'chrome-gbm.so','libEGL.so.1'),
                          (base/'eagle.so','eagle.so'),
                          (base/'libxgb.so.1','private/libxgb.so.1'),
                          *((pvr/name,name) for name in CHROME_LIBS)]:
        if not trusted(source,stat.S_ISREG):raise PermissionError(source)
        args+=['--ro-bind',str(source),'/run/gpu/'+target]
    for name in ('LD_LIBRARY_PATH','LIBGL_DRIVERS_PATH','GBM_DRIVERS_PATH'):
        args+=['--setenv',name,'/run/gpu']
    if devices:
        for node in (RENDER,Path('/dev/pvr_sync'),Path('/dev/dma_heap/system')):
            if node.is_char_device() and not node.is_symlink() and os.access(node,os.R_OK|os.W_OK):
                args+=['--dev-bind',str(node),str(node)]
        for item in ('/sys/dev/char','/sys/devices/platform','/sys/class/drm','/sys/bus/platform/drivers/pvrsrvkm'):
            if Path(item).is_dir():args+=['--ro-bind',item,item]
    return args

def wrapped(root,home,run=None,gpu=False):
    if not os.getuid() or not os.getgid():raise PermissionError()
    root=Path(root)
    home=Path(home)
    if home.is_symlink() or not home.is_dir() or home.stat().st_uid!=os.getuid():
        raise PermissionError('profile location')
    args=['/usr/bin/bwrap','--die-with-parent','--unshare-pid','--unshare-ipc',
          '--ro-bind',str(root),'/','--proc','/proc','--dev','/dev','--tmpfs','/tmp',
          '--tmpfs','/run','--dir','/run/music','--bind',str(home),'/home/music',
          '--clearenv','--chdir','/home/music']
    env=dict(PATH='/usr/bin:/bin',HOME='/home/music',LANG='C.UTF-8',LANGUAGE='zh_CN:zh',LC_MESSAGES='zh_CN.UTF-8',USER='music',LOGNAME='music',
             XDG_RUNTIME_DIR='/run/music',GSETTINGS_BACKEND='memory',TMPDIR='/tmp')
    for path in ('/usr/share/fonts/wqy-zenhei','/etc/ssl/certs','/etc/resolv.conf'):
        if Path(path).exists():args+=['--ro-bind',path,path]
    # The image is read-only. Prepare mountpoints on a private /sys first.
    args+=['--tmpfs','/sys']
    if Path('/sys/devices/system/cpu').exists():
        args+=['--ro-bind','/sys/devices/system/cpu','/sys/devices/system/cpu']
    if run:
        display=os.environ['DISPLAY']
        if not display.startswith(':') or not display[1:].isdigit():raise ValueError('display')
        sock='/tmp/.X11-unix/X'+display[1:]
        args+=['--ro-bind',sock,sock,'--ro-bind',str(run/'auth'),'/run/music/auth',
               '--ro-bind',str(run/'audio'),'/run/music/audio']
        env.update(XAUTHORITY='/run/music/auth',PULSE_SERVER='unix:/run/music/audio',DISPLAY=display)
        bus=run/'media-bus'
        if bus.is_socket() and not bus.is_symlink() and bus.stat().st_uid==os.getuid():
            args+=['--ro-bind',str(bus),'/run/music/media-bus']
            env['DBUS_SESSION_BUS_ADDRESS']='unix:path=/run/music/media-bus'
    if gpu:
        if not graphics_ready():raise RuntimeError('GPU unavailable')
        args+=graphics_mounts(GRAPHICS)
    for k,v in env.items():args+=['--setenv',k,v]
    return args+['--','/opt/google/chrome/chrome']

ROOT=Path('/x08/apple-runtime')
ROLLBACK=Path('/x08/apple-chromium')
PROFILE=Path('/home/music/official')

def trusted(p,kind):
    info=p.lstat()
    return kind(info.st_mode) and info.st_uid==0 and not (info.st_mode & 0o022)

def ready(root=ROOT):
    try:
        if ROLLBACK.exists() or not Path('/usr/bin/bwrap').is_file():return False
        if not trusted(root,stat.S_ISDIR):return False
        for child in ('version','approved.json','opt/google/chrome/chrome'):
            if not trusted(root/child,stat.S_ISREG):return False
        stamp=(root/'version').read_text().splitlines()
        report=json.loads((root/'approved.json').read_text())
        return (len(stamp)==2 and report['package']==stamp[0] and report['sha256']==stamp[1]
                and report['aacMSE'] is True and report['keys'] is True and report['pulse'] is True)
    except (ValueError,KeyError,IndexError,TypeError,OSError):
        return False

def command(run,flags,site,official,root=ROOT,home=PROFILE):
    if official:
        home.mkdir(mode=0o700,exist_ok=True)
        return wrapped(root,home,run,'--use-angle=gles-egl' in flags)+[*flags,'--user-data-dir=/home/music/profile',site]
    return ['dbus-run-session','--','chromium',*flags,'--user-data-dir=/home/music/profile',site]
