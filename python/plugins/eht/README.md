# Ellipso-height topometry plugin

Ellipso-height topometry (EHT) after K. Leonhardt, *Interferometry for ellipso-height-topometry,
part 2*, Optik 121 (2010) 623–632: a Linnik interferometer whose illumination enters the
objective's back focal plane off axis, so that the whole field is lit under one global angle of
incidence φ0; a polariser selects p and s, and two z-scans give **maps of the ellipsometric angles
Ψ and Δ**, the **height H** as a white-light evaluation measures it and the **height h corrected for
the materials** (Eq. 20), with a material map and the Ψ–Δ diagram. Plugin id `eht`; needs `numpy`
and RTT-Fusion with height maps; the height evaluation is the white-light plugin's (`kli_signal`).

## Model (`eht_model`) – the local model

Every pixel is a plane of its region (a stack of thin films on a substrate, Fresnel/Abelès) at its
height and slope. Per polariser the interference sums over the directions of the source disc
(radius D_c/2f in direction sines around sin φ0) and the spectrum (Gaussian, samples equidistant in
wavenumber):

    I(z) = DC + 2 Re Σ_λ Σ_dirs w · A · conj(A_ref) · exp(i 2k cos θ (z − h)),

A = r_p cos²ψ + r_s sin²ψ (p) or r_p sin²ψ + r_s cos²ψ (s) at the local angle of incidence, ψ the
azimuth of the local plane of incidence; the reference an ideal mirror (r_p = +1, r_s = −1); the
instrument's p/s factors d_p, d_s (the paper's matrix D); a direction reflected out of the
aperture returns nothing. **Coherence** comes from the sums: every direction carries its own
carrier 2 cos θ / λ, and over the source disc cos θ spreads by about r tan φ0 – the spatial
coherence that narrows the envelope at oblique incidence (part 1; Eq. 1) – while the spectrum adds
the temporal coherence. Slopes (roughness) tilt the local incidence: the clouds of the Ψ–Δ diagram.

Δ is reported in the paper's convention (N = n − ik): gold 35.1° / 147.7°, quartz 12.6° / 180°.

## Evaluation (`eht_signal`)

R = Ĩ_p(f_c)/Ĩ_s(f_c) at the carrier frequency f_c = 2 cos φ0 / λ itself (Eqs. 13, 14) – not at the
nearest bin: every frequency of the band belongs to other angles of the source, so normal and sample
must be read at the same frequency whatever their scan lengths. tan Ψ = |R/V|, Δ = arg R − arg V
(Eqs. 16, 17) with V calibrated on a normal (Eq. 19), from the model, or ideal. H from the s-stack
(envelope for the order, phase for the fine value); the material: the nearest region model in
(Ψ, Δ); h = H + λ arg(r_s / r_s,ref) / (4π cos φ0) of that material (Eq. 20 in this convention).

## Blocks and action

| Type | Out | |
|---|---|---|
| `eht.scan` | scans (polariser 0°/90° around z-scans, as a sweep of the polariser gives them), topography, setup | sample `gold_bars` (the paper's: Au 180 nm on Ti 5 nm, 16 µm bars, 32 µm period, on quartz), `silitec` (Section 7: silicon in aluminium, oxides of varying thickness), `uniform` (a normal; materials by name or as an index "1.52", "0.94+3.4i") or `file` (material map, heights, thickness of the variable layers, regions as text); roughness; instrument (φ0, λ, bandwidth, source radius, NA, d_p/d_s, the objectives from a system file) |
| `eht.evaluate` | Ψ, Δ (images in °), height h and H (`height_map`), materials, Ψ–Δ diagram (density image), layer thickness (`height_map`) | calibration `normal` (scans of the normal at Calibration), `model`, `given` (|V|, arg V) or `none`; region models from the setup or as text |

Regions as text: `name: substrate [+ layer t, …] [@ height]`, separated by `;`, e.g. `quartz:
quartz; gold: quartz + gold 180, titanium 5 @ 185; silicon: silicon + sio2 ?` – a thickness `?`
marks the **variable layer**: the sample gives it per pixel, the evaluation fits it (inverse
ellipsometry, the paper's Fig. 14) along the region's curve Ψ(t), Δ(t), identifies the material by
the nearest curve and corrects the height with r_s at the fitted thickness.

**The objectives** (`objective`: their Raytatouille system, e.g. `de10316415_objektiv.rtt.json`):
the Jones pupil along the pupil's x axis gives the radial (p) and tangential (s) transmission; a
direction of sine u meets the pupil at u/NA and returns at the opposite point, both arms of the
Linnik pass their objective twice, so the interference carries |J_rad|⁴ and |J_tan|⁴ – for the
uncoated Zeiss 100×/0.95 at 47.5° tan Ψ is 1.9 times too large without calibration (quartz reads
22.9°, gold 53°); calibrated on quartz 12.56° and 35.05°.

*Set up EHT* adds the gold grating (or the Silitec surface, panel *Sample of Set up EHT*), a normal,
the evaluation, the displays (with the oxide thickness for Silitec) and the comparison of h with
the topography (`kli.compare`).

**EHT on a Linnik in the engine** (*Set up EHT on a Linnik*, panel group *Engine*): the Linnik system
(e.g. `wli_linnik_de10316415.rtt.json`) made an EHT – the source's field points on a disc around the
angle that gives φ0 (traced: sin φ = 61.3 · tan θ for the user's Linnik), the spectrum as weighted
wavelengths, an ideal polariser 5 mm in front of the tube lens – and the workflow: a z-scan of the
sample, a sweep of the polariser's pose (rz 0, π/2) around it (a sweep around a sweep, RTT-Fusion
W108), `eht.evaluate` (V from the objective's Jones pupil when given). Rigorous ray optics with
polarisation through the real objectives, beam splitter and polariser; the sample is what the
system has (the ideal mirror of the user's Linnik: R is the instrument alone). Checked: 7 source
points × 5 wavelengths, 139 positions × p, s in 75 s; Ψ 43.98°, Δ 178.9° for the ideal mirror (45° /
180° expected) – the local instrument model agrees with the rigorous one within 8 % in |V|.

## Checked (`tests/python/test_eht.py`)

Regions as text and samples from files; a known 5 nm SiO2 on silicon found within 0.2 nm; the
Silitec surface: materials > 99 %, SiO2 thickness within 0.5 nm rms, Al2O3 within 2 nm, heights
corrected; ideal objectives leave p and s alike; with the Zeiss objective (when its file is there)
quartz reads > 20° uncalibrated, the model's V explains the calibration within 3 %, gold calibrated
within 0.3°; polariser angles in radians from a pose sweep; the Linnik set-up (when the user's files
are there): scale 55 … 70, 7 source points at φ0, the polariser on every path, the sweeps linked.
Fresnel against closed forms (Brewster: Ψ = 0; a quarter-wave layer reflects nothing) and the
paper's values; the coherence against a fine integral over the source disc (3 %): at 47.5° twice
the source halves the envelope, at normal incidence it hardly narrows; uniform samples give
Fresnel's Ψ, Δ (0.15° / 0.3°); a crooked instrument (|d_p/d_s| = 1.2, 15°) is wrong uncalibrated and
right after the quartz normal; on the gold grating H is off by λ Δarg(r_s)/(4π cos φ0) (25 nm) and h
right within 1 nm, the materials 100 % right; roughness spreads Ψ with the local slope; the blocks
and the set-up.

With the defaults (128 px, 141 positions): scans 2 s; after the quartz normal quartz 12.57° / 180°,
gold 35.6° / 147.4° (Fresnel 35.1° / 147.7°: the averaging over the source's angles differs between
the materials, which one normal cannot remove – the paper measures 35.5° against 34.8°).

## Limits

Cross-polarisation of the objectives and the beam splitter is left out of the local model (8 % in
|V| against the rigorous ray tracing; a normal removes it). A normal cannot remove the
material-dependent averaging over the source's angles (gold +0.5° in Ψ). Patterned samples in the
engine (bars with edges) need a grating block of a rigorous solver under oblique incidence – many
orders at 32 µm period, a server job. Native-oxide thickness on aluminium is fitted within about
1.5 nm rms (less sensitive than SiO2 on silicon, 0.3 nm).
