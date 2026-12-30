"""Read kernel-timestamped RS replies. No transmit operations."""
import errno,fcntl,socket,struct,time,math
from .hardware_hold import status_matches

STATUS_REPLY_TIMEOUT = .08
# Linux asm-generic/socket.h. CPython does not always export this constant.
SO_RXQ_OVFL = getattr(socket, 'SO_RXQ_OVFL', 40)


class StatusTimeout(TimeoutError):
    def __init__(self, channel, missing, mode, observed_modes):
        self.observed_modes = dict(observed_modes)
        self.ack_diagnostics = {}
        motors = ', '.join(str(mid) for mid in sorted(missing))
        expected = f'mode {mode} status' if mode is not None else 'status'
        detail = f', received modes {self.observed_modes}' if self.observed_modes else ''
        super().__init__(f'Motor {motors} on {channel}: no fresh {expected}{detail}')


class RSStatus:
    def __init__(self,channel):
        self.channel = channel
        self.reports={}
        self._type2={}
        self.bus=socket.socket(socket.PF_CAN,socket.SOCK_RAW,socket.CAN_RAW)
        # Position polling continues while torque is OFF. Do not let unrelated
        # parameter replies fill this idle socket and drop a later reset ACK.
        self.bus.setsockopt(socket.SOL_CAN_RAW,socket.CAN_RAW_FILTER,
            struct.pack('=II',socket.CAN_EFF_FLAG | (2<<24) | 0xfd,
                        socket.CAN_EFF_FLAG | socket.CAN_RTR_FLAG | (0x1f<<24) | 0xff))
        self.bus.setsockopt(socket.SOL_SOCKET,35,1)
        self.rxq_overflow_enabled=False
        self._rxq_samples=0
        self._rxq_drops=None
        try:
            self.bus.setsockopt(socket.SOL_SOCKET, SO_RXQ_OVFL, 1)
            self.rxq_overflow_enabled=True
        except OSError:
            pass  # Optional accounting must not prevent the status reader opening.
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
            elif level==socket.SOL_SOCKET and kind==SO_RXQ_OVFL and len(value)>=4:
                self._rxq_drops=struct.unpack_from('=I',value)[0]
                self._rxq_samples=getattr(self,'_rxq_samples',0)+1
        raw=cid&0x1fffffff;mid=(raw>>8)&255
        if (dlc==8 and raw>>24==2 and raw&255==0xfd and 1<=mid<=7
                and received is not None and math.isfinite(received)):
            if not hasattr(self,'reports'):self.reports={}
            if received>self.reports.get(mid,{}).get('received',float('-inf')):
                self.reports[mid]=dict(motor_id=mid,mode=(raw>>22)&3,flags=(raw>>16)&63,
                    temperature=int.from_bytes(payload[6:8],'big')/10.,received=received)
                # Retain the same reply for diagnostics. Keep float conversion off the ACK path.
                if not hasattr(self,'_type2'):self._type2={}
                self._type2[mid]=(received,payload)
        return cid,received

    def feedback_diagnostics(self,mid,received):
        """Signed measurements from this Type 2 frame, in the motor's native coordinates."""
        sample=getattr(self,'_type2',{}).get(mid)
        if not sample or sample[0]!=received or not 0<=time.time()-received<.1:
            return {}
        # PositionReader's two models and motorbridge 0.5.6 decode_status_frame.
        model,vmax,tmax=('rs-06',50.,36.) if mid<=3 else ('rs-00',33.,14.)
        speed,torque=struct.unpack_from('>HH',sample[1],2)
        return dict(motor_model=model,speed_rad_s=(speed/0x7fff-1.)*vmax,
                    torque_nm=(torque/0x7fff-1.)*tmax)

    def arm_feedback(self, gravity, *, now=None):
        """Snapshot the six already acknowledged Type 2 frames. Never poll CAN here."""
        now=time.time() if now is None else now
        rows=[self.reports.get(i) for i in range(1,7)]
        if any(not r or r['flags'] or r['mode']!=2 or not 0<=now-r['received']<.1 for r in rows):
            return None
        stamps=[r['received'] for r in rows]
        values=[self.feedback_diagnostics(i,t) for i,t in enumerate(stamps,1)]
        if not all(values) or len(gravity)!=6 or not all(map(math.isfinite,gravity)):
            return None
        return dict(stamp=min(stamps), stamps=stamps, torque_nm=[r['torque_nm'] for r in values],
                    speed_rad_s=[r['speed_rad_s'] for r in values], gravity_nm=list(gravity))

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
        started = time.monotonic()
        deadline = started + timeout_s
        prior_samples = getattr(self, '_rxq_samples', 0)
        prior_drops = getattr(self, '_rxq_drops', None)
        accepted, rejected, counts = {}, {}, {}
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
                if cid is None:
                    counts['invalid_size'] = counts.get('invalid_size', 0) + 1
                    continue
                axis = (cid >> 8) & 255
                if axis not in missing:
                    reason = 'duplicate' if axis in modes else 'unrequested'
                    counts[reason] = counts.get(reason, 0) + 1
                    continue
                now = time.time()
                mid = status_matches(cid, received, since, now, None, allow_fault=allow_fault)
                received_mode = (cid >> 22) & 3
                if mid is None:
                    if received is None: reason = 'missing_kernel_timestamp'
                    elif received < since: reason = 'before_batch'
                    elif received > now: reason = 'future_timestamp'
                    elif now - received >= .1: reason = 'stale_timestamp'
                    else: reason = 'invalid_status'
                elif mode is not None and received_mode != mode:
                    observed_modes[mid] = received_mode
                    reason = 'wrong_mode'
                else:
                    missing.remove(mid)
                    modes[mid] = received_mode
                    accepted[mid] = received
                    continue
                counts[reason] = counts.get(reason, 0) + 1
                rejected[axis] = dict(reason=reason, received_at=received, mode=received_mode)
        finally:
            self.bus.settimeout(previous)
        if missing:
            wrong_modes = {mid: observed_modes[mid] for mid in missing if mid in observed_modes}
            exc = StatusTimeout(self.channel, missing, mode, wrong_modes)
            # The socket counter is cumulative and delivered with a later frame.
            # No message, or no baseline, does not establish zero drops.
            sampled = getattr(self, '_rxq_samples', 0) != prior_samples
            drops = self._rxq_drops if sampled else None
            delta = (drops-prior_drops) & 0xffffffff if sampled and prior_drops is not None else None
            exc.ack_diagnostics = dict(
                channel=self.channel, expected_mode=mode, missing_motor_ids=sorted(missing),
                batch_started_at=since, send_started_at={}, wait_timeout_ms=timeout_s*1000,
                wait_elapsed_ms=(time.monotonic()-started)*1000,
                accepted_at={str(k):v for k,v in accepted.items()},
                last_rejected={str(k):v for k,v in rejected.items()}, rejection_counts=counts,
                rxq_overflow_enabled=getattr(self,'rxq_overflow_enabled',False),
                rxq_drops_total=drops, rxq_drops_delta=delta)
            raise exc
        return modes
    def close(self):self.bus.close()
