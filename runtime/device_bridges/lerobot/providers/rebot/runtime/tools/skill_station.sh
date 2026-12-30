#!/usr/bin/env bash
set -e
cd "$(dirname "$0")/.."
work=$(/usr/bin/python3 -c 'from rebot_paths import resolve_paths; print(resolve_paths().work_root)')
source /opt/ros/jazzy/setup.bash
ros="$work/grasp-search-ros/root/opt/ros/jazzy"
export PYTHONPATH="$ros/lib/python3.12/site-packages:$PYTHONPATH" LD_LIBRARY_PATH="$ros/lib:$LD_LIBRARY_PATH"
export ROS_DOMAIN_ID="${ROS_DOMAIN_ID:-73}" ROS_AUTOMATIC_DISCOVERY_RANGE=LOCALHOST
export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 MKL_NUM_THREADS=1 NUMEXPR_NUM_THREADS=1
exec /usr/bin/python3 tools/skill_station.py "$@"
