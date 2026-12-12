import struct
import numpy as np
import pytest
from rebot_vr_mock.media_video import Protocol, camera_request, compose, Encoder, packet
from rebot_vr_mock.media_core import Frame


def command(name, payload):
    n=name.encode()
    inner=struct.pack('<I',len(n))+n+struct.pack('<I',len(payload))+payload
    # Official Android TcpClient.send wraps Unity's little-endian command.
    return struct.pack('>I',len(inner))+inner


def request():
    return b'\xca\xfe\x01'+struct.pack('<7i',2560,720,60,4000000,0,2,12345)+b'\x03ZED\x09127.0.0.1'


def test_fragmented_coalesced_control_messages():
    data=command('OPEN_CAMERA',request())+command('CLOSE_CAMERA',b'')
    p=Protocol(); out=[]
    for byte in data:out.extend(p.feed(bytes([byte])))
    assert [n for n,_ in out]==['OPEN_CAMERA','CLOSE_CAMERA']
    assert camera_request(out[0][1])['width']==2560
    assert camera_request(out[0][1])['fps']==30


def test_bad_lengths_and_size_rejected_before_allocating():
    with pytest.raises(ValueError):Protocol().feed(struct.pack('>I',2**31))
    with pytest.raises(ValueError):camera_request(b'bad')
    with pytest.raises(ValueError):camera_request(request()+b'extra')


def test_coalesced_android_envelopes():
    assert Protocol().feed(command('CLOSE_CAMERA',b'')*2)==[('CLOSE_CAMERA',b'')]*2


@pytest.mark.parametrize('inner',[
    struct.pack('<I',65)+b'x'*65+struct.pack('<I',0),
    struct.pack('<I',12)+b'CLOSE_CAMERA',
    struct.pack('<I',12)+b'CLOSE_CAMERA'+struct.pack('<I',4097),
    struct.pack('<I',12)+b'CLOSE_CAMERA'+struct.pack('<I',0)+b'extra',
])
def test_malformed_inner_command_rejected(inner):
    with pytest.raises(ValueError):Protocol().feed(struct.pack('>I',len(inner))+inner)


def test_flat_montage_shows_each_camera_once():
    colors={'front':(110,20,30),'left_wrist':(20,120,30),'right_wrist':(20,30,130)}
    frames={name:Frame(1.,np.full((48,64,3),color,np.uint8),np.ones((48,64,1),np.float32))
            for name,color in colors.items()}
    img=compose(frames,2560,720,1.01)
    assert img.shape==(720,2560,3)
    # Wrist | large front | wrist: one row, no duplicate views.
    for name,color in colors.items():
        ys,xs=np.where(np.all(img==color,axis=2))
        assert xs.size>0
        assert (xs.max()-xs.min()+1)*(ys.max()-ys.min()+1)==xs.size
        if name=='front':
            assert xs.min()<1280<xs.max() and ys.max()-ys.min()>650
        elif name=='left_wrist':assert xs.max()<512 and ys.min()<360<ys.max()
        else:assert xs.min()>=2048 and ys.min()<360<ys.max()


def test_actual_annex_b_packet_decodes():
    import av
    enc=Encoder(320,240,30,500000,'libx264')
    data=b''.join(enc.encode(np.full((240,320,3),100,np.uint8)))
    assert data.startswith(b'\x00\x00\x00\x01')
    wire=packet(data)
    assert struct.unpack('>I',wire[:4])[0]==len(data)
    decoder=av.CodecContext.create('h264','r')
    decoded=[]
    for p in decoder.parse(data)+decoder.parse(b''):decoded.extend(decoder.decode(p))
    decoded.extend(decoder.decode(None))
    assert decoded[0].width==320 and decoded[0].height==240


def test_process_encoder_returns_real_video_and_closes_worker():
    import av,os
    from rebot_vr_mock.media_encoder import ProcessEncoder
    enc=ProcessEncoder(320,240,30,500000,'libx264')
    proc=enc.process
    try:
        assert proc.pid!=os.getpid() and proc.poll() is None
        data=b''.join(enc.encode(np.full((240,320,3),100,np.uint8)))
        decoder=av.CodecContext.create('h264','r')
        assert decoder.decode(av.Packet(data))[0].width==320
    finally:enc.close()
    assert proc.poll() is not None


def test_encoder_pipe_write_has_deadline_even_when_worker_never_reads():
    import os
    from rebot_vr_mock.media_encoder import write_packet
    reader,writer=os.pipe()
    with os.fdopen(reader,'rb',buffering=0),os.fdopen(writer,'wb',buffering=0) as stream:
        with pytest.raises(TimeoutError,match='write timed out'):
            write_packet(stream,b'x'*1000000,timeout=.05)


def test_encoder_ipc_can_be_cancelled_while_peer_is_idle():
    import os,threading
    from rebot_vr_mock.media_encoder import read_packet,write_packet
    cancel=threading.Event();cancel.set();reader,writer=os.pipe()
    with os.fdopen(reader,'rb',buffering=0) as source,os.fdopen(writer,'wb',buffering=0) as target:
        with pytest.raises(RuntimeError,match='stopping'):read_packet(source,cancel=cancel)
        with pytest.raises(RuntimeError,match='stopping'):write_packet(target,b'frame',cancel=cancel)


def test_native_control_and_video_over_real_tcp():
    import socket,time
    import av
    from rebot_vr_mock.media_video import QuestVideo
    from rebot_vr_mock.media_core import FrameHub
    hub=FrameHub();server=QuestVideo(hub,'127.0.0.1',0,'libx264')
    listener=socket.socket();listener.bind(('127.0.0.1',0));listener.listen(1);listener.settimeout(3)
    control=socket.create_connection(server.server.getsockname())
    try:
        payload=b'\xca\xfe\x01'+struct.pack('<7i',320,240,30,500000,0,2,listener.getsockname()[1])+b'\x03ZED\x09127.0.0.1'
        wire=command('OPEN_CAMERA',payload)
        control.sendall(wire[:5]);control.sendall(wire[5:])
        conn,_=listener.accept();conn.settimeout(3)
        def read(n):
            b=b''
            while len(b)<n:b+=conn.recv(n-len(b))
            return b
        with conn:
            data=read(struct.unpack('>I',read(4))[0])
        decoder=av.CodecContext.create('h264','r')
        frames=decoder.decode(av.Packet(data))+decoder.decode(None)
        assert frames[0].width==320
        control.sendall(command('CLOSE_CAMERA',b''))
    finally:control.close();listener.close();server.close()
