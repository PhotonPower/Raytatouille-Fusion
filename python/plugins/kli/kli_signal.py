"""Evaluation of short-coherence correlograms (concept KL-Interferometrie, RTT-Fusion
docs/konzept-plugin-kl-interferometrie.md, section 6) – NumPy only, no app and no RTT-Fusion.

A scan is a stack of camera frames I_n(pixel) at the sample positions z_n (mm, uniform steps). For
one pixel the signal is, summed over wavelengths and illumination directions,

    I(z) = Σ w [I_R + I_M + 2 √(I_R I_M) cos(4π (z − z*) cos θ / λ + φ)],

so its fringes are strongest where the optical paths of both arms are equal, at z = z*. The
height of the pixel is h = sign · z*. The scan moves the sample along its surface's z axis, and a
point with sag s reaches equal paths at z* = c − s: the default sign +1 gives h = −s + const, the
height towards the light for Raytatouille's mirrors (their z axis points along the incoming
light, so a bump towards the objective has a negative sag); sign −1 gives the sag itself.

Methods (`evaluate`):
- `envelope_centroid`: centroid of the squared envelope (analytic signal of the fringe part) over
  the z values where it exceeds `threshold` of its peak,
- `envelope_peak`: vertex of the parabola through the logarithm of the squared envelope at its
  peak and both neighbours (exact for a Gaussian envelope),
- `phase`: frequency-domain analysis [wli-fda]: the phase of the Fourier transform of the fringe
  part is −q (z* − z₀) + φ₀ over the band; its weighted slope gives z* coarsely (fringe order),
  its value at the band's centroid q₀ the fine value,
- `envelope_phase`: the fringe order from the envelope centroid, the fine value from the phase.

The fringe frequency q is read from the data (it already contains cos θ), so the phase methods
need no aperture factor. The trend of a pixel (its incoherent background, a quadratic in z fitted
by least squares – the fringes average out) gives the contrast (envelope peak over mean
background).

A pixel gets no height when it is dark; at the edge of the light (its background below 80 % of that
of its brightest neighbour: a pixel the edge of the illuminated field cuts); when its fringes lie
at an end of the scan; when it is not lit in every position (its background falls somewhere in
the scan by more than `edge` of its maximum – the image of the field stop blurs while the sample
moves out of focus); when its contrast is below `min_contrast`; and, for the phase methods, when
the fringe order is uncertain (envelope and phase differ by more than a quarter of a fringe).
The thresholds were chosen on the Linnik of the concept (NA 0.95, scan ±1.5 µm): there the edge
pixels are the only ones whose fringe order fails, and the blur of the field edge changes the
background of the outer field by 10–50 %, of the inner one by about 1 %.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

METHODS = ("envelope_centroid", "envelope_peak", "phase", "envelope_phase")
SIGNS = {"minus_sag": 1.0, "sag": -1.0}


class SignalError(ValueError):
    """A scan that cannot be evaluated (too few frames, uneven steps, different frame sizes)."""


@dataclass
class Scan:
    """z values (mm, ascending, uniform) and frames (n, ny, nx) with the camera extent (mm)."""

    z: np.ndarray
    frames: np.ndarray
    extent: tuple[float, float, float, float]

    @property
    def step(self) -> float:
        return float(self.z[1] - self.z[0])


@dataclass
class Evaluation:
    """Heights z* (mm, NaN where invalid) per pixel, contrast, and why pixels were dropped."""

    zero: np.ndarray
    contrast: np.ndarray
    valid: np.ndarray
    dropped: dict[str, int] = field(default_factory=dict)

    def note(self) -> str:
        parts = [f"{n} {why}" for why, n in self.dropped.items() if n]
        total = self.valid.size
        return f"{total - int(self.valid.sum())} of {total} pixels without height ({', '.join(parts)})" \
            if parts else ""


def scan_of(values, frames, extent) -> Scan:
    """A scan from parameter values (mm) and frames (arrays of one shape), sorted by z."""
    z = np.asarray(values, dtype=float).reshape(-1)
    if z.size < 8:
        raise SignalError(f"a scan needs at least 8 positions, not {z.size}")
    stack = [np.asarray(f, dtype=float) for f in frames]
    if len(stack) != z.size:
        raise SignalError(f"{z.size} positions but {len(stack)} frames")
    shapes = {f.shape for f in stack}
    if len(shapes) != 1 or len(next(iter(shapes))) != 2:
        raise SignalError(f"the frames must be images of one size, not {sorted(shapes)}")
    order = np.argsort(z, kind="stable")
    z = z[order]
    steps = np.diff(z)
    if steps.min() <= 0:
        raise SignalError("two frames at the same position")
    if np.ptp(steps) > 1e-6 * steps.mean():
        raise SignalError("the positions must be evenly spaced (meta.sweep with start, stop, count)")
    return Scan(z, np.stack([stack[i] for i in order]), tuple(float(x) for x in extent))


def scan_of_result(result) -> Scan:
    """A scan from a sweep's result (`rtt_fusion.graph.meta.MetaResult` of camera images)."""
    images = list(getattr(result, "results", None) or [])
    if not images or not all(hasattr(i, "values") and hasattr(i, "extent") for i in images):
        raise SignalError("connect the results of a sweep (meta.sweep) whose observed output is a camera image")
    return scan_of(result.values, [i.values for i in images], images[0].extent)


def analytic(ac: np.ndarray) -> np.ndarray:
    """The analytic signal of real signals along axis 0 (FFT; negative frequencies removed)."""
    n = ac.shape[0]
    spec = np.fft.fft(ac, axis=0)
    h = np.zeros(n)
    h[0] = 1.0
    if n % 2 == 0:
        h[n // 2] = 1.0
        h[1:n // 2] = 2.0
    else:
        h[1:(n + 1) // 2] = 2.0
    return np.fft.ifft(spec * h.reshape((n,) + (1,) * (ac.ndim - 1)), axis=0)


def trend(z: np.ndarray, signal: np.ndarray) -> np.ndarray:
    """The incoherent background: a quadratic in z fitted to each column of `signal` (n, P)."""
    t = (z - z.mean()) / max(float(np.ptp(z)), 1e-300)
    basis = np.stack([np.ones_like(t), t, t * t], axis=1)
    coef, *_ = np.linalg.lstsq(basis, signal, rcond=None)
    return basis @ coef


def _envelope_centroid(z, power, threshold):
    peak = power.max(axis=0)
    w = np.where(power >= threshold * peak, power, 0.0)
    total = w.sum(axis=0)
    return (z[:, None] * w).sum(axis=0) / np.where(total > 0, total, 1.0)


def _envelope_peak(z, power):
    n = power.shape[0]
    k = np.clip(np.argmax(power, axis=0), 1, n - 2)
    cols = np.arange(power.shape[1])
    tiny = 1e-300
    lm, l0, lp = (np.log(np.maximum(power[k + d, cols], tiny)) for d in (-1, 0, 1))
    den = lm - 2 * l0 + lp
    delta = np.where(den < 0, 0.5 * (lm - lp) / np.where(den < 0, den, -1.0), 0.0)
    return z[k] + np.clip(delta, -1.0, 1.0) * (z[1] - z[0])


def _band(spec_power: np.ndarray, threshold: float) -> np.ndarray:
    """Bins (above 0) of the contiguous band around the peak of the summed power spectrum where it
    exceeds `threshold` of the peak."""
    total = spec_power.sum(axis=1)
    total[0] = 0.0
    k = int(np.argmax(total))
    if total[k] <= 0:
        raise SignalError("no fringes in the scan")
    lo = hi = k
    while lo > 1 and total[lo - 1] >= threshold * total[k]:
        lo -= 1
    while hi < len(total) - 1 and total[hi + 1] >= threshold * total[k]:
        hi += 1
    if hi - lo < 1:  # at least two bins for a slope
        lo, hi = max(1, k - 1), min(len(total) - 1, k + 1)
    return np.arange(lo, hi + 1)


def _phase_fit(z, ac, threshold, zref):
    """(coarse z* from the slope, phase a at q0 relative to `zref`, q0) per pixel [wli-fda].

    The phase is taken relative to `zref` (per pixel, near z*): relative to the start of the scan
    it would turn by about π from bin to bin and could not be unwrapped."""
    n = ac.shape[0]
    half = np.fft.rfft(ac, axis=0)  # Σ ac_m exp(−i q (z_m − z_0)), q = 2π k / (n Δz)
    q = 2 * np.pi * np.fft.rfftfreq(n, d=float(z[1] - z[0]))
    power = np.abs(half) ** 2
    band = _band(power, threshold)
    qb = q[band]
    w = power[band]
    shifted = half[band] * np.exp(1j * np.multiply.outer(qb, np.asarray(zref) - z[0]))
    phi = np.unwrap(np.angle(shifted), axis=0)
    wsum = np.maximum(w.sum(axis=0), 1e-300)
    q0 = (qb[:, None] * w).sum(axis=0) / wsum
    p0 = (phi * w).sum(axis=0) / wsum
    dq = qb[:, None] - q0
    slope = (w * dq * (phi - p0)).sum(axis=0) / np.maximum((w * dq * dq).sum(axis=0), 1e-300)
    # φ(q) = −q (z* − zref) + φ₀ → the slope is −(z* − zref); φ at q0 = p0 (weighted line through the mean)
    return zref - slope, p0, q0


def _fine(z0, coarse, a, q0):
    """z* from the phase a at q0 with the fringe order that brings it closest to `coarse`."""
    q = np.where(q0 > 0, q0, 1.0)  # q0 = 0: a dark pixel (dropped anyway)
    m = np.round((q * (coarse - z0) + a) / (2 * np.pi))
    return np.where(q0 > 0, z0 + (2 * np.pi * m - a) / q, coarse)


#: a pixel whose background is below this share of its brightest neighbour's is cut by the edge of the light
#: (on the Linnik of the concept: good pixels reach 0.91 or more, the cut ones 0.39 … 0.8)
EDGE_OF_LIGHT = 0.8


def _brightest_neighbour(mean: np.ndarray) -> np.ndarray:
    """The largest value of the 3 × 3 neighbourhood of every pixel (the pixel included)."""
    padded = np.pad(mean, 1, mode="edge")
    ny, nx = mean.shape
    return np.max([padded[1 + a:1 + a + ny, 1 + b:1 + b + nx] for a in (-1, 0, 1) for b in (-1, 0, 1)], axis=0)


def evaluate(scan: Scan, method: str = "envelope_centroid", threshold: float = 0.25,
             min_contrast: float = 0.5, edge: float = 0.3) -> Evaluation:
    """Positions of equal paths z* (mm) for every pixel of a scan, with contrast and validity."""
    if method not in METHODS:
        raise SignalError(f"method {method!r}: one of {', '.join(METHODS)}")
    n, ny, nx = scan.frames.shape
    sig = scan.frames.reshape(n, ny * nx)
    background = trend(scan.z, sig)
    ac = sig - background
    env = np.abs(analytic(ac))
    power = env * env
    mean = background.mean(axis=0)
    brightest = float(mean.max()) if mean.size else 0.0
    lit = mean > 1e-3 * brightest if brightest > 0 else np.zeros_like(mean, dtype=bool)
    safe = np.where(lit, mean, 1.0)
    contrast = np.where(lit, np.clip(env.max(axis=0) / safe, 0.0, 1.0), 0.0)
    lowest, highest = background.min(axis=0), background.max(axis=0)
    fall = np.where(lit, 1.0 - lowest / np.where(highest > 0, highest, 1.0), np.inf)
    rim = mean < EDGE_OF_LIGHT * _brightest_neighbour(mean.reshape(ny, nx)).reshape(-1)
    order_ok = np.ones_like(lit)

    if method == "envelope_centroid":
        zero = _envelope_centroid(scan.z, power, threshold)
    elif method == "envelope_peak":
        zero = _envelope_peak(scan.z, power)
    else:
        if method == "envelope_phase":
            zref = _envelope_centroid(scan.z, power, threshold)
            _, a, q0 = _phase_fit(scan.z, ac, threshold, zref)
            coarse = zref
        else:
            zref = np.full(sig.shape[1], 0.5 * (scan.z[0] + scan.z[-1]))
            coarse, a, q0 = _phase_fit(scan.z, ac, threshold, zref)
        zero = _fine(zref, coarse, a, q0)
        envelope = zref if method == "envelope_phase" else _envelope_centroid(scan.z, power, threshold)
        quarter = np.where(q0 > 0, 0.5 * np.pi / np.where(q0 > 0, q0, 1.0), 0.0)  # a quarter fringe
        order_ok = np.abs(zero - envelope) <= quarter

    # fringes at an end of the scan first (the envelope there above half its peak): half a packet
    # also spoils the background's fit
    top = power.max(axis=0)
    inside = (power[0] < 0.5 * top) & (power[-1] < 0.5 * top) & (zero >= scan.z[0]) & (zero <= scan.z[-1])
    steady = fall <= edge
    dropped = {}
    left = np.ones_like(lit)
    for why, ok in (("dark", lit), ("at the edge of the light", ~rim), ("fringes at the end of the scan", inside),
                    ("not lit in every position", steady), ("low contrast", contrast >= min_contrast),
                    ("fringe order uncertain", order_ok)):
        dropped[why] = int((left & ~ok).sum())
        left &= ok
    valid = left
    return Evaluation(np.where(valid, zero, np.nan).reshape(ny, nx), contrast.reshape(ny, nx),
                      valid.reshape(ny, nx), dropped)


def to_sample(values: np.ndarray, extent, magnification: float = 1.0, flip_x: bool = False):
    """A camera grid (rows v, columns u, extent in mm on the camera) on the sample: coordinates
    divided by the magnification (negative: an inverted image, both axes turn), mirrored in x
    with `flip_x`. Returns (values, extent) with an ascending extent."""
    if magnification == 0 or not np.isfinite(magnification):
        raise SignalError("the magnification must be a number other than 0")
    u0, u1, v0, v1 = (float(e) for e in extent)
    out = np.asarray(values)
    x0, x1, y0, y1 = u0 / magnification, u1 / magnification, v0 / magnification, v1 / magnification
    if magnification < 0:
        out = out[::-1, ::-1]
        x0, x1, y0, y1 = x1, x0, y1, y0
    if flip_x:
        out = out[:, ::-1]
        x0, x1 = -x1, -x0
    return np.ascontiguousarray(out), (x0, x1, y0, y1)


def correlogram(scan: Scan, u: float = 0.0, v: float = 0.0, size: int = 1):
    """Signal, background and envelope of the pixel nearest to (u, v) (camera mm), averaged over
    `size` × `size` pixels: (z, signal, upper, lower, (i, j))."""
    n, ny, nx = scan.frames.shape
    u0, u1, v0, v1 = scan.extent
    i = int(np.clip(np.floor((u - u0) / (u1 - u0) * nx), 0, nx - 1))
    j = int(np.clip(np.floor((v - v0) / (v1 - v0) * ny), 0, ny - 1))
    r = max(int(size), 1) // 2
    patch = scan.frames[:, max(j - r, 0):j + r + 1, max(i - r, 0):i + r + 1]
    sig = patch.reshape(n, -1).mean(axis=1)
    background = trend(scan.z, sig[:, None])[:, 0]
    env = np.abs(analytic((sig - background)[:, None]))[:, 0]
    return scan.z, sig, background + env, background - env, (i, j)


# --------------------------------------------------------------------------- planning
def mean_cos(na: float) -> float:
    """⟨cos θ⟩ over a uniformly filled illumination pupil of numerical aperture `na` (uniform in
    sin² θ): (2/3)(1 − cos³α)/sin²α; 1 for na = 0."""
    s2 = min(max(float(na), 0.0), 0.999999) ** 2
    if s2 < 1e-12:
        return 1.0
    c = np.sqrt(1.0 - s2)
    return float((2.0 / 3.0) * (1.0 - c ** 3) / s2)


def model_correlogram(dz_um: np.ndarray, wavelengths_um, weights, na: float = 0.0, rings: int = 8):
    """The fringe part Σ w ⟨cos(4π Δz cos θ / λ)⟩ of an ideal two-beam signal over the path
    difference Δz (µm), the pupil (uniform in sin² θ up to `na`) sampled with `rings` rings."""
    lam = np.asarray(wavelengths_um, dtype=float)
    w = np.asarray(weights, dtype=float)
    if na > 0:
        u = (np.arange(rings) + 0.5) / rings * min(na, 0.999999) ** 2  # sin²θ, equal areas
        cos_t = np.sqrt(1.0 - u)
    else:
        cos_t = np.array([1.0])
    phase = 4 * np.pi * np.multiply.outer(np.asarray(dz_um, dtype=float), np.multiply.outer(1 / lam, cos_t))
    return (np.cos(phase).mean(axis=2) * w).sum(axis=1)


@dataclass
class Plan:
    """A proposed scan (µm) and what limits it."""

    start: float
    stop: float
    step: float
    count: int
    envelope: float  # half width of the envelope down to ENVELOPE_LEVEL of its peak (µm)
    repeat: float  # path difference in z after which the correlogram comes back (µm; inf: never)
    warnings: list[str] = field(default_factory=list)


#: the plan covers the envelope (amplitude) down to this share of its peak on both sides
ENVELOPE_LEVEL = 0.05


def plan_scan(wavelengths_um, weights, na: float, sag_nm: tuple[float, float],
              samples_per_fringe: float = 8.0, reference: bool = False) -> Plan:
    """z range and step for a sample whose sag lies in `sag_nm` (min, max): Nyquist for the
    shortest fringe period λ_min/2 (step < λ_min/4; proposed λ_min/samples_per_fringe), the
    envelope on both sides, and a check that the correlogram does not come back within the scan
    (discrete wavelengths: exactly after 1/(2 Δσ) for equidistant wavenumbers)."""
    lam = np.asarray(wavelengths_um, dtype=float)
    w = np.asarray(weights, dtype=float)
    if lam.size == 0 or np.any(lam <= 0):
        raise SignalError("the source has no wavelengths")
    period_min = lam.min() / 2 * mean_cos(0.0)  # on axis: the shortest period
    step = np.floor(lam.min() / samples_per_fringe * 1000 / 5) * 5 / 1000  # µm, a multiple of 5 nm
    step = max(step, 0.005)
    # envelope and repetition from the model correlogram on a fine grid
    span = 60.0 * lam.max()
    dz = np.arange(0.0, span, lam.min() / 16)
    full = np.concatenate([-dz[:0:-1], dz])
    ac = model_correlogram(full, lam, w, na)
    env = np.abs(analytic(ac[:, None]))[:, 0]
    centre = len(dz) - 1
    peak = env[centre]
    half = env[centre:]
    first = int(np.argmax(half < 0.5 * peak)) if np.any(half < 0.5 * peak) else len(half) - 1
    again = np.nonzero(half[first:] >= 0.5 * peak)[0]
    if again.size:  # the correlogram comes back: its next maximum
        j = first + int(again[0])
        j += int(np.argmax(half[j:j + 2 * first + 1]))
        repeat = float(dz[j])
    else:
        repeat = float("inf")
    within = half[: int(np.searchsorted(dz, repeat / 2)) if np.isfinite(repeat) else len(half)]
    below = np.nonzero(within < ENVELOPE_LEVEL * peak)[0]
    envelope = float(dz[below[0]]) if below.size else float(dz[int(np.argmin(within))])
    s_lo, s_hi = (float(x) / 1000 for x in sorted(sag_nm))
    # equal paths at z* = −sag when the sample moves, at z* = +sag when the reference moves
    zs = (s_lo, s_hi) if reference else (-s_hi, -s_lo)
    start = np.floor((zs[0] - envelope) / step) * step
    stop = zs[1] + envelope
    count = int(np.ceil((stop - start) / step)) + 1
    plan = Plan(start, start + (count - 1) * step, float(step), count, envelope, repeat)
    if not below.size:
        plan.warnings.append("the envelope does not fall below 5 % before the correlogram comes back")
    if step > period_min / 2:
        plan.warnings.append(f"step {step * 1000:.0f} nm is above λ_min/4 = {period_min / 2 * 1000:.0f} nm")
    if plan.stop - plan.start >= repeat:
        plan.warnings.append(
            f"the scan ({(plan.stop - plan.start):.2f} µm) is longer than the repetition of the correlogram "
            f"({repeat:.2f} µm): use more wavelengths, equidistant in wavenumber")
    return plan


def check_scan(z_um, wavelengths_um, weights, na: float) -> list[str]:
    """Warnings for an existing scan: step against λ_min/4, length against the repetition."""
    z = np.sort(np.asarray(z_um, dtype=float))
    out = []
    if z.size < 2:
        return ["the scan has fewer than two positions"]
    step = float(np.max(np.diff(z)))
    lam = np.asarray(wavelengths_um, dtype=float)
    if step > lam.min() / 4:
        out.append(f"step {step * 1000:.0f} nm is above λ_min/4 = {lam.min() / 4 * 1000:.0f} nm")
    plan = plan_scan(lam, weights, na, (0.0, 0.0))
    if np.ptp(z) >= plan.repeat:
        out.append(f"the scan ({np.ptp(z):.2f} µm) is longer than the repetition of the correlogram "
                   f"({plan.repeat:.2f} µm)")
    return out


# --------------------------------------------------------------------------- spectra
SHAPES = ("gaussian", "blackbody", "file")


def spectrum_density(shape: str, lam_nm: np.ndarray, *, centre: float = 550.0, fwhm: float = 100.0,
                     temperature: float = 3200.0, file_table=None) -> np.ndarray:
    """Relative spectral power per wavelength S(λ) at `lam_nm`."""
    lam = np.asarray(lam_nm, dtype=float)
    if shape == "gaussian":
        sigma = fwhm / (2 * np.sqrt(2 * np.log(2)))
        return np.exp(-0.5 * ((lam - centre) / sigma) ** 2)
    if shape == "blackbody":
        c2 = 1.438776877e7  # h c / k in nm K
        x = c2 / (lam * temperature)
        return lam ** -5 / np.expm1(np.minimum(x, 700.0))
    if shape == "file":
        if file_table is None or len(file_table) < 2:
            raise SignalError("the spectrum file needs two columns: wavelength (nm) and relative power")
        t = np.asarray(file_table, dtype=float)
        t = t[np.argsort(t[:, 0])]
        return np.interp(lam, t[:, 0], np.maximum(t[:, 1], 0.0), left=0.0, right=0.0)
    raise SignalError(f"spectrum {shape!r}: one of {', '.join(SHAPES)}")


def sample_spectrum(shape: str, count: int, band_nm: tuple[float, float], **kw) -> tuple[np.ndarray, np.ndarray]:
    """`count` wavelengths (nm), equidistant in wavenumber σ = 1/λ over `band_nm`, and their
    weights: the power per wavenumber S(λ) λ² at each, normalised to a mean of 1 (the total power
    stays that of `count` unweighted wavelengths)."""
    lo, hi = sorted(float(b) for b in band_nm)
    if lo <= 0 or hi <= lo:
        raise SignalError("the band needs 0 < shortest < longest wavelength")
    count = max(int(count), 1)
    sig = np.linspace(1 / hi, 1 / lo, count) if count > 1 else np.array([2 / (lo + hi)])
    lam = 1 / sig
    w = spectrum_density(shape, lam, **kw) * lam ** 2
    if not np.any(w > 0):
        raise SignalError("the spectrum is zero in the band")
    w = w / w.mean()
    order = np.argsort(lam)
    return lam[order], w[order]


def band_of(shape: str, *, centre: float = 550.0, fwhm: float = 100.0, temperature: float = 3200.0,
            file_table=None, level: float = 0.01) -> tuple[float, float]:
    """The band (nm) where S(λ) is above `level` of its peak, within 300 … 1100 nm."""
    lam = np.linspace(300.0, 1100.0, 1601)
    s = spectrum_density(shape, lam, centre=centre, fwhm=fwhm, temperature=temperature, file_table=file_table)
    if s.max() <= 0:
        raise SignalError("the spectrum is zero between 300 and 1100 nm")
    above = np.nonzero(s >= level * s.max())[0]
    return float(lam[above[0]]), float(lam[above[-1]])
