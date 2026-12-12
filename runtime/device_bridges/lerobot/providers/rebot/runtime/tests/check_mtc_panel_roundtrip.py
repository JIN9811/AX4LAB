"""Check native RViz DisplaySolution output without any action client or motor command."""
from pathlib import Path
import copy,sys
sys.path.insert(0,'/workspace/tools')
from rclpy.serialization import deserialize_message
from moveit_task_constructor_msgs.msg import Solution
from mtc_repeat import matches_panel_solution
p=Path('/workspace/.runtime/mtc-build')
a=deserialize_message((p/'published.cdr').read_bytes(),Solution)
b=deserialize_message((p/'panel.cdr').read_bytes(),Solution)
assert b.task_id=='' and not b.sub_solution
assert matches_panel_solution(b,a),'Native MTC Exec serialization rejected'
for field in ('positions','velocities','accelerations'):
 changed=copy.deepcopy(b);v=getattr(changed.sub_trajectory[1].trajectory.joint_trajectory.points[0],field);v[0]+=.001
 assert not matches_panel_solution(changed,a),field
changed=copy.deepcopy(b);changed.sub_trajectory=changed.sub_trajectory[1:]
assert not matches_panel_solution(changed,a),'Partial path must be rejected'
changed=copy.deepcopy(b);changed.sub_trajectory[1].trajectory.joint_trajectory.points[-1].time_from_start.nanosec+=100
assert not matches_panel_solution(changed,a),'Timing changes must be rejected'
print('PASS: actual RViz roundtrip accepted')
