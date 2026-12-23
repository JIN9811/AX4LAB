# AX4LAB UTM articulated model

Build a standalone, offline, dimensioned model of the photographed QMESYS QM100T-family UTM. The user explicitly requested implementation on 2026-11-09, opting out of further design questions. This directory is an isolated artifact workspace; do not change running robot or UTM software.

Use the supplied Indicator Manual (pages 7, 11–13), photographs 30614–30583, and the BONGSHIN DSCK manufacturer drawing. Preserve dimension provenance and uncertainty. Use metres internally, +X right, -Y front, +Z up, origin at floor centre of the cabinet footprint.

Fixed assembly: cabinet, columns, top beam, top adapter, lower compression fixture, indicator. Moving assembly: central crosshead, top adapter, DSCK load cell and upper compression fixture. One vertical prismatic joint; q is compression platen gap in metres, with q=0 at contact. Upper and lower bellows deform visually with crosshead position.

Deliver: editable dimension JSON; deterministic generator; USD joint model and animated USD preview; URDF with separately identifiable lower and upper contact frames and collision geometry; GLB; browser preview with orbit, gap slider, animation, presets and component visibility. Export individual STL meshes, because a single STL cannot retain movement. Bounds are preview bounds inferred from geometry, NOT measured hardware travel limits. No hardware connection or force/material simulation.

Confirmed dimensions: base920×750, overall1910, decktop531, frame cumulative0/205/677/882, front/column/rear120/320/310mm, frameY−95mm. Latest topology: one black top plate covers the full882x320mm frame surface atZ1870mm. White casings reach its underside; the central beam spans472mm below it. Plate display thickness2mm is unmeasured; combined central thickness50mm and overall1910mm remain unchanged.

Photo reread: lower fixture114±3, lower platen148×23, upper platen150×24(photo ratio ±10/±3), crosshead50, top adapter82×60mm. Upper shaft60×68 and collar68×24; lower shaft52 diameter, collar62×20; upper connector58 long with separate narrow neck, hex nut and upper boss. Source pixel anchors and uncertainties are in measurements/. Indicator180×260×60, deckfascia40, topbeam50. No manual exterior dimensions drive the model. Verified DSCK drawing dimensions remain. Unobservable offsets, exact bolt PCD, hidden threads and bellows relief remain explicitly unresolved display approximations.

Lower contactZ645, default upperZ755 and crossheadtop1025mm. Gap preview0–740mm remains a visualization bound, not hardware travel. Full stack clearance is741mm with30mm separation from fixed upper adapter. Emergency-stop cap/collar reuse an attributed CC-BY-3.0 FreeCAD-library asset; the yellow upper/lower guard is photo reconstruction. Source mesh remains40mm diameter and24.0204mm outward projection. Visible white arrow is a separate reconstruction.


Upper tensile-holder body82x54mm, crosshead holder82x60mm. No front/right exterior stickers. Rear load-cell nameplate retained. Previous open-column-top interpretation superseded by full-width black top plate.

Indicator cable, rear cable connector (including rings), and column connection port omitted at user request. Mounting arm and bracket retained.
