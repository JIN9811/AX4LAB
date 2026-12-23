"""Bounded one-frame IPC to an encoder process; no camera, ROS or CAN access.

NVENC context creation can hold Python's GIL for hundreds of milliseconds.
Keep it outside the LeRobot process, including on viewer reconnects.
"""
import json
import os
from pathlib import Path
import select
import struct
import subprocess
import sys
import time


def read_exact(stream,size,timeout=5.,cancel=None):
    deadline=time.monotonic()+timeout;parts=[]
    while size:
        if cancel is not None and cancel.is_set():raise RuntimeError('Video encoder stopping')
        remaining=deadline-time.monotonic()
        if remaining<=0:raise TimeoutError('Video encoder IPC timed out')
        if not select.select([stream],[],[],min(remaining,.1))[0]:continue
        part=os.read(stream.fileno(),size)
        if not part:raise EOFError('Video encoder exited')
        parts.append(part);size-=len(part)
    return b''.join(parts)


def read_packet(stream,limit=16*1024*1024,timeout=5.,cancel=None):
    size=struct.unpack('>I',read_exact(stream,4,timeout,cancel))[0]
    if size>limit:raise ValueError('Video encoder IPC packet too large')
    return read_exact(stream,size,timeout,cancel)


def write_packet(stream,data,timeout=5.,cancel=None):
    fd=stream.fileno();blocking=os.get_blocking(fd);deadline=time.monotonic()+timeout
    os.set_blocking(fd,False)
    try:
        for part in (struct.pack('>I',len(data)),data):
            view=memoryview(part)
            while view:
                if cancel is not None and cancel.is_set():raise RuntimeError('Video encoder stopping')
                remaining=deadline-time.monotonic()
                if remaining<=0:raise TimeoutError('Video encoder write timed out')
                if not select.select([],[fd],[],min(remaining,.1))[1]:continue
                try:count=os.write(fd,view)
                except BlockingIOError:continue
                if count<=0:raise EOFError('Video encoder pipe closed')
                view=view[count:]
    finally:os.set_blocking(fd,blocking)


class ProcessEncoder:
    def __init__(self,width,height,fps,bitrate,codec='auto',cancel=None):
        self.shape=(height,width,3);self.cancel=cancel
        self.process=subprocess.Popen([sys.executable,'-u',str(Path(__file__).resolve()),
            json.dumps([width,height,fps,bitrate,codec])],stdin=subprocess.PIPE,stdout=subprocess.PIPE,bufsize=0)
        try:self.name=json.loads(read_packet(self.process.stdout,4096,15.,cancel))['name']
        except BaseException:self.close();raise

    def encode(self,rgb):
        if rgb.shape!=self.shape or str(rgb.dtype)!='uint8':raise ValueError('Unexpected video frame format')
        # Only one request is outstanding: slow encoding drops preview cadence,
        # never builds a queue of old images or blocks the control-loop thread.
        write_packet(self.process.stdin,rgb.tobytes(),cancel=self.cancel)
        data=read_packet(self.process.stdout,cancel=self.cancel)
        return [data] if data else []

    def close(self):
        proc=self.process
        if proc.stdin:proc.stdin.close()
        try:proc.wait(2)
        except subprocess.TimeoutExpired:
            proc.terminate()
            try:proc.wait(2)
            except subprocess.TimeoutExpired:
                proc.kill();proc.wait(2)  # Encoder only; never a motor owner.
        finally:
            if proc.stdout:proc.stdout.close()


def worker():
    os.nice(10)
    import numpy as np
    from media_video import Encoder
    config=json.loads(sys.argv[1]);width,height=config[:2]
    encoder=Encoder(*config)
    write_packet(sys.stdout.buffer,json.dumps({'name':encoder.name}).encode())
    while True:
        # Idle workers may wait indefinitely between frames; EOF ends cleanly.
        if not select.select([sys.stdin.buffer],[],[],None)[0]:continue
        try:raw=read_packet(sys.stdin.buffer,width*height*3)
        except EOFError:return
        if len(raw)!=width*height*3:raise ValueError('Unexpected RGB payload size')
        rgb=np.frombuffer(raw,dtype=np.uint8).reshape(height,width,3)
        write_packet(sys.stdout.buffer,b''.join(encoder.encode(rgb)))


if __name__=='__main__':worker()
