# Planning reuse without reducing the solution space

User requirement: improve route planning fundamentally; do not shorten search
budgets, discard candidates, coarsen collisions or change existing motion.

## Findings

The latest recorded successful printer pickup (`20261208-190733-413904`) took
133.645 s from CAPTURE_READY to MTC_PRINTER_PICK_PLANNED, including grasp
processing and failed connected-placement candidates. The planner was already
resident. Startup was not the sole explanation.

An isolated native replay of the saved four-candidate left weighing route
(`home-transit-20261202/plan-left`) took 17.723 s inside the request. Its existing
successful-motion cache covered only `scale_` targets. Consequently the same
HOME transit was solved four times, taking 8.124 s in total. The scene was
16.26 MB and reconstruction took about 0.98 s per identical request. Each motion
cache key contained ~8.50 MB of YAML, principally repeated attached gripper meshes.

## Changes

- Successful motion reuse now includes the other weighing stages, including
  withdrawal and HOME transit. The key includes the complete authored stage
  identity, actual goal, seed, closed-finger value and incoming scene. Stage IDs
  are globally unique within the authored graph. Different goals, prefixes,
  attachments, joints or collision permissions still solve separately.
- Meshes in request-local keys are interned by exact message equality. Vertex
  coordinates and triangle indices are not rounded or hashed approximately.
  Attachment transforms, touch links, other geometry and metadata remain in
  the key. This storage is released with the planning request.
- The shared scene factory retains at most two complete snapshots, matched by
  full ROS-message equality. A match returns a private copy-on-write diff.
  A changed message follows the original full reconstruction path. A mutex
  protects the small LRU; caller mutations cannot affect its cached snapshot.
- Results retain `prefix_cache_hits` for compatibility and expose
  `motion_cache_hits_by_target` for diagnosis.

No candidates, time budgets, tolerances, collision sampling resolutions, mesh
triangles, motion scaling, task stages, or hardware execution logic were removed
or changed. Only successful identical computations are reused, not failed searches.

## Measured result and limits

The same saved request and scene produce:

| Measurement | Before | After |
| --- | ---: | ---: |
| Native weighing request | 17.723 s | 11.147 s |
| Four HOME transit visits, total | 8.124 s | 2.143 s |
| Motion key generation, request total | 0.771 s | 0.104 s |
| Identical warmed scene reconstruction | ~0.98 s | ~0.001 s |
| One representative motion key | 8,496,155 bytes | 36,941 bytes |

All four candidates remain, winner index 3 is unchanged, and both results have
the same 11 motion stages and continuous segment boundaries. HOME transit has
three cache hits. The request improvement is about 37%; these figures describe
one recorded route, not a promised full-cycle speedup. First-time scene creation
still costs about 0.99 s. Changed goals and genuinely difficult searches still
require their normal computation.

Native regressions cover both-arm weighing with an earlier infeasible candidate,
continued HOME motion, exact mesh/pose/ACM invalidation, snapshot mutation isolation
and bounded eviction. Benchmarks and tests use an isolated network-disabled
container with no devices. Evidence is under
`.runtime/planning-performance-20261209/`. No physical robot movement was performed.

## Runtime application

Runtime and deployment source copies are synchronized. The installed production
image `rebot-tasks:jazzy` now contains the change; the previous image is retained
as `rebot-tasks:before-planning-reuse-20261209`. Existing device processes stayed
stopped. The standard next launch uses the updated image.

Six selected release-image CTest suites passed: graspnet_one_pick,
graspnet_weigh_transfer, printer_continuous_withdrawal, planning_context_feedback,
planning_scene_factory, and motion_scene_key. Installed planner/console executable
code sections match the tested build binaries; whole-file hashes differ because
CMake removes the build RUNPATH during installation. Independent review found no
issues with exact cache identity or scene isolation.
