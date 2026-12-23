"""Copy specified historical UTM CSVs through the existing AX4LAB bridge.

Only /raw-data/search, /raw-data/collect and /artifacts/{id} are used.
No GUI operation, test start, actuator command, or connection-setting mutation.
Credentials stay in the existing local connection file and are never logged.
"""
import argparse
import base64
import hashlib
import json
from pathlib import Path
from urllib.parse import quote

import requests


def main():
    p = argparse.ArgumentParser()
    p.add_argument('--connection', type=Path, required=True)
    p.add_argument('--output', type=Path, required=True)
    p.add_argument('--test-no', default='3Axis')
    p.add_argument('--samples', nargs='+', default=['1','2','3'])
    args = p.parse_args()
    if args.output.exists() and any(args.output.iterdir()):
        p.error('Use a new empty directory; original archives must not be overwritten.')
    c = json.loads(args.connection.read_text())
    session = requests.Session()
    session.headers[c['token_header']] = c['internal_key']
    base = c['bridge_url'].rstrip('/')
    raw = args.output/'raw'
    raw.mkdir(parents=True)
    def post(endpoint, payload):
        r = session.post(base+endpoint, json=payload, timeout=30)
        r.raise_for_status()
        d = r.json()
        if not d.get('ok'):
            raise RuntimeError(f'{endpoint}: {d.get("status")}: {d.get("message", "")}')
        return d
    records = []
    for sample in args.samples:
        identity = {'test_no':args.test_no, 'sample_no':sample}
        found = post('/raw-data/search', identity)
        copied = post('/raw-data/collect', {**identity, 'run_id':'newton-fd-historical',
            'specimen_id':f'{args.test_no}-{sample}', 'not_before_unix':1, 'stable_for_sec':.1})
        artifact = copied['output_artifacts'][0]
        r = session.get(base+'/artifacts/'+quote(artifact['artifact_id'], safe=''), timeout=30)
        r.raise_for_status()
        result = r.json()
        content = base64.b64decode(result['content_base64'], validate=True)
        digest = hashlib.sha256(content).hexdigest()
        if digest != result['sha256'] or digest != artifact['sha256']:
            raise ValueError('Downloaded file checksum does not match the remote artifact.')
        name = found['file']['name']
        if Path(name).name != name or '/' in name or '\\' in name:
            raise ValueError('Unsafe remote basename.')
        target = raw/name
        target.write_bytes(content)
        records.append({'identity':identity,'source':found['file'],'artifact_id':artifact['artifact_id'],
                        'sha256':digest,'local_path':str(target.resolve()),
                        'acquisition_purpose':'Historical comparison; not a new physical test.'})
        (args.output/'retrieved-manifest.json').write_text(json.dumps(records,ensure_ascii=False,indent=2))
        print(f'{name}: {len(content)} bytes, SHA-256 verified')


if __name__ == '__main__':
    main()
