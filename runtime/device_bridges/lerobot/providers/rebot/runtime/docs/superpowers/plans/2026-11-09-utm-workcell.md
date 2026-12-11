# UTM and measured table workcell implementation plan

Goal: integrate the completed QM100T into existing MoveIt launches and complete
the table's photographed aluminium extrusion underframe. Keep world Z=0 at the
tabletop and preserve all robot mount coordinates, joint limits and motor code.

Architecture: `workcell.py` owns measured table configuration and static URDF
assembly. `utm_scene.py` owns model kinematics, RViz meshes and MoveIt collision
objects. Existing launches start that scene publisher; no parallel product stack.
Assets are generated from the completed UTM scene, with its licences and textures.

User already requested implementation in the existing physical workspace.
Work in place because the actual runtime is bind-mounted here and has unrelated
uncommitted work; copy only task changes to the distribution workspace.

Measurements: retain previously specified 900x900 mm tabletop footprint. Photos
30613/30614 show tabletop about 565 +/-10 mm above floor and wood about25 +/-3mm.
40mm extrusion, 60mm wheels, lower shelf top158mm are photo-based approximations,
not manufacturer drawings. Keep these in one editable configuration with sources.
UTM keeps 920x750x1910mm, deck531mm, default platen gap30mm. Its table-relative
placement is at the user-confirmed near edge X=0, front facing +X. The10mm seam and Y centring remain unmeasured; no physical registration.

Tasks:
- [x] Add table height/profiles/shelf/wheels/floor; verify unchanged robot mounts,
      tabletop datum and collision checks for movable robot links.
- [x] Generate six grouped COLLADA visual meshes and compact collision meshes
      from the completed model. Preserve hollow fixtures, indicator separation,
      rear nameplate and source attribution. Do not include photos/manual PDFs.
- [x] Add validated gap/pose configuration and a scene publisher with atomic
      collision updates, RViz publication only after MoveIt acknowledgement,
      and a model-only gap topic. No hardware command path or serial offset.
- [x] Wire existing launches/RViz, install package, run pure and isolated ROS
      tests (actual FCL contact/motion/asset loading), and inspect a visual preview.
- [x] Sync scoped changes to deployment checkout, review, report evidence.

Review focus: metre/mm conversion; tabletop-versus-floor datum; near/far placement
orientation; nonfinite/out-of-range gap; scene service failure must not publish
unapplied visuals. All are pinned by tests. Physical robot process restart and
motion are outside this modelling task.

Verified:13 scoped tests passed in ROS Jazzy;7 deployment geometry/layout tests passed.
Real MoveIt/FCL: baseline and demo states valid; both arm/table collisions remain
checked;6 UTM objects,30mm gap, moving contacts,NaN rejection and scene-loss recovery passed.
Assimp loaded all6 COLLADA assets. Browser inspected overall/table frame and130mm
platen movement; final default restored30mm. Actual runtime package rebuilt.
Review fixed static floor contact and orphaned service request recovery; no further
important findings. Full repository run was not green (696passed,23failed,11skipped,29collection errors).
No physical controller/device or motor commands were used.
