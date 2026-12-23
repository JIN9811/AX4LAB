#!/usr/bin/env bash
# Research only. No PLC, robot or network is needed.
set -euo pipefail
cd "$(dirname "$0")"
BASE="$(realpath ../..)"
WORK="$(PYTHONPATH="$BASE" python3 -c 'from rebot_paths import resolve_paths;print(resolve_paths().work_root)')"
LAB="$(PYTHONPATH="$BASE" python3 -c 'from rebot_paths import resolve_paths;print(resolve_paths().workcell_root)')"

DATA="${AX4LAB_DATA:-$WORK/world-model-compression}"
ASSETS="${AX4LAB_UTM:-$LAB/exports/assets/utm}"
ISA="${ISAAC_PYTHON:-$HOME/IsaacSim/python.sh}"
PRED="${PREDICT_REPO:-$HOME/external_repos/cosmos-predict2.5}"
MESH="$DATA/mesh-coarse/tetmesh.npz"
RAW="$DATA/fd-comparison/raw"
RUN="${1:?supply a new experiment directory}"
RUN="$(realpath -m "$RUN")"
MODE="${2:-all}"
S="$RUN/study"
export PYTHONUNBUFFERED=1 OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=2 HF_HUB_OFFLINE=1
predict_python() {
    PYTHONPATH="$PRED" "$PRED/.venv/bin/python" "$@"
}
case "$MODE" in
    test) predict_python -m unittest discover -s tests; exit ;;
    report) predict_python report36.py "$S" "$RAW"; python3 movie36.py "$S/joint"; exit ;;
    all|pilot|newton) ;;
    *) echo 'Valid modes are all, pilot, newton, report, test' >&2; exit 2 ;;
esac
mkdir -p "$(dirname "$RUN")"
mkdir "$RUN"
if [[ "$MODE" != pilot ]]; then
    "$ISA" physics_newton.py --out "$RUN/coupon"
    common=(--mesh "$MESH" --steps 1104 --iterations 150 --voxel-mm 1.25
            --uniform --vendor "$DATA/vendor" --ramp --transfer pic --basis Q1
            --air-drag 1 --integration gimp)
    "$ISA" physics_newton.py "${common[@]}" --out "$RUN/mpm-pic" --units m --dt 0.00001
    "$ISA" physics_newton.py "${common[@]}" --out "$RUN/mpm-mm-gimp" --units mm --dt 0.000005
    # A partial run keeps its audit but cannot be rendered as a full trajectory.
    if python3 replay36.py diagnostic "$RUN/mpm-pic"; then
        "$ISA" render_rollout.py --proxy --vendor "$DATA/vendor" --utm "$ASSETS" --run "$RUN/mpm-pic"
    else
        echo 'No complete Newton replay. Check audit.json.' >&2
    fi
    [[ "$MODE" != newton ]] || exit 0
fi
# Separate exploratory track. Never takes MPM targets from the preceding stage.
python3 run_experiment.py prepare --out "$S" --mesh "$MESH"
python3 run_experiment.py calibrate --out "$S" --raw "$RAW"
"$ISA" run_experiment.py evaluate --out "$S" --raw "$RAW"
for label in A B-fit B-holdout-1 B-holdout-2 B-holdout-3; do
    python3 run_experiment.py forecast --out "$S" --label "$label"
    "$ISA" render_rollout.py --proxy --vendor "$DATA/vendor" --utm "$ASSETS" --run "$S/$label"
done
"$ISA" replay36.py export "$S"
predict_python joint.py --root "$S" --raw "$RAW" --out "$S/joint" --width 416 --height 240
predict_python report36.py "$S" "$RAW"
python3 movie36.py "$S/joint"
predict_python initial_only.py "$S"
