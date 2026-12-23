#!/usr/bin/env bash
# Run from the AX4LAB workcell checkout, without loading ROS or motor services.
set -euo pipefail
here=$(cd -- "$(dirname -- "$0")" && pwd)
cd "$here/../.."
data=${AX4_COMPRESSION_DATA:-"$(cd ../.. && pwd)/work/world-model-compression"}
study="$data/material-policy"
python=${AX4_COSMOS_PYTHON:-"$HOME/external_repos/cosmos/.venv/bin/python"}
edge=${AX4_EDGE_SNAPSHOT:-"$HOME/.cache/huggingface/hub/models--nvidia--Cosmos3-Edge/snapshots/6afc1256321c3a8e623d89be3bc5117a1e90f96b"}
isaac=${AX4_ISAAC_PYTHON:-"$HOME/IsaacSim/python.sh"}
ax4=${AX4LAB_ROOT:-"$HOME/autonomous_researcher"}
export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=2 HF_HUB_OFFLINE=1
function material_python() {
    PYTHONPATH="$study/vendor" "$python" "$@"
}
function policy_main() {
    material_python -m integrations.material_policy "$@"
}
case "${1:-}" in
    setup)
        uv pip install --python "$python" --target "$study/vendor" --no-deps -r "$here/overlay-requirements.txt"
        ;;
    test)
        export PYTEST_DISABLE_PLUGIN_AUTOLOAD=1
        material_python -m pytest -q integrations/material_policy integrations/cosmos_compression/tests
        ;;
    isaaclab)
        shift
        "$isaac" -m integrations.material_policy.isaac_replay "$@"
        ;;
    compare)
        shift
        material_python -m integrations.material_policy.compare "$@"
        ;;
    reproduce)
        out=${2:?Provide an unused absolute output directory}
        [[ "$out" = /* && ! -e "$out" ]] || { echo "Use a new absolute output directory" >&2; exit 2; }
        mkdir -p "$out"
        if [[ ! -f "$study/edge.npz" ]]; then
            policy_main encode --snapshot "$edge" --out "$study/edge.npz"
        fi
        runs="$data/experiments/gyroid36-20261212"
        policy_main replay --raw "$data/fd-comparison/raw" --context "$study/edge.npz" \
            --target "${3:-$here/example_target.csv}" --newton "$runs/mpm-pic" "$runs/mpm-mm-gimp" --out "$out/replay"
        policy_main propose --checkpoint "$out/replay/v3" --ax4lab "$ax4" --out "$out/candidate"
        material_python -m integrations.material_policy.compare --replay "$out/replay" --out "$out/policy_comparison.json"
        "$isaac" -m integrations.material_policy.isaac_replay --checkpoint "$out/replay/v3" --out "$out/isaaclab"
        ;;
    *) policy_main "$@" ;;
esac
