"""Nonblocking numeric face dialog, usable by host and container ROS workers."""
import hashlib,os,shlex,shutil,signal,subprocess,sys,tempfile,threading
from pathlib import Path
from rebot_vr_mock.placement_selection import face_number

TITLE='Placement face'
TEXT='Face pointing UP: 1=+X, 2=-X, 3=+Y, 4=-Y, 5=+Z, 6=-Z'

class FaceDialog:
    def __init__(self,cache_dir):
        self.cache_dir=Path(cache_dir);self.child=None;self.lock=threading.Lock();self.closed=False
    def start(self,current):
        with self.lock:
            if self.closed or self.child is not None:return False
            self.child=subprocess.Popen([sys.executable,str(Path(__file__).resolve()),str(current or 5),str(self.cache_dir)],
                stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True,start_new_session=True)
            return True
    def poll(self):
        with self.lock:
            if self.child is None or self.child.poll() is None:return False,None,None
            child=self.child;self.child=None
        out,err=child.communicate()
        if child.returncode==1:return True,None,None  # Cancel, no target change.
        if child.returncode!=0:return True,None,err.strip() or 'Face dialog unavailable'
        try:return True,face_number(out),None
        except ValueError as exc:return True,None,str(exc)
    def close(self):
        with self.lock:
            self.closed=True;child=self.child;self.child=None
        if child is not None:
            if child.poll() is None:
                try:os.killpg(child.pid,signal.SIGTERM)
                except ProcessLookupError:pass
            child.communicate()


def main():
    current=face_number(sys.argv[1]);cache=Path(sys.argv[2]);cache.mkdir(parents=True,exist_ok=True)
    if not os.environ.get('DISPLAY'):raise RuntimeError('Face dialog requires a desktop DISPLAY')
    if shutil.which('zenity'):
        os.execvp('zenity',['zenity','--entry','--title='+TITLE,'--text='+TEXT,'--entry-text='+str(current)])
    # The RViz container already has Qt5 and a compiler; cache this tiny native
    # dialog rather than introducing another GUI framework or blocking ROS.
    source=Path(__file__).with_suffix('.cpp');digest=hashlib.sha256(source.read_bytes()).hexdigest()[:16]
    binary=cache/('face-input-'+digest)
    if not binary.exists():
        flags=shlex.split(subprocess.check_output(['pkg-config','--cflags','--libs','Qt5Widgets'],text=True))
        fd,temp=tempfile.mkstemp(prefix='face-build-',dir=cache);os.close(fd)
        try:
            subprocess.run(['g++','-fPIC',str(source),'-o',temp,*flags],check=True,capture_output=True,text=True,timeout=30)
            os.chmod(temp,0o755);os.replace(temp,binary)
        finally:Path(temp).unlink(missing_ok=True)
    os.execv(str(binary),[str(binary),str(current)])

if __name__=='__main__':
    try:main()
    except Exception as exc:print(str(exc),file=sys.stderr);raise SystemExit(2)
