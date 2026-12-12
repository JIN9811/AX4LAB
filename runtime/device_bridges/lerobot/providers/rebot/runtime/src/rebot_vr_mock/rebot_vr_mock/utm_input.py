"""Nonblocking actual-platen-gap dialog; no hardware control."""
import hashlib
import os
from pathlib import Path
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
from .utm_live import checked_gap
from .workcell import data_root


class GapDialog:
    def __init__(self,cache_dir):
        self.cache_dir=Path(cache_dir);self.child=None

    def start(self,current):
        if self.child is not None:return False
        self.child=subprocess.Popen([sys.executable,'-m','rebot_vr_mock.utm_input',
            str(checked_gap(current)),str(self.cache_dir)],stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,text=True,start_new_session=True)
        return True

    def poll(self):
        if self.child is None or self.child.poll() is None:return False,None,None
        child=self.child;self.child=None
        out,err=child.communicate()
        if child.returncode==1:return True,None,None
        if child.returncode!=0:return True,None,err.strip() or 'UTM gap dialog unavailable'
        try:return True,checked_gap(float(out.strip())),None
        except ValueError as exc:return True,None,str(exc)

    def close(self):
        if self.child is None:return
        if self.child.poll() is None:
            try:os.killpg(self.child.pid,signal.SIGTERM)
            except ProcessLookupError:pass
        self.child.communicate();self.child=None


def main():
    current=checked_gap(float(sys.argv[1]));cache=Path(sys.argv[2]);cache.mkdir(parents=True,exist_ok=True)
    if not os.environ.get('DISPLAY'):raise RuntimeError('UTM input requires a desktop DISPLAY')
    if shutil.which('zenity'):
        os.execvp('zenity',['zenity','--entry','--title=UTM Input range',
            '--text=Current platen gap (mm): 0–740','--entry-text='+str(current)])
    source=data_root()/'assets/utm_input.cpp'
    digest=hashlib.sha256(source.read_bytes()).hexdigest()[:16];binary=cache/('utm-input-'+digest)
    if not binary.exists():
        flags=shlex.split(subprocess.check_output(['pkg-config','--cflags','--libs','Qt5Widgets'],text=True))
        fd,tmp=tempfile.mkstemp(prefix='utm-input-build-',dir=cache);os.close(fd)
        try:
            subprocess.run(['g++','-fPIC',str(source),'-o',tmp,*flags],check=True,
                capture_output=True,text=True,timeout=30)
            os.chmod(tmp,0o755);os.replace(tmp,binary)
        finally:Path(tmp).unlink(missing_ok=True)
    os.execv(str(binary),[str(binary),str(current)])


if __name__=='__main__':
    try:main()
    except Exception as exc:print(str(exc),file=sys.stderr);raise SystemExit(2)
