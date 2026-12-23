"""Compare untouched Qmesys CSVs with Newton; never fit or rescale the forces."""
import argparse
import csv
import hashlib
import json
from pathlib import Path

import numpy as np


def read_qm(path):
    raw = path.read_bytes()
    for encoding in ('utf-8-sig', 'cp949'):
        try:
            text = raw.decode(encoding)
            break
        except UnicodeDecodeError:
            continue
    else:
        raise ValueError(f'Unsupported encoding: {path}')
    rows = list(csv.reader(text.splitlines()))
    if rows[0] != ['Time', 'Load', 'Disp', 'Table']:
        raise ValueError(f'Unexpected Qmesys columns: {path}')
    units = [v.lower().strip() for v in rows[1]]
    if units[0] != 'sec' or units[2:] != ['mm', 'mm']:
        raise ValueError(f'Unexpected units: {path}')
    if units[1] not in ('kgf', 'n', 'kn'):
        raise ValueError(f'Unexpected load unit: {units[1]}')
    factor = {'kgf': 9.80665, 'n': 1.0, 'kn': 1000.0}[units[1]]
    a = np.array([[float(v) for v in r] for r in rows[2:] if r], dtype=float)
    if not np.isfinite(a).all() or (np.diff(a[:, 0]) < 0).any():
        raise ValueError(f'Invalid numbers/time order: {path}')
    if (np.diff(a[:, 2]) < -1e-9).any():
        raise ValueError('Loading/unloading branches require explicit separation; do not sort them together.')
    t, d, f = a[:, 0], a[:, 2], a[:, 1] * factor
    # Machine displacement and force zeros are retained. No assumed contact shift.
    return d, f, {
        'path': str(path.resolve()), 'sha256': hashlib.sha256(raw).hexdigest(),
        'encoding': encoding, 'source_units': rows[1], 'force_multiplier_to_N': factor,
        'samples': len(a), 'time_span_s': float(t[-1] - t[0]),
        'displacement_span_mm': float(d[-1] - d[0]),
        'average_crosshead_rate_mm_min': float(60 * (d[-1] - d[0]) / (t[-1] - t[0])),
        'initial_recorded_displacement_mm': float(d[0]), 'initial_recorded_force_N': float(f[0]),
        'duplicate_displacement_samples': int(len(d) - len(np.unique(d))),
        'loading_monotonic': True, 'finite': True,
    }


def unique_curve(d, f):
    # Repeated 0.01 mm instrument bins are averaged only for interpolation/metrics.
    x, inverse, counts = np.unique(d, return_inverse=True, return_counts=True)
    return x, np.bincount(inverse, weights=f) / counts


def metrics(d, f, maximum=20.0):
    x, y = unique_curve(d, f)
    low = max(0., float(x[0]))
    high = min(maximum, float(x[-1]))
    xx = np.r_[low, x[(x > low) & (x < high)], high]
    yy = np.interp(xx, x, y)
    force = {str(v): float(np.interp(v, x, y)) if x[0] <= v <= x[-1] else None
             for v in [2, 5, 10, 20]}
    loading = (d >= low) & (d <= high)
    peak_index = np.flatnonzero(loading)[np.argmax(f[loading])]
    slope_mask = (x >= .2) & (x <= .8)
    slope = float(np.polyfit(x[slope_mask], y[slope_mask], 1)[0]) if slope_mask.sum() >= 3 else None
    return {'force_N_at_mm': force, 'work_J': float(np.trapezoid(yy, xx) / 1000),
            'work_interval_mm': [low, high], 'peak_N_in_interval': float(f[peak_index]),
            'peak_displacement_mm': float(d[peak_index]),
            'initial_secant_fit_N_per_mm_0p2_to_0p8': slope,
            'force_offset_removed_N': 0., 'displacement_offset_removed_mm': 0.}


def main():
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    p = argparse.ArgumentParser()
    p.add_argument('--run', required=True, type=Path)
    p.add_argument('--measurements', required=True, type=Path)
    args = p.parse_args()
    out = args.measurements
    manifest = json.loads((out/'retrieved-manifest.json').read_text())
    selected, excluded = [], []
    for item in manifest:
        identity = item['identity']
        (selected if identity['test_no'] == '3Axis' and identity['sample_no'] in ['1','2','3']
         else excluded).append(item)
    if len(selected) != 3:
        raise ValueError('Expected user-confirmed 3Axis_1, 3Axis_2, 3Axis_3')
    with (args.run/'force-displacement.csv').open() as file:
        rows = list(csv.DictReader(file))
    numeric = lambda key: np.array([float(r[key]) for r in rows])
    sd, sf = numeric('displacement_mm'), numeric('top_reaction_N')
    meta = json.loads((args.run/'newton.json').read_text())
    audit = json.loads((args.run/'verification.json').read_text())
    report = {
        'schema': 'ax4lab.newton_fd_comparison.v1',
        'specimen_match': 'User confirmed 3Axis_1~3 are the 50 mm Gyroid tests on 2026-12-04.',
        'orientation_map': None,
        'replicate_assumption': False,
        'experimental_STL_hash_available': False,
        'newton_STL_sha256': 'ed793153f6c2e2f2687b0f83cd062c518b3f6f18e8bf4f4cdc05b631d9b6482a',
        'method': 'Recorded machine zeros retained; kgf converted to N; no fitting, smoothing, force scaling, or contact-onset alignment. Repeated displacement bins averaged for metric interpolation only.',
        'displacement_kind': 'UTM crosshead travel, not independently measured specimen shortening; machine compliance not corrected.',
        'simulation': {'run': str(args.run.resolve()), 'metrics': metrics(sd, sf), 'audit': audit,
                       'constitutive_model': meta['constitutive_model'],
                       'force_source': 'Upper platen reaction; lower reaction also plotted'},
        'experiments': [], 'excluded': [], 'force_ratio_ranges': {},
        'interpretation': 'Elastic Newton baseline does not reproduce the measured post-peak collapse plateau. This comparison is not a calibrated or validated PLA failure model.',
    }
    fig, (ax, zoom) = plt.subplots(1, 2, figsize=(12, 5.2))
    colors = ['#007F8B', '#C86B12', '#7751A8']
    for item, color in zip(sorted(selected, key=lambda i:i['identity']['sample_no']), colors):
        path = Path(item['local_path'])
        d, f, provenance = read_qm(path)
        assert provenance['sha256'] == item['sha256']
        m = metrics(d, f)
        report['experiments'].append({'name': path.stem.removeprefix('Compression_'),
            'identity': item['identity'], 'source': item['source'], 'provenance': provenance, 'metrics': m})
        for axis in (ax, zoom):
            axis.plot(d, f/1000, color=color, lw=1.4, label=path.stem.removeprefix('Compression_'))
    ax.plot(sd, sf/1000, color='#BE263D', lw=2.1, label='Newton: elastic model')
    ax.plot(sd, numeric('bottom_reaction_N')/1000, color='#BE263D', ls='--', lw=1., label='Newton: lower reaction')
    bad = audit['unconverged_frames']
    if bad:
        indices = [i for i, r in enumerate(rows) if int(r['frame']) in bad]
        ax.scatter(sd[indices], sf[indices]/1000, color='#402028', marker='x', s=25,
                   label='Equilibrium criterion not met', zorder=4)
    for axis in (ax, zoom):
        axis.set(xlim=(0,20), xlabel='Recorded compression displacement (mm)', ylabel='Force (kN)')
        axis.set_ylim(bottom=0)
        axis.grid(alpha=.22)
        axis.legend(fontsize=8, loc='upper left')
    ax.set_title('Newton vs measured tests — common force scale', fontsize=11)
    zoom.set_title('Measured curves — expanded force scale', fontsize=11)
    fig.suptitle('AX4LAB · 50 mm PLA Gyroid · 0–20 mm compression', fontsize=14)
    fig.tight_layout(rect=(0,.08,1,.91))
    fig.text(.5,.025,'3Axis_1–3 confirmed by user; axis mapping unknown. No fitted scaling. Newton omits plasticity and fracture.',
             ha='center', fontsize=9)
    fig.savefig(out/'comparison.png', dpi=190)
    fig.savefig(out/'comparison.svg')
    plt.close(fig)
    for point in ['2','5','10','20']:
        exp = [r['metrics']['force_N_at_mm'][point] for r in report['experiments']]
        sim = report['simulation']['metrics']['force_N_at_mm'][point]
        report['force_ratio_ranges'][point] = {'simulation_N':sim,'measured_N_min':min(exp),
            'measured_N_max':max(exp),'model_over_measured_min':sim/max(exp),'model_over_measured_max':sim/min(exp)}
    for item in excluded:
        d, f, prov = read_qm(Path(item['local_path']))
        report['excluded'].append({'identity': item['identity'], 'sha256':prov['sha256'],
            'reason':'Not in the user-confirmed 3Axis_1–3 comparison set.', 'max_force_N':float(max(f)),
            'average_crosshead_rate_mm_min':prov['average_crosshead_rate_mm_min']})
    (out/'comparison.json').write_text(json.dumps(report,ensure_ascii=False,indent=2))
    with (out/'metrics.csv').open('w') as file:
        writer=csv.writer(file);writer.writerow(['source','F_2mm_N','F_5mm_N','F_10mm_N','F_20mm_N','work_to_20mm_J'])
        for name,m in [('Newton',report['simulation']['metrics'])]+[(r['name'],r['metrics']) for r in report['experiments']]:
            writer.writerow([name,*[m['force_N_at_mm'][s] for s in ['2','5','10','20']],m['work_J']])
    print(json.dumps(report['force_ratio_ranges'],indent=2))


if __name__ == '__main__':
    main()
