#!/usr/bin/env python3
"""Loopback native Quest video protocol against an already-running media service.

Only call when no Quest viewer is connected. Does not open cameras or control robots.
"""
from pathlib import Path
import sys as _path_sys
_path_sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from rebot_paths import resolve_paths
_rebot_paths = resolve_paths()
import socket
import struct
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src/rebot_vr_mock'))
from media import rpc


def read_exact(sock,n):
    out=b''
    while len(out)<n:
        part=sock.recv(n-len(out))
        if not part:raise RuntimeError('stream closed')
        out+=part
    return out


def main():
    import av
    import cv2
    from native import status as native_status
    state=native_status()
    if not (state.get('alive') and state.get('ready') and state.get('fresh')):
        state=rpc({'op':'status'})
    if state['video']['connected']:raise SystemExit('Quest connected: skipping loopback')
    listener=socket.socket();listener.bind(('127.0.0.1',0));listener.listen(1);listener.settimeout(5)
    control=socket.create_connection(('127.0.0.1',state['listen_port']))
    def command(name,payload):
        name=name.encode()
        inner=struct.pack('<I',len(name))+name+struct.pack('<I',len(payload))+payload
        control.sendall(struct.pack('>I',len(inner))+inner)
    try:
        payload=b'\xca\xfe\x01'+struct.pack('<7i',2560,720,30,4000000,0,2,listener.getsockname()[1])+b'\x03ZED\x09127.0.0.1'
        command('OPEN_CAMERA',payload)
        conn,_=listener.accept();conn.settimeout(5)
        decoder=av.CodecContext.create('h264','r');frames=[]
        with conn:
            for _ in range(5):
                n=struct.unpack('>I',read_exact(conn,4))[0]
                if not 0<n<16*1024*1024:raise ValueError('invalid video packet size')
                frames.extend(decoder.decode(av.Packet(read_exact(conn,n))))
        assert frames and frames[-1].width==2560 and frames[-1].height==720
        output=_rebot_paths.work_root/'vr-media/preview-loopback.png'
        cv2.imwrite(str(output),frames[-1].to_ndarray(format='bgr24'))
        print('NATIVE_VIDEO_OK',len(frames),'decoded frames',output)
        command('CLOSE_CAMERA',b'')
    finally:control.close();listener.close()

if __name__=='__main__':main()
