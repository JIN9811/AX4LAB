# Printer D405 RGB-D edge refinement

The existing printer GraspNet path still selects the above-bed connected depth
component, applies the measured-bed registration, and uses the same grasp and
transfer planning. Both `printer_graspnet.prepare` and the direct printer path in
`grasp_search.add_capture` now pass the already aligned RGB image into that
selection. No additional capture, model loading, or motion is introduced.

The optional refinement compares normalized RGB sampled from the upper/interior
depth component with the surrounding measured bed. If their chromatic contrast
exceeds both 0.05 and 2.5 times the observed bed color variation, it keeps the foreground-connected silhouette, fills internal
holes/highlights, and intersects it with the original valid depth component.
The observed upper/interior depth surface is retained regardless of its color;
only the lower edge descending toward the bed can be rejected. Thus a bed-colored
strip on the same specimen surface is not cut away by RGB.
Lattice completion may add foreground depth islands supported by the RGB
silhouette; new edge pixels must also be within 3 mm of its interior in 3-D.
It never assumes a specimen color or fixed dimensions.
Processing is restricted to the component's image rectangle plus 11 pixels.

Missing RGB, insufficient samples, weak color contrast (including neutral or
bed-colored material), or insufficient retained depth support keeps the existing
depth mask. Colors alone do not establish another object. The red-specific table
detector is not used or changed.

## Stored capture replay, 2026-12-03

| Capture | Depth component | RGB-D component | Fitted XY size |
| --- | ---: | ---: | --- |
| `20261203-142125-aa2e44` | 3218 | 2893 | 101.63 × 61.19 → 60.96 × 56.08 mm |
| `20261202-214905-bd4d67` | 3046 | 3046 | 59.38 × 55.80 mm, unchanged |

The failed capture had grey bed pixels connected through a depth-edge tail.
Its component-to-bed chromatic contrast was 0.1281; 100% of the interior core
remained and fitted height stayed 52.96 mm. The successful capture's contrast was
0.0405, so the pre-change depth algorithm is preserved exactly. No size clipping
or 50 mm prior is applied. Synthetic red, green, and blue fixtures also exercise
the same rule; neutral colors use depth fallback.

Full stored-frame replay took about 16–20 ms for selection and preparation on
this host (one local measurement, not a latency guarantee). These are offline
capture checks. Actual robot execution is separate.

The small fixtures in `tests/fixtures/printer_rgbd` are unscaled image crops of
those captures; XYZ remains in its original camera coordinates. Their JSON files
retain the capture calibration and measured bed needed to replay preparation.

## 2026-12-07 update

See [entrance registration and saved-frame replay](d405-entrance-registration-20261207.md)
for the bilateral fixed-mouth frame, flying-depth completion repair and the
shared GraspNet / YOLO / FoundationPose / display transform.
