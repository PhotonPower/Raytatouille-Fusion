"""Confocal z-scans of a topography and their evaluation – NumPy only (the optics comes from
`cf_optics`).

Convention as in the white-light plugin: the scan moves the sample along the z axis of its surface
(away from the objective for δ > 0); a point with sag s is in focus at δ* = −s, so the height
towards the light h = −s equals δ* (up to the reference's constant). A topography is given as
heights h (mm) on a grid of pixel centres with its extent (u0, u1, v0, v1) in mm.

Evaluation (`evaluate`) per pixel of the axial response I(δ):
- `peak`: the position of the largest sample,
- `parabola`: vertex of the parabola through the largest sample and its neighbours (of log I: exact
  for a Gaussian peak),
- `centroid`: centroid of I − `threshold`·peak over the main lobe (the side lobes stay out),
- `sinc2`: the centre of the main lobe by a least-squares fit of the ideal response
  sinc²(a (δ − δ*)) over the samples above `threshold` (the shape of a plane mirror's response).
A pixel gets no height when its peak is below `min_signal` of the median peak (dark, steep, off
the sample) or lies at an end of the scan.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

METHODS = ("parabola", "centroid", "peak", "sinc2")
SHAPES = ("plane", "tilt", "bump_and_groove", "step", "grid", "file")


class SignalError(ValueError):
    """A scan or topography that cannot be used, with a message for the user."""


# --------------------------------------------------------------------------- topographies
def topography(shape: str, points: int = 121, size_um: float = 60.0, *, height_nm: float = 200.0,
               width_um: float = 4.0, depth_nm: float = 100.0, groove_um: float = 3.0, slope: float = 0.0,
               bump_x_um: float = 4.0, groove_x_um: float = -5.0, heights_nm=None, pitch_um: float = 0.5,
               grid: dict | None = None):
    """(heights towards the light in mm (ny, nx), extent in mm). Shapes: plane; tilt (`slope` nm per
    µm along x); bump_and_groove (as the white-light example: a Gaussian bump of `height_nm`, FWHM
    `width_um`, at x = `bump_x_um`, a Gaussian groove of `depth_nm`, FWHM `groove_um`, along y at
    x = `groove_x_um`); step (`height_nm` for x > 0); grid (a Raytatouille grid sag: heights = −sag);
    file (`heights_nm`, rows y, `pitch_um`)."""
    if shape == "grid":
        if not grid:
            raise SignalError("no grid sag given")
        nx, ny = int(grid["nx"]), int(grid["ny"])
        sx, sy = float(grid["spacing_x"]), float(grid["spacing_y"])
        cx, cy = float(grid.get("decenter_x", 0.0)), float(grid.get("decenter_y", 0.0))
        sag = np.asarray(grid["sag"], dtype=float).reshape(ny, nx)
        return -sag, (cx - nx * sx / 2, cx + nx * sx / 2, cy - ny * sy / 2, cy + ny * sy / 2)
    if shape == "file":
        h = np.asarray(heights_nm, dtype=float)
        if h.ndim != 2:
            raise SignalError("the topography file needs a 2D grid of heights (nm)")
        ny, nx = h.shape
        d = pitch_um * 1e-3
        return h * 1e-6, (-nx * d / 2, nx * d / 2, -ny * d / 2, ny * d / 2)
    n = max(int(points), 3)
    spacing = size_um / n
    c = (np.arange(n) - (n - 1) / 2) * spacing  # µm, pixel centres
    x, y = np.meshgrid(c, c)
    s_b = width_um / (2 * np.sqrt(2 * np.log(2)))
    s_g = groove_um / (2 * np.sqrt(2 * np.log(2)))
    if shape == "plane":
        h = np.zeros_like(x)
    elif shape == "tilt":
        h = slope * x
    elif shape == "bump_and_groove":
        h = height_nm * np.exp(-((x - bump_x_um) ** 2 + y ** 2) / (2 * s_b ** 2)) \
            - depth_nm * np.exp(-((x - groove_x_um) ** 2) / (2 * s_g ** 2))
    elif shape == "step":
        h = np.where(x > 0, height_nm, 0.0)
    else:
        raise SignalError(f"topography {shape!r}: one of {', '.join(SHAPES)}")
    half = n * spacing / 2 * 1e-3
    return h * 1e-6, (-half, half, -half, half)


def grid_term(heights: np.ndarray, extent) -> dict:
    """A Raytatouille grid sag (sag = −height) of a topography, centred on its extent."""
    ny, nx = heights.shape
    u0, u1, v0, v1 = extent
    return {"type": "grid_sag", "nx": int(nx), "ny": int(ny), "spacing_x": (u1 - u0) / nx,
            "spacing_y": (v1 - v0) / ny, "decenter_x": (u0 + u1) / 2, "decenter_y": (v0 + v1) / 2,
            "sag": [round(float(-v), 12) for v in heights.reshape(-1)]}


def slopes(heights: np.ndarray, extent) -> np.ndarray:
    """|∇h| per pixel (central differences on the grid)."""
    ny, nx = heights.shape
    u0, u1, v0, v1 = extent
    gy, gx = np.gradient(heights, (v1 - v0) / ny, (u1 - u0) / nx)
    return np.hypot(gx, gy)


# --------------------------------------------------------------------------- scans
def auto_deltas(heights: np.ndarray, fwhm: float, step: float = 0.0, margin: float = 0.0) -> np.ndarray:
    """z positions (mm) covering the heights with `margin` (default 3 FWHM) on both sides, in steps of
    `step` (default FWHM/8: well sampled for the peak fits)."""
    step = step or fwhm / 8
    margin = margin or 3 * fwhm
    h = heights[np.isfinite(heights)]
    lo, hi = float(h.min()) - margin, float(h.max()) + margin
    lo = np.floor(lo / step) * step
    return lo + np.arange(int(np.ceil((hi - lo) / step)) + 1) * step


@dataclass
class Table:
    """R(δ, slope) on a fine grid, for the local model."""

    deltas: np.ndarray
    slopes: np.ndarray
    values: np.ndarray  # (slopes, deltas)

    def __call__(self, delta: np.ndarray, slope: np.ndarray) -> np.ndarray:
        """Bilinear interpolation; 0 outside the δ range, the last slope row beyond it."""
        d = np.asarray(delta, dtype=float)
        g = np.clip(np.asarray(slope, dtype=float), self.slopes[0], self.slopes[-1])
        j = np.clip(np.searchsorted(self.slopes, g) - 1, 0, len(self.slopes) - 2)
        t = (g - self.slopes[j]) / (self.slopes[j + 1] - self.slopes[j])
        fd = (d - self.deltas[0]) / (self.deltas[1] - self.deltas[0])
        i = np.clip(np.floor(fd).astype(int), 0, len(self.deltas) - 2)
        s = np.clip(fd - i, 0.0, 1.0)
        inside = (fd >= 0) & (fd <= len(self.deltas) - 1)
        v = self.values

        def at(row):
            return v[row, i] * (1 - s) + v[row, i + 1] * s
        out = at(j) * (1 - t) + at(j + 1) * t
        return np.where(inside, out, 0.0)


def table(objective, span: float, slopes_max: float | None = None, n_slopes: int = 25) -> Table:
    """The response table of an objective over δ in ±`span` (mm) and slopes up to the aperture."""
    lam = objective.wavelength_um * 1e-3
    deltas = np.arange(-span, span + lam / 80, lam / 80)
    gmax = slopes_max if slopes_max is not None else np.tan(np.arcsin(min(objective.na, 0.999)))
    g = np.linspace(0.0, gmax, n_slopes)
    return Table(deltas, g, objective.response(deltas, g))


def scan_local(tab: Table, heights: np.ndarray, extent, deltas) -> np.ndarray:
    """Frames (n, ny, nx) of the local model: each pixel a plane at its height with its slope."""
    g = slopes(np.nan_to_num(heights), extent)
    return np.stack([tab(delta - heights, g) for delta in deltas])


def scan_rays(objective, heights: np.ndarray, extent, xs, deltas, y: float = 0.0, report=None) -> np.ndarray:
    """Frames (n, 1, len(xs)) of the ray model along a line y = `y` (mm): for every scan point the
    topography is moved under the focus (stage scanning) and traced there and back."""
    base = grid_term(heights, extent)
    out = np.zeros((len(deltas), 1, len(xs)))
    total = len(xs) * len(deltas)
    for i, x in enumerate(xs):
        term = dict(base, decenter_x=base["decenter_x"] - float(x), decenter_y=base["decenter_y"] - float(y))
        for k, delta in enumerate(deltas):
            if report is not None:
                report((i * len(deltas) + k) / total, f"rays: point {i + 1}/{len(xs)}")
            out[k, 0, i] = objective.double_pass(float(delta), term)
    return out


# --------------------------------------------------------------------------- evaluation
@dataclass
class Evaluation:
    """Focus positions δ* (mm, NaN where invalid), the peak signal and why pixels were dropped."""

    zero: np.ndarray
    peak: np.ndarray
    valid: np.ndarray
    dropped: dict[str, int] = field(default_factory=dict)

    def note(self) -> str:
        parts = [f"{n} {why}" for why, n in self.dropped.items() if n]
        return (f"{self.valid.size - int(self.valid.sum())} of {self.valid.size} pixels without height "
                f"({', '.join(parts)})") if parts else ""


def _sinc2_fit(z, sig, k0, threshold, width):
    """Centre of the main lobe by fitting a sinc² of the given width (mm, FWHM) around the peak."""
    a = 2.783115 / width  # sinc²(a x) has its half maximum at a x = ±1.3916 (np.sinc: sin(πx)/(πx) → ×π)
    lo = k0
    while lo > 0 and sig[lo - 1] >= threshold * sig[k0]:
        lo -= 1
    hi = k0
    while hi < len(sig) - 1 and sig[hi + 1] >= threshold * sig[k0]:
        hi += 1
    zz, ss = z[lo:hi + 1], sig[lo:hi + 1]

    def err(c):
        model = np.sinc(a * (zz - c) / np.pi) ** 2
        amp = (model @ ss) / max(model @ model, 1e-300)
        return float(((ss - amp * model) ** 2).sum())
    cs_ = np.linspace(z[k0] - (z[1] - z[0]), z[k0] + (z[1] - z[0]), 41)
    errs = np.array([err(c) for c in cs_])
    i = int(np.clip(np.argmin(errs), 1, len(cs_) - 2))
    e0, e1, e2 = errs[i - 1], errs[i], errs[i + 1]
    den = e0 - 2 * e1 + e2
    shift = 0.5 * (e0 - e2) / den if den > 0 else 0.0  # the minimum between the grid points
    return float(cs_[i] + np.clip(shift, -1.0, 1.0) * (cs_[1] - cs_[0]))


def evaluate(z, frames: np.ndarray, method: str = "parabola", threshold: float = 0.5, min_signal: float = 0.05,
             fwhm: float = 0.0) -> Evaluation:
    """Focus positions of a confocal scan (frames (n, ny, nx) at the positions z, mm)."""
    if method not in METHODS:
        raise SignalError(f"method {method!r}: one of {', '.join(METHODS)}")
    z = np.asarray(z, dtype=float)
    n, ny, nx = frames.shape
    if n < 5:
        raise SignalError(f"a scan needs at least 5 positions, not {n}")
    sig = frames.reshape(n, -1)
    k = np.argmax(sig, axis=0)
    peak = sig.max(axis=0)
    cols = np.arange(sig.shape[1])
    step = float(z[1] - z[0])
    if method == "peak":
        zero = z[k]
    elif method == "parabola":
        kk = np.clip(k, 1, n - 2)
        lm, l0, lp = (np.log(np.maximum(sig[kk + d, cols], 1e-300)) for d in (-1, 0, 1))
        den = lm - 2 * l0 + lp
        delta = np.where(den < 0, 0.5 * (lm - lp) / np.where(den < 0, den, -1.0), 0.0)
        zero = z[kk] + np.clip(delta, -1.0, 1.0) * step
    elif method == "centroid":
        # the threshold subtracted: the weights fall to zero smoothly (a hard cut jumps by a sample)
        w = np.clip(sig - threshold * peak, 0.0, None)
        # only the main lobe: the samples connected to the peak
        idx = np.arange(n)[:, None]
        above = sig >= threshold * peak
        left = np.where(~above & (idx < k), idx, -1).max(axis=0)
        right = np.where(~above & (idx > k), idx, n).min(axis=0)
        w = np.where((idx > left) & (idx < right), w, 0.0)
        zero = (z[:, None] * w).sum(axis=0) / np.maximum(w.sum(axis=0), 1e-300)
    else:
        if fwhm <= 0:
            raise SignalError("the sinc² fit needs the axial FWHM of the objective")
        zero = np.array([_sinc2_fit(z, sig[:, c], int(k[c]), threshold, fwhm) for c in cols])
    lit = peak > 0
    reference = float(np.median(peak[lit])) if lit.any() else 0.0
    strong = peak >= min_signal * reference
    inside = (k > 0) & (k < n - 1)
    dropped = {"no signal": int((~lit).sum()), "weak (steep or off the sample)": int((lit & ~strong).sum()),
               "peak at an end of the scan": int((lit & strong & ~inside).sum())}
    valid = lit & strong & inside
    return Evaluation(np.where(valid, zero, np.nan).reshape(ny, nx), peak.reshape(ny, nx), valid.reshape(ny, nx),
                      dropped)
