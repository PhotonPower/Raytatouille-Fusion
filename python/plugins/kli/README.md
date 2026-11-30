# White-light interferometry plugin

Short-coherence (white-light) interferometry in Raytatouille Fusion's node workflow: the
**height map** of a sample from the scan of an interferometer (Linnik, Michelson, Mirau), the
**correlogram** of a pixel, and the **comparison** with the sample's topography – the question a
digital twin of the instrument answers: which systematic error does this instrument make on this
sample. Plugin id `kli`; concept: RTT-Fusion `docs/konzept-plugin-kl-interferometrie.md`.

The plugin computes no optics: the Raytracer's blocks (RTT-Fusion) trace the interferometer, the
workflow engine's `meta.sweep` moves the sample. Needs `numpy` and `rtt_fusion`; the evaluation
blocks need RTT-Fusion with height maps (`graph.heightmap`, after 0.6.1).

## Steps

1. An interferometer in the workflow: a source (`rtt.source`), the sample as a mirror block, a
   camera and a `meta.sweep` whose `drive` moves the sample and whose `observe` input takes the
   camera image (e.g. `wli_linnik_de10316415.rttf`).
2. **Set spectrum** (panel group *Spectrum*: Gaussian, blackbody or a file): `count` wavelengths
   **equidistant in wavenumber** σ = 1/λ with the power per wavenumber S(λ) λ² as weights
   (mean 1) – the correlogram then comes back exactly after 1/(2 Δσ) of scan, not earlier.
3. **Set topography** (group *Topography*: plane, tilt, bump and groove, step, file): a
   `grid_sag` on the sample's surface, also written into every comparison block.
4. **Plan scan**: the sweep's positions – step λ_min / *Samples per fringe* (Nyquist: λ_min/4),
   range = heights ± the envelope; warnings when the scan is longer than the repetition.
   **Check scan** checks an existing one.
5. **Add evaluation** (or right-click on the sweep): `kli.height_map` with displays of the height
   map and the fringe contrast, `kli.correlogram`, `kli.compare` with deviation and profile.
6. Enter the **magnification** camera → sample in `kli.height_map` (negative for an inverted
   image, e.g. −f_tube/f_objective), then **Run workflow**.

## Blocks

| Type | In → out | |
|---|---|---|
| `kli.height_map` | scan (`result`) → height (`height_map`), contrast (image view) | height per pixel; `method`: `envelope_centroid`, `envelope_peak`, `phase` (frequency domain), `envelope_phase`; pixels that are dark, at the edge of the light (below 80 % of their brightest neighbour), with fringes at an end of the scan, not lit in every position (background falls by more than `edge`), of low contrast (`min_contrast`) or – phase methods – of uncertain fringe order (envelope and phase more than a quarter fringe apart) get NaN; `file`: save heights, contrast and stack as `.npz` |
| `kli.correlogram` | scan → curves | signal and envelope at (u, v) on the camera, `size` × `size` averaged |
| `kli.compare` | height, reference (`height_map`, optional) → difference (`height_map`), profile | piston (and with `tilt` the plane) removed; rms and peak-to-valley in the profile's title; the reference from the input, from `grid` (Set topography) or a file (nm, centred, `pitch`) |

Heights point towards the light: the scan moves the sample along its surface's z axis, a point
with sag s reaches equal paths at z* = c − s, and h = z* = −s + c (`sign` `minus_sag`, the
default; Raytatouille's mirrors have their z axis along the incoming light, so a bump towards the
objective has a negative sag). `sag` gives the sag itself. Heights are relative – c depends on the
reference arm, the comparison removes it. *Set topography* writes the heights as sag = −h. The phase methods read the fringe frequency from the data, so they
need no aperture factor; a phase change on reflection that differs between materials shows as a
height step in them.

## Tests

`tests/python/test_kli.py` (ctest `kli_plugin`; skips without RTT-Fusion's height maps): the
reference cases a–e of the concept against closed forms (plane, tilt to 1 %, bump and groove,
fringe period λ/2 and λ/(2 cos θ)), equidistant wavenumbers and their repetition, dropped
pixels, the blocks through the engine's remote evaluator, the actions on a Linnik-like workflow,
and a Michelson computed by the real engine with a tilted mirror (slope to 1 %, plane to 1 nm).

## Scanning the reference; rigorous samples

*Scan the reference mirror* moves the scan's drive to the reference mirror (as in the real
instrument) and sets `scanned` = `reference` in the evaluation blocks: moving the reference back by
d equals moving the sample forward by d, so the heights turn sign. *Scan the sample* undoes it. The
plugin finds the sample (a grating block, or the mirror with a topography) and the reference (the
other plain mirror) or takes them from the panel (*Sample block*, *Reference block*).

A rigorous sample – `fg.grating` (FourierGrating) or `hpfem.grating` in place of the sample mirror
– has no drive: it stays still, its Jones table is built once, and the scan costs as with a mirror.
On a subwavelength grating only the zeroth order returns and the instrument shows the height
−Δφ(q0)/q0 of the phase of r0 at the spectrum's centroid, for the source's polarisation
(Raytatouille's rays are polarised along x: across the grooves, TM). Checked on the Michelson with a
lamellar grating (period 0.3 µm, n = 2.1, depth 30 and 60 nm) against FourierGrating directly: within
0.3 nm; at 60 nm TM shows 35 nm, TE 14 nm. Gratings whose orders the camera resolves, and edges
(case f, KLI-4), need many orders and incidence directions – a server job.

## Uncertainty over the field (KLI-U)

- `kli.uncertainty` (action *Add uncertainty*): Monte Carlo of the random contributions on the
  scan's image stack – camera (shot noise from the full well, read noise, bits), scan jitter, an
  unknown piezo bow, source noise and drift – a map of the standard uncertainty and a budget
  along the profile; the log names median, 95 % and correlation length per contribution. Scan
  errors are exact: the fringe part of the stack is interpolated to the true positions by its
  Fourier series (`kli_uncertainty.Shifter`).
- `kli.sensitivity` (action *Compute sensitivities*, table *Tolerances*: block, pose component,
  step, uncertainty in µm or µrad): a sweep of the tolerance around the scan, ∂h/∂p per pixel by a
  line through the heights (piston or plane removed), the contribution |∂h/∂p| u(p); chained into
  the uncertainty (root sum of squares). Two scans per tolerance; needs RTT-Fusion with W108 (a
  sweep that collects a sweep).
- On the Linnik (phase, common camera and scan values): 0.44 nm (camera 0.33, scan 0.24, source
  0.05 nm), the envelope centroid about 6 nm.

## Checked on the concept's Linnik

`wli_linnik_de10316415.rttf` (NA 0.95, 61 positions over ±1.5 µm, magnification −100, a 200 nm
bump and a 100 nm groove): 80 % of the lit pixels get a height, 92 % on bump and groove; the
deviation from the topography (rms, mean removed) is 1.0 nm with `phase` and `envelope_phase`,
9 nm with the envelope methods, no fringe-order jumps. With the 15 weighted wavelengths of *Set
spectrum* instead of the example's 9 unweighted ones: 1.3 nm and 10–12 nm.

## Not yet

Setting up the interferometer from an objective file (concept: "Aufbau anlegen"), the
magnification from the system, scanning the reference or the objective instead of the sample,
measured image stacks from a file, rigorous samples (gratings, edges).
