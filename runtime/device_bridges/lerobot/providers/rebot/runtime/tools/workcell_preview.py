#!/usr/bin/env python3
"""Serve the lightweight model and existing measured data on loopback only."""
import argparse
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import sys as _path_sys
_path_sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from rebot_paths import resolve_paths
_rebot_paths = resolve_paths()

import sys
from urllib.parse import parse_qs, urlsplit
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'src/rebot_vr_mock'))
from rebot_vr_mock.workcell_live import SerialReader, robot_snapshot
from rebot_vr_mock.gripper_assets import AssetConfig,ARMS,KINDS,parts
WEB=ROOT/'src/rebot_vr_mock/web/workcell'
DEFAULT_ASSETS=ROOT/'.runtime/workcell-preview'


class Handler(SimpleHTTPRequestHandler):
    def __init__(self,*args,assets,status,serial,grippers=None,**kwargs):
        self.assets=Path(assets).resolve();self.status=Path(status);self.serial=serial
        self.grippers=grippers or AssetConfig()
        super().__init__(*args,directory=str(self.assets),**kwargs)

    def log_message(self,*args):pass

    def end_headers(self):
        self.send_header('Cache-Control','no-store')
        self.send_header('X-Content-Type-Options','nosniff')
        super().end_headers()

    def local_request(self):
        host=self.headers.get('Host','')
        parsed=urlsplit('http://'+host)
        origin=self.headers.get('Origin')
        return (parsed.hostname in ('127.0.0.1','localhost','::1')
                and self.headers.get('Sec-Fetch-Site')!='cross-site'
                and (not origin or origin=='http://'+host))

    def reply(self,data,status=200):
        raw=json.dumps(data,allow_nan=False).encode()
        self.send_response(status);self.send_header('Content-Type','application/json')
        self.send_header('Content-Length',str(len(raw)));self.end_headers();self.wfile.write(raw)

    def do_GET(self):
        if not self.local_request():self.send_error(403);return
        parsed=urlsplit(self.path);path=parsed.path
        if path=='/api/grippers':
            try:
                data=self.grippers.read()
                data['catalog']={kind:{jaw:parts(kind,jaw) for jaw in ARMS} for kind in KINDS}
                self.reply(data)
            except (OSError,ValueError):self.reply({'error':'Cannot read gripper config'},503)
            return
        if path=='/api/robot':
            try:
                with self.status.open() as f:data=json.load(f)
            except (OSError,ValueError):data=None
            self.reply(robot_snapshot(data));return
        if path.startswith('/api/serial/'):
            try:
                if path=='/api/serial/profiles':data={'profiles':self.serial.profiles()}
                elif path=='/api/serial/latest':data=self.serial.latest(parse_qs(parsed.query).get('profile_id',[''])[0])
                else:self.send_error(404);return
                self.reply(data)
            except (OSError,ValueError,TypeError,KeyError):
                self.reply({'state':'unavailable','stale':True,'measurement':None,'profiles':[]},503)
            return
        if path.startswith('/api/'):
            self.send_error(404);return
        super().do_GET()

    def do_POST(self):
        if not self.local_request():self.send_error(403);return
        if urlsplit(self.path).path!='/api/grippers':self.send_error(404);return
        try:
            length=int(self.headers.get('Content-Length','0'))
            if not 0<length<=1024 or self.headers.get('Content-Type','').split(';')[0]!='application/json':
                self.send_error(400);return
            data=json.loads(self.rfile.read(length))
            if not isinstance(data,dict) or set(data)!={'arm','asset'}:raise ValueError('Expected arm and asset')
            self.reply(self.grippers.select(data['arm'],data['asset']))
        except (ValueError,TypeError):self.reply({'error':'Invalid gripper selection'},400)
        except OSError:self.reply({'error':'Cannot save gripper config'},503)

    def do_HEAD(self):
        if not self.local_request():self.send_error(403);return
        if urlsplit(self.path).path.startswith('/api/'):
            self.send_error(405);return
        super().do_HEAD()

    def translate_path(self,path):
        name=urlsplit(path).path.lstrip('/') or 'index.html'
        # No directory listing, source files, logs, or arbitrary local-file access.
        if name in {'index.html','viewer.js','robot-view.mjs','live-state.mjs','live-ui.mjs','gripper-ui.mjs'}:
            return str(WEB/name)
        if name in {'workcell.json','utm.json.gz'}:return str(self.assets/name)
        if name.startswith(('robot/','vendor/','textures/')) and '..' not in Path(name).parts:
            return str(self.assets/name)
        return str(self.assets/'__not_found__')

    def list_directory(self,path):self.send_error(404);return None


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--assets',type=Path,default=DEFAULT_ASSETS)
    p.add_argument('--status-file',type=Path,default=_rebot_paths.work_root/'rs-observer/hardware-sink-status.json')
    p.add_argument('--serial-base',default='http://127.0.0.1:7861')
    p.add_argument('--port',type=int,default=8878)
    a=p.parse_args()
    if a.assets.resolve() == DEFAULT_ASSETS.resolve():
        from export_workcell_preview import export_assets, write_description
        if all((a.assets/name).exists() for name in ('utm.json.gz', 'textures', 'robot', 'vendor')):
            write_description(a.assets)
        else:
            export_assets(a.assets)
    server=ThreadingHTTPServer(('127.0.0.1',a.port),partial(Handler,assets=a.assets,status=a.status_file,serial=SerialReader(a.serial_base)))
    print(f'Workcell viewer http://127.0.0.1:{a.port} (asset selection only; no motor commands)',flush=True)
    try:server.serve_forever()
    except KeyboardInterrupt:pass
    finally:server.server_close()

if __name__=='__main__':main()
