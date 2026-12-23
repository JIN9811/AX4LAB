"""Publish a small content revision after model/viewer files are ready."""
import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent


def publish():
    files = ('index.html', 'viewer.js', 'scene.json')
    hashes = {name: hashlib.sha256((ROOT / name).read_bytes()).hexdigest() for name in files}
    revision = hashlib.sha256(json.dumps(hashes, sort_keys=True).encode()).hexdigest()[:16]
    data = {'revision': revision, 'files': hashes}
    temporary = ROOT / 'revision.json.tmp'
    temporary.write_text(json.dumps(data, indent=2) + '\n')
    temporary.replace(ROOT / 'revision.json')
    return data


if __name__ == '__main__':
    print(json.dumps(publish(), indent=2))
