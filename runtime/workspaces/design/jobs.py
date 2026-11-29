"""Receipt verification; no numerical work runs in this module."""
import hashlib
import json
from pathlib import Path

from .engine import request_sha256
from .profiles import DesignError

TERMINAL = {'succeeded', 'failed', 'cancelled', 'interrupted'}
ARTIFACTS = {'stl': ('geometry.stl', 'model/stl'), 'section_svg': ('section.svg', 'image/svg+xml'),
             'original_stl': ('geometry_original.stl', 'model/stl')}


def contained(root, path):
    root, path = Path(root).absolute(), Path(path).absolute()
    if not path.is_relative_to(root) or any(p.is_symlink() for p in (path, *path.parents)):
        raise DesignError('artifact_invalid', 'Artifact containment violation')
    return path


def verify_receipt(job, root, receipt):
    try:
        return _verify_receipt(job, root, receipt)
    except DesignError:
        raise
    except (OSError, ValueError, TypeError, KeyError) as exc:
        raise DesignError('artifact_invalid', 'Artifact or receipt is missing or unreadable') from exc


def _verify_receipt(job, root, receipt):
    if (not isinstance(receipt, dict) or receipt.get('schema') != 'ax4lab.geometry_receipt.v1'
            or receipt.get('ok') is not True or receipt.get('request') != job['request']
            or receipt.get('request_sha256') != request_sha256(job['request'])
            or receipt.get('source_fingerprint') != job['source_fingerprint']
            or receipt.get('identity') != {'job_id':job['id']}):
        raise DesignError('artifact_invalid', 'Worker receipt does not match accepted job')
    receipt_path = contained(root, root/'result/receipt.json')
    if json.loads(receipt_path.read_text()) != receipt:
        raise DesignError('artifact_invalid', 'Stored receipt mismatch')
    artifacts = receipt.get('artifacts')
    expected = job.get('expected_artifacts', ['stl'])
    if (not isinstance(artifacts, dict) or set(artifacts) != set(expected) or
            not set(expected) <= set(ARTIFACTS) or 'stl' not in expected):
        raise DesignError('artifact_invalid', 'Missing or unexpected artifact')
    for key, item in artifacts.items():
        basename, mime = ARTIFACTS[key]
        if item.get('basename') != basename or item.get('media_type', mime) != mime:
            raise DesignError('artifact_invalid', 'Unexpected artifact basename/type')
        file = contained(root, root/'result'/basename)
        digest = hashlib.sha256()
        with file.open('rb') as stream:
            for block in iter(lambda: stream.read(1024*1024), b''):
                digest.update(block)
        if file.stat().st_size != item.get('size_bytes') or digest.hexdigest() != item.get('sha256'):
            raise DesignError('artifact_invalid', 'Artifact file hash mismatch')
    return contained(root, root/'result/geometry.stl')
