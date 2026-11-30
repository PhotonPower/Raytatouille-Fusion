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
| `eht.scan` | scans (polariser 0°/90° around z-scans, as a sweep of the polariser gives them), topography, setup | sample `gold_bars` (the paper's: Au 180 nm on Ti 5 nm, 16 µm bars, 32 µm period, on quartz) or `uniform` (a normal; materials by name or as an index "1.52", "0.94+3.4i"), roughness, instrument (φ0, λ, bandwidth, source radius, NA, d_p/d_s) |
| `eht.evaluate` | Ψ, Δ (images in °), height h and H (`height_map`), materials, Ψ–Δ diagram (density image) | calibration `normal` (scans of the normal at Calibration), `model` or `none` |

*Set up EHT* adds the gold grating, a quartz normal, the evaluation, the displays and the comparison
of h with the topography (`kli.compare`).

## Checked (`tests/python/test_eht.py`)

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

## Not yet

Materials maps from a file, layer thickness maps (inverse ellipsometry, the paper's Fig. 14),
the instrument's D from a ray-traced objective (Jones pupil), the rigorous path (a grating block
under oblique illumination, the RTT-Fusion engine; the evaluation already takes a polariser sweep
around a z-scan).
