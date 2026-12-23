"""XRoboToolkit native Quest wire protocol; camera acquisition is elsewhere.

Protocol reference: XRoboToolkit Unity Quest NetworkDataProtocolSerializer.cs,
CameraRequestSerializer.cs, Android TcpClient.java and Orin video sender.
"""
from fractions import Fraction
import logging
import socket
import struct
import threading
import time
import numpy as np


class Protocol:
    def __init__(self):
        self.buffer = bytearray()

    def feed(self, data):
        self.buffer.extend(data)
        if len(self.buffer) > 16384:
            raise ValueError('control message too large')
        messages = []
        while len(self.buffer) >= 4:
            # Android TcpClient.send adds an outer network-order packet length.
            # The enclosed Unity command uses little-endian integer fields.
            total = struct.unpack_from('>I', self.buffer)[0]
            if not 9 <= total <= 8+64+4096:
                raise ValueError('invalid control packet length')
            if len(self.buffer) < 4+total:
                break
            body = bytes(self.buffer[4:4+total])
            n = struct.unpack_from('<I', body)[0]
            if not 1 <= n <= 64:
                raise ValueError('invalid command length')
            if len(body) < 8+n:
                raise ValueError('truncated command')
            size = struct.unpack_from('<I', body, 4+n)[0]
            if size > 4096:
                raise ValueError('invalid payload length')
            if len(body) != 8+n+size:
                raise ValueError('control payload length mismatch')
            messages.append((body[4:4+n].decode('ascii'),body[8+n:]))
            del self.buffer[:4+total]
        return messages


def camera_request(data):
    if len(data) < 33 or data[:3] != b'\xca\xfe\x01':
        raise ValueError('invalid camera request header')
    w,h,fps,bitrate,hevc,mode,port = struct.unpack_from('<7i', data, 3)
    pos = 31
    strings = []
    for _ in range(2):
        if pos >= len(data):
            raise ValueError('truncated camera request')
        n = data[pos]; pos += 1
        if pos+n > len(data):
            raise ValueError('truncated camera name/address')
        strings.append(data[pos:pos+n].decode('utf8')); pos += n
    if pos != len(data):
        raise ValueError('trailing camera request bytes')
    if not (320 <= w <= 2560 and 240 <= h <= 1440 and w % 4 == 0 and h % 2 == 0
            and 1 <= fps <= 120 and 100000 <= bitrate <= 40000000
            and 1024 <= port <= 65535 and hevc == 0 and mode == 2):
        raise ValueError('unsupported dimensions/rate/codec/render mode/port')
    return dict(width=w,height=h,fps=min(30,fps),bitrate=min(bitrate,12000000),
                port=port,camera=strings[0],ip=strings[1])


def packet(data):
    return struct.pack('>I',len(data))+data


def compose(frames, width, height, now):
    """One flat dashboard; no side-by-side eye duplication.

    Wrist | large front | wrist in one row. Keep negotiated decoder dimensions
    and preserve every source's aspect ratio.
    """
    import cv2
    canvas = np.zeros((height,width,3),np.uint8)
    wrist_width = width//5
    wrist_height = min(height,round(wrist_width*3/4)+28)
    wrist_y = (height-wrist_height)//2
    regions = {'front':(wrist_width,0,width-2*wrist_width,height),
               'left_wrist':(0,wrist_y,wrist_width,wrist_height),
               'right_wrist':(width-wrist_width,wrist_y,wrist_width,wrist_height)}
    for name,(x,y,w,h) in regions.items():
        f = frames.get(name)
        valid = f is not None and 0 <= now-f.time <= .5
        if valid:
            ih,iw = f.rgb.shape[:2]; scale=min(w/iw,(h-28)/ih)
            nw,nh=max(1,int(iw*scale)),max(1,int(ih*scale))
            image=cv2.resize(f.rgb,(nw,nh),interpolation=cv2.INTER_AREA)
            xx,yy=x+(w-nw)//2,y+28+(h-28-nh)//2
            canvas[yy:yy+nh,xx:xx+nw]=image
        label=name if valid else name+'  NO FRESH FRAME'
        cv2.putText(canvas,label,(x+8,y+20),cv2.FONT_HERSHEY_SIMPLEX,.5,
                    (210,230,255) if valid else (255,70,70),1,cv2.LINE_AA)
    return canvas


class Encoder:
    def __init__(self,width,height,fps,bitrate,codec='auto'):
        import av
        def create(name):
            ctx=av.CodecContext.create(name,'w')
            ctx.width=width;ctx.height=height;ctx.pix_fmt='yuv420p'
            ctx.time_base=Fraction(1,fps);ctx.framerate=Fraction(fps,1)
            ctx.bit_rate=bitrate;ctx.gop_size=fps;ctx.max_b_frames=0;ctx.thread_count=2
            ctx.options=({'preset':'p1','tune':'ull','zerolatency':'1'} if name=='h264_nvenc' else
                         {'preset':'ultrafast','tune':'zerolatency',
                          'x264-params':'repeat-headers=1:annexb=1:scenecut=0'})
            ctx.open()
            return ctx
        if codec=='auto':
            try:self.ctx=create('h264_nvenc');self.name='h264_nvenc'
            except Exception as exc:
                logging.warning('NVENC unavailable; using libx264: %s',exc)
                self.ctx=create('libx264');self.name='libx264'
        else:self.ctx=create(codec);self.name=codec
        self.index=0

    def encode(self,rgb):
        import av
        frame=av.VideoFrame.from_ndarray(rgb,format='rgb24')
        frame.pts=self.index;self.index+=1
        return [bytes(p) for p in self.ctx.encode(frame)]


class QuestVideo:
    def __init__(self,hub,host='0.0.0.0',port=13579,codec='auto'):
        self.hub=hub;self.codec=codec;self.stop_event=threading.Event()
        self.lock=threading.Lock();self.request=None;self.generation=0
        self.state={'connected':False,'frames':0,'error':'','encoder':None}
        self.server=socket.socket();self.server.setsockopt(socket.SOL_SOCKET,socket.SO_REUSEADDR,1)
        self.server.bind((host,port));self.server.listen(1);self.server.settimeout(.3)
        self.threads=[threading.Thread(target=fn,daemon=True) for fn in (self._control,self._video)]
        for thread in self.threads:thread.start()

    def _set(self,request):
        with self.lock:self.request=request;self.generation+=1

    def status(self):
        with self.lock:return dict(self.state)

    def _control(self):
        while not self.stop_event.is_set():
            try:conn,peer=self.server.accept()
            except socket.timeout:continue
            except OSError:break
            conn.settimeout(.3);parser=Protocol()
            try:
                with conn:
                    while not self.stop_event.is_set():
                        try:data=conn.recv(8192)
                        except socket.timeout:continue
                        if not data:break
                        for name,payload in parser.feed(data):
                            if name=='OPEN_CAMERA':
                                cfg=camera_request(payload)
                                # Only send to the requester, never an arbitrary IP in a payload.
                                cfg['ip']=peer[0];self._set(cfg)
                            elif name=='CLOSE_CAMERA':self._set(None)
                            else:raise ValueError('unsupported video command')
            except (OSError,ValueError) as exc:
                with self.lock:self.state['error']=str(exc)
            finally:self._set(None)

    def _video(self):
        from .media_encoder import ProcessEncoder
        while not self.stop_event.is_set():
            with self.lock:cfg=self.request;generation=self.generation
            if cfg is None:self.stop_event.wait(.1);continue
            enc=None
            try:
                with socket.create_connection((cfg['ip'],cfg['port']),timeout=1.) as sock:
                    sock.settimeout(.3);sock.setsockopt(socket.IPPROTO_TCP,socket.TCP_NODELAY,1)
                    enc=ProcessEncoder(cfg['width'],cfg['height'],cfg['fps'],cfg['bitrate'],self.codec,cancel=self.stop_event)
                    with self.lock:self.state.update(connected=True,error='',encoder=enc.name,peer=cfg['ip'])
                    while not self.stop_event.is_set():
                        with self.lock:
                            if self.generation!=generation:break
                        start=time.monotonic()
                        rgb=compose(self.hub.snapshot(),cfg['width'],cfg['height'],start)
                        for data in enc.encode(rgb):sock.sendall(packet(data))
                        with self.lock:self.state['frames']+=1
                        self.stop_event.wait(max(0,1/cfg['fps']-(time.monotonic()-start)))
            except Exception as exc:
                with self.lock:self.state['error']=str(exc)
                self.stop_event.wait(.5)
            finally:
                with self.lock:self.state['connected']=False
                if enc:enc.close()

    def close(self):
        self.stop_event.set();self.server.close()
        # IPC observes stop_event within100ms; encoder cleanup is bounded by6s.
        for thread in self.threads:thread.join(8)
        if any(thread.is_alive() for thread in self.threads):
            raise RuntimeError('Video worker still stopping; ownership retained')
