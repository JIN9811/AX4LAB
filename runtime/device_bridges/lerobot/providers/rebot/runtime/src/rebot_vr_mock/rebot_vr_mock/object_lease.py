"""Whole-job reservation for planning action proxies; call under proxy lock.
A stale claim stays reserved until the owner explicitly releases while idle.
No torque, hardware or transport operations live here.
"""
class ScanLease:
    def __init__(self,timeout=5.):
        self.token=None;self.renewed=0.;self.timeout=timeout
    def request(self,op,token,now,busy):
        accepted=False
        if not isinstance(token,str) or not 1<=len(token)<=128:
            return {'accepted':False,'token':token,'reason':'Invalid token'}
        if op=='claim' and not busy and self.token is None:
            self.token=token;self.renewed=now;accepted=True
        elif op=='renew' and self.token==token and now-self.renewed<self.timeout:
            self.renewed=now;accepted=True
        elif op=='release' and self.token==token and not busy:
            self.token=None;accepted=True
        return {'accepted':accepted,'token':token,'op':op,'owner':self.token,
                'stale':self.token is not None and now-self.renewed>=self.timeout}
    def allows(self,frame,now):
        if self.token is None:return not frame.startswith('object-scan:')
        return frame=='object-scan:'+self.token and 0<=now-self.renewed<self.timeout
