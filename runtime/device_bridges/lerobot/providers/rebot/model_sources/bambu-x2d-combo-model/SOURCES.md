# Sources and dimensional provenance

Retrieved 2026-11-28. Original file checksums are in `sources/manifest.json`.

| Reference | Verified information | Model use |
|---|---|---|
| [Bambu Lab X2D specification](https://store.bblcdn.com/s3/default/c36bd23b20bc493a90e3b5e27c32a9a4/X2D_spec.pdf), p1 | Nominal 392×406×478 mm; main volume 256×256×260 mm; auxiliary 235.5×256×256 mm | Dimension reference and nominal print travel |
| [Bambu Lab X2D user manual v1.0](https://csm.bblcdn.com/hub/7c58718aaa2e40edab56efb87419a96a.pdf), printed pp12–16, 74–75, 142–144 | Front/rear/upper components, head/extruder arrangement, output regions, X/Y rods and Z bed/lead screws | Component organization and motion directions; drawings are not dimensioned engineering drawings |
| [Bambu Lab AMS 2 Pro document](https://csm.bblcdn.com/hub/d4c796c40411479fb1f149edd4d66123.pdf), specification table | 372×280×226 mm | Independent AMS nominal dimensions; source Z envelope 226.2 mm corrected to 226 mm |
| [Bambu Lab X2D quick start](https://csm.bblcdn.com/hub/e8804d0060934a3d9c74d8440eb8b5bd.pdf) | Assembly and package illustrations | Secondary visual cross-check |
| [Bambu Lab explanation of dual extrusion](https://blog.bambulab.com/two-extruders-one-purpose-what-is-x2d-direct-drive-extrusion-and-auxiliary-extrusion/) | Main extruder on toolhead; auxiliary extruder at printer rear | Scope distinction: moving head versus rear stationary hardware |
| [Walid Mafuj — Bambu Lab X2D Combo, Unofficial Visual Model (Cable-Free)](https://grabcad.com/library/bambu-lab-x2d-combo-unofficial-visual-model-cable-free-1), uploaded 2026-11-12 | F3D component geometry, colors/reference preview; author explicitly describes approximate photo-based visual geometry | Primary visual geometry, not verified metrology |

## Confirmed vs. inferred

- The source outer enclosure measures ±196 mm X, ±203 mm Y, top Z478 mm. Feet reach Z0. These reproduce the official nominal chassis dimensions without global rescaling.
- Side glass extends to ±197.5 mm X. Screen/front details extend to Y−239.84 mm; rear components reach Y+230.5 mm. Those are **source-CAD projections**, not manufacturer-confirmed footprint dimensions.
- The nominal print square is 256 mm. The original 259 mm source sheet and separate tab have been replaced with the exact slicer mesh selected by the official X2D profile (`bbl-3dp-X1.stl`). Its full outline including tabs is 258×276 mm, and its file thickness is 0.4 mm. These are slicer display geometry values, not certified part tolerances.
- The main nozzle/source datum is (−11, −78, 316) mm. Head-local geometry is referenced to this tip; the assembled head has XY travel over the print area centered at Y−10 mm.
- Source nozzle height 316 mm, bed top 184.7 mm, and support offsets were visually constructed. The earlier arbitrary +24 mm shift has been removed. The revised estimate is 342.2 mm, derived from overall height 478 minus community-reported glass thickness 2.8 minus official slicer nozzle-to-lid distance 133. This assumes the nominal height datum is the glass upper face. See `docs/dimension-chain.md`; this remains an indirect estimate.
- Source door pivot (−154, −206, 0) mm and AMS hinge near (0, 177, 596) mm are unmeasured. Door/AMS swing limits are visualization limits.
- The source auxiliary nozzle offset was 26 mm. It is now 20.5 mm, inferred from the official shared-carriage printable envelopes (256 versus 235.5 mm and auxiliary X start 20.5). Its datum remains labelled `aux_nozzle_visual`; nozzle switching now has an explicitly unmeasured kinematic visualization; see `docs/scan-drive-revision.md`.
- No mass/inertia model or thermal, extrusion, belt, firmware, networking or printer control model is claimed.

## Attribution and reuse

Visual geometry: **Walid Mafuj**, original GrabCAD model linked above. Original manufacturer designs/trademarks: **Bambu Lab**. Conversion, kinematic organization, independent exports and preview: this AX4LAB workspace. Adaptations include coordinate frames, evidence-derived dimensional corrections, official slicer plate substitution, shared surface collision geometry and materials reconstructed from the author's part names/reference image.

The download does not contain an explicit permissive geometry license. Preserve author credit and the source record; this work does not relicense that geometry. No public repository upload or external publication was performed.

Conversion tool: [InventorLoader](https://github.com/jmplonka/InventorLoader/tree/e94bdf5e29052a0dc7ce6fdf755e956ae507caec), Jens M. Plonka and contributors; FreeCAD 1.0.0. The tool's source is not bundled here. Viewer uses Three.js (MIT), with notice in `vendor/THREE-LICENSE.txt`.

## Additional dimensional and engine references

- [Bambu Studio X2D machine profile](https://github.com/bambulab/BambuStudio/blob/3f126b717ed1f10fee0f32f05ed9731808d0c8bb/resources/profiles/BBL/machine/Bambu%20Lab%20X2D.json): identifies the exact bed mesh. Pinned local source and hashes in `sources/bambustudio/provenance.json`.
- [X2D 0.4 nozzle profile](https://github.com/bambulab/BambuStudio/blob/3f126b717ed1f10fee0f32f05ed9731808d0c8bb/resources/profiles/BBL/machine/Bambu%20Lab%20X2D%200.4%20nozzle.json): 133 mm nozzle–lid clearance and 32.8 mm nozzle–lower-rod clearance. Their meanings were checked in the same revision's `src/libslic3r/PrintConfig.cpp`. Profile printable height 261 mm differs from the marketed 260 mm; the model retains the official spec's 260 mm nominal travel and does not treat it as a firmware hard stop.
- [3DParts.sk, Top Glass Support for X2D P2S](https://makerworld.com/en/models/2810213-top-glass-support-for-x2d-p2s): primary author's published 2.8 mm glass thickness and 3.0 mm slot, verified in the rendered original page. Independent community dimensional evidence; not a manufacturer tolerance. Accessory geometry was not redistributed.
- [idea Lab, X2D Toolhead Holder](https://makerworld.com/en/models/2991210-toolhead-holder), and [X2D tube fixing clip](https://makerworld.com/en/models/2904563-x2d-tool-head-filament-tube-fixing-clip): mechanical arrangement/photo cross-checks. Downloads did not return a file, so no STL dimensions were asserted from them.
- [NVIDIA Isaac Sim 6.2 physics fundamentals](https://docs.isaacsim.omniverse.nvidia.com/6.2.0/physics/simulation_fundamentals.html) and [PhysX rigid body collision](https://nvidia-omniverse.github.io/PhysX/physx/5.8.0/docs/RigidBodyCollision.html): static versus kinematic collision behavior. This asset uses a static chassis and externally positioned kinematic moving parts, validated in the installed 6.2 runtime. It does not claim an actuator/inertia simulation of the printer.

The Bambu Studio source files and mesh retain their upstream repository license, copied into `sources/bambustudio/LICENSE`. See that license and upstream notices before redistribution; no blanket relicensing of either upstream geometry is granted here.

## X2D official service photographs

The retained CAD's simple internal shapes were replaced selectively using **X2D-specific** official service photos, not an H2D or P2S model. See [part-by-part reconstruction](docs/photo-reconstruction.md) and `sources/official-reference/reference-index.json` for original page URLs, image URLs and SHA-256 values. Four core SKU photographs are retained for reproducibility; their copyright remains with Bambu Lab.

- [Toolhead housing](https://wiki.bambulab.com/en/x2d/maintenance/replace-toolhead-housing): FAE053 front, FAE054 perforated rear, FAE055 top/middle covers. Front/rear silhouettes traced into `sources/photo-profiles.json`.
- [Hotend cooling fans](https://wiki.bambulab.com/en/x2d/maintenance/replace-cooling-fan-for-hotend): side fan and bracket arrangement. The official X2D user manual p15 also shows one hotend cooling fan on each side.
- [Hotend and silicone sock](https://wiki.bambulab.com/en/x2d/maintenance/replace-hotend-and-silicone-sock): finned heatbreak, barrel and sock outlines.
- [Toolhead camera](https://wiki.bambulab.com/en/x2d/maintenance/replace-toolhead-camera), [flow blocker](https://wiki.bambulab.com/en/x2d/maintenance/replace-flow-blocker-assembly): exposed board, connectors and camera placement. Internal geometry is simplified and unmeasured.
- [XY belt](https://wiki.bambulab.com/en/x2d/maintenance/replace-xy-belt): vertically stacked X rods and belt arrangement.
- [Heatbed](https://wiki.bambulab.com/en/x2d/maintenance/replace-heatbed): FAC219 rounded outline, fixings, rear wiring and mounting layers.
- [Left side panel](https://wiki.bambulab.com/en/x2d/maintenance/replace-left-side-panel), [right side panel](https://wiki.bambulab.com/en/x2d/maintenance/replace-right-side-panel): FAS079/FAS080 upper windows retained after checking official SKU photographs.

These are photographic sources, not dimensioned component drawings. Photo-specific dimensions and uncertainty are in `photo_dimensions.json`. A 57 mm unmeasured width anchor retained from source `g06_b001` must not be described as a manufacturer specification.

Position telemetry has its own [source-backed investigation](docs/printer-position-telemetry.md). No printer connection was made.

## Assembled-product audit

The [assembled-product comparison](docs/assembly-photo-audit.md) uses seven further official images saved with their URLs and SHA-256 values in `sources/assembly-reference/index.json`. These cover the X2D whole-product diagram, display close-up, installed chamber heater, AMS lid and AMS feeder. Geometry changes and unmeasured dimensions are recorded separately in `assembly_dimensions.json`. The semi-circular AMS lid was confirmed and retained; the transport fixture in unboxing photos was excluded.

## Camera-visible interior revision

See [interior reference notes](docs/interior-camera-model.md) and `sources/interior-reference/index.json` for retained official photographs and SHA-256. Part proportions and light intensity remain unmeasured.

## X2D Z-axis end hardware correction

[X2D periodic maintenance](https://wiki.bambulab.com/en/x2d/maintenance/periodic-maintenance) photographs and the [X2D manual](https://csm.bblcdn.com/hub/7c58718aaa2e40edab56efb87419a96a.pdf), printed pp. 139–140, replace the previously referenced P2S Z-axis photo. Three leadscrews and two front guides; the source CAD rear guide was removed. Upper covers, sloping lips, lower bearing rings/retainers and guide sockets are reconstructed; exact dimensions and thread pitch remain unmeasured. See [detail and limitations](docs/x2d-z-endcaps.md).


## User-supplied X2D interior photographs (2026-11-28)

Five private modelling references are kept in `sources/user-interior-reference/` and packed in the local Blender file. Source filenames and SHA-256 hashes are recorded in `index.json`. These images were supplied by the user; no public redistribution license is asserted. They are references, not textures. See `docs/user-interior-photo-audit.md` for observations and the limitations of the bed-plane homography.

## 2026-11-28 detailed revision

User photographs `31098.jpg`–`31106.jpg` are private local references indexed with hashes in `sources/user-interior-reference/index.json`. See [per-part changes](docs/detail-photo-revision.md).

[Official X2D extruder component replacement](https://wiki.bambulab.com/en/x2d/maintenance/replace-extruder-components) and [3508 extruder servo replacement](https://wiki.bambulab.com/en/x2d/maintenance/replace-3508-extruder-servo-motor) provide component photographs and assembly relationships. HTML and image URLs/hashes are retained in `sources/extruder-reference/`. Exact teeth, thicknesses and coordinates remain visual estimates; these pages do not supply dimensioned engineering drawings. Fonts used for planar markings are DejaVu Sans substitutes, not OEM print artwork.


## Drive and nozzle-blocker revision

- [X2D XY belt replacement](https://wiki.bambulab.com/en/x2d/maintenance/replace-xy-belt): two 1.5GT, 7 mm wide, 1444 mm stock belts; four toolhead ends.
- [Shared idler service](https://wiki.bambulab.com/en/p2s/maintenance/replace-idler-pulley) and [XY motor service](https://wiki.bambulab.com/en/p2s/maintenance/replace-xy-motor): linked by the [X2D maintenance index](https://wiki.bambulab.com/en/x2d). Shared service images establish counts and mounting topology; not exact X2D coordinates.
- [FAC207 blocker](https://wiki.bambulab.com/en/x2d/maintenance/replace-flow-blocker) and [FAC208 assembly](https://wiki.bambulab.com/en/x2d/maintenance/replace-flow-blocker-assembly): strip cap, sliding support, guide rollers and coupled auxiliary hotend.
- Download URL/hash inventory: `sources/drive-reference/index.json` and `pages.json`.
- User-authorized D555 recording, 2026-11-28: `sources/d555-scan-reference/index.json`. Private workshop reference, not licensed for external publication. Keep depth-camera optical coordinates and metre units; selected RGB may contain incidental monitor reflections. These reflections are not instructions or applied model textures.

## User ruler photographs (2026-11-28)

Three additional private references, `31107.jpg`–`31109.jpg`, are preserved with SHA-256 hashes in `sources/user-ruler-reference/index.json`. Manual readings in `readings.json` distinguish the side window's approximately 100 mm black perimeter from its approximately 80 mm clear opening. These rounded readings are not perspective-corrected metrology. Nominal outer dimensions and motion axes are unchanged. See [the geometry revision](docs/scan-drive-revision.md#줄자-사진으로-측면-창-크기-재대조).
