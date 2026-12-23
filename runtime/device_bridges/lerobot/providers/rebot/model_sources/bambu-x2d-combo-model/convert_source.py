#!/usr/bin/env python3
"""Convert the F3D's ASM BReps using FreeCAD + InventorLoader, offline.

Run with FreeCAD's Python; put FreeCAD/lib and InventorLoader on PYTHONPATH.
Requires zstandard, olefile. The source author did not supply engineering CAD.
"""
import argparse
import json
import re
import struct
import zipfile
from pathlib import Path


def unpack(source, destination):
    import zstandard
    raw = source.read_bytes()
    with zipfile.ZipFile(source) as archive:
        for info in archive.infolist():
            if info.is_dir():
                continue
            target = (destination / info.filename).resolve()
            if not target.is_relative_to(destination.resolve()):
                raise ValueError('Unsafe archive path')
            if info.compress_type == 93:
                n, e = struct.unpack_from('<HH', raw, info.header_offset + 26)
                start = info.header_offset + 30 + n + e
                data = zstandard.ZstdDecompressor().decompress(
                    raw[start:start + info.compress_size], max_output_size=info.file_size)
            else:
                data = archive.read(info)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)


def component_labels(extracted):
    data = (extracted / 'FusionDesignSegmentType1/BulkStream.dat').read_bytes()
    strings = [m.group().decode('utf-16le') for m in re.finditer(rb'(?:[ -~]\x00){4,}', data)]
    groups = []
    current = None
    for i, value in enumerate(strings):
        if value.startswith('BREP.'):
            current = dict(name=strings[i-1], file=value, labels=[])
            groups.append(current)
        elif current is not None and value == 'PrismMaterial-018' and i+1 < len(strings):
            label = strings[i+1]
            if not re.match(r'^[0-9a-f]{8}-', label, re.I):
                current['labels'].append(label)
    for a, b in zip(groups, groups[1:]):
        if a['labels'] and a['labels'][-1] == b['name']:
            a['labels'].pop()
    # The design stream resumes the parent AMS bodies after the lid component.
    # Those 34 labels belong to its parent BRep, not to the one-body glass lid.
    ams = next(g for g in groups if g['name'] == '09  AMS 2 Pro')
    lid = next(g for g in groups if g['name'] == 'Clear domed lid')
    ams['labels'].extend(lid['labels'][1:])
    lid['labels'] = lid['labels'][:1]
    return groups


def main():
    import FreeCAD
    import FreeCADGui
    FreeCADGui.showMainWindow()  # QT_QPA_PLATFORM=offscreen; required by ImportGui.
    import Part
    import MeshPart
    from Acis import AcisReader
    from Acis2Step import export
    from importerSAT import resolveNodes
    from importerUtils import setDumpFolder

    parser = argparse.ArgumentParser()
    parser.add_argument('--work', type=Path, required=True)
    args = parser.parse_args()
    root = Path(__file__).resolve().parent
    extracted = args.work / 'extracted'
    unpack(root / 'sources/grabcad/Bambu Lab X2D Combo - Cable-free.f3d', extracted)
    extracted /= 'FusionAssetName[Active]'
    out = root / 'sources/converted'
    out.mkdir(parents=True, exist_ok=True)
    setDumpFolder(str(args.work / 'converted.sat'))
    report = []
    for gi, group in enumerate(component_labels(extracted)):
        source = extracted / 'Breps.BlobParts' / group['file']
        reader = AcisReader(source.open('rb'))
        reader.name = source.stem
        reader.readBinary()
        bodies = resolveNodes(reader)
        assert len(bodies) == len(group['labels']), (group['name'], len(bodies), len(group['labels']))
        step = export(str(source), reader.header, bodies)
        shape = Part.Shape()
        shape.read(step)
        children = shape.childShapes() if len(bodies) > 1 else [shape]
        assert len(children) == len(bodies), (group['name'], len(children), len(bodies))
        print(gi, group['name'], len(children), flush=True)
        for bi, body in enumerate(children):
            active = bi < len(group['labels'])
            label = group['labels'][bi] if active else f'Unlisted retained BRep body {bi}'
            mesh = MeshPart.meshFromShape(Shape=body, LinearDeflection=0.18,
                                          AngularDeflection=0.15, Relative=False)
            vertices, faces = mesh.Topology
            assert len(faces) > 0, (group['name'], label)
            item = dict(id=f'g{gi:02d}_b{bi:03d}', group=group['name'], label=label, active=active,
                        source_brep=group['file'], vertices_mm=[list(v) for v in vertices], faces=faces)
            (out / (item['id'] + '.json')).write_text(json.dumps(item, separators=(',', ':')))
            b = body.BoundBox
            report.append({k:v for k,v in item.items() if k not in ('vertices_mm','faces')} |
                          dict(bounds_mm=[[b.XMin,b.YMin,b.ZMin],[b.XMax,b.YMax,b.ZMax]],
                               triangles=len(faces), closed=body.isClosed()))
    (out / 'manifest.json').write_text(json.dumps(report, indent=2))
    print('Converted', len(report), 'parts', flush=True)


if __name__ == '__main__':
    main()
