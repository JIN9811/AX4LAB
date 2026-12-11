#!/usr/bin/env bash
set -eo pipefail
[[ ${ROS_DOMAIN_ID:-} == 75 ]] || exit 2
source /opt/ros/jazzy/setup.bash
source /workspace/install/setup.bash
source /opt/rebot-bt/install/setup.bash
export PYTHONPATH=/workspace/console:${PYTHONPATH:-}
python3 /workspace/console/runtime/planning_parameters.py --output /sim/bt.yaml --warehouse-path /sim/warehouse.sqlite3 --trajectory-directory /sim/trajectories
python3 - <<'PY'
import yaml
from pathlib import Path
p=Path('/sim/bt.yaml');d=yaml.safe_load(p.read_text());cfg=d['bt_console']['ros__parameters']
cfg.update(use_sim_time=True,groot2_port=1691)
p.write_text(yaml.safe_dump(d))
PY
exec python3 /workspace/integrations/isaac_sim/console.py
