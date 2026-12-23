"""Durable idempotent localization jobs. No ROS or hardware imports."""
import json
import sqlite3
import time
import uuid
from .object_localization import validate_request

class JobStore:
    def __init__(self,path):
        self.path=str(path)
        with self.connect() as db:
            db.execute('CREATE TABLE IF NOT EXISTS jobs (id TEXT PRIMARY KEY, key TEXT UNIQUE, request TEXT, status TEXT, created REAL, result TEXT)')
    def connect(self):return sqlite3.connect(self.path,timeout=5)
    @staticmethod
    def decode(row):
        if row is None:raise KeyError('Job not found')
        return dict(job_id=row[0],request=json.loads(row[2]),status=row[3],created_at=row[4],result=json.loads(row[5]) if row[5] else None)
    def get(self,job_id):
        with self.connect() as db:return self.decode(db.execute('SELECT * FROM jobs WHERE id=?',(job_id,)).fetchone())
    def submit(self,key,request):
        if not isinstance(key,str) or not 1<=len(key)<=128:raise ValueError('Idempotency-Key required (1..128 characters)')
        payload=json.dumps(validate_request(request),sort_keys=True)
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            row=db.execute('SELECT * FROM jobs WHERE key=?',(key,)).fetchone()
            if row:
                if row[2]!=payload:raise ValueError('Idempotency-Key reused with different request')
                return self.decode(row),False
            if db.execute("SELECT 1 FROM jobs WHERE status='running'").fetchone():raise RuntimeError('Another localization job is active')
            job_id=uuid.uuid4().hex
            db.execute('INSERT INTO jobs VALUES (?,?,?,?,?,?)',(job_id,key,payload,'running',time.time(),None))
        return self.get(job_id),True
    def finish(self,job_id,result):
        with self.connect() as db:db.execute('UPDATE jobs SET status=?, result=? WHERE id=?',(result['status'],json.dumps(result),job_id))
    def interrupt_active(self):
        with self.connect() as db:
            ids=[r[0] for r in db.execute("SELECT id FROM jobs WHERE status='running'")]
            db.execute("UPDATE jobs SET status='interrupted',result=? WHERE status='running'",(json.dumps({'status':'interrupted','updated':None,'error':'Server restarted; inspect execution evidence before retry'}),))
            return ids


def worker_failure(backend,error,launched=True):
    uncertain=backend=='hardware' and launched
    return {'status':'outcome_uncertain' if uncertain else 'failed',
            'updated':None if uncertain else False,'error':str(error),'backend':backend}
