"""Run the isolated Newton → depth → Cosmos experiment; no hardware clients."""
import argparse
import json
import os
import subprocess
import sys
from pathlib import Path


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--displacement-mm', type=float, default=20)
    parser.add_argument('--physics-only', action='store_true')
    args = parser.parse_args()
    code = Path(__file__).resolve().parent
    workspace = code.parents[1]
    sys.path.insert(0, str(workspace))
    from rebot_paths import resolve_paths
    paths = resolve_paths()
    work = paths.work_root / 'world-model-compression'
    run = args.output.resolve()
    if run.exists() and any(run.iterdir()):
        parser.error('Choose a new empty output directory to preserve previous experiments.')
    run.mkdir(parents=True, exist_ok=True)
    python = os.environ.get('ISAAC_PYTHON', str(Path.home()/'IsaacSim/python.sh'))
    env = dict(os.environ, OPENBLAS_NUM_THREADS='1', OMP_NUM_THREADS='1',
               MKL_NUM_THREADS='1', PYTHONUNBUFFERED='1', HF_HUB_DISABLE_XET='1')
    def call(name, command, cwd=workspace):
        print(name, flush=True)
        with (run / f'{name}.log').open('w') as log:
            subprocess.run([str(arg) for arg in command], cwd=cwd, env=env,
                           stdout=log, stderr=subprocess.STDOUT, check=True)
    call('newton', [python, code/'compress_newton.py', '--mesh', work/'mesh-coarse/tetmesh.npz',
        '--output', run, '--displacement-mm', args.displacement_mm, '--self-contact',
        '--iterations', 50, '--relaxations', 2, '--loading-substeps', 12, '--max-relax-batches', 128])
    call('audit', [python, code/'summarize_run.py', '--run', run])
    audit = json.loads((run/'verification.json').read_text())
    if not (audit['finite_positions'] and audit['min_tet_jacobian'] > 0 and
            audit['max_platen_penetration_mm'] < 0.001):
        raise RuntimeError('Invalid geometry; inspect verification.json before rendering.')
    if not audit['all_frames_equilibrated']:
        print('Some frames did not meet equilibrium tolerance. See verification.json; forces are provisional.', flush=True)
    call('render', [python, code/'render_rollout.py', '--run', run, '--vendor', work/'vendor',
                   '--utm', paths.workcell_root/'exports/assets/utm'])
    if not args.physics_only:
        repo = Path.home() / Path('external_repos/cosmos-transfer2.5')
        checkpoint = Path.home() / Path('.cache/huggingface/hub/models--nvidia--Cosmos-Transfer2.5-2B/snapshots') / (
            'ce8440327c632d8313c3bde69db13b627ba5cae1/general/depth/626e6618-bfcd-4d9a-a077-1409e2ce353f_ema_bf16.pt')
        call('cosmos-inference', [repo/'.venv/bin/python', code/'run_cosmos.py',
                                 '--run', run, '--checkpoint', checkpoint], cwd=repo)
    print(run, flush=True)


if __name__ == '__main__':
    main()
