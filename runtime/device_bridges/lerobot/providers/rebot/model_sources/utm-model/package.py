"""Bundle the generated viewer and models, excluding caches and environments."""
from pathlib import Path
from zipfile import ZipFile, ZIP_DEFLATED

root=Path(__file__).resolve().parent
destination=root/'utm-model.zip'
with ZipFile(destination,'w',ZIP_DEFLATED,compresslevel=6) as archive:
    for path in sorted(root.rglob('*')):
        rel=path.relative_to(root)
        if not path.is_file() or path==destination:continue
        if any(p.startswith('.') or p=='__pycache__' for p in rel.parts):continue
        if path.suffix in ('.pyc','.log'):continue
        archive.write(path,Path('utm-model')/rel)
with ZipFile(destination) as archive:
    assert archive.testzip() is None
print(f'{destination} ({destination.stat().st_size:,} bytes)')
