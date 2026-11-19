# Airless live mapping

Approved in chat: a live tire envelope and cell-placement mesh, followed by mapping the selected unit cell and generating one final, high-resolution STL. Reuse the existing Design viewer, descriptor-driven fields, profiles, job API and agent contract. No hardware actions or experiment-loop changes.

## Design

- Tire dimensions and optional rings define the annular domain. The existing viewer can switch between a live layout and an accepted STL.
- Primitive/Gyroid cylindrical placement supports CH (axial cell height, mm), CR (radial cell pitch, mm), AC (integer angular count), and rotation. Preserve exact CH/CR and clip incomplete boundary cells, rather than silently fitting them. Existing count and fitted-pitch profiles remain unchanged.
- VF is the material fraction of the free annular spoke core, excluding rings and bore. Solve the nodal band numerically; report target and sampled achieved VF and keep final mesh-volume evidence separate. This is not a claim of reproducing the paper's unverified full equations.
- The lightweight layout endpoint uses the same normalized/resolved placement as the generator. It neither writes artifacts nor schedules meshing. The browser debounces input and ignores stale replies, preserves camera/color, and never offers a layout as a printable STL.
- Generation remains explicit and uses the existing bounded numerical worker and validation. Old accepted artifacts remain immutable and selectable.

## Alternatives

Selected: lightweight layout geometry on edits and explicit final meshing. Regenerating a full STL on each edit is unnecessarily heavy; a separate frontend-only placement formula risks disagreement with the generator.

## Implementation decisions

New CH/CR/AC and target-VF modes are optional, discoverable descriptor inputs; legacy defaults are retained for API/profile compatibility. Live layout is a placement grid, not an approximation of the detailed TPMS surface. Controls can be invalid or too fine for final meshing without showing a stale successful result.
