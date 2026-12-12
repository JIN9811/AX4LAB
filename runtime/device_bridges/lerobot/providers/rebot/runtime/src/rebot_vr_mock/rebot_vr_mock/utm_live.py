"""QM100T gap tracking. Uses the existing serial owner; never drives the machine."""
import json
import os
from pathlib import Path
import tempfile
import time
from urllib.parse import quote
from urllib.error import HTTPError
from urllib.request import Request
from .workcell_live import SerialReader, finite

# Workcell contact calibration shared with AX4LAB Virtual Lab (2026-11-30).
REFERENCE_ABS_MM=314.46
REFERENCE_GAP_MM=367.
MAX_AGE_S=2.


def fresh_timestamp(stamp,now):
    return finite(stamp) and 0<=now-stamp<=MAX_AGE_S


def checked_gap(value):
    if not finite(value) or not 0<=value<=740:
        raise ValueError('Platen gap must be a finite number from 0 to 740 mm')
    return float(value)


def displacement(snapshot,now):
    if not isinstance(snapshot,dict):raise ValueError('Serial API unavailable; retaining gap')
    if snapshot.get('state')!='connected' or snapshot.get('stale') is not False:
        raise ValueError('Serial disconnected or stale; retaining gap')
    age=snapshot.get('age_s');m=snapshot.get('measurement')
    if not finite(age) or not 0<=age<=MAX_AGE_S or not isinstance(m,dict):
        raise ValueError('Serial measurement stale or missing; retaining gap')
    stamp=m.get('received_at')
    if not fresh_timestamp(stamp,now):
        raise ValueError('Serial timestamp stale; retaining gap')
    values,units=m.get('values'),m.get('units')
    if (m.get('valid') is not True or m.get('checksum_valid') is not True
            or not isinstance(values,dict) or not isinstance(units,dict)
            or units.get('disp2')!='mm' or not finite(values.get('disp2'))):
        raise ValueError('Invalid DISP2 measurement; retaining gap')
    profile=snapshot.get('profile_id')
    if not isinstance(profile,str) or not profile:raise ValueError('Missing QM profile')
    return profile,abs(values['disp2'])


class GapState:
    def __init__(self,gap):
        self.gap=checked_gap(gap);self.mode='serial';self.references={}
        self.snapshot=None;self.connected=False;self.profile_id='';self.error='Waiting for serial data'
        self.received_at=None
        self.source='config'

    def observe(self,snapshot,*,now=None):
        now=time.time() if now is None else now
        self.snapshot=snapshot
        try:
            profile,value=displacement(snapshot,now)
            ref=self.references.get(profile,[REFERENCE_ABS_MM,REFERENCE_GAP_MM])
            gap=checked_gap(ref[1]-(value-ref[0]))
        except ValueError as exc:
            self.connected=False;self.received_at=None;self.error=str(exc);return
        self.profile_id=profile;self.connected=True;self.error=''
        self.received_at=snapshot['measurement']['received_at']
        if self.mode=='serial':self.gap=gap;self.source='serial'

    def expire(self,*,now=None):
        now=time.time() if now is None else now
        if not self.connected or fresh_timestamp(self.received_at,now):
            return False
        self.connected=False
        self.error='Serial timestamp stale; retaining gap'
        return True

    def input_gap(self,value,*,now=None,calibrate=True):
        value=checked_gap(value);now=time.time() if now is None else now
        try:profile,raw=displacement(self.snapshot,now)
        except ValueError:profile=None
        if calibrate and profile:
            self.references[profile]=[raw,value];self.mode='serial'
        else:self.mode='manual'
        self.gap=value;self.source='manual'

    def reconnect(self):
        self.mode='serial'

    def save(self,path,*,gap):
        path=Path(path);path.parent.mkdir(parents=True,exist_ok=True)
        data={'schema':1,'gap_mm':checked_gap(gap),'mode':self.mode,'references':self.references}
        fd,tmp=tempfile.mkstemp(prefix=path.name+'.',dir=path.parent)
        try:
            with os.fdopen(fd,'w') as f:json.dump(data,f,allow_nan=False)
            os.replace(tmp,path)
        finally:Path(tmp).unlink(missing_ok=True)

    @classmethod
    def load(cls,path,default):
        path=Path(path)
        if not path.exists():return cls(default)
        data=json.loads(path.read_text())
        if not isinstance(data,dict) or data.get('schema')!=1:raise ValueError('Invalid saved UTM state')
        state=cls(data['gap_mm']);state.source='saved'
        if data.get('mode') not in ('manual','serial'):raise ValueError('Invalid saved UTM mode')
        refs=data.get('references')
        if not isinstance(refs,dict):raise ValueError('Invalid saved UTM references')
        for key,ref in refs.items():
            if (not key or not isinstance(ref,list) or len(ref)!=2
                    or not finite(ref[0]) or ref[0]<0):raise ValueError('Invalid saved UTM reference')
            checked_gap(ref[1])
        state.mode=data['mode'];state.references=refs
        return state


class UTMSerialClient(SerialReader):
    """GET snapshots; explicit Reconnect may reopen only the selected QM reader."""
    def __init__(self,base_url,*,get_json=None,post_json=None):
        super().__init__(base_url,get_json)
        self.post_json=post_json or self._post_session

    def _post_session(self,path):
        request=Request(self.base+path,data=b'',method='POST',headers={'Accept':'application/json'})
        try:
            with self.opener.open(request,timeout=2.) as response:
                response.read(1024*1024+1)
        except HTTPError as exc:
            with exc:
                try: detail=json.loads(exc.read(4096)).get('detail')
                except (ValueError, AttributeError): detail=None
            if isinstance(detail,dict) and isinstance(detail.get('message'),str):
                raise RuntimeError(f"QM100T reconnect failed: {detail['message']}") from exc
            raise

    def read(self,profile_id='',*,reconnect=False):
        if reconnect or not self.allowed or time.monotonic()-self.profiles_at>10:
            self.profiles()
        if not profile_id:
            if len(self.allowed)!=1:raise ValueError('Expected one QM100T profile; set serial_profile_id explicitly')
            profile_id=next(iter(self.allowed))
        data=self.latest(profile_id)  # Enforces the QM-only allowlist before POST.
        if reconnect:
            try:displacement(data,time.time())
            except ValueError:
                path='/api/serial/profiles/'+quote(profile_id,safe='')
                # AX4LAB's connect is a no-op for an open but stalled reader.
                # A fresh, valid measurement keeps the shared session intact.
                if data.get('state')=='connected':self.post_json(path+'/disconnect')
                self.post_json(path+'/connect')
                data=self.latest(profile_id)
        return data
