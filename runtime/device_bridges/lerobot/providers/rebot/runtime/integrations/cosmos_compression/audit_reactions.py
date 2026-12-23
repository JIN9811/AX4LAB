"""Independent float64 virtual-work check before self-contact activates."""
import argparse
import csv
import json
from pathlib import Path
import numpy as np


def main():
    p = argparse.ArgumentParser()
    p.add_argument('--run', type=Path, required=True)
    p.add_argument('--output', type=Path, required=True)
    args = p.parse_args()
    meta = json.loads((args.run/'newton.json').read_text())
    src = np.load(meta['mesh'])
    v = src['vertices'].astype(np.float32)
    v = (v-v.min(0))/(v.max(0)-v.min(0))*.05
    v[:,:2] -= .025
    v = v.astype(np.float64)
    t = src['tets']
    D = np.stack([v[t[:,i]]-v[t[:,0]] for i in [1,2,3]], -1)
    inv, vol = np.linalg.inv(D), np.linalg.det(D)/6
    E, nu = meta['young_pa'], meta['poisson']
    mu, lam = E/(2*(1+nu)), E*nu/((1+nu)*(1-2*nu))
    def energy(q):
        F = np.stack([q[t[:,i]]-q[t[:,0]] for i in [1,2,3]], -1)@inv
        J, B = np.linalg.det(F), F-np.eye(3)
        return float((vol*(mu/2*np.sum(B*B,(1,2))+mu*np.trace(B,axis1=1,axis2=2)
                          -mu*(J-1)+(lam+mu)/2*(J-1)**2)).sum())
    with (args.run/'force-displacement.csv').open() as f:
        rows = list(csv.DictReader(f))
    checks = []
    for frame in [1,9,23]:
        state = np.load(args.run/'states'/f'{frame:04d}.npz')
        q, tags = state['positions'].astype(np.float64), state['tags']
        h = 1e-8
        plus, minus = q.copy(), q.copy()
        plus[tags==1,2] -= h
        minus[tags==1,2] += h
        fd = (energy(plus)-energy(minus))/(2*h)
        reported = float(rows[frame]['top_reaction_N'])
        relative = abs(fd-reported)/abs(fd)
        contact = float(rows[frame]['max_self_contact_nodal_force_N'])
        checks.append({'frame':frame,'displacement_mm':float(rows[frame]['displacement_mm']),
            'reported_reaction_N':reported,'independent_float64_energy_derivative_N':fd,
            'relative_difference':relative,'self_contact_force_N':contact,
            'pass':bool(relative < .001 and contact == 0)})
    result = {'force_derivative_checks':checks,'perturbation_m':1e-8,
        'units':'coordinates m; volume m^3; modulus Pa; dU/dd yields N',
        'all_checks_pass':all(c['pass'] for c in checks),
        'scope':'Reaction summation/unit check only; not constitutive-model or mesh validation.'}
    args.output.write_text(json.dumps(result,indent=2))
    print(json.dumps(result,indent=2))
    if not result['all_checks_pass']:
        raise SystemExit(1)


if __name__ == '__main__':
    main()
