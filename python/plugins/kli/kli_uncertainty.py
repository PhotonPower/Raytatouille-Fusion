"""Measurement uncertainty of white-light interferometry over the field (KLI-U).

Two layers (RTT-Fusion docs/konzept-plugin-kl-interferometrie.md, stage KLI-U):

- **Random contributions by Monte Carlo on the computed image stack** (`monte_carlo`): what only
  changes the frames or the scan positions, not the optics – camera (shot noise from the full
  well, read noise, quantisation), scan jitter, a piezo bow of unknown sign and size (uniform,
  type B), source fluctuation and drift. The optics is computed once; every run perturbs the
  stack and evaluates it again (GUM Supplement 1). Scan errors are exact: the fringe part of the
  stack is band-limited and sampled well, so it is interpolated to the true positions by its
  discrete Fourier series, the background by its parabola (`Shifter`).
- **Optical tolerances by sensitivities** (`sensitivity`): a parameter p (a pose of a block) is
  varied around the scan by an outer sweep; the change of the heights per pixel gives ∂h/∂p, the
  contribution is |∂h/∂p| u(p).

The combined standard uncertainty is the root sum of squares per pixel. Errors of the scan are
correlated over pixels of equal height (the same positions), camera noise is not; the budget
names the correlation length of each contribution.
"""

from __future__ import annotations

import warnings
from dataclasses import dataclass, field

import numpy as np

import kli_signal as ks


@dataclass
class Settings:
    """Camera, scan and source of the Monte Carlo (the defaults: common values)."""

    runs: int = 30
    seed: int = 1
    full_well: float = 10_000.0  # electrons
    read_noise: float = 5.0  # electrons rms
    bits: int = 12
    exposure: float = 0.8  # the brightest pixel of the stack at this share of the full well
    z_jitter_nm: float = 1.0  # rms per position
    piezo_bow_nm: float = 0.0  # largest deviation of a bow over the scan (uniform ± per run)
    source_noise: float = 0.002  # relative rms per frame
    source_drift: float = 0.01  # largest relative drift over the scan (uniform ± per run)

    @staticmethod
    def of(params: dict) -> Settings:
        d = Settings()
        return Settings(
            runs=max(int(params.get("runs", d.runs)), 2), seed=int(params.get("seed", d.seed)),
            full_well=float(params.get("full_well", d.full_well)),
            read_noise=float(params.get("read_noise", d.read_noise)), bits=int(params.get("bits", d.bits)),
            exposure=float(params.get("exposure", d.exposure)),
            z_jitter_nm=float(params.get("z_jitter", d.z_jitter_nm)),
            piezo_bow_nm=float(params.get("piezo_bow", d.piezo_bow_nm)),
            source_noise=float(params.get("source_noise", d.source_noise * 100)) / 100,
            source_drift=float(params.get("source_drift", d.source_drift * 100)) / 100)


class Shifter:
    """The stack at other positions than it was computed at: the fringe part by its discrete
    Fourier series (band-limited, sampled at the scan's step), the background by its parabola."""

    def __init__(self, scan: ks.Scan) -> None:
        self.z = scan.z
        n, ny, nx = scan.frames.shape
        self.shape = (n, ny, nx)
        flat = scan.frames.reshape(n, -1)
        self.basis = self._basis(self.z)
        self.coef, *_ = np.linalg.lstsq(self.basis, flat, rcond=None)
        self.spectrum = np.fft.fft(flat - self.basis @ self.coef, axis=0) / n
        self.q = 2 * np.pi * np.fft.fftfreq(n, d=float(self.z[1] - self.z[0]))

    def _basis(self, z: np.ndarray) -> np.ndarray:
        t = (z - self.z.mean()) / np.ptp(self.z)
        return np.stack([np.ones_like(t), t, t * t], axis=1)

    def at(self, z_true: np.ndarray) -> np.ndarray:
        """Frames (n, ny, nx) taken at the positions `z_true` (mm) instead of the scan's."""
        phase = np.exp(1j * np.outer(np.asarray(z_true) - self.z[0], self.q))
        fringes = np.real(phase @ self.spectrum)
        return (fringes + self._basis(np.asarray(z_true)) @ self.coef).reshape(self.shape)


def camera(frames: np.ndarray, s: Settings, gain: float, rng: np.random.Generator) -> np.ndarray:
    """Frames as a camera records them: Poisson shot noise of the electrons, Gaussian read noise,
    quantisation to `bits` over the full well; returned in the stack's units."""
    electrons = rng.poisson(np.clip(frames * gain, 0.0, None)).astype(float)
    electrons += rng.normal(0.0, s.read_noise, frames.shape)
    per_count = s.full_well / 2 ** s.bits
    counts = np.clip(np.round(electrons / per_count), 0, 2 ** s.bits - 1)
    return counts * per_count / gain


CONTRIBUTIONS = ("camera", "scan jitter", "piezo bow", "source")


@dataclass
class Budget:
    """Standard uncertainties (mm, per pixel of the camera grid, NaN where no height) per
    contribution and combined, with their median, 95th percentile and correlation length."""

    maps: dict[str, np.ndarray] = field(default_factory=dict)
    total: np.ndarray | None = None
    lengths: dict[str, int] = field(default_factory=dict)

    def summary(self, name: str) -> tuple[float, float]:
        m = self.maps[name] if name in self.maps else self.total
        ok = np.isfinite(m)
        if not ok.any():
            return float("nan"), float("nan")
        return float(np.median(m[ok])), float(np.percentile(m[ok], 95))


def _quiet(f, *args, **kw):
    """A NaN-aware NumPy reduction without its warning for pixels that have no value in any run."""
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)
        return f(*args, **kw)


def correlation_length(errors: np.ndarray) -> int:
    """Pixels along x after which the autocorrelation of an error map falls below 1/2."""
    ok = np.isfinite(errors)
    if ok.sum() < 4:
        return 0
    a = np.where(ok, errors - np.nanmean(errors), 0.0)
    m = ok.astype(float)
    fa, fm = np.fft.fft2(a), np.fft.fft2(m)
    ac = np.real(np.fft.ifft2(fa * fa.conj())) / np.maximum(np.real(np.fft.ifft2(fm * fm.conj())), 1.0)
    if ac[0, 0] <= 0:
        return 0
    row = ac[0, : errors.shape[1] // 2] / ac[0, 0]
    below = np.nonzero(row < 0.5)[0]
    return int(below[0]) if below.size else errors.shape[1] // 2


def monte_carlo(scan: ks.Scan, s: Settings, evaluate, report=None) -> Budget:
    """The random contributions and their combination. `evaluate(scan) -> (z* in mm, valid)`
    evaluates a perturbed scan as the height map does; a pixel keeps its uncertainty when it has a
    height in at least 90 % of the runs. `report(part, text)`: progress."""
    rng = np.random.default_rng(s.seed)
    frames = scan.frames
    n = frames.shape[0]
    gain = s.exposure * s.full_well / max(float(frames.max()), 1e-300)  # electrons per unit
    shifter = Shifter(scan) if (s.z_jitter_nm > 0 or s.piezo_bow_nm > 0) else None
    t = (scan.z - scan.z.mean()) / (np.ptp(scan.z) / 2)  # −1 … 1 over the scan

    def jitter():
        return scan.z + rng.normal(0.0, s.z_jitter_nm * 1e-6, n)

    def bow():
        return scan.z + rng.uniform(-1.0, 1.0) * s.piezo_bow_nm * 1e-6 * (1.0 - t * t)

    def source():
        f = 1.0 + rng.normal(0.0, s.source_noise, n) + rng.uniform(-1.0, 1.0) * s.source_drift * t / 2
        return f[:, None, None]

    makers = {}
    if s.full_well > 0:
        makers["camera"] = lambda: camera(frames, s, gain, rng)
    if s.z_jitter_nm > 0:
        makers["scan jitter"] = lambda: shifter.at(jitter())
    if s.piezo_bow_nm > 0:
        makers["piezo bow"] = lambda: shifter.at(bow())
    if s.source_noise > 0 or s.source_drift > 0:
        makers["source"] = lambda: frames * source()

    def combined():
        z_true = scan.z.copy()
        if s.z_jitter_nm > 0:
            z_true = jitter()
        if s.piezo_bow_nm > 0:
            z_true = z_true + (bow() - scan.z)
        f = shifter.at(z_true) if shifter is not None else frames
        if s.source_noise > 0 or s.source_drift > 0:
            f = f * source()
        return camera(f, s, gain, rng) if s.full_well > 0 else f

    budget = Budget()
    base, base_ok = evaluate(scan)
    jobs = list(makers.items()) + ([("combined", combined)] if len(makers) > 1 else [])
    for k, (name, make) in enumerate(jobs):
        heights, oks = [], []
        for i in range(s.runs):
            if report is not None:
                report((k + i / s.runs) / len(jobs), f"uncertainty: {name} {i + 1}/{s.runs}")
            zero, ok = evaluate(ks.Scan(scan.z, make(), scan.extent))
            heights.append(np.where(ok, zero, np.nan))
            oks.append(ok)
        h = np.array(heights)
        kept = (np.mean(oks, axis=0) >= 0.9) & base_ok
        u = np.where(kept, _quiet(np.nanstd, h, axis=0, ddof=1), np.nan)
        budget.maps[name] = u
        budget.lengths[name] = correlation_length(np.where(kept, h[0] - base, np.nan))
    if "combined" in budget.maps:
        budget.total = budget.maps.pop("combined")
        budget.lengths["total"] = budget.lengths.pop("combined")
    elif budget.maps:
        name = next(iter(budget.maps))
        budget.total, budget.lengths["total"] = budget.maps[name], budget.lengths[name]
    else:
        budget.total = np.where(base_ok, 0.0, np.nan)
    return budget


def add_tolerances(budget: Budget, tolerances: dict) -> None:
    """Adds sensitivity contributions (name → map in mm on the camera grid) to the budget and to
    its total (root sum of squares)."""
    for name, c in tolerances.items():
        c = np.abs(np.asarray(c, dtype=float))
        budget.maps[name] = c
        budget.total = np.sqrt(budget.total ** 2 + c ** 2)


def sensitivity(values, scans: list[ks.Scan], evaluate, remove: str = "piston") -> tuple[np.ndarray, np.ndarray]:
    """∂z*/∂p per pixel (mm per unit of p) from scans at the parameter values (at least two), by
    a least-squares line through the heights; before, each run's piston (median difference to
    the mean) – or its best plane with `remove` "plane" – is removed: a tolerance that only shifts
    or tilts the whole map does not change the topography. Returns (slope, valid)."""
    p = np.asarray(values, dtype=float)
    if p.size < 2 or np.ptp(p) <= 0:
        raise ks.SignalError("a sensitivity needs at least two different values of the parameter")
    zs, oks = zip(*(evaluate(sc) for sc in scans), strict=True)
    h = np.array([np.where(ok, z, np.nan) for z, ok in zip(zs, oks, strict=True)])
    valid = np.all(oks, axis=0)
    mean = _quiet(np.nanmean, h, axis=0)
    ny, nx = mean.shape
    yy, xx = np.mgrid[0:ny, 0:nx]
    for k in range(len(h)):
        d = h[k] - mean
        ok = valid & np.isfinite(d)
        if not ok.any() or remove == "none":
            continue
        if remove == "plane" and ok.sum() >= 3:
            a = np.stack([np.ones(ok.sum()), xx[ok], yy[ok]], axis=1)
            c, *_ = np.linalg.lstsq(a, d[ok], rcond=None)
            h[k] -= c[0] + c[1] * xx + c[2] * yy
        else:
            h[k] -= np.median(d[ok])
    dp = p - p.mean()
    slope = np.tensordot(dp, h - _quiet(np.nanmean, h, axis=0), axes=(0, 0)) / float(dp @ dp)
    return np.where(valid, slope, np.nan), valid
