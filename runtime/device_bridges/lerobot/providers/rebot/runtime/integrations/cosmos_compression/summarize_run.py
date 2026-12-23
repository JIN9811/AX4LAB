"""Numerical audit and force/displacement figure for an offline Newton run."""
import argparse
import csv
import json
from pathlib import Path

import numpy as np


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--run', type=Path, required=True)
    args = parser.parse_args()
    run = args.run
    meta = json.loads((run / 'newton.json').read_text())
    data = np.load(run / 'rollout.npz')
    q = data['positions']
    with (run / 'force-displacement.csv').open() as file:
        rows = list(csv.DictReader(file))
    numeric = lambda key: np.array([float(row[key]) for row in rows])
    displacement = numeric('displacement_mm')
    top = meta['initial_height_m'] - displacement / 1000
    penetration = np.maximum(q[:, :, 2].max(axis=1) - top, -q[:, :, 2].min(axis=1))
    initial = q[0].copy()
    affine = initial.copy()
    affine[:, 2] *= ((1000 * meta['initial_height_m'] - displacement[-1]) /
                     (1000 * meta['initial_height_m'] - displacement[0]))
    # Recompute the numeric criteria, including a loaded resume's first frame.
    equilibrium = (displacement == 0) | (
        (numeric('force_imbalance_fraction') < 0.02) &
        (numeric('free_residual_l2_N') < 0.05 * np.maximum(np.abs(numeric('top_reaction_N')), 1.0)))
    equilibrium &= np.array([row['equilibrium_pass'] == 'True' for row in rows])
    report = {
        'frames': len(q),
        'finite_positions': bool(np.isfinite(q).all()),
        'initial_extent_mm': (np.ptp(initial, axis=0) * 1000).tolist(),
        'final_extent_mm': (np.ptp(q[-1], axis=0) * 1000).tolist(),
        'max_platen_penetration_mm': float(max(0, penetration.max()) * 1000),
        'min_tet_jacobian': float(numeric('min_det_F').min()),
        'all_frames_equilibrated': bool(equilibrium.all()),
        'unconverged_frames': [int(rows[i]['frame']) for i in np.flatnonzero(~equilibrium)],
        'max_loaded_force_imbalance': float(numeric('force_imbalance_fraction')[displacement > 0].max()),
        'final_nonaffine_rms_mm': float(np.sqrt(np.mean(np.sum((q[-1] - affine)**2, axis=1))) * 1000),
        'constitutive_model': meta['constitutive_model'],
        'measured_validation': False,
        'plastic_crushing_prediction': False,
        'self_contact_enabled': meta.get('self_contact', False),
    }
    report['numerical_checks_pass'] = bool(report['finite_positions'] and
        report['min_tet_jacobian'] > 0 and report['max_platen_penetration_mm'] < 0.001 and
        report['all_frames_equilibrated'])
    (run / 'verification.json').write_text(json.dumps(report, indent=2))
    try:
        import matplotlib
        matplotlib.use('Agg')
        import matplotlib.pyplot as plt
        fig, ax = plt.subplots(figsize=(8, 4.6), layout='constrained')
        ax.plot(displacement, numeric('top_reaction_N') / 1000, label='Upper platen')
        ax.plot(displacement, numeric('bottom_reaction_N') / 1000, '--', label='Lower platen')
        if not equilibrium.all():
            ax.scatter(displacement[~equilibrium], numeric('top_reaction_N')[~equilibrium] / 1000,
                       marker='x', color='crimson', label='Equilibrium tolerance not met', zorder=4)
        ax.set(xlabel='Compression displacement (mm)', ylabel='Model reaction (kN)',
               title='Newton elastic baseline — not validated PLA crushing')
        ax.grid(alpha=0.2)
        ax.legend()
        fig.savefig(run / 'force-displacement.png', dpi=180)
        plt.close(fig)
    except ImportError:
        print('Matplotlib unavailable; numerical audit and CSV still saved.')
    print(json.dumps(report, indent=2))


if __name__ == '__main__':
    main()
