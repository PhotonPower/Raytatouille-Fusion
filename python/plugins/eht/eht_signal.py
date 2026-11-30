"""Evaluation of an ellipso-height scan (Leonhardt, Optik 121 (2010), Sections 4–8).

Two stacks I_p(z), I_s(z) (same positions, uniform steps). Per pixel:
- the Fourier component of both stacks at the carrier frequency f_c = 2 cos φ0 / λ (Eq. 13), taken
  at f_c itself rather than at the bin nearest to it: under oblique incidence every frequency of
  the band belongs to other angles of the source's spread, so the normal and the sample must be
  read at the same frequency whatever their scan lengths: R = Ĩ_p(f_c) / Ĩ_s(f_c) (Eq. 14);
- with the instrument constant V (Eq. 15, or calibrated on a normal: V = R_cal / ρ_normal, Eq. 19):
  tan Ψ = |R/V|, Δ = arg R − arg V (Eqs. 16, 17) – reported in the N = n − ik convention;
- the height H from the s-stack as in white-light interferometry (envelope for the fringe order,
  phase at the carrier for the fine value);
- the material: the region model nearest in (Ψ, Δ) (the paper's segmentation of the Ψ–Δ diagram) –
  for a region with a variable layer (an oxide of unknown thickness) its curve Ψ(t), Δ(t), and the
  thickness the point of the curve nearest to the pixel (inverse ellipsometry, the paper's Fig. 14);
- the corrected height h = H − λ arg{S} / (4π cos φ0) (Eq. 20), S the s-reflection of that model at
  that thickness.

Ψ, Δ in degrees, heights in nm.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

import eht_model as em


class EvaluationError(ValueError):
    """Stacks that cannot be evaluated, with a message for the user."""


@dataclass
class Result:
    psi: np.ndarray
    delta: np.ndarray
    raw_height: np.ndarray  # H (nm)
    height: np.ndarray  # h, corrected (nm)
    material: np.ndarray  # index into the models, −1: none
    valid: np.ndarray
    carrier_bin: int
    notes: list[str] = field(default_factory=list)
    thickness: np.ndarray | None = None  # of the variable layer (nm), NaN where the region has none


def _component(z: np.ndarray, frames: np.ndarray, f: float) -> np.ndarray:
    """Ĩ(f) per pixel: the Fourier transform of the frames without their mean at the frequency f
    (cycles per nm), z relative to the scan's first position."""
    ac = frames - frames.mean(axis=0, keepdims=True)
    phase = np.exp(-2j * np.pi * f * (np.asarray(z, dtype=float) - float(z[0])))
    return np.tensordot(phase, ac, axes=(0, 0))


def carrier(angle_deg: float, wavelength_nm: float) -> float:
    """f_c = 2 cos φ0 / λ (cycles per nm, Eq. 13)."""
    return 2 * np.cos(np.radians(angle_deg)) / wavelength_nm


def carrier_bin(z: np.ndarray, frames_s: np.ndarray, angle_deg: float, wavelength_nm: float, mode: str = "data") -> int:
    """The carrier bin: from φ0 and λ (Eq. 13, `mode` "nominal") or the strongest bin of the s-stack
    summed over the pixels (`mode` "data")."""
    n = len(z)
    length = float(z[1] - z[0]) * n  # B_z (nm)
    if mode == "nominal":
        return int(round(length * 2 * np.cos(np.radians(angle_deg)) / wavelength_nm))
    spec = np.abs(np.fft.rfft(frames_s - frames_s.mean(axis=0, keepdims=True), axis=0)) ** 2
    total = spec.reshape(spec.shape[0], -1).sum(axis=1)
    total[0] = 0.0
    return int(np.argmax(total))


def carrier_frequency(z, frames_s, angle_deg: float, wavelength_nm: float, mode: str = "nominal") -> float:
    """The frequency read: f_c (`mode` "nominal", Eq. 13) or the strongest bin of the s-stack ("data")."""
    if mode == "nominal":
        return carrier(angle_deg, wavelength_nm)
    k = carrier_bin(z, frames_s, angle_deg, wavelength_nm, "data")
    return k / (float(z[1] - z[0]) * len(z))


def ratio(z, frames_p, frames_s, f: float) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """(R, Ĩ_p(f), Ĩ_s(f)) per pixel at the frequency f (Eq. 14)."""
    ip, is_ = _component(z, frames_p, f), _component(z, frames_s, f)
    return ip / np.where(np.abs(is_) > 0, is_, np.nan), ip, is_


#: ρ of the reference mirror (an ideal mirror: r_p = +1, r_s = −1)
RHO_REFERENCE = -1.0


def instrument_v(instrument: em.Instrument) -> complex:
    """V of the model (Eq. 15): what R is for ρ = 1 – the instrument's d_p / d_s, the objectives'
    |t_p|² / |t_s|² (both arms; mean over the source's directions), over the reference mirror's ρ."""
    v = complex(instrument.d_p) / complex(instrument.d_s) / RHO_REFERENCE
    if instrument.per_direction is not None:
        tp, ts = (np.asarray(x, dtype=complex) for x in instrument.per_direction)
        v *= float(np.mean(np.abs(tp) ** 2) / np.mean(np.abs(ts) ** 2))
    return v


def calibrate(z, frames_p, frames_s, f: float, rho_normal: complex) -> complex:
    """V from the scan of a normal of known ρ (Eqs. 18, 19) at the carrier frequency f: the median
    of R / ρ over its pixels."""
    r, _, _ = ratio(z, frames_p, frames_s, f)
    r = r[np.isfinite(r)]
    if r.size == 0:
        raise EvaluationError("the calibration scan has no fringes")
    v = r / rho_normal
    return complex(np.median(v.real), np.median(v.imag))


def model_curves(regions: list[em.Region], angle_deg: float, wavelength_nm: float, library=None, step: float = 0.05):
    """Per region: (thicknesses, Ψ, Δ, r_s) along its variable layer's range (one point without)."""
    cos0 = np.array([np.cos(np.radians(angle_deg))])
    lam = np.array([wavelength_nm])
    out = []
    for region in regions:
        ts = np.arange(0.0, region.max_thickness + step / 2, step) if region.variable is not None \
            else np.array([np.nan])
        psi, delta, rs_all = [], [], []
        for t in ts:
            rp, rs = em.fresnel(*region.stack(library, None if np.isnan(t) else t), cos0, lam)
            p, d = em.psi_delta(rp, rs)
            psi.append(p[0])
            delta.append(d[0])
            rs_all.append(complex(rs[0]))
        out.append((ts, np.array(psi), np.array(delta), np.array(rs_all)))
    return out


def models_psi_delta(regions: list[em.Region], angle_deg: float, wavelength_nm: float, library=None):
    """(Ψ, Δ, r_s) of the region models at φ0 and λ (the reference points of the Ψ–Δ diagram)."""
    out = []
    cos0 = np.cos(np.radians(angle_deg))
    for region in regions:
        stack, substrate = region.stack(library)
        rp, rs = em.fresnel(stack, substrate, np.array([cos0]), np.array([wavelength_nm]))
        p, d = em.psi_delta(rp, rs)
        out.append((float(p[0]), float(d[0]), complex(rs[0])))
    return out


def evaluate(z, frames_p, frames_s, angle_deg: float, wavelength_nm: float, v: complex,
             models: list[em.Region] | None = None, library=None, carrier: str = "nominal",
             min_contrast: float = 0.1, height_method: str = "envelope_phase") -> Result:
    """Ψ, Δ, H, h and the material map of two stacks (frames (n, ny, nx), z in nm, uniform)."""
    import kli_signal as ks

    z = np.asarray(z, dtype=float)
    if frames_p.shape != frames_s.shape or frames_p.shape[0] != z.size:
        raise EvaluationError("the p and s scans must have the same positions and image size")
    k = carrier_bin(z, frames_s, angle_deg, wavelength_nm, carrier)
    f = carrier_frequency(z, frames_s, angle_deg, wavelength_nm, carrier)
    r, ip, is_ = ratio(z, frames_p, frames_s, f)
    rv = r / v
    psi = np.degrees(np.arctan(np.abs(rv)))
    delta = np.degrees(-np.angle(rv)) % 360.0
    # the height from the s-stack (the white-light evaluation; z in mm for it)
    scan = ks.Scan(z * 1e-6, frames_s, (-0.5, 0.5, -0.5, 0.5))
    ev = ks.evaluate(scan, height_method, min_contrast=min_contrast, edge=1.0)
    raw = ev.zero * 1e6  # nm; the sample moves away: z* = h
    valid = ev.valid & np.isfinite(psi)
    notes = []
    material = np.full(psi.shape, -1, dtype=int)
    height = raw.copy()
    thickness = None
    if models:
        curves = model_curves(models, angle_deg, wavelength_nm, library)
        # nearest model curve in (Ψ, Δ); Δ wraps at 360°
        flat_p, flat_d = psi.reshape(-1), delta.reshape(-1)
        dist, best = [], []
        for ts, cp, cd, _ in curves:
            dd = (flat_d[:, None] - cd[None, :] + 180.0) % 360.0 - 180.0
            d2 = np.hypot(flat_p[:, None] - cp[None, :], dd)
            j = np.argmin(np.where(np.isfinite(d2), d2, np.inf), axis=1)
            dist.append(d2[np.arange(len(j)), j])
            best.append(j)
        dist_a = np.array(dist)
        material = np.argmin(np.where(np.isfinite(dist_a), dist_a, np.inf), axis=0)
        index_t = np.array(best)[material, np.arange(material.size)]
        fitted = np.full(material.size, np.nan)
        phase_s = np.zeros(material.size)
        for m, (ts, _, _, rs) in enumerate(curves):
            sel = material == m
            # the s-fringes carry arg(r_s / r_s,ref) (the reference mirror: r_s = −1)
            phase_s[sel] = np.angle(-rs[index_t[sel]])
            if models[m].variable is not None:
                fitted[sel] = ts[index_t[sel]]
        material = np.where(valid.reshape(-1), material, -1).reshape(psi.shape)
        correction = np.where(material >= 0, phase_s.reshape(psi.shape), 0.0)
        # Eq. 20: the s-reflection's phase shifts the fringes by arg S / (2k cos φ0)
        height = raw + wavelength_nm * correction / (4 * np.pi * np.cos(np.radians(angle_deg)))
        if any(m.variable is not None for m in models):
            thickness = np.where(valid, fitted.reshape(psi.shape), np.nan)
        refs = models_psi_delta(models, angle_deg, wavelength_nm, library)
        notes.append(" / ".join(f"{m.name}: Ψ {p:.1f}°, Δ {d:.1f}°" for m, (p, d, _) in zip(models, refs, strict=True)))
    return Result(np.where(valid, psi, np.nan), np.where(valid, delta, np.nan), np.where(valid, raw, np.nan),
                  np.where(valid, height, np.nan), material, valid, k, notes, thickness)
