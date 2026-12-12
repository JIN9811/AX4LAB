"""Verify that captures use the model files recorded at worker startup."""
import hashlib
import subprocess


def verify_checkout(path, commit, *paths):
    actual = subprocess.check_output(['git', '-C', str(path), 'rev-parse', 'HEAD'], text=True).strip()
    if actual != commit:
        raise ValueError(f'Unexpected revision at {path}: {actual}, expected {commit}')
    subprocess.run(['git', '-C', str(path), 'diff', '--exit-code', 'HEAD', '--', *paths],
                   check=True, stdout=subprocess.DEVNULL)
    return actual


def file_identity(path):
    stat = path.stat()
    return stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns


def digest_file(path):
    with path.open('rb') as fp:
        return hashlib.file_digest(fp, 'sha256').hexdigest()


class ModelFiles:
    def __init__(self, paths):
        self.identities = {path: file_identity(path) for path in paths}
        self.digests = {path: digest_file(path) for path in self.identities}
        self.verify()

    def verify(self):
        for path, identity in self.identities.items():
            current = file_identity(path)
            if current != identity:
                if digest_file(path) != self.digests[path] or file_identity(path) != current:
                    raise ValueError(f'Model file changed since loading: {path}')
                self.identities[path] = current
