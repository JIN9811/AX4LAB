"""Read kernel-timestamped RS replies. No transmit operations."""
import errno,fcntl,socket,struct,time,math
from .hardware_hold import status_matches

STATUS_REPLY_TIMEOUT = .08


class StatusTimeout(TimeoutError):
    def __init__(self, channel, missing, mode, observed_modes):
        self.observed_modes = dict(observed_modes)
        motors = ', '.join(str(mid) for mid in sorted(missing))
        expected = f'mode {mode} status' if mode is not None else 'status'
        detail = f', received modes {self.observed_modes}' if self.observed_modes else ''
        super().__init__(f'Motor {motors} on {channel}: no fresh {expected}{detail}')


class RSStatus:
    def __init__(self,channel):
        self.channel = channel
        self.reports={}
        self.bus=socket.socket(socket.PF_CAN,socket.SOCK_RAW,socket.CAN_RAW)
        # Position polling continues while torque is OFF. Do not let unrelated
        # parameter replies fill this idle socket and drop a later reset ACK.
        self.bus.setsockopt(socket.SOL_CAN_RAW,socket.CAN_RAW_FILTER,
            struct.pack('=II',socket.CAN_EFF_FLAG | (2<<24) | 0xfd,
                        socket.CAN_EFF_FLAG | socket.CAN_RTR_FLAG | (0x1f<<24) | 0xff))
        self.bus.setsockopt(socket.SOL_SOCKET,35,1)
        self.bus.bind((channel,));self.bus.settimeout(STATUS_REPLY_TIMEOUT)
    def _link_is_up(self):
        channel=self.bus.getsockname()[0]
        flags=fcntl.ioctl(self.bus.fileno(),0x8913,struct.pack('256s',channel.encode()))
        return bool(struct.unpack_from('H',flags,16)[0]&1)  # SIOCGIFFLAGS / IFF_UP
    def _decode(self,data,anc):
        if len(data)!=16:return None,None
        cid,dlc,payload=struct.unpack('=IB3x8s',data);received=None
        for level,kind,value in anc:
            if level==socket.SOL_SOCKET and kind==35 and len(value)>=16:
                sec,ns=struct.unpack('=qq',value[:16]);received=sec+ns/1e9
        raw=cid&0x1fffffff;mid=(raw>>8)&255
        if (dlc==8 and raw>>24==2 and raw&255==0xfd and 1<=mid<=7
                and received is not None and math.isfinite(received)):
            if not hasattr(self,'reports'):self.reports={}
            if received>self.reports.get(mid,{}).get('received',float('-inf')):
                self.reports[mid]=dict(motor_id=mid,mode=(raw>>22)&3,flags=(raw>>16)&63,
                    temperature=int.from_bytes(payload[6:8],'big')/10.,received=received)
        return cid,received
    def latest(self,mid):
        report=getattr(self,'reports',{}).get(mid)
        return dict(report) if report and 0<=time.time()-report['received']<.1 else None
    def drain(self,max_frames=128):
        """Bounded nonblocking read between owner ticks, never an SDK cache."""
        previous=self.bus.gettimeout();self.bus.setblocking(False)
        try:
            for _ in range(max_frames):
                try:data,anc,_,_=self.bus.recvmsg(16,128)
                except BlockingIOError:break
                self._decode(data,anc)
        finally:self.bus.settimeout(previous)
    def __call__(self, ids, since, mode, allow_fault=False, *, timeout_s=STATUS_REPLY_TIMEOUT):
        missing = set(ids)
        modes, observed_modes = {}, {}
        deadline = time.monotonic() + timeout_s
        previous = self.bus.gettimeout()
        recovered_down_error = False
        try:
            while missing:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    break
                self.bus.settimeout(remaining)
                try:
                    data, anc, _, _ = self.bus.recvmsg(16, 128)
                except TimeoutError:
                    break
                except OSError as exc:
                    # A recovered SocketCAN socket can still have one NETDEV_DOWN pending.
                    if exc.errno != errno.ENETDOWN or recovered_down_error or not self._link_is_up():
                        raise
                    recovered_down_error = True
                    continue
                cid, received = self._decode(data, anc)
                if cid is None or ((cid >> 8) & 255) not in missing:
                    continue
                mid = status_matches(cid, received, since, time.time(), None, allow_fault=allow_fault)
                if mid is None:
                    continue
                received_mode = (cid >> 22) & 3
                if mode is not None and received_mode != mode:
                    observed_modes[mid] = received_mode
                    continue
                missing.remove(mid)
                modes[mid] = received_mode
        finally:
            self.bus.settimeout(previous)
        if missing:
            wrong_modes = {mid: observed_modes[mid] for mid in missing if mid in observed_modes}
            raise StatusTimeout(self.channel, missing, mode, wrong_modes)
        return modes
    def close(self):self.bus.close()
