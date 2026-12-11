#!/usr/bin/env bash
set -eo pipefail
source /opt/ros/jazzy/setup.bash
if [[ -f /workspace/install/setup.bash ]]; then source /workspace/install/setup.bash; fi
source /opt/rebot-bt/install/setup.bash
export PYTHONPATH=/opt/rebot-tasks/console:${PYTHONPATH:-}
mkdir -p "$HOME"
mode=${REBOT_TASKS_MODE:-simulation}
if [[ "$mode" == planning ]]; then
  python3 /opt/rebot-tasks/console/runtime/planning_parameters.py --output /tmp/rebot-tasks-planning.yaml --warehouse-path /workspace/.runtime/warehouse/moveit.sqlite3
  config=/tmp/rebot-tasks-planning.yaml
elif [[ "$mode" == simulation ]]; then
  config=/opt/rebot-bt/install/rebot_bt_console/share/rebot_bt_console/config/simulation.yaml
else
  exit 2
fi
exec python3 -m rebot_tasks.server --host "${REBOT_TASKS_HTTP_HOST:-127.0.0.1}" \
  --mode "$mode" --data /data --static /opt/rebot-tasks/console/web/dist --bt-config "$config"
