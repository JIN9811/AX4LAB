# Airless three-view workspace

Approved user layout: one page, three columns: **Unit cell | Tire | Final result**.
The first two columns put their own parameters above independent previews. The
third retains final STL generation/progress, accepted mesh, checks and download.
Each viewer has manual drag/zoom, fit and individual expand/restore. No automatic
rotation. Initial fit is retained. Existing AX4LAB visual language is unchanged.

- Dynamic descriptor sections partition unit-cell and tire/placement inputs.
- Unit-cell preview uses the existing family equations and resolved parameters;
  distinguish a reference/unwrapped cell from its annular placement. Include all
  nine existing airless families. No invented printable certification.
- Tire preview retains the existing read-only envelope/placement mesh.
- Final result remains tied to its accepted request, never relabelled as the
  current draft. Mark it out of date when inputs differ; retain download/history.
- Non-airless modules retain their existing editor/final result behavior.
- Save/profile/API fields, STL generation and all hardware workflows stay intact.
- Lightweight previews are bounded and latest-response-wins; no persisted jobs
  or STL files on each input. Final STL remains the sole printable output.
- Existing 3D nodal-band/VF semantics remain explicit: this layout change must not
  mislabel a dimensionless band as millimetres or promise exact wall thickness.

Research basis already inspected: Kim et al. 2024 (10.1007/s40684-023-00587-4),
Kim et al. 2024 RPAS (10.1038/s41598-024-62101-3), Ju et al. 2012
(10.1016/j.compstruct.2011.12.022), Yang et al. 2024 (10.3390/app14135425).
Separate cell shape and layout parameters; do not claim RPAS reproduction for
the current unmodified Primitive equation.
