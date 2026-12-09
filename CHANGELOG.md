# Changelog

All notable changes are documented here. Format: [Keep a Changelog](https://keepachangelog.com),
versioning: [SemVer](https://semver.org): from 1.0 on, the `.nfcad` format and the plugin API
(`nfcad`, API 1) change compatibly within a major version.

## [Unreleased]

### Fixed
- **Raytracer: the overview of a section shows all of its elements** – a section whose own
  assembly is not in the block (an arm whose mirror or sample is a block of its own, e.g. the
  measuring and reference arm of a Linnik interferometer) drew only its first element, the
  objective behind it was missing. `rtt_preview.tree` now puts every element without a parent in
  the block under one assembly in tree order; the rays follow the block's run through all of them.
  Test in `tests/python/test_rtt_preview.py`.

## [1.8.0] - 2026-12-04

### Added
- **Raytracer: Gaussian beam and fibre per light source** (RTT-Fusion 0.13: `rtt.source`
  `gaussian_waist`, `fibre_core_radius`, `fibre_na`, `fibre_rays`; #230) – the panel has the
  fields *Gaussian waist*, *Fibre core radius*, *Fibre NA* and *Fibre rays* in the group *Light
  source* (first source, new action *Set light source*: writes them into its source block, 0 takes
  them out) and in *Further light source* (*Add light source* writes them into the new source's
  block). What is off stays out of the block, so workflows without them still run with an older
  RTT-Fusion; with RTT-Fusion < 0.13 a waist or fibre that is switched on is refused with the
  hint to *Upgrade packages…* (`fusion_at_least((0, 13, 0))`; `rtt_fusion` in `plugin.json`
  unchanged). Negative values, an NA above 1 and fewer than 100 fibre rays are refused before
  anything is written. The node editor already shows the new parameters of `rtt.source` and
  `rtt.mirror` (`thermoreflectance_phase`, rad/K) with unit, bounds and description.
- **Workflow: a fibre source is checked before the run** – it computes whole paths without fields
  (H) and spectra (S) and needs a finite object; a link into its detector set to H or S, a branch
  that is no path of its system (node-wise) and an object at infinity are reported before
  computing, not as RTT-Fusion's `exec.param`. The note "rays per lit pixel" of the fibre image
  stays in the status line and the log.
- **Example** `dilatometer_camera.rtt.json` + `dilatometer_heating.rtt.json` (Raytracer plugin,
  `examples/`): camera with uniform illumination, heating laser as a fibre (105 µm, NA 0.22), both
  imaged; the heating image has the power π w. Test in `tests/python/test_raytracer_light_sources.py`
  (skipped by CI without raytatouille and RTT-Fusion 0.13: run it locally).
- **Manual** (both languages): Raytracer chapter (Gaussian beam and fibre per source, the
  dilatometer example), thermomechanics chapter (C_φ next to C_TR, apparent height
  −C_φ ΔT λ/(4π n), fringes against the envelope in white light, heating path), block appendix
  (`rtt.source`, `rtt.mirror`).
- **CI: job *Python plugins*** – runs the Python tests of the Raytracer and Workflow plugins
  (light sources, workflow model, rays, previews, workflow plugin, block previews, parameters)
  with RTT-Fusion ≥ 0.13 and raytatouille from PyPI, without Qt. A test that skips (exit code 77)
  fails the job, so they cannot silently stop running; until now they ran only on a developer's
  machine.

### Fixed
- **Node editor: the bounds of a parameter are enforced** – the parameter dialog read the keys
  `minimum` / `maximum`, the plugin schema sends `min` / `max`, so integer fields never had their
  range. Number fields had no bounds at all: a negative Gaussian waist or an NA above 1 could be
  typed (the plugin refused it only at the run). The field now takes `min` / `max` into its
  validator, the integer field into its range.
- **Raytracer: *Workflow from system* no longer doubles the branch of a further light source**
  (#231) – the paths of the system rebuilt from a further source already carry its prefix, and
  `add_raytatouille` prefixed them again (`heating_heating_beam` next to `heating_beam`, same
  steps), so the workflow stopped with `graph.branch_duplicate`. The prefix is taken off before the
  import; the test checks branch names, unique steps and a run after *Workflow from system*.

## [1.7.0] - 2026-12-02

### Added
- **A further light source in the node workflow** (RTT-Fusion #176, design a; RTT-Fusion ≥ 0.10) –
  the Raytracer's *Add light source* imports the system chosen under *Further light source* (e.g. a
  heating laser with its own wavelengths, fields and paths) into the document's workflow with
  `add_raytatouille`: its blocks get the prefix *Name* (default: from the file name) and
  `rtt_source`, its source block keeps the system's glass catalogues. Every light source's system is
  drawn in a group of its own ("… (workflow)", "… – <source> (workflow)", entities marked
  `rtt.source`) and redrawn on its own when the workflow changes it; *Trace rays*, *Camera image*
  and *Rays for the Path Tracer* take the paths of every source (a surface id both systems have is
  looked up in the right one). *Remove light source* takes a source out again with its blocks,
  connections, branches and the displays only it fed. *Workflow from system* keeps further sources;
  *Optimise* writes back into the first system's blocks only; *Section → group* works on a
  further source's section from RTT-Fusion 0.12 (refused before: its `section_to_group` put the
  tree into the first system). The workflow engine's catalogue key covers every source. Refused cleanly without a
  workflow, with an older RTT-Fusion or with a name in use. Manual: Raytracer chapter (further light sources), appendix, thermomechanics (both languages).
- **Manual: thermomechanics of the sample** (both languages) – the blocks `hpfem.thermoelastic`
  (steady and modulated heating, a void, shrinkage, transparent layers) and `hpfem.bonded_part`,
  the height input of `rtt.mirror`, the heating path as a second light source and the camera noise
  block `analysis.camera_noise`, thermoreflectance at the mirror and the curing model
  `material.curing`; entries in the block appendix.
- **hp-FEM plugin offers `hpfem.bonded_part`** (a part on an adhesive layer) when RTT-Fusion has it
  (0.10).

## [1.6.0] - 2026-12-01

### Fixed
- **EHT with the reference mirror scanned** (RTT-Fusion #170): `eht.evaluate` takes the parameter
  `scanned` (sample / reference) like the white-light blocks – scanning the reference by +d acts
  as moving the sample by −d; without it Δ read 360° − Δ and the heights changed sign. *Scan the
  reference mirror* of the white-light plugin sets it on the EHT evaluation too.

### Added
- **White-light interferometry: scan a rigorous sample** – *Scan the sample* now also moves a
  grating block (`fg.grating`, `hpfem.grating`) as the sample, with RTT-Fusion 0.8: the block moves
  the surface it replaced, its solution is reused, so the scan costs what one of a mirror does; the
  sample leaves the focus as in the instrument (scanning the reference keeps it sharp). The grating
  blocks' `drive` input is in the block reference of both manuals.

- **hp-FEM plugin: block `hpfem.thermoelastic`** – the thermoelastic deformation of a laser-heated
  sample (Linnik micro-dilatometer): steady, axisymmetric, a stack of layers; input the heating
  laser's irradiance on the sample (or a Gaussian spot), outputs the surface displacement as a
  height map, the temperature rise, the profiles and a report. Offered when RTT-Fusion has it
  (0.8, PhotonPower/RTT-Fusion#169) and hp-FEM computes it (0.7, PhotonPower/hp-FEM#257).

### Changed
- **Companion releases**: RTT-Fusion 0.8.0 (rigorous samples move, the block hpfem.thermoelastic,
  interference with a replaced sample) and hp-FEM 0.7.0 (boundary heat flux, axisymmetric heat
  conduction). New plugin versions: White-light interferometry 0.2.0 and Ellipso-height topometry
  0.2.0 (both need RTT-Fusion 0.8.0), hp-FEM 0.6.0 (the thermoelastic block needs hp-FEM 0.7.0);
  the others unchanged. Manual version 1.6.

## [1.5.1] - 2026-12-01

### Added
- **User manual in English**: `docs/manual/en/manual.pdf`, a complete translation of the German
  manual (same chapters, appendices and index; LaTeX source in `docs/manual/en/`, built from the
  shared preamble with a language switch).

### Fixed
- **Every confocal workflow failed with `graph.cycle`** (#216): `confocal.scan` had an input and an
  output named `topography`, `kli.sensitivity` an input and an output named `budget` – the engine
  read the block's own dependency as a loop, so *Check workflow* stopped and no display of the
  document was computed. The inputs are now `sample` and `previous`; the evaluators still take the
  old names. Documents saved with them load renamed with RTT-Fusion 0.7.1, which also reports such
  a block as `graph.socket_duplicate` and lets a model of data blocks only (the confocal and EHT
  set-ups on an empty workflow) run without a branch. The plugin tests now check the set-ups'
  workflows.
- **A confocal document needed the objective's file** (#216): *Set up confocal scan* stores the
  objective's system and its glass catalogues in the `confocal.objective` block (`system_data`,
  `catalog_data`, the catalogues as RTT-Fusion's embedded sources hold them); the document computes
  without the files, also on another computer. A file named in the block still comes first.
- **Manual** (both languages): the bundled-plugins table lists all nine plugins with their current
  versions and requirements (it still said five); the Path Tracer chapter names its eight material
  blocks and says measured materials come as tabulated BSDFs; Chamfer surfaces is no longer
  announced as a future command.

### Changed
- **Companion release**: the plugins kli, confocal and eht need RTT-Fusion 0.7.1 (documents saved
  with the old socket names load renamed; a model of data blocks only needs no branch). New plugin
  versions: Confocal microscopy 0.2.0, White-light interferometry 0.1.1, Ellipso-height topometry
  0.1.1; the others unchanged.

## [1.5.0] - 2026-12-01

### Added
- **Ellipso-height topometry plugin** (`eht`, after Leonhardt, Optik 121 (2010)): a Linnik with
  oblique illumination and p/s z-scans gives maps of the ellipsometric angles Ψ and Δ, the height H
  as measured and the height h corrected for the materials (Eq. 20), a material map and the Ψ–Δ
  diagram. Local model of thin-film regions (Fresnel/Abelès) summed over the off-axis source and the
  spectrum – the spatial coherence of the oblique illumination narrows the envelope by itself;
  calibration of V on a normal, from the model or ideal; both stacks read at the carrier frequency
  itself. *Set up EHT*: the paper's gold grating on quartz glass with a quartz normal (H 25 nm off on
  gold, h within 0.1 nm) or its Silitec surface. **Layer thickness maps** by inverse ellipsometry
  (a variable layer marked "?"; SiO2 on silicon within 0.3 nm), samples from files, regions as
  text; **the objectives from their Raytatouille system** (Jones pupil, both arms: the uncoated Zeiss
  100×/0.95 makes tan Ψ 1.9 times too large without calibration); **Set up EHT on a Linnik**: the
  Linnik system with oblique illumination, a polariser in front of the tube lens and a polariser
  sweep around the z-scan in the engine (rigorous ray optics with polarisation; the local instrument
  model agrees within 8 % in |V|).
- **Confocal microscopy plugin** (`confocal`): a point-scanning confocal microscope with a z-scan,
  built on an objective's Raytatouille system (e.g. the Zeiss 100×/0.95 of DE 103 16 415 A1).
  Block *confocal.objective* (pupil, best focus, wavefront, axial FWHM), *confocal.scan* with two
  models – the **pupil model** (the axial response of a tilted plane mirror for an ideal pinhole,
  each pixel from its local height and slope: a whole field in seconds) and the **ray model** (the
  double pass over the real topography along a line: curvature and edges in) – and
  *confocal.height_map* (parabola, centroid, peak, sinc² fit); the comparison is *kli.compare*.
  Action *Set up confocal scan* measures the sample of the workflow's interferometer. On the
  Linnik's sample: 0.5 nm rms (pupil model), the rays show the bump 6 nm lower and the groove
  9 nm shallower (curvature).
- **White-light interferometry plugin** (`kli`, concept KL-Interferometrie of RTT-Fusion): the
  height map of a sample from the z-scan of a short-coherence interferometer in the node workflow
  (block *kli.height_map*: envelope centroid or peak, frequency-domain phase, envelope + phase;
  fringe contrast; dropped pixels named), the correlogram of a pixel (*kli.correlogram*) and the
  comparison with the sample's topography (*kli.compare*: deviation, profile, rms and
  peak-to-valley). Actions set the source's spectrum (wavelengths equidistant in wavenumber,
  weighted), the sample's topography (grid sag), plan or check the scan and add the evaluation
  behind a sweep. Needs RTT-Fusion with height maps (after 0.6.1) for the blocks. Manual chapter
  *Weißlicht-Interferometrie*.
- **White-light interferometry: uncertainty over the field** (KLI-U): block *kli.uncertainty*
  (action *Add uncertainty*) – Monte Carlo of camera, scan and source on the scan's image stack,
  a map of the standard uncertainty and a budget with correlation lengths – and *kli.sensitivity*
  with the action **Compute sensitivities**: the optical tolerances of a table in the panel (pose
  components of blocks, µm or µrad) as sweeps around the scan, their contributions |∂h/∂p| u(p)
  chained into the budget. Needs RTT-Fusion with a sweep around a sweep (W108).
- **White-light interferometry: scanning the reference mirror and rigorous samples**: actions *Scan
  the reference mirror* / *Scan the sample* (parameter `scanned` of the evaluation blocks; the heights
  turn sign); a grating block (`fg.grating`, `hpfem.grating`) as the sample stays still and is solved
  once. On a subwavelength lamellar grating the measured height equals the phase of FourierGrating's
  zeroth order within 0.3 nm – for the source's polarisation (TM and TE differ by 20 nm at 60 nm
  depth). *Add evaluation* no longer fails on a sample without a grid sag.

### Fixed
- **White-light interferometry: pixels without height** – the edge test dropped half of the lit
  pixels of the concept's Linnik, among them the tops of its bump and groove: the image of the
  field stop blurs while the sample moves out of focus, and a 5 % change of the background was
  too strict. A pixel is now dropped when its background *falls* by more than `edge` (default
  0.3) of its maximum, when it lies at the edge of the light (below 80 % of its brightest
  neighbour) or – phase methods – when envelope and phase disagree on the fringe order. On the
  Linnik: 80 % of the lit pixels with height instead of 43 %, 1.0 nm rms deviation (phase).

### Changed
- **Companion release**: the plugins kli, confocal and eht need RTT-Fusion 0.7.0 (height maps, a
  sweep around a sweep); with an older one they offer their actions but not their blocks. New
  plugin versions: White-light interferometry 0.1.0, Confocal microscopy 0.1.0, Ellipso-height
  topometry 0.1.0; the others unchanged.

## [1.4.0] - 2026-11-30

### Added
- **Material as a property of objects and layers**: *Properties* shows the rows *Layer* and
  *Material* as choices – for one object or every selected object at once. *Material* offers the
  materials of the running plugins (the Path Tracer's table and its material and pattern blocks),
  a name typed in, or *By layer*, the default. The *Layers* dock has a column *Material*
  (double-click, or *Material…* in its context menu): objects without a material of their own
  take their layer's. Undo steps; saved with the document (a layer's `material`, an object's
  attribute `material`). The Path Tracer resolves own → layer → *Material of the other objects*
  and publishes its names after every edit of its table or the workflow (action *Publish
  materials*); documents with the older attribute `pt.material` still work, and a new choice
  replaces it.
- Plugin API: `ctx.set_materials(...)`, `@action(on_params_edit=True)` (run after an edit of the
  plugin's parameters, after a document was opened and when the plugin starts), and `layer` /
  `layer_material` in `ctx.entities()`.
- **An app icon**: a lens with golden NURBS control points that brings a spectrum to its focus –
  in the Windows executable (desktop shortcut, Start menu, taskbar), the installer and *Apps &
  features*, the macOS bundle and Dock, the window title bars and the Linux desktop entry.
  Master: `resources/app/raytatouille-fusion.svg`; `tools/make_app_icons.sh` renders `.ico`
  and `.icns` from it.
- **Plugins → Settings → Upgrade packages…**: installs the newest versions of the packages the
  plugins need from PyPI into the interpreter (`pip install --upgrade`) and lists what changed;
  editable installs (a development checkout) stay, the plugins stop meanwhile and start again.
- Plugin API: `ctx.drawn()` – the keys of the line drawings shown now.

### Fixed
- **The Path Tracer's camera follows its parameters**: a shown viewing pyramid is redrawn after
  every edit of the camera's parameters (quiet action *Follow the camera*), not only by *Show
  camera*; a hidden or deleted one stays away.
- **Zoom extents includes the Path Tracer's camera** – and every drawing bound to parameters;
  rays and other result lines still do not count.
- **The tool column's icons flow back** when the column is narrowed again: widening it put the
  icons into more columns, but they stayed so and the column could not get narrower than that
  (reported on Windows 11). A long group title is cut instead of keeping the column wide.
- The Path Tracer's plugin test listed its actions without *hp-FEM: write job*.

### Changed
- **Companion release**: RTT-Fusion 0.6.1 lets the weights of a Raytatouille system's wavelengths
  and field points act on the power of its sources (Raytracer plugin, `rtt.source`). Plugin
  versions: Path Tracer 0.4.0 (the others unchanged).

## [1.3.0] - 2026-11-29

### Added
- **Coatings on any substrate** (ADR 0011, stage M4b): the coating block takes polished metal
  (n,k) or any BSDF – e.g. another coating – under the layer; a clear coat over a mirror stays a
  mirror, a clear coat over a coloured base keeps its colour.
- **Satin and matt coatings** (ADR 0011, M4b): the coating block's *Surface roughness* (GGX α)
  makes the coating's surface rough.
- **Birefringent pigments** (ADR 0011, M4b): the particles block takes an extraordinary index –
  three Mie spheres as a quick approximation, or rigorously with hp-FEM as a server job (action
  *hp-FEM: write job*).
- **Pattern materials** (ADR 0011, stage M6): the workflow block *pattern* lays two materials over
  each face – a checker, stripes or a grey image (PNG) – e.g. a print on a paint or worn places on
  a metal; both kernels (C++ from 0.6.0) and every method.
- **The luminaire's exit surface glows**: a source with a *Ray file* assigned to the luminaire's exit
  surface makes that surface emit with the rays' angular distribution – path tracing sees the
  Raytatouille luminaire too, and the camera image shows its glowing exit.
- **A Raytatouille luminaire lights the CAD model** (ADR 0011, stage M5): the Raytracer plugin's
  *Rays for the Path Tracer* writes the rays that leave the luminaire (position, direction,
  wavelength, power) as a ray file; a source of the Path Tracer with that *Ray file* puts the lamp's
  flux, times the luminaire's efficiency, into the model by light tracing or the bidirectional
  method (both kernels; C++ from 0.5.0).
- **Paints as workflow blocks** (ADR 0011, stage M4a): *particles* (pigments by Mie, or any shape
  by CliffordBem averaged over orientations) and *coating* (pigments in a binder on a substrate,
  by adding–doubling radiative transfer) give the BSDF of a paint – white, coloured, glossy –
  for a material block. Expensive blocks keep their results while nothing changes.
- **Rigorous rough surfaces with SpeckleBem** (ADR 0011, stage M3b): the workflow block
  *SpeckleBem* writes the rigorous runs of a BSDF as a job for a server (context menu *SpeckleBem:
  write job*: `job.json` and a script on SpeckleBem's Python API) and reads the result folders,
  copied back, as a BSDF for a material block. Runs of another surface or material are refused.
- **Rough surfaces as workflow blocks** (ADR 0011, stage M3a): *refractive index* (n + ik, constant or a
  table, e.g. from elliDFT), *topography* (statistics or a measured height map) and *rough surface*
  – the BSDF of a slightly rough interface by the Rayleigh–Rice approximation, ready for a material
  block. The fast stand-in for the rigorous SpeckleBem runs. Needs RTT-Fusion with `nk` and
  `topography`.
- **Materials as blocks of the node workflow** (ADR 0011, stage M2): the Path Tracer provides the
  data blocks *BSDF file*, *analytic BSDF* (Lambert, GGX metal), *BSDF mix* and *material*; a
  material block's name is assigned to objects like a name of the material table, and the plugin
  reads the blocks itself when it computes (no workflow run needed). The block preview shows a
  sphere in the material. Needs RTT-Fusion with the data type `bsdf`.
- **Tabulated materials in the Path Tracer** (ADR 0011, stage M1): the material kind `tabulated`
  takes a BSDF from a `.bsdf` file (`rtt_fusion.material`, simulated or measured) – mirror
  reflection and refraction plus a diffuse part over the incidence angle and the wavelength,
  column *BSDF file*. A material may have both parts (a clear coat over a matt base); the
  bidirectional method weighs their mirror events correctly. Both kernels (C++ from 0.4.0;
  *automatic* uses NumPy with an older C++ kernel).
- **Shrink wrap and meshes** (Nurbforge 0.18): Shrink wrap (`shrinkwrap`, tool group *Solids*) builds one
  closed triangle mesh around selected surfaces and solids, even overlapping, gapped or open ones.
  Triangle meshes are a new kind of object (*Mesh*): drawn, picked, transformed, hidden, saved
  (`.nfcad` type `mesh`), checked, described in the properties and exported as STL.
- **Hide / Unhide for result drawings**: Hide (H) also hides selected rays and other result drawings,
  Unhide (Shift+H) shows them again.
- **Dimensions** (tool group *Dimensions*): linear (horizontal / vertical), aligned, angle, radius,
  diameter, arc length and ordinate dimensions, leaders, and Dimension text (`<>` = the value).
  Dimensions are objects: picked (also at their text), moved, rotated, copied, hidden, deleted and
  saved like curves; their value is measured whenever they are drawn.
- **Drawings from the view** (Nurbforge 0.17): Silhouette, Make2D (visible and hidden lines as a 2D
  drawing, parallel or perspective) and Outline of surfaces and solids as the active view shows them;
  Chamfer surfaces (`chamfersrf`, two distances measured within the surfaces).
- **Analysis**: Zebra, environment map, curvature analysis (Gaussian, mean, max, min) and draft angle
  analysis shown on the faces in every viewport; Continuity (GCon) of curves and surfaces; Area
  centroid; Check and Select bad objects. Points on now also shows and drags the control net of
  surfaces (alias `surfaceeditpt`).
- **Solids and deformations**: Boolean split, Shell (open at picked faces); Bend, Twist, Taper, Shear,
  Stretch, Maelstrom, Flow along curve / surface, Cage edit and Splop for every kind of object (tool
  group *Deform*; Shear and Stretch exact); Unroll surface, Smash and Squish.
- **Editing surfaces** (tool group *Edit surfaces*): Untrim (one hole or all), Extract surface (picked
  faces of a solid), Shrink trimmed surface, Extend surface, Rebuild surface and Rebuild in one
  direction, Change surface degree, Slab, Thicken and Make hollow.
- **Blends and continuity**: Blend surface and Match surface (G0 / G1 / G2 at clicked edges), Merge
  surfaces (across a common edge), Connect surfaces (extended and trimmed to meet), Tween surfaces,
  Fillet / Chamfer edges of solids (`blendedge`, `bevel`), Variable fillet, Merge faces. Commands can
  take picked edges of a solid.
- **Creating surfaces**: Surface from points (3 or 4 corners), Edge surface (2 to 4 edges),
  Planar surface (with holes), Patch (fitted to curves and points), Surface from point grid, Rail
  revolve, Extrude along curve, Extrude to point, Extrude tapered, Extrude surface (a solid), Pipe,
  Ellipsoid and Paraboloid (exact), Drape, Heightfield (from an image) and Developable loft; aliases
  `extrudecrv`, `birail`, `networksrf`. Commands can ask for a file (a file dialog before they start).
- **Control points of curves**: Points on / off show a curve's control points as grips with its
  control polygon (saved with the document). Grips are picked by a click or a window and dragged
  with the mouse; Move, Rotate and Scale move the selected ones (the curve follows), Weight sets
  their weights, Select points selects all of them, Insert control point adds one on the control
  polygon; the property panel shows a grip's position and weight.
- **Editing curves** (tool group *Edit curves*): Extend, Divide and Divide by length (points),
  Rebuild, Change degree, Flip direction (also surface normals), Close, Seam, Insert and Remove
  knot, Smooth and Fair; Match (G0 / G1 / G2 to another curve), Simplify (exact lines and arcs)
  and Arc blend (two tangent arcs between two curves).
- **Curves from objects** (tool group *Curves from objects*): Project and Pull curves onto
  surfaces, Section and Contour of surfaces and solids, Duplicate edge and Duplicate border, Extract
  isocurve and Extract wireframe, Offset curve on surface (geodesic) and Curve Boolean (union,
  intersection, difference of closed planar curves). Commands can now take picked edges and faces
  of solids (Ctrl+Shift-click) as curves and surfaces.
- **Curves**: Curve from control points (`crv`), Ellipse (`el`), Spiral (`spi`), Parabola
  (`para`), Hyperbola (`hyp`), Conic by start, end, apex and rho (`conic`), Sketch – a freehand
  curve fitted to the cursor's path (`sk`) – and Curve through the selected points (`crvpts`);
  `interpcrv` also starts the interpolated curve (Spline). Ellipse and the conic sections are
  exact rational NURBS. In the tool group *Curves*; manual: Modelling chapter.
- **Curves from curves**: Blend curves (`blend`, G1 or G2 between the ends of two curves), Chamfer
  curves (`cha`: between two curves, or every corner of one – `chamfercorners`), Tween curves
  (`tween`); `filletcorners` starts Fillet curves. Tangent lines (`tan`: from a point to a curve,
  or common tangents of two curves) and Perpendicular lines (`perp`: from points to their feet on
  a curve). Raytatouille Fusion now builds with Nurbforge
  0.16.
- **Trace rays through the gratings of a node workflow**: where a branch passes a block of another
  kind (a FourierGrating grating or stack, an hp-FEM grating), the Raytracer's Raytatouille system
  ends in front of it, and *Trace rays* drew only a short piece up to the first grating (in the
  FrObSy exposure head: 11 mm behind the laser). It now computes the workflow with rays only and
  draws the rays through every block to the detectors, each diffraction order that is not weaker
  than *Weakest order drawn* (default 0.01 of the strongest through the same block). Needs
  RTT-Fusion with `graph.ray_paths` (RTT-Fusion #145). Manual: Raytracer chapter.
- **Actuators** (RTT-Fusion `fusion.actuator`, under *Add block → meta*): one value for a stage
  of the setup. It sets a free parameter of the Raytatouille system and moves the blocks the stage
  carries. The Raytracer draws the system with the actuators applied. Manual: workflow chapter
  (*Aktuatoren*) and the block reference.
- **Recompute** in the context menu of every block of the node workflow: the block and everything
  behind it up to the displays are computed again, and their kept and cached results are dropped.
  That is needed after an update that fixes a computation: a document saved with the older version
  otherwise keeps showing the old result as up to date (an empty camera image, RTT-Fusion #137). A
  plugin action can now be offered on every block (`block_types=("*",)`).

### Fixed
- Shrink wrap no longer freezes the window while it computes: it runs on a worker thread, the
  views keep drawing and a busy cursor is shown.
- The program no longer freezes when the cursor (or a mouse-wheel zoom) comes near two curves or
  edges that nearly coincide, e.g. edges of neighbouring objects a few micrometres apart: the
  intersection snap is refined locally instead of by a global curve/curve intersection.
- **The planes of blocks without a Raytatouille surface are drawn**: a FourierGrating stack (in
  the FrObSy exposure head E1 and E2, the outer faces of the grating plates), a grating added in the
  workflow. The rays bend there – at E2 they leave the glass of the second plate –, but nothing was
  drawn, so their corner hung 1 mm above the drawn second grating. Each such block is a disc as
  large as the nearest drawn surface, in the group *Blocks of the workflow*, where it lies now
  (offsets and actuators applied, also its own `point`, `normal` and pose: an edit redraws).
- **Grating and hp-FEM blocks show their numbers in their dialog again**: period and Fourier
  orders, layer thicknesses and indices of a FourierGrating block (tabs *Grating*, *Layers*,
  *Materials*); period, order p, the mesh and indices of an hp-FEM block (tab *Mesh*: a structured
  mesh's columns and row bands, Gmsh's element sizes and interface factor – the block meshes again
  with them). The plugins describe their blocks after every edit of the workflow, when a document
  is opened and when they start, not only after *Store … in block*: a block whose configuration
  came with a document, an import or an embedded file had no such tab.
- Plugins that follow the workflow set only their blocks' dialog fields (`ctx.set_block_fields`,
  new): run after the same edit, they no longer overwrite each other's fields. With a CAD
  before this request, `ctx.set_block_fields` writes the workflow as before (plugins from a newer
  checkout in an older build keep their fields).

### Changed
- **Companion releases**: the material blocks of the Path Tracer need RTT-Fusion 0.6.0 (older ones
  report what they lack); the C++ kernel draws pattern materials from PathTracer 0.6.0 (before, the
  NumPy kernel does). Plugin versions: Path Tracer 0.3.0, Raytracer 0.2.0, Workflow 0.2.0,
  FourierGrating 0.2.0, hp-FEM 0.5.0.
- Built against Nurbforge 0.18.0.
- **The node workflow is a model (version 2) only** – an old document whose workflow is a socket
  graph (version 1) is converted into a model when it is opened (Workflow plugin, *Convert to
  model*; reported in the status line); the document is then modified and is saved with the
  model. Without the Workflow plugin or RTT-Fusion 0.5.1 the node editor shows a note instead of
  the blocks and leaves the graph unchanged. Nothing writes or edits version 1 any more: the
  Raytracer's *Workflow from system* writes models only, *Check* and *Run workflow* and the block
  actions of the FourierGrating and hp-FEM plugins work on models, and the editor's socket-graph
  mode is gone (a new workflow in the editor is a model).

## [1.2.1] - 2026-11-25

### Added
- **Update drawing in the node workflow**: a button above the editor – every running plugin that
  follows the workflow updates what it shows now (the Raytracer draws the system as CAD bodies), as
  shortly after an edit; useful after opening a document whose workflow is not drawn yet.
- **Workflow: Convert to model** – an old socket graph (version 1, as older versions or scripts
  write it) becomes a model: ports, connections, its light ways as branches; groups, sections and
  the branch panel then work on it. Transmission gratings chained `out` → `in` go on through their
  back port `back_out` (needs RTT-Fusion 0.5.1).

### Fixed
- **Raytracer: the system of a workflow saved as a socket graph** (version 1, `workflow.graph`,
  e.g. written by a script) is drawn as CAD bodies again – after an edit of the workflow or with
  *Update drawing*; before, only a model (version 2) was read and such a document showed no CAD
  model at all.
- **Raytracer overview of a block behind a fold** (a tube lens, mirror or camera along x): the
  y–z section misses it, and a lens raised an error ("section plane is not parallel …"), so no
  overview appeared. Such a block is drawn in its x–z section now (axes z–x, noted); an element
  tilted against the section no longer stops the drawing.
- **Node workflow: Replace with for blocks with a front and a back port** (the gratings of
  RTT-Fusion 0.5.1): a mirror's single port goes to the front port; a block the branches pass
  through gets the front port where the light enters and the back port where it leaves. Before,
  only the same port name or a single new port were mapped – the two-port gratings were no longer
  offered for a mirror or a section.
- **Perspective view: grid and coordinate axes cut off in front** – the near plane sat just before
  the model (d − 2R), and the grid and axes, which reach far beyond a small model towards the eye,
  were clipped there visibly. It now stays within a tenth of the distance from the eye; result
  lines (rays) count for the depth range too, so they are not cut either.

### Changed
- **Manual: the grating blocks' back port** – `fg.grating` and `hpfem.grating` have the output
  `back_out` with the transmitted orders (RTT-Fusion 0.5.1, RTT-Fusion#120): a transmission
  grating is a step between two neighbours in the model, e.g. two gratings in a row.
- **The Workflow and Raytracer plugins require `rtt_fusion>=0.5.1`** – Convert to model reads
  chains of transmission gratings through their back port, and Replace with maps the gratings'
  front and back ports; *Check environment* shows the `pip install` command for an older version.

## [1.2.0] - 2026-11-24

### Added
- **hp-FEM plugin** (step 1): grating jobs of hp-FEM's job runner in the panel – unit cell with
  slabs and shapes, materials by tag, layer stack, incidence and sweep (wavelength or θ), mesh
  (structured, Gmsh or a file) and solver; *Load job* / *Save job* (the same file again, every
  other key kept under *Advanced*), *Check* (mesh and memory without solving) and *Solve* with
  progress and Cancel: efficiencies per order, for a sweep ΣR, ΣT, A and the orders as curves.
  Needs `hpfem>=0.5` in the plugin environment.
- **hp-FEM plugin** (step 2): *Field map* – one point of the sweep, E, H or the Poynting vector S
  (total or scattered) on a grid over several periods in the Image window (|F|², |F_i|, Re, Im),
  optionally as .npz; *Show cell* – the cell's tags without solving.
- **hp-FEM plugin** (step 3): the block `hpfem.grating` in the node workflow – a rigorous grating
  computed by hp-FEM in the place of a mirror, its diffraction orders as channels (RTT-Fusion
  R35, needs RTT-Fusion 0.5 in the plugin environment). *Store job in block* gives a block the
  panel's job (period, order and indices in its dialog), *Load block job into panel* brings it
  back to edit; the rays at the block set the incidence.
- **hp-FEM plugin** (step 4): *Shapes from CAD bodies* – closed CAD bodies (lines along CAD +Y,
  stack normal CAD +Z) cut exactly by Nurbforge across the lines become polygons of the unit cell,
  holes included, with a tag per material (attribute `material` or the body's name).

### Fixed
- **Raytracer overview of blocks whose poses name parameters**: the y–z section of an imported
  system's block (e.g. an objective at `{"param": "Z_MO"}`) failed with "no parameter row"; the
  preview's system now carries the source's parameter rows and schema version. A system the
  installed raytatouille cannot read (schema 0.11 with apertures as parameters needs
  raytatouille 1.0) says so and how to update, instead of an exception.
- **Release drafts for tags**: the RPM lies in an architecture folder of its artifact; the release
  job now finds it (the draft of v1.1.0 was made by hand from the same artifacts).

## [1.1.0] - 2026-11-22

### Added
- **Help → About names the build**: the version and the commit the app was built from
  (`git describe`, "-dirty" for local changes), so an installed or self-built app can be told
  from an older one.

### Fixed
- **A fresh build from the sources compiles again**: without options CMake downloaded Nurbforge
  v0.7.0, which lacks the API `main` uses (labelled trimmed surfaces), while CI built against a
  newer commit. The default (`NFCAD_NURBFORGE_TAG`) is now the commit CI tests; an existing build
  directory keeps its cached value – configure it again with
  `-DNFCAD_NURBFORGE_TAG=a35e92994ed55d5dbaba4e72f30bbdd106584d1c` or use a fresh one.
- **Workflow: elliptical and circular light from the collimated source** – the new parameter
  *ellipticity_deg* χ of `optics.collimated_source` (−45° … 45°; 0 linear, ±45° circular) in the
  node dialog; *polarisation* is then the major axis. The rays carry the complex field through
  every block (RTT-Fusion 0.3.2, R31). The source's overview names its polarisation. The Workflow
  and Raytracer plugins require `rtt_fusion>=0.3.2`.
- **Automotive Lighting plugin**: the patterned lens of **cylinder strips** – *Lens → Structure*,
  the new default (*cells* as before). Cylinder lenses run through their sector, *Strip width*
  wide (5 mm), upright under the horizontal branch, leaning by the rise (15°) in the wedge, as the
  flutes of a classic H4 lens; along a strip its *Strip segments* (10 mm; 0: in one piece) are the
  elements, each with a prism of its own, the cylinder the strip's (*Optimise lens* chooses it for
  all of a strip's segments at once). In CAD the strips are B-spline faces through their sector
  (degree 5 across, cubic along), steps only where a segment's prism changes, between unlike
  strips and along the radial lines – no longer a mosaic of square cells whose cylinders do not
  run on. *Optimise: strips spread at least* (0°): with 1° or 2° every strip is a curved cylinder
  lens. For the H4 (ray tracing) R112 is met with 0° (75R 11 100, 50R 17 700 cd, at most
  18 400 cd, zone III 625 cd, 415 elements instead of 1 116 cells); with 1° or 2° 75R and zone III
  are missed, and strips in one piece – no prisms up or down, as continuous flutes alone – reach
  7 600 cd at most.
- **Plane-wave spectra (S) on workflow links** (RTT-Fusion R30e). The transport menu of a link or
  connection names each representation (*auto – the planner chooses*, *R – rays*, *H – fields*,
  *S – plane-wave spectra*, *G*, *T*, *P*), ticks the current one and disables those the
  installation cannot compute, with the reason in the tooltip (the document's new `available`,
  e.g. `["H", "R", "S"]` with fieldtracing; *Check workflow* writes it). After a run a link shows
  what it actually carried: on an *auto* link planned R a spectrum (e.g. from `fusion.convert` to a
  camera) reads **R→S**, as fields near a focus read R→H; the tooltip names the conversions on the
  way (*last run: S (R→H→S) – lens gave rays; spectra on the link; Camera takes them as they are*),
  also on a fixed link. The warnings of the spectrum conversions (`exec.spectrum_cut`,
  `exec.spectrum_rays`) mark the link (⚠, the lines in the tooltip) or the block, and the status
  line names the first one; `exec.spectrum_support` (a spectrum without sampling cannot become a
  field or rays) marks its link as well. The conversions on the way need RTT-Fusion with
  `Context.used` per link (R30e); with an older one the links show the plan as before. The
  Raytracer's check of a socket graph plans with RTT-Fusion's `workflow.checked` (S available, what
  the blocks take natively). Manual: chapter *Node-Workflow* (representations, when S is used, the
  transport menu, the new messages) and the block appendix (sockets RHS, `fusion.convert` to S).
- **Overview of every workflow block.** The parameter dialog of a block in the node editor opens on
  a new first tab *Overview*: a drawing of the block's sub-model with the values in the dialog
  (also those not applied yet), redrawn a moment after a value changes and with *Update*. The
  Raytracer draws `rtt.*` blocks in the meridional section – lenses as the closed outlines of their
  glass segments from the exact sag profiles, coloured by glass with the index in the legend,
  cemented groups, stops, mirrors, ideal lenses, detectors, the axis and a fan of real rays along
  the block's run; the source the whole system. The FourierGrating plugin draws a grating's or
  stack's cross-section over two periods with layer thicknesses, profiles (lamellar, sinus,
  triangle, points, 2D layers cut), materials and the incidence; the workflow engine the ideal
  optics (`optics.*`) and the particle. Every other block shows its schematic (ports, sockets,
  parameters). Context menu: copy or save the image. Plugin API: `Plugin.preview_block(request)`
  returns a dependency-free 2-D vector drawing (`nfcad.drawing`, format `nfcad-drawing` 1:
  polygons with materials, polylines, texts, dimensions, arrows; CAD draws it scaled, dark-palette
  aware, with a legend); `plugin.json` may list further types under `"previews"`
  (docs/plugin-api.md, "Block previews"). A future kernel (e.g. FEM) draws its mesh's section the
  same way.
- **Saving results.** *Results* dock: *Save run…* (a folder named after the run, one file per
  result) and *Save…* for one result, also as a button under the tree; *Image* window: *Save…* →
  *Image as PNG…* (one pixel per value, colour map and log scale as shown), *View with axes as
  PNG…*, *Values as CSV…*. Images and fields as PNG and CSV (a grid, `numpy.loadtxt` reads it),
  curves, tables, bars and rays as CSV (docs/plugins.md, "Saving results").
- **Result drawings are objects in the views.** The rays of a run (Raytracer *Trace rays*) and the
  Path Tracer's camera are one clickable element each: hovered and selected like an object
  (Shift / Cmd–Ctrl add and remove), *Move* and *Rotate* move them (alone or with objects, one
  undo step; a display transform – the rays are not traced again, CSV export and *Convert to CAD
  curves* use the shown place), *Delete* removes them (undoable). Copy, Scale, Mirror and the
  arrays stay for objects.
- **Path Tracer: move and rotate the camera in the views.** Moving or rotating the drawn viewing
  pyramid writes *Position*, *Looks at*, *Up* and the new *Roll* (`camera_roll`: turn about the
  view direction, degrees) into the panel, in the same undo step; *Up* is the axis needing the
  least turn, *Roll* the rest, so every rotation is kept exactly.
- **Plugin API: `ctx.lines(..., key=..., binding=...)`** – a keyed drawing replaces the earlier
  line items with that key; a binding names point parameters and a camera orientation that
  moving the drawing writes back (docs/plugin-api.md, "Drawings bound to parameters").
- **User manual (German, LaTeX and PDF)**: `docs/manual/handbuch.pdf`, about 390 pages – installation,
  main window, navigation, modelling with every command, layers and groups, files, plugins, the
  node workflow, the Raytracer, Path Tracer, FourierGrating and Automotive Lighting plugins; appendices
  with all keyboard shortcuts, every command of the command line, the programs' command-line options
  and environment variables, a parameter reference per plugin, every workflow block, plugin
  management, the file format, troubleshooting and a glossary. Source in `docs/manual/` (`make`).
- **Layers: current layer, lock, delete.** The current layer (bold in the *Layers* dock, *Make
  current*) receives new objects – drawn, imported with *Import STEP…*, made by plugins – and is
  saved with the document. A locked layer's objects stay visible and can be snapped to, but cannot
  be selected and so not changed. *Delete layer…* asks whether the objects move to *Default* or are
  deleted; *Default* stays. File format: optional `"locked"` per layer and `"current_layer"`
  (docs/file-format.md), compatible both ways.
- **File → Open Recent** with the last ten documents and *Clear list*.
- **Opening files from the Finder (macOS) and the file manager (Linux).** The application's
  `Info.plist` declares `.rttf` / `.nfcad` (documents), `.step` / `.stp` and `.nfplugin`, and a
  double-clicked file arrives as `QFileOpenEvent`; Linux installs the MIME types
  `application/x-raytatouille-fusion` and `application/x-raytatouille-fusion-plugin`
  (shared-mime-info) and the desktop file names them. As with the command-line argument, a
  `.nfplugin` is installed, a document or STEP file opened after asking to save the changes.
- **File → Open… shows plugin packages (`.nfplugin`)**, which it installs; choosing one no longer
  asks to save the document first.
- **The plugins ship with the application** (Windows installer, macOS DMG, RPM): Raytracer,
  Workflow, FourierGrating, Path Tracer and Automotive Lighting are installed with it and load
  without a signature, as part of the installation (ADR 0009, addendum). A plugin folder of one's
  own with the same plugin id replaces the installed plugin.
- **Create environment… installs everything the plugins need**: numpy and the kernel packages
  from PyPI (raytatouille, rtt-fusion, photonpower-fieldtracing, fouriergrating, pathtracer – wheels
  for Windows, Linux and macOS), not only numpy. `plugin.json` `requires` can name the pip
  distribution when it differs from the import name: `"fieldtracing>=0.2 (photonpower-fieldtracing)"`.
  On Windows, the Python on the PATH skips the Microsoft Store stubs and also finds the launcher `py`.
- **Results are saved in the `.rttf` file.** The newest result of every display window of the
  node workflow (camera images, pupil images, curves of sweeps, tables, bars) is written with
  the document and shown again after opening. Each result carries a fingerprint of what it was
  computed from. If the workflow and its settings are unchanged, the display counts as up to
  date (green tick), and *Run workflow* does not compute it again ("(unchanged)" in the status
  line). Change something and it is computed anew. The intermediate results (ray bundles, fields)
  are not saved. A run with new results marks the document as modified. Plugin API: `stamp=` for
  `ctx.image`/`curve`/`table`/`bars` and `ctx.result_stamps()`. File format: optional section
  `results` (docs/file-format.md).
- **Glass catalogues in one place: the Raytracer panel.** The workflow takes the catalogues listed
  there (and *.agf next to the system file) and stores them in the document at the next Check or
  Run. The `.rttf` file then computes without the .agf files, also in the Raytracer panel, which
  uses the stored catalogues when a file is missing. A catalogue that cannot be read no longer
  stops *Run workflow* with a traceback. The log and the status line name the catalogue, the
  glasses that are missing, and the fix (RTT-Fusion #87, #89). Plugin API:
  `ctx.plugin_params(plugin_id)` reads another plugin's panel values.
- **Automotive Lighting plugin**: *Optimise lens* fits a **target beam** and **searches the
  sectors**. *Optimise: target beam* (a weight, 0.3; 0: none): besides R112's points the whole
  field is fitted to the shape of a classic lens' beam made from the plane lens' own light – each
  row under the cut-off spread across anew (a core to the driver's side, a wide part, both wider
  further down), the rows lifted to follow the rise up to 1°, nothing above the line; the rounds
  log how far the beam is off it. The wedge found is no longer taken as it is: its two radial
  lines are moved (± 6, ± 12°) one after the other and the lowest objective kept (the parts near
  the lines optimised again for each; the log lists them), and the wedge's cylinders may turn by
  10 … 20° instead of exactly 15°. For the H4 a wider, more even beam whose rise is lit along its
  line out to 8° (under the rise 4 800 instead of 3 300 cd, the 2000 cd line at H = 8° at 0.55°
  instead of −1.65°), a sharper cut-off, R112 met in the ray tracing; the hot spot lower (15 700
  instead of 19 000 cd). A bin of the screen is probed once, whichever requirement judges it.
- **Automotive Lighting plugin**: lens **sectors** – radial sections about the lamp axis, as the
  zones of a clear-lens reflector (a new table: azimuth and cut-off branch). They cut the cells along
  radial lines, each part an element of its own (a new *sector* column of the element table), the
  step between two parts a wall along the line (exact, degree 10). *Optimise lens* cuts out the
  wedge whose light ends at the rising branch – where a classic H4 lens has its slanted flutes –
  and the elements there follow the rise: for the H4 a brighter rise that follows its line further,
  R112 met in the ray tracing.
- **Node editor: a link on auto shows what the last run used**, e.g. **R→H** at the link into the
  pupil camera when it switched to fields near a focus; the tooltip says why (RTT-Fusion #85). The
  label stays while the camera's result is up to date and goes back to the planned representation
  once the result is out of date.
- **Automotive Lighting plugin**: *Optimise lens* makes a real beam's cut-off. *Optimise: along
  the edges* – every element spreads and deflects along the edge of its own light, as the flutes of
  a classic lens (cylinders turned by 15° in the wedge in front of the shield's slanting edge);
  *Optimise: under the cut-off* and *under the rise* – the beam brightest just under both branches
  and the rise lit and sharp, weighted below R112's limits; and the lens is ray traced (20 million
  paths at least) and optimised twice more for what the ray tracing has beyond the blurred view.
  For the H4 the band under the horizontal branch is 2.5 times as bright (6 500 instead of 2 500 cd
  at −10 … −2°) with R112 met in the ray tracing.
- **Workflow panel: *Wave optics near a focus (automatic)*, on by default.** A camera on a link
  left on auto checks whether the rays cross or focus near it and then computes fields from the
  last surface on, as if the link were set to H; elsewhere it keeps rays. A link set to R or H
  keeps its setting. The log says why it switched. With the default ε (0.02) the pupil camera of
  the reflected-light microscope switches by itself and takes about 3 minutes; Debye stands in
  for a Rayleigh–Sommerfeld step that would only cover a few micrometres of the window, with its
  estimated error in the log (RTT-Fusion #84).
- **Automotive Lighting plugin**: *Optimise: start with* – *Optimise lens* starts every cell
  with a cylinder lens spreading 6° across (new default), with plane glass, or from both and keeps
  the better. The search stays near its start: from cylinder lenses about 45 % of the H4's cells keep
  one and the beam is more even (ray tracing: bumps 3.7 instead of 4.2 %, hot spot 20 200 instead of
  23 400 cd, G 0.46 instead of 0.35), with less to spare at 75R (11 000 instead of 12 200 cd).
- **Automotive Lighting plugin**: *Optimise: evenness* – *Optimise lens* also makes the beam even
  below the cut-off: the bumps (second differences over 1° across and 0.3° up and down, in the
  lamp's blur) cost in the objective. For the H4 they halve (9.2 → 4.2 % of 50R's minimum in the
  ray tracing) with R112 still met.

### Changed
- **auto plans S behind a spectrum** (RTT-Fusion R30f): a link between two blocks that take
  spectra natively is planned S once the light leaving the first is a spectrum (behind
  *fusion.convert* to S, a fixed S link, or a grating, stack, condensed group or particle fed a
  spectrum), so such links read S instead of R→S. Workflows without spectra keep their plan.
- **Raytracer and Workflow plugins need RTT-Fusion 0.3** (plane-wave spectra on links, the
  representation each link carried). *Plugins → Settings…* reports an older version; *Create
  environment…* installs 0.3 from PyPI.
- **More undo steps**: new, renamed, recoloured and deleted layers, renamed groups, and every edit
  in the node editor (moving a block counts once, at the release; before, only plugin runs that
  changed the workflow could be undone).
- **Automotive Lighting plugin**: the elements of a patterned lens may be turned (*spread turned
  by*, a new column of the element table): a cylinder lens turned by 15° spreads the light along a
  line that rises by 15°, as the facets of a clear-lens reflector lay their filament images along
  the cut-off. *Optimise lens* chooses per cell a prism and a cylinder lens – its strength and its
  direction – instead of spreads across and up and down.

### Fixed
- **Path Tracer: *Show camera* drew the new camera over the old one.** The drawing now replaces
  the previous one (keyed line result `pathtracer:camera`).
- **Path Tracer: *Show light paths* added new paths over the old ones.** They now replace the
  previous drawing as well (keyed line result `pathtracer:light_paths`).
- **Extrude: a typed distance went along +Z in every view.** It now follows the normal of the
  construction plane of the view one works in (Front: −Y, Left: −X), as the prompt says.
- **Right-click with no running command repeats the last command** in the views (like Enter on an
  empty command line), as documented; a right drag still orbits / pans.
- **Tool tooltips named shortcuts that did not exist** (L, C, M). They now say what to type, e.g.
  "Type: l + Enter"; only Delete has a real shortcut.
- **H in a view always meant Hide**, so the Helix alias could not be typed there. With nothing
  selected, H is now typed into the command line; with a selection it still hides.
- **Snaps on polylines, rectangles and polygons**: every corner is an End and every segment has a
  Mid (before: only the ends and the middle of the whole curve). The points of a polyline being
  drawn snap too, so it can be closed by snapping its start point.
- **Error messages say why**: Fillet curves, Offset curve, Revolve, Extrude, Split and Trim show the
  reason ("Fillet: radius 5 too large for these curves", "Split: the point is at an end of the
  curve") instead of only "Input not accepted – <prompt>"; the kernel's function names are not
  shown.
- **Workflow: blocks that cannot be computed are no longer offered.** *Add block* listed planned
  types without an evaluator (`analysis.camera_image`, `biooptomd.layer`, and before RTT-Fusion
  0.2.1 `fusion.convert`); a run with one stopped with `exec.no_evaluator`. The library now holds
  only types this installation can compute (plus those the workflow already uses), and *Check
  workflow* warns on each block without an evaluator (`check.no_evaluator`).
- **Closing did not ask to save after layer and visibility changes.** Creating, renaming,
  recolouring layers, renaming groups and showing or hiding layers, groups and objects (Hide,
  Isolate, Unhide, the check boxes) now mark the document modified.
- **Windows (and Linux under a light system theme): the menu bar and other texts were dark on
  dark.** The dark style sheet coloured only some widgets; the rest took the light system palette.
  The application now uses a dark palette everywhere: Fusion with the colours of `dark.qss` on
  Windows and Linux, the native dark appearance on macOS.
- **Automotive Lighting plugin**: lamp data checked against UN/ECE R37 Rev. 7 – HB3 5.1 mm and
  1860 lm, HB4 1095 lm, P21W/PY21W 6.0 mm; the black top of H7, H8, H11 from γ3 at the coil's end
  nearest the reference plane, of the HB4 from its centre (it reached not far enough back); bulbs
  within R37's outlines (H1 8.5 mm, the tips of P21W, PY21W, R5W, R10W); the H4's shield 4.3 mm in
  radius as on sheet H4/3. The README says where the H4's mirror has its focus (at the
  driving-beam coil, 6.7 mm behind): then its shining shield sends no light above the cut-off.

### Added
- **Workflow panel: *Field accuracy ε (H links)*.** The allowed error of a field propagation,
  relative to the peak amplitude (default 0.02, Fieldtracing's). Fieldtracing takes the cheapest
  method within it; near a focus 0.05 often allows Debye (seconds) instead of Rayleigh–Sommerfeld
  (hours). With RTT-Fusion #83 a pupil camera behind a grating (link H) takes about 3 minutes
  instead of not finishing; the log names the method and its error.
- **Automotive Lighting plugin**: *Optimise lens* – every cell of a patterned lens gets its own
  deflection and spread so that the low beam meets the R112 test points and zones with a margin
  (H4: the shield makes the cut-off). The cells' light of the plane lens is shifted and smeared
  per element choice (a surrogate of the filament images, within a few per cent), the cells are
  optimised one by one in sweeps, the lens is built and checked in rounds; with the lamp's blur
  measured by ray tracing the limits hold for the lamp as it is too. Zone I of R112 (the
  foreground, at most 2 × I(50R)) is now in the table of the test points.
- **Colour images** in the *Image* window: `ctx.image(…, rgb=)` shows an image in the colours the
  plugin gives it (red, green, blue per pixel), without colour map, colour bar and log scale; the
  value under the cursor stays the number of `values`.
- **Path Tracer plugin**: *Camera image* adds an image in colour when the scene has several
  wavelengths (*Colour image* in the Camera group, on by default) – every wavelength in the colour
  of the CIE 1931 observer, equal power on all wavelengths as white, exposed by *White at
  percentile*. The prism example now shows its rainbow in the application; the example documents
  ask for the colour image instead of one grey image per wavelength, and `make_examples.py`
  writes that image as the picture.
- **Path Tracer plugin**: example documents in `examples/pathtracer` – a Cornell box, caustics of
  glass and polished metal, a prism that fans white light into its colours (31 wavelengths) and
  materials with depth of field –, each ready for *Camera image*, with `make_examples.py` that
  writes them and puts the images of the wavelengths together to colour pictures.
- **FourierGrating plugin**: the dialog of a grating or stack block (double-click) shows the
  numbers of its configuration – period, Fourier orders, layer thicknesses, lamella edges,
  refractive indices – once *Store panel configuration in block* stored it.
- **Hide / Unhide** buttons in the View toolbar (also *Edit* menu, H and Shift + H): Hide hides
  the selected objects and deselects them, so a later Delete or Move cannot act on them unseen;
  Unhide shows what Hide and Isolate hid and leaves layers and model-tree check boxes as they are.
- **Automotive Lighting plugin**: *Generate lamp* – the lamp of the ray tracing in the model, to
  look at what is traced: the coil's wire (the traced quarter turns, with their luminance as an
  attribute), the bulb's glass and black top, the H4's shield and other coil as NURBS faces in the
  group *Lamp &lt;lamp&gt;*, each part in a group of its own that can be hidden.
- **FourierGrating plugin**: a grating or stack block holds its configuration in the document –
  *Store panel configuration in block* (right-click on the block) takes over a configuration
  loaded from GUI-FourierGrating, *Load block configuration into panel* brings it back to edit,
  solve or optimise it.
- **Automotive Lighting plugin**, *Light distribution (ray tracing)*: the lamp as it is – the
  coil's cooler ends (the temperature along the wire from its heat balance, each quarter turn
  shining by its temperature), the bulb as a glass body with its black top where R37 puts it, the
  H4's shield as a mirror and its driving-beam coil (R37 sheet H4/3) in its place; *H4: lit coil →
  driving beam* gives the same reflector's high beam with the driving-beam points of UN/ECE R112.
- **Path Tracer plugin**: `escapes(..., skip=...)` in both kernels (package `pathtracer` 0.3.0) –
  the first surface past given entities, e.g. what the light of a lamp meets after its bulb.
- **Automotive Lighting plugin**: *Light distribution (ray tracing)* – the coil modelled as a
  helix of tungsten wire (one NURBS face per turn; wire diameter and turns estimated from the
  lamp's power or given), the H4's shield and cap, the mirror's facets and connecting faces or
  the paraboloid, and the lens as a glass body with Fresnel's reflection and refraction, traced
  by the Path Tracer plugin's kernel (C++ if installed) from the wire through every reflection
  until the light leaves; the same image, test points and cuts as *Light distribution*, with the
  flux split into beam, direct, backwards, housing and absorbed, and the noise. The filament
  images and the design keep the cylinder.
- **Path Tracer plugin**: `escapes` in both kernels (`pt_integrator`, `pt_native`; package
  `pathtracer` 0.2.0) – the light that leaves the scene: per light path its direction, flux,
  number of surface events and its first and last surface; the base of far-field results such
  as luminous intensities.
- **Automotive Lighting plugin**: the facetted reflector of a clear-lens headlamp. For a
  filament lamp (H1, H4, H7, H8, H9, H11, HB3, HB4 or own data), the cut-off line and the frame
  of the mirror, the reflector is cut into zones and strips whose filament images all touch the
  cut-off – each strip a family of characteristic strips of that condition (an ordinary
  differential equation). *Generate reflector* adds the facets as trimmed NURBS faces; *Filament
  images* and *Light distribution* show the images on the screen, the luminous intensity, the test
  points of UN/ECE R112 and the sharpness of the cut-off; *Show strips* draws the strips.
  **Connecting faces** (step 2): walls with a draft angle, rounded at foot and head, join the
  facets to one mirror surface that can be injection-moulded; their stray light is part of the
  light distribution. **Facet length**: strips cut into rows of facets, so the spread of a zone
  holds all over the mirror.
  **Patterned lens** (Streuscheibe): a second system – a paraboloid mirror and a lens whose inner
  side is a grid of elements (prisms, cylinder lenses, pillows) that turn and spread the light –
  with the ray trace through the lens. **Signal lamps**: the standard light distribution of
  UN R148 (position, stop, direction indicator, daytime running lamps) as test points, and the
  lamps P21W, PY21W, R10W, R5W. The lens may lean back, run back to one side and be domed;
  the walls between its elements are faces of their own and mirror the light that meets them
  (stray light), or with a draft angle lean, are rounded and refract it.
  The facetted reflector also takes lamps with the filament across the axis (H3: fog lamps);
  its light distribution leaves out the rays that a step of the mirror shades and follows those
  it stops after the reflection through a second one. The H4 brings its shield as UN/ECE R37
  draws it (sheets H4/1 to H4/5): a trough under the coil, closed at the back and open in front,
  its edges where the sheet puts them relative to the coil, and the black cap on the bulb's tip.
  *Direct light of the lamp*: what leaves the coil forwards past the mirror (and through the
  patterned lens) is part of the light distribution.
  ([python/plugins/automotive_lighting](python/plugins/automotive_lighting/README.md))
- **Layer stacks** in the node workflow: the FourierGrating plugin provides `fg.stack` (coatings,
  filters, mirror layers between two media, exact per ray), with an RTT-Fusion that has it.
- **FourierGrating plugin** (ADR 0010, W4, step 1): a grating's structure, materials, layers and
  incidence in the plugin panel; load and save FourierGrating configurations; *Solve* shows the
  efficiency of every order as a table and as bars; *Scan* shows the efficiency per order over λ,
  an angle, the polarisation or a sweep as curves and can write all values as CSV; *Near field*
  shows the field in the grating (|E|², |H|², power flow, components, material) as images; the
  plugin provides the grating block `fg.grating` of the node workflow, computed in its process;
  *Optimise* finds layer depths, breakpoints or periods for an objective Σ weight · efficiency with
  FourierGrating's exact gradients (live curve, the optimum applied to the panel); *Set Littrow
  angle*; the order table as CSV and the near field as `.npz`; *Layer from CAD bodies* turns
  drawn bodies into a grating layer (FourierGrating's STEP slicer) and *Check CAD layers* shows its
  bands and findings. Plugins can write entities as STEP (`ctx.export_step`). *Estimate* gives
  the size and rough memory of a computation; *Scan* and *Optimise* warn when it nears the RAM.
- Plugins: structured parameters (lists, tables, JSON), result tables and bar charts,
  `ctx.set_params` (ADR 0010, W4a).
- **Path Tracer plugin**: light transport on the CAD model – surfaces, bodies and points as light
  sources (flux, emission cone, side), materials on the others (absorber, diffuse with
  transmission, mirror, glossy, glass with absorption); *Irradiance* as a texture on the faces
  (W/m²) with a table per face, *Camera image* (radiance of a pinhole camera) in the Image window;
  light tracing, path tracing and bidirectional path tracing as one estimator with multiple
  importance sampling; *Show light paths* and *Show camera* as previews. NumPy only.
  Material `detector`: a face the light passes unchanged, only to measure the irradiance there.
  Method *photon mapping* for camera images: also finds light through glass or off mirrors that
  is seen through glass or in a mirror.
  Wavelengths: sources emit lines with shares of their flux, glass disperses by its Abbe number,
  results as the sum or per wavelength.
  Curves as sources: thin glowing wires (filaments, lines of LEDs).
  The noise of the results (standard error from the spread of the batches) in the table and
  the log; *Also write to file* saves the numbers as NumPy archives.
  Larger computations use several processor cores (*Processes*).
  Samples are spread evenly over texels, pixels and sources (less noise for the same samples).
  *Adaptive sampling*: samples move to the texels / pixels that are still uncertain.
  Coloured materials: reflectance (glass: absorption) by wavelength.
  Exact normals where rays hit curved faces (the NURBS surface itself, not the triangle).
  Luminaire files (IES, EULUMDAT) as the distribution of surface and point sources; flux in
  lumens; results in lx and cd/m² (weighted with V(λ)).
  Materials `metal` (rough metal) and `frosted` (rough glass): GGX microfacets.
  Camera with a lens: sharp at a focus distance, blurred elsewhere.
  Glass bodies that touch (cemented surfaces) or lie inside one another (immersion).
  *Kernel*: the computations also exist in C++ (package `pathtracer`, all processor cores);
  the plugin uses it when it is installed.
- **Camera image** (Raytracer): the irradiance on the last surface of each path from many rays
  (default 200 000 per field and wavelength, millions possible), square pixels over the
  sensor, shown in the new **Image** window and optionally on the surface in 3D. The quick
  irradiance of *Trace rays* is now optional (off).
- Documents are saved as **`.rttf`** (Raytatouille Fusion file); `.nfcad` files from before
  1.0 still open (same content), *Save As* offers them as `.rttf`. Windows associates both.
- Raytracer: the number of rays is set directly (*Rays (drawn)*, *Rays (quick irradiance)*,
  per field and wavelength) instead of pupil rings.
- *Plugins → Uninstall plugin* lists every plugin; those from a plugin folder are shown greyed
  out with the folder they come from.
- **Image** window and result type: 2D images with physical axes, colour bar, linear / log
  scale, read-out under the cursor, zoom and pan; plugin API `ctx.image`.

### Changed
- Raytracer plugin: the irradiance comes from Raytatouille (`rt.analysis.irradiance_map`, #379)
  on the last surface of the path – incident weight per projected cell area, uncounted rays
  in the plugin log – instead of the plugin's own binning; it needs a Raytatouille with #379.

### Added
- Plugin parameter type `Param.files` (a list of files with *Add…* / *Remove*); the Raytracer's
  *Glass catalogues* use it – catalogues are chosen with the file dialog instead of typing
  `;`-separated paths (documents with the old text are still read).

### Fixed
- **Workflow: a camera behind a grating computes.** The camera of a path through a FourierGrating
  sample was evaluated in the Raytracer plugin's process, which has no grating – the run stopped
  with *raytracer: … no evaluator for fg.grating*. Such a detector is now computed by the
  workflow engine itself, which reaches both plugins (needs RTT-Fusion #82).
- **Node editor**: a block of another kind that replaces a Raytatouille block (*Replace with*)
  keeps its element and traversals, keyed by the new ports, so the Raytracer still draws it.
- **Workflow: a document computes on its own.** A grating (`fg.grating`) or layer stack
  (`fg.stack`) that named its FourierGrating configuration or Jones table by path failed on any
  other machine – every display behind it gave up and the status line only said *nothing
  computed*. *Check workflow* (and *Run workflow*) now store such files in the blocks and clear the
  paths (RTT-Fusion W75), so the `.rttf` carries them; a file that cannot be read is a warning at
  the check. A run that computes nothing names the first reason in the status line.
- Crash when hiding results (e.g. the rays of one arm) or a layer with its check box: the panel
  rebuilt its list while Qt was still handling the click. The lists also keep their scroll
  position now.
- Raytracer: loading some systems failed with "Singular matrix" (a rounding error put the
  last interpolation point outside the parameter range); steep, nearly hemispherical lenses
  were drawn up to 0.1 mm off – rotationally symmetric surfaces are now surfaces of revolution
  (all surfaces of the tested objectives and the Linnik within 0.1 µm).
- Raytracer: *Trace rays* traces every path of the system (or the ones listed under *Paths*),
  one line set per path, *Colour by → path*; paths ending on the same surface add up in its
  irradiance.
- Raytracer: *Trace rays* works for folded / tilted paths (beam splitter, Linnik) whose stop is
  the first surface: the plugin builds the start rays itself, identical to Raytatouille's
  `make_rays` where both work.
- Plugin panel in a narrow dock: rows wrap (editor below its label), the file chooser button is
  no longer cut off, an empty file field says what to do.
- Plugin errors the user can fix (`nfcad.UserError`, e.g. no system file chosen, missing glass
  catalogue) are shown as a message instead of a Python traceback in the log.

## [1.0.0] - 2026-11-11

First release: a CAD front end for Nurbforge with four views, object snaps, drawing, solids,
STEP / STL, results on the model – and plugins for computation kernels, starting with the
Raytatouille ray tracer. Packages: Windows 11 installer, AlmaLinux / RHEL 10 RPM, macOS disk
image (universal, unsigned).

### Added
- **Release 1.0 (M8):** macOS build as a universal binary (arm64 + x86_64); local crash
  reports (written on a crash, pointed to at the next start, never sent); versioned settings
  migration; user guide with screenshots and shortcuts (`docs/user-guide.md`); example
  models (`examples/`); a tag `v*` builds the packages and drafts a GitHub release.
- A plugin run that fills an empty document zooms all views to its result.

### Fixed
- Closing the window with an undo history could call into the half-destroyed window (crash in
  debug builds, undefined behaviour in release builds).
- Model tree: names get the column width instead of the type column.

### Added
- **Plugin distribution (P7):** `.nfplugin` packages (zip of the plugin folder with its
  signature; `nfcad-plugin pack`), *Plugins → Install plugin…* / *Uninstall plugin* into the
  folder for installed plugins (also by opening the file); requirements in `plugin.json`
  (`requires`) with *Check environment* and *Create environment…* in the plugin settings;
  manual update check *Help → Check for updates…* (GitHub releases, `update_url` of plugins).
- **Raytracer plugin (P6)**, `python/plugins/raytracer`: loads Raytatouille systems
  (`.rtt.json`) as NURBS faces (bridge rtt → NURBS: interpolated sag within a tolerance,
  exact trims, lens rims, stop ring) in a model tree following the rtt node tree; traces rays
  (line set) and the irradiance on the image surface (face field); optimises with live
  surface updates and a merit curve; saves the system. Undo in CAD follows the system revision.
- Plugin API: `ctx.remove`, `ctx.groups`, `ctx.add_group`, `ctx.remove_group`, `group=` in
  `ctx.add` – all part of the run's single undo step.
- **Plugin signatures (P5):** only plugins signed with the built-in publisher key load
  (Ed25519 via Monocypher; file `SIGNATURE`); they run from a private, checked copy. Developer
  mode loads unsigned plugins, marked, with a red banner. Tool `nfcad-plugin` (keygen, sign,
  verify); test `signed_plugins` checks signed plugins in the repository. ADR 0009.
- **Plugin parameter panel (P4):** plugins describe their parameters with `nfcad.Param`
  (number with unit and limits, integer, boolean, choice, text, file, number list, point,
  model object); CAD builds a form in the new *Plugin* dock with the plugin's action buttons.
  Points are picked in the views with object snaps, objects taken from the selection. The
  values are saved per plugin in the `.nfcad` document and arrive in `ctx.params` as Python
  types.

### Changed
- Renamed to **Raytatouille Fusion** (was *Nurbforge CAD*): window and menu texts, executable
  and bundle (`RaytatouilleFusion`), installer, RPM `raytatouille-fusion` (replaces
  `nurbforge-cad`), desktop entry and bundle id. Settings of the old name are taken over on the
  first start; the Windows installer keeps its AppId (updates the old installation). Unchanged:
  namespace and Python package `nfcad`, format `.nfcad`, `NFCAD_*` variables.
- GitHub repository renamed from `PhotonPower/CAD` to `PhotonPower/Raytatouille-Fusion`
  (GitHub redirects the old URLs).

### Added
- P3 – plugin host (docs/plugin-api.md): plugins in their own Python process
  (`python -m nfcad.host`), TCP channel on 127.0.0.1 with a token, JSON lines, arrays as mapped
  temporary files; Python package `nfcad` (actions, context with progress / log / cancel, model
  access, results API, geometry helpers incl. `nurbforge` conversion); Plugins menu and a
  tool-column group per plugin, settings (Python interpreter, plugin folders), progress bar with
  Cancel, plugin log dock; one undo step per run (`Document::recordApplied`); demo plugin;
  tests with a real Python process (model, results, cancel, errors, crash, foreign connection)
- P2 – result display (docs/plugins.md): `ResultStore` with runs of line sets (rays, coloured
  by a value), face fields / images (textures on faces via the mesh (u, v)) and curves; colour
  maps (viridis, inferno, plasma, coolwarm, grey) with a colour bar per view; Results dock;
  Plot dock with live curves; rays → CAD curves; *Help → Demo results on the selected object*;
  offscreen render test
- P1 – model tree and attributes (docs/plugins.md): groups (nested, undoable group / ungroup),
  visibility of objects and groups (inherited), isolate, show all; Model dock with selection
  in both directions; entity attributes (key / value, undoable, edited in the property panel,
  `sim.inactive`); `.nfcad` version 2 (groups, attributes; version 1 still read); STEP files
  import as one group; (u, v) texture coordinates in the display meshes
- M7 – Windows 11 and AlmaLinux / RHEL 10: CI jobs required; `Packages` workflow with Inno
  Setup installer (`.nfcad` association), RPM (desktop entry, icon, AppStream metadata) and
  unsigned macOS DMG; install component `app` with Qt deployment (windeployqt / macdeployqt);
  `NFCAD_RHI_BACKEND` override; THIRD_PARTY_NOTICES.md
- M6c – editing and analysis: Join (curve chains in any order, faces into shells), Explode,
  Cap planar holes (`kernel::cap_planar_holes`), Split, Trim, Intersect, Area, Volume,
  Curvature; tests incl. exact volumes of a joined box and a capped extrusion
- M6b – surfaces from curves: Spline, Offset curve, Fillet curves (two curves or all corners),
  Plane, Extrude, Revolve, Loft, Sweep 1 / 2 rails, Coons, Gordon (network sorted
  automatically), Offset surface, Fillet surfaces; tests against exact areas
- M6a – solids, transforms, export: commands Box, Sphere, Cylinder, Cone, Torus, Union,
  Difference, Intersection, Move, Copy, Rotate, Scale, Mirror, Linear / Grid / Polar array,
  Angle; selection-based commands (selection order kept for Difference); `Document::apply`
  (add / remove / replace as one undo step); File → Export STEP / STL; tests with exact volumes
- M5 – drawing commands: command framework (`Command`, `CommandController`), Point, Line,
  Polyline, Rectangle, Polygon, Circle, Circle (3 points), Arc, Helix, Distance; typed command
  names and aliases, coordinates (`x,y,z`, `x,y` in the construction plane, `@` relative,
  `d<a` polar), numbers and lengths; orange rubber-band preview; ortho (F8); Enter /
  right-click finish or repeat, Esc cancels; one undo step per result; typing in a view goes to
  the command line; docs/commands.md; tests for parser, commands and controller
- M4 – object snaps: `SnapEngine` with Point, End, Mid, Centre, Quadrant (cut points of the
  coordinate planes), Near, Intersection (real and apparent), Face corner, Face edge and Grid;
  exact refinement with Nurbforge (circle detection, arc length, closest point, curve/curve
  intersection); magnetic cursor with glyphs and labels, Tab cycles candidates, Alt suppresses,
  F3 and status bar toggles; tools Point and Distance; tests for every snap type against exact
  values, 0.34 ms per query with 10 000 curves

### Changed
- Snap priority: Face corner ranks right after End (corners are the ends of B-rep edges)
- M3 – picking and selection: CPU picking with BVHs over the display meshes (ADR 0007);
  click / Shift / Cmd-Ctrl selection, Cmd/Ctrl+Shift for faces, edges and vertices, window
  (left → right) and crossing (right → left) selection with rubber band; hover highlight (cyan)
  and selection highlight (yellow, face overlays); property panel (type, degrees, knots,
  length, area, volume); layer panel (visibility, colour, rename, new layer, move selection);
  Edit menu Delete / Select All / Select None; tests for picking, selection, layer assignment,
  properties and viewport selection
- M2 – document model and display: `Document` with entities (point, curve, surface, trimmed
  surface, shell), layers, undo/redo; STEP import (Nurbforge reader, in the background); native
  format `.nfcad` (JSON, docs/file-format.md); adaptive display tessellation in worker threads
  (CDT for trimmed faces, ADR 0006); shared `Scene` and per-view `SceneRenderer` with the display
  modes wireframe (edges + iso-curves), surfaces (flat) and shaded (Blinn–Phong, two headlights);
  MSAA; zoom extents fits the model (tight box fit in parallel views); File menu (New, Open,
  Import STEP, Save, Save As), Edit menu (Undo, Redo); command line options `file`,
  `--display-mode`, `--benchmark`; `tools/make_demo_model`; tests for tessellation, document,
  file format and STEP import
- M1 – viewports and camera: `Camera` (orthographic / perspective with the same scale,
  project / pick ray, pan, zoom to cursor, turntable orbit, zoom extents), standard views
  Front / Left / Top / Perspective, adaptive grid in the construction plane with world-coloured
  axes, axis triad, view menu on the view title, cursor coordinates in the status bar,
  trackpad pan / pinch zoom on macOS, line pipeline (`render/line_renderer`, shaders via
  `qt_add_shaders`), tests for camera, grid and viewport input
- Project structure, documentation (plan, UI concept, object snaps, rendering, architecture,
  ADRs 0001–0005, build guides for macOS, Windows 11 and AlmaLinux / RHEL 10)
- CMake build with Qt 6 and Nurbforge (installed package, local checkout or download)
- Main window skeleton: tool column with collapsible groups, 2×2 viewports (`QRhiWidget`),
  display-mode buttons, snap bar
- CI: macOS (required), Windows 11 and AlmaLinux 10 (prepared)

### Fixed
- Qt 6.8: `Qt6::GuiPrivate` comes with `Gui`; the separate package is only searched from Qt 6.9 on
