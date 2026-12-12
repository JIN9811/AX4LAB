# Airless metamaterial geometry

These are independent geometry implementations informed by primary research.
No publisher figures, source code, material fits or performance results are
embedded. Geometry validation is not a load-capacity or printing certification.

## Bounded meshing

### Material structures

Tire TPMS use the same six analytic nodal functions as the independent
unit-cell module: Primitive, Gyroid, Diamond, I-WP, Neovius and Fischer–Koch S.
For mapped nodal value `f`, level `L` and half-band `c`, material is:

```text
cylindrical_sheet: abs(f - L) <= c
network_positive: f >= L
network_negative: f <= L
```

Positive and negative networks partition the core at the same level; selecting
VF independently for each solves different levels. Equal-volume midpoint
quadrature samples uniformly in `r²`, azimuth and axial position. Its quantile
fit excludes the ring domains but includes the blend inside the free core.
It reports the achieved post-join sampled fraction. It is not the
whole-STL fraction or a prediction of sliced mass. Network schemas deliberately
exclude sheet width and band-grading controls. BCC/FCC/Octet use mapped graph
edges and physical capsule diameters, rather than a TPMS threshold alias.

`density_mode=wall_thickness` is available only for Primitive/Gyroid sheets.
The provider projects Cartesian points onto the mapped nodal surface, refines
closest-point stationarity, and offsets by half the requested width. Admission
requires a thin target relative to local pitch, uniform radial cell grading and
uniform band grading. Deterministic interior normal rays must provide at least
32 samples with a maximum width error within 5% of target. The receipt records
this local evidence; it excludes crops, ring joins, critical points and printed
walls. It is not a global minimum-thickness proof. Other TPMS sheets retain
explicit dimensionless band or VF modes, not falsely labelled mm controls.

`joint_blend_mm=0` retains the exact original ring union. Positive widths use a
polynomial implicit smooth union before intersecting the fixed tire envelope.
The width is a blending-field scale, not an exact circular CAD fillet radius;
non-distance fields do not imply the same physical rounding at every junction.

The implementation reuses `providers/tpms.py::nodal` and its analytic gradient.
For cylindrical phase coordinates `(u,v,w)`, let `su=sin(u)`, `cu=cos(u)`
and likewise for `v,w`:

| Nodal family | `f(u,v,w)` |
| --- | --- |
| Primitive | `cu + cv + cw` |
| Gyroid | `su*cv + sv*cw + sw*cu` |
| Diamond | `su*sv*sw + su*cv*cw + cu*sv*cw + cu*cv*sw` |
| I-WP | `2*(cu*cv + cv*cw + cw*cu) - cos(2u) - cos(2v) - cos(2w)` |
| Neovius | `3*(cu+cv+cw) + 4*cu*cv*cw` |
| Fischer–Koch S | `cos(2u)*sv*cw + cu*cos(2v)*sw + su*cv*cos(2w)` |

These are analytic nodal approximations, not exact minimal-surface solutions.
The shared `providers/strut.py::cell_graph` defines BCC as eight center-to-corner
edges, FCC as 24 corner-to-face-center edges, and Octet as that FCC graph plus
12 adjacent-face-center edges. Annular beams curve those edges through the
cylindrical placement mapping before forming physical round-capped tubes.
Neither an edge count nor a topology label establishes tire stiffness.

Planar providers use a single resolved XY field. Marching-squares
contours are nested by containment and triangulated with
[mapbox-earcut](https://github.com/skogler/mapbox_earcut_python), including cell
holes. Cap area is checked against contour area before axial extrusion. Contour
simplification is bounded to twice float32 epsilon times the maximum envelope
dimension, preventing numerical slivers at STL precision (about 0.000034 mm for
142 mm diameter). This is not smoothing at a physical feature scale.

Spatial web, beam, TPMS and layered providers use globally indexed overlapping
Z slabs. Shared sample planes are identical; only external specimen boundaries
receive closure padding. Internal seams are welded after extraction. Existing
TPMS equal-volume calibration is cached for the full parameter set and reused in
all slabs. No per-slab density fitting occurs.

Host limits are 4,251,528 working samples including slab padding, 192,000,000
unique-lattice padded samples, 384,000,000 processed samples including overlaps
and retries, and 4,000,000 pre-cleanup spatial triangles. A cooperative
240-second field-extraction budget is checked between slabs; it is not a hard
timeout on an individual slab, subsequent welding or export. The planar section has the same working-sample
limit. Limits do not include Python/library baseline memory or all later STL
validation allocations, so they are allocation bounds, not an RSS guarantee.
Field resolution and all topology checks remain unchanged. Other unit-cell
providers retain their existing dense meshing route.

## Expanded honeycomb and re-entrant cells

Use reference radius R=(a+b)/2, where a and b are the centerline attachment radii,
at the midpoint of each enabled ring. Let N be circumferential repeats,
theta the signed angle from the radial direction, and q=h/l the straight
tangential wall to inclined-wall ratio.

```text
l = 2 pi R / [2 N (q + sin(theta))]
h = q l
radial_pitch = 2 l cos(theta)
radial_rows = (b-a) / radial_pitch
```

Hexagon vertices in the unwrapped (u,v) plane are
`(h/2+l sin(theta),0), (h/2,l cos(theta)), (-h/2,l cos(theta))`
and their opposite vertices. Adjacent columns are separated by `h+l sin(theta)`
and staggered by half the radial pitch. Map `u/R` to azimuth and `a+v` to radius.
Clip to the attachment radii; do not rescale radial pitch afterward. Consequently
theta and q each affect geometry. Angles are exact in the reference plane, not
at every radius after rolling. Negative theta makes a re-entrant cell;
`q > 2 |sin(theta)|` prevents crossed centerlines. Thick walls may merge, so mesh
validity is not proof of open porosity or auxetic response. Degenerate/resource-heavy
inputs are rejected; final mesh checks remain authoritative for geometry validity.

The previous row-fitted hexagon had tangential edge `h=2 pi R/(3 N)` and inclined
components `h/2` and `(b-a)/(2 rows)`. Legacy requests convert these to
`l=hypot(h/2,(b-a)/(2 rows))`, `theta=atan2(h/2,(b-a)/(2 rows))`, and `q=h/l`.
Legacy flat agent inputs and saved profiles also convert through this same hook;
reading a profile returns migrated controls without rewriting its stored revision.
Legacy rows and explicit theta/q cannot be mixed. Source fingerprints change;
old artifacts remain immutable and need regeneration for new acceptance checks.
Regenerated legacy requests preserve their row count under the current attachment
rule, not the old half-wall attachment geometry.

## Rhombus, anti-tetrachiral and hybrid cells

The new planar cells use the same physical capsule-wall field and final
planar-width check as the existing spokes. Their unwrapped reference coordinates
are mapped through azimuth `u/R` and radius `a+v`, then clipped at ring-midpoint
anchors. Preview and STL share the centerline equations.

- **Rhombus:** for repeat count `N`, circumferential pitch `P=2*pi*R/N` and
  nominal included angle `alpha`, radial pitch is
  `H=P/tan(alpha/2)*cell_radial_scale`. The four vertices are
  `(-P/2,0),(0,H/2),(P/2,0),(0,-H/2)`. Radial stretching therefore changes the
  effective angle; the receipt reports `2*atan(P/H)`. Copies are half-pitch
  staggered. An open-pore admission check rejects excessively wide walls.
- **Anti-tetrachiral:** each angular repeat contains two alternating nodes,
  so the complete circumference has `2*N` node columns and closes with the same
  tangent parity. Circular reference nodes have independent radius and wall
  width. Adjacent nodes connect along external common tangents, with offsets
  alternating by `(-1)^(column+row)`. Radial pitch and ligament width are
  independent inputs. Node centers and curves are rolled; nodes are not exact
  Cartesian circles at every radius. Chord sagitta is bounded relative to wall
  width, and intersecting/overdense node layouts are rejected. This construction
  does not establish a negative Poisson ratio without a mechanical test.
- **Layered hybrid:** Zone A and Zone B each choose honeycomb, re-entrant or
  rhombus, with independent wall widths. The split is radial or axial; the
  second zone has an independent angular phase. A real annular band (radial
  split) or annular disk (axial split) bridges the interface. Band thickness may
  not consume a zone. Honeycomb/re-entrant angles and h/l are currently fixed
  at 30°/1 and −30°/2; rhombus angle/stretch are shared shape inputs. Both modes
  use spatial field meshing, and **do not claim the planar-width certificate**.

All three use AX4LAB editable defaults, not recovered paper specimens. The
starting rhombus uses 16 repeats, a 90° nominal angle, radial scale 0.65 and
1.62 mm walls. Anti-tetrachiral starts with eight two-node repeats, 3 mm node
radius, 0.8 mm node walls/ligaments and 14 mm radial pitch. The default hybrid
combines honeycomb/rhombus at a 50% radial split, 1.62 mm walls and joining band.
Their common envelope is 142/82/28 mm with 2 mm rings. See the contract for
current admission bounds; not every allowed combination forms a connected STL.

### Ring joints

For bore radius Ri, outer radius Ro and enabled ring thicknesses ti/to, the
centerline anchors are `a=Ri+ti/2`, `b=Ro-to/2`. Each ring therefore sets its own
attachment depth independently of cell-wall width. Capsule caps extend beyond
these centerlines; `inner_overlap_mm` and `outer_overlap_mm` in effective layout
are nominal anchor depths, not measured minimum contact widths. Disabled rings
add no overlap; bare capsule endpoints keep their half-wall envelope clearance.
The rings themselves retain their full requested thickness.

Planar capsule walls also enforce a post-contouring spoke-width floor. The
floor is `spoke_thickness_mm * min(1, tangential_wall_ratio) *
(1 - abs(wall_radial_gradient))`. Exact finite-segment distances from every
centerline to the float32 section boundary, together with containment, establish
an inscribed-disk lower bound along the entire centerline, including junctions.
This is not a point-sampling estimate or a physical printability test. Tiny
deficits are compensated in the spoke distance field only; ring fields and
midpoint anchors are unchanged. Each correction adds the deficit plus
`4 * float32_epsilon * max(envelope)` to the radius allowance. A correction
above 10% of the requested minimum radius triggers XY refinement instead;
at most two refinements and five correction attempts per grid are allowed.
Existing grid and triangle budgets still apply. An unverified floor is an
error, not a valid manufacturing result. Receipts retain the verified minimum,
allowance and attempt count under `planar_wall_floor`; `wall_floor_refinements`
records additional grid refinements. Spatial/TPMS paths are not certified by
this check.
The width guarantee is within the prescribed annular envelope. Edges on the
bore/outer-domain cut are excluded with a recorded, grid-dependent circular
interpolation tolerance (`annular_clip`), not confused with transverse walls.
All centerlines and internal cell-hole/junction edges remain checked. Ring
thickness is an independent input: a 2 mm spoke joined to a 1 mm ring does not
require making that ring 2 mm thick. This does not change either diameter.
With a disabled ring, the rounded terminal cap is excluded from shaft-width
verification: the checked path ends one nominal wall radius before that free
centerline end, without trimming the geometry. `free_end_caps_excluded` records
this scope. Ring-attached centerlines and internal junction edges are not removed.

TPMS coordinates, physical cell pitches and VF calibration remain on the free
core `Ri+ti .. Ro-to`. The sheet continues from that same mapping to the ring
midpoints before union with the full rings. Moving the coordinate origin as well
would alter cell phase and void topology, so attachment and mapping are distinct.

This midpoint convention is an AX4LAB CAD rule, not a literature-derived strength
criterion. [Yang et al. (2024), section 2.3.2](https://www.mdpi.com/2076-3417/14/13/5425)
use tie constraints between tire components in their honeycomb FE model.
[Sim et al. (2021)](https://www.mdpi.com/2076-3417/11/5/2369) compare filleted
spokes and show that a fillet changes structural response. Neither establishes a
universal half-ring overlap rule. No fillet or local wall thickening is added
automatically: optional `joint_blend_mm` is explicit and defaults to zero.
Single-body/watertight checks do not certify joint strength.

## Cylindrical TPMS mapping

For free spoke radii a,b (without centerline overlap), axial width W and counts
N, Nr, Nz, use:

```text
u = N (atan2(y,x) - phase)
v = 2 pi Nr (r-a)/(b-a)
w = 2 pi Nz z/W
f = selected nodal function(u,v,w)
Sheet at zero level: abs(f) <= iso_half_band
```

Integer N closes the angular seam. Radial/axial cells do not change the tire
envelope. These nodal bands have spatially varying physical thickness and are
not exact minimal surfaces or constant-distance offsets. No RPAS cell rotation
or negative Poisson-ratio claim is made.

Without shear/warp/twist, the physical gradient bound is
`L=k*sqrt((N/r_min)^2 + (2 pi Nr/(b-a))^2 + (2 pi Nz/W)^2)`.
Conservative per-phase partial bounds `k` are 1, 2, sqrt(2), 6, 7 and 4 for
Primitive, Gyroid, Diamond, I-WP, Neovius and Fischer–Koch S respectively.
Sheet-band sampling uses at least three intervals across `2*minimum_band/L`
and enabled ring thicknesses. Network sampling resolves mapped periods, not a
nonexistent sheet band; physical-wall mode resolves its explicit width with four
intervals. These admission rules do not prove minimum width at ring/crop
junctions. Host allocation budgets and serialized STL checks remain authoritative.

## Primary research and scope

### Physical cylindrical cells and core VF

`placement_mode=cylindrical_cells` sets `N=AC`, `Nr=(b-a)/CR`, `Nz=W/CH`.
CH and CR are millimetre periods and may leave partial boundary cells; no integer
rounding changes their dimensions. AC stays integer for seam closure. The live
wire mesh follows these coordinate boundaries, phases and radial warp; it is
not a surface mesh or geometry certification. Beam layouts can also show
the placed graph; only final generation produces the accepted STL.

`density_mode=volume_fraction` samples the free annulus uniformly in `r²`,
azimuth and Z. Uniform-r sampling would overweight the inner radius. For a
positive ring blend, invert the same monotone ring union used by the generator
at each radial midpoint (36 bisections). Multiply the occupied-distance cutoff
by the nodal gradient bound to obtain the nodal shift `s(r)`; it is zero for
sharp unions. For target fraction `v`, solve:

| Representation | Calibrated parameter |
| --- | --- |
| Sheet | `half_band = quantile((abs(f - level_offset) - s) / band_scale, v)` |
| Positive network | `level = quantile(f + s, 1 - v)` |
| Negative network | `level = quantile(f - s, v)` |

Reapply the union to evaluate `sampled_final_core` (also `sampled_achieved`).
`sampled_pre_join_core` is the same design before blending. Their difference
times `π(b²-a²)W` is `sampled_junction_added_volume_mm3`. Ring volume is
reported separately. Older records with only `sampled_achieved` describe the
pre-join field. Unattainable targets are rejected, not clamped. This is
implicit-field quadrature, not STL metrology: the envelope fraction uses the
serialized volume divided by the bounding-box volume. Topology and sampling
checks still apply to the generated mesh.

Kim et al.'s public figures identify CH, CR, AC and VF for cylindrical Primitive
spokes. These names inform the interface; the implementation remains our nodal
sheet model, not a verified reproduction of the paper's full geometry or mechanics.

The Primitive default uses the comparison specimen in Fig. 4, not the AC=16
parametric example in Fig. 3: CH=CR=14 mm, AC=22, VF=0.30, W=28 mm and 2 mm
rings. Reading the 82 mm bore and 2+26+2 mm radial section gives OD=142 mm.
Our 90° radial phase is an implementation-specific ring-junction choice. It
avoids the small closed void shells produced by our zero-phase nodal mapping.
VF remains defined on the free annular core, so it is not a claim of matching
the paper's total mass or its minimum wall thickness of 4.05 mm.
The installed Primitive descriptor allows at most 9,000,000 padded samples;
crossed struts allow 5,000,000; the other descriptors retain the 4,251,528 default. Requests cannot set this
budget. The measured default passed the existing serialized STL checks using
about 2.7 GiB peak RSS. Mechanical and printing validation remain separate.

Airless families share this 142/82/28 mm envelope and 2 mm rings
for new requests. Existing profiles supply their explicit parameters unchanged.
Fig. 4 also reports honeycomb/re-entrant AC=16, CR=CH=14 mm, VF=0.30 and minimum
walls 2.23/1.62 mm respectively. Their defaults use those wall widths and count,
with AX4LAB angle/h/l choices 30°/1 and −30°/2. The radial stretch is
`14 / (2 * (2*pi*56/48) * cos(pi/6)) = 1.1026577908435842`, yielding the 14 mm
reference-plane radial period. These angle/ratio choices are inferred mappings,
not reported paper settings. The section remains extruded, and no exact VF or
paper geometry equivalence is claimed. Independent XY sampling measured about
29.5% / 27.2% free-core occupancy for these two defaults, not 30% by assertion.

Straight webs use AC=38 but remain planar walls, whereas the paper uses radial
cylindrical columns. A 2.78 mm plate width gives approximately 30% sampled
free-core area; applying the paper's 4.97 mm cylinder diameter as plate width
would not preserve density. Curved, sinusoidal, twisted, crossed and Gyroid
defaults inherit only the common envelope. Their topology controls are not
attributed to this paper. Gyroid retains band mode (0.8), not a 30% VF constraint.

### SDL placement and graded cells

`placement_mode=counts` preserves original counts. In `cell_size` mode,
`N=floor(2*pi*R/target_circumferential_pitch + 0.5)`; radial/axial periods use
the same rounding against available spans. Counts outside the descriptor range
are rejected, not clamped. R is the mean envelope radius for TPMS/spokes and
the centerline attachment reference radius for rolled hexagons. Target sizes
remain immutable inputs; effective periods/pitches are separate outputs.

Hexagon radial stretch scales the radial vertex coordinate before clipping.
The reported inclined-wall length is `hypot(l*sin(theta), scale*l*cos(theta))`
in the unwrapped reference plane. Radial phase translates cells in periods.
Tilt applies `u'=u+v*tan(tilt)` before rolling; radial grading maps normalized
position with `warp(s)=s+bias*s*(1-s)`. Its derivative is positive throughout
the supported range. Tangential walls have a separate width multiplier.
Taper multiplies local width by `1+gradient*(2*s-1)`; sampling uses the minimum
width including both taper and tangential-wall ratio.

For TPMS, the expanded equation is:

```text
s = (r-a)/(b-a)
u = N * [azimuth - pattern_phase - tan(tilt)*(r-a)/R - twist*z/W]
v = 2*pi*Nr*warp(s) + radial_phase
w = 2*pi*Nz*z/W + axial_phase
c(s,z) = half_band * [1+gr*(2*s-1)] * [1+gz*2*z/W]
solid = abs(f(u,v,w) - level_offset) <= c(s,z)
```

Grading factors are clamped at the envelope on the padded grid. The gradient
bound includes tilt, twist and maximum warp derivative. Minimum-band sampling
uses `half_band*(1-|gr|)*(1-|gz|)`. Integer angular periods preserve the seam.
These are expanded nodal equations, not an exact rotated minimal surface,
constant-mm wall, certified auxetic response or validated physical tire.

At exact nodal/ring or spatial capsule/ring grid-plane intersections, float32 STL welding can collapse
faces. Only when the first opted-in spatial mesh is non-watertight, one field-level
perturbation of `2*float32_epsilon*max(envelope)` is attempted. Its value is
recorded as `numerical_field_offset`; it is not a bound on physical wall error
because the nodal field is not a signed distance. Existing valid meshes are
unchanged. No smoothing, hole filling, component deletion or relaxed mesh checks
are used; results that still fail validation remain rejected.

Cell-size/level-set co-grading is supported by
[Multifunctional gradations of TPMS architected heat exchanger (2025)](https://www.nature.com/articles/s41598-025-04940-2).
Our annular mapping and GUI ranges are implementation choices, not copied
optima or validated tire performance from that paper.

- [Ali et al., 2022](https://doi.org/10.1186/s44147-022-00093-5): angle, wall
  lengths and thickness in honeycomb tire spokes. Our angular convention and
  clipped annular fitting are defined above, rather than borrowing a paper optimum.
- [Kim et al., 2024](https://doi.org/10.1007/s40684-023-00587-4): cylindrical
  Primitive TPMS tire spokes and comparison with column/honeycomb/re-entrant
  designs. The accessible abstract establishes the family; it does not supply
  an implementation or justify reproducing their mechanical results.
- [Kim et al., 2024, Scientific Reports](https://doi.org/10.1038/s41598-024-62101-3):
  rotated Primitive-based auxetic structures. Relevant research direction;
  the current Primitive provider does **not** implement their RPAS rotation.
- [Seshadri et al., 2023](https://doi.org/10.1007/s12008-022-01144-0): rhombus,
  hexagonal, auxetic and hybrid spokes. Supports the family comparison;
  our two-zone construction uses independent cell parameters and an explicit
  joining band, not the paper's material/load configuration or exact specimen.
- [Wu et al., 2020 online / 2021 issue](https://doi.org/10.1080/15376494.2020.1734888):
  gradient anti-tetrachiral non-pneumatic tires. Supports the cell-family choice;
  circular wall nodes, alternating tangential ligaments and annular fitting here
  are explicitly defined AX4LAB geometry, not reproduced performance results.
- [D’Aprile, doctoral thesis, chapters 2 and 4](https://iris.unipv.it/bitstream/11571/1532376/2/Tesi_PhD_Donato_DAprile_Defense.pdf):
  cylindrical mappings and Gyroid airless-tire concepts. The nodal-band
  implementation is not a reproduction of the thesis's multi-material assembly.

Use `/api/design/modules/airless_tire_designer/geometries/{id}/contract` for
current input keys, bounds, sections and templates. The normal jobs, immutable
receipts, Design-agent tool adapter and printability/support path are shared.
