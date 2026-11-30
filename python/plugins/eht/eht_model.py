"""Ellipso-height topometry (EHT, Leonhardt, Optik 121 (2010) 623–632): the measurement model.

A Linnik interferometer whose illumination enters the objective's back focal plane off axis (offset
d, source width D_c): every point of the field is lit under the same global angle of incidence φ0,
from a small disc of directions around it. A polariser in the common path selects p or s; two
z-scans (p, s) give two image stacks. This module computes them for a sample of regions (each a
stack of layers on a substrate, with its height) – the *local model*: every pixel is a plane of its
region at its height and slope, its amplitude reflection by the Fresnel equations of thin films at
the local angle of incidence.

Interference of one pixel, polariser axis e (x: p, y: s – the illumination is offset along x, so the
plane of incidence is xz):

    I(z) = DC + 2 Re Σ_λ Σ_dirs w_λ · A(dir) · conj(A_ref) · exp(i 2k cos θ (z − h)),

A_ref the reference mirror's (an ideal mirror: r_p = +1, r_s = −1, ρ_ref = −1) through the same
polariser,

A(dir) = r_p cos²ψ + r_s sin²ψ for e = x (r_p sin²ψ + r_s cos²ψ for e = y), ψ the azimuth of the
local plane of incidence, r_p, r_s at the local angle θ_loc between the direction and the local
normal; the instrument (beam splitter, objectives, reference: paper's matrix D) multiplies p and
s by d_p, d_s. A direction whose reflection leaves the aperture (NA) returns nothing.

Coherence: every direction of the source disc carries its own carrier 2 cos θ / λ; over a disc of
radius r_s (in direction sines) around sin φ0, cos θ spreads by about r_s tan φ0 – the spatial
coherence that narrows the envelope at oblique incidence (paper, Eq. 1; part 1) – and the spectrum
adds the temporal coherence. Both enter by the sums, nothing is put in by hand.

Conventions: complex indices N = n + ik internally (fields e^{−iωt}); Δ is reported as in the
paper and in most ellipsometry (N = n − ik): Δ = −arg(r_p/r_s) mod 360°, so gold at 47.5° and 455
nm has Ψ ≈ 35°, Δ ≈ 148°, quartz Ψ ≈ 12.6°, Δ = 180°. Lengths in nm unless named otherwise.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

#: complex indices N = n + ik near 455 nm (paper, Table 1 and Section 6; gold: Johnson–Christy)
MATERIALS = {
    "air": 1.0,
    "quartz": 1.465,
    "glass": 1.6,
    "water": 1.33,
    "gold": 1.40 + 1.88j,
    "titanium": 2.12 + 2.95j,
    "silicon": 4.66 + 0.0085j,
    "aluminium": 0.935 + 3.41j,  # the paper's equivalent medium of the aluminium matrix
    "sio2": 1.47,
    "al2o3": 1.77,
}


class ModelError(ValueError):
    """A sample or instrument that cannot be used, with a message for the user."""


def index(name_or_value, library: dict | None = None) -> complex:
    """A complex index from a name of the library (or `MATERIALS`) or a number."""
    if isinstance(name_or_value, (int, float, complex)):
        return complex(name_or_value)
    try:  # an index typed as a number, e.g. "1.52" or "0.94+3.4j"
        return complex(str(name_or_value).replace(" ", "").replace("i", "j"))
    except ValueError:
        pass
    lib = {**MATERIALS, **{str(k).lower(): v for k, v in (library or {}).items()}}
    key = str(name_or_value).strip().lower()
    if key not in lib:
        raise ModelError(f"unknown material {name_or_value!r} (known: {', '.join(sorted(lib))})")
    return complex(lib[key])


# --------------------------------------------------------------------------- thin films
def fresnel(stack, substrate: complex, cos0: np.ndarray, wavelength_nm: np.ndarray, ambient: complex = 1.0):
    """(r_p, r_s) of a stack of layers [(N, thickness nm), …] (top first) on a substrate, for the
    cosines of incidence `cos0` in the ambient (arrays broadcast with `wavelength_nm`). Abelès'
    recursion from the substrate up; r_p in the convention r_p = (N cos θi − cos θt)/(…) at an
    interface, so r_p = −r_s at normal incidence."""
    cos0 = np.asarray(cos0, dtype=complex)
    lam = np.asarray(wavelength_nm, dtype=float)
    sin0 = np.sqrt(1 - cos0 ** 2)
    kx = ambient * sin0  # conserved

    def cos_in(n):
        c = np.sqrt(1 - (kx / n) ** 2 + 0j)
        return np.where(np.imag(n * c) < 0, -c, c)  # decaying into the medium

    media = [complex(ambient)] + [complex(n) for n, _ in stack] + [complex(substrate)]
    cosines = [cos_in(n) for n in media]
    r_p = r_s = None
    for j in range(len(media) - 2, -1, -1):  # interface j | j+1, from the bottom up
        n1, n2 = media[j], media[j + 1]
        c1, c2 = cosines[j], cosines[j + 1]
        rs = (n1 * c1 - n2 * c2) / (n1 * c1 + n2 * c2)
        rp = (n2 * c1 - n1 * c2) / (n2 * c1 + n1 * c2)
        if r_p is None:
            r_p, r_s = rp, rs
            continue
        t = float(stack[j][1])  # the layer j+1 (index j in the stack) below interface j
        phase = np.exp(2j * (2 * np.pi / lam) * n2 * c2 * t)
        r_p = (rp + r_p * phase) / (1 + rp * r_p * phase)
        r_s = (rs + r_s * phase) / (1 + rs * r_s * phase)
    return r_p, r_s


def psi_delta(r_p, r_s) -> tuple[np.ndarray, np.ndarray]:
    """Ψ and Δ in degrees (Δ in the N = n − ik convention, 0 … 360°)."""
    rho = np.asarray(r_p) / np.asarray(r_s)
    return np.degrees(np.arctan(np.abs(rho))), np.degrees(-np.angle(rho)) % 360.0


# --------------------------------------------------------------------------- sample
@dataclass
class Region:
    """A region of the sample: layers (material, thickness nm) on a substrate, its top at `height`.
    A layer whose thickness is None is the *variable* one (e.g. an oxide of unknown thickness): the
    sample gives it per pixel (`Sample.thickness`), the evaluation fits it (inverse ellipsometry);
    `nominal` is its thickness where none is given."""

    name: str
    substrate: str
    layers: list[tuple[str, float | None]] = field(default_factory=list)
    height: float = 0.0  # nm, towards the light
    nominal: float = 0.0
    max_thickness: float = 20.0  # nm, the range of the fit

    @property
    def variable(self) -> int | None:
        return next((k for k, (_, t) in enumerate(self.layers) if t is None), None)

    def stack(self, library=None, thickness: float | None = None):
        t_var = self.nominal if thickness is None else float(thickness)
        return ([(index(m, library), t_var if t is None else float(t)) for m, t in self.layers],
                index(self.substrate, library))

    def describe(self) -> str:
        parts = [f"{m} {'?' if t is None else f'{t:g}'}" for m, t in self.layers]
        return f"{self.name}: {self.substrate}" + (f" + {', '.join(parts)}" if parts else "") + \
            (f" @ {self.height:g}" if self.height else "")


def parse_regions(text: str) -> list[Region]:
    """Regions as text, separated by ";": "name: substrate [+ layer t, layer t] [@ height]", a layer
    thickness "?" for the variable layer, e.g.
    "quartz: quartz; gold: quartz + gold 180, titanium 5 @ 185; silicon: silicon + sio2 ?"."""
    out = []
    for part in str(text or "").split(";"):
        if not part.strip():
            continue
        if ":" not in part:
            raise ModelError(f"region {part.strip()!r}: write name: substrate [+ layers] [@ height]")
        name, rest = (x.strip() for x in part.split(":", 1))
        height = 0.0
        if "@" in rest:
            rest, h = rest.rsplit("@", 1)
            try:
                height = float(h)
            except ValueError:
                raise ModelError(f"region {name}: height {h.strip()!r} is no number") from None
        substrate, _, layer_text = rest.partition("+")
        layers: list[tuple[str, float | None]] = []
        for item in layer_text.split(","):
            bits = item.split()
            if not bits:
                continue
            if len(bits) != 2:
                raise ModelError(f"region {name}: layer {item.strip()!r} – material and thickness (nm or ?)")
            try:
                layers.append((bits[0], None if bits[1] == "?" else float(bits[1])))
            except ValueError:
                raise ModelError(f"region {name}: thickness {bits[1]!r} is no number") from None
        if sum(t is None for _, t in layers) > 1:
            raise ModelError(f"region {name}: one variable layer at most")
        region = Region(name, substrate.strip(), layers, height)
        region.stack()  # the materials exist
        out.append(region)
    if not out:
        raise ModelError("no regions given")
    return out


@dataclass
class Sample:
    """Regions on a grid: `labels` (ny, nx) of region indices, heights (nm), pixel pitch (nm), and
    the thickness (nm) of each region's variable layer per pixel (NaN: the nominal)."""

    regions: list[Region]
    labels: np.ndarray
    heights: np.ndarray
    pitch: float
    thickness: np.ndarray | None = None

    @property
    def extent_mm(self):
        ny, nx = self.labels.shape
        return (-nx * self.pitch / 2e6, nx * self.pitch / 2e6, -ny * self.pitch / 2e6, ny * self.pitch / 2e6)


def gold_bars(points: int = 128, field_um: float = 56.0, period_um: float = 32.0, width_um: float = 16.0,
              gold_nm: float = 180.0, titanium_nm: float = 5.0, roughness_nm: float = 0.0,
              correlation_um: float = 1.0, seed: int = 1) -> Sample:
    """The paper's sample (Section 6): gold bars (Au 180 nm on Ti 5 nm) of 16 µm on quartz glass,
    period 32 µm, along y; an optional random roughness (rms nm, Gaussian correlation)."""
    n = max(int(points), 4)
    pitch = field_um * 1000.0 / n
    x = (np.arange(n) - (n - 1) / 2) * pitch / 1000.0  # µm
    xx = np.broadcast_to(x[None, :], (n, n))
    on_bar = ((xx + width_um / 2) % period_um) < width_um
    labels = on_bar.astype(int)  # 0 quartz, 1 gold bar
    regions = [Region("quartz", "quartz", [], 0.0),
               Region("gold", "quartz", [("gold", gold_nm), ("titanium", titanium_nm)], gold_nm + titanium_nm)]
    heights = np.where(on_bar, regions[1].height, 0.0) + roughness(n, pitch, roughness_nm, correlation_um, seed)
    return Sample(regions, labels, heights, pitch)


def silitec(points: int = 128, field_um: float = 30.0, silicon_share: float = 0.4, oxide_si: tuple = (2.0, 6.0),
            oxide_al: tuple = (2.0, 8.0), step_nm: float = 40.0, roughness_nm: float = 2.0, seed: int = 1) -> Sample:
    """The paper's second sample (Section 7, a Silitec cylinder bore): silicon crystals in an
    aluminium matrix (the paper's equivalent medium), both with native oxides of varying thickness
    (SiO2 on Si, Al2O3 on Al, Table 1), the crystals `step_nm` higher, a polished roughness."""
    n = max(int(points), 8)
    pitch = field_um * 1000.0 / n
    blobs = roughness(n, pitch, 1.0, field_um / 8, seed)
    labels = (blobs > np.quantile(blobs, 1 - silicon_share)).astype(int)  # 1: silicon
    regions = [Region("aluminium", "aluminium", [("al2o3", None)], 0.0, nominal=sum(oxide_al) / 2),
               Region("silicon", "silicon", [("sio2", None)], step_nm, nominal=sum(oxide_si) / 2)]
    smooth = roughness(n, pitch, 1.0, field_um / 5, seed + 1)
    span = (smooth - smooth.min()) / max(np.ptp(smooth), 1e-300)
    thickness = np.where(labels == 1, oxide_si[0] + span * (oxide_si[1] - oxide_si[0]),
                         oxide_al[0] + span * (oxide_al[1] - oxide_al[0]))
    heights = np.where(labels == 1, step_nm, 0.0) + roughness(n, pitch, roughness_nm, 1.0, seed + 2)
    return Sample(regions, labels, heights, pitch, thickness)


def from_files(regions: list[Region], labels, heights=None, thickness=None, pitch_um: float = 0.5) -> Sample:
    """A sample from maps: region indices (ints), heights (nm; default the regions' heights) and
    thickness of the variable layers (nm)."""
    lab = np.asarray(labels).astype(int)
    if lab.ndim != 2:
        raise ModelError("the material map must be a 2D grid of region indices")
    if lab.min() < 0 or lab.max() >= len(regions):
        raise ModelError(f"the material map has indices {lab.min()} … {lab.max()} for {len(regions)} regions")
    h = np.array([r.height for r in regions])[lab] if heights is None else np.asarray(heights, dtype=float)
    t = None if thickness is None else np.asarray(thickness, dtype=float)
    for name, a in (("height", h), ("thickness", t)):
        if a is not None and a.shape != lab.shape:
            raise ModelError(f"the {name} map {a.shape} does not fit the material map {lab.shape}")
    return Sample(regions, lab, h, pitch_um * 1000.0, t)


def uniform(region: Region, points: int = 32, field_um: float = 10.0) -> Sample:
    n = max(int(points), 4)
    return Sample([region], np.zeros((n, n), dtype=int), np.full((n, n), region.height), field_um * 1000.0 / n)


def roughness(n: int, pitch_nm: float, rms_nm: float, correlation_um: float, seed: int) -> np.ndarray:
    if rms_nm <= 0:
        return np.zeros((n, n))
    rng = np.random.default_rng(seed)
    noise = rng.normal(size=(n, n))
    f = np.fft.fftfreq(n, d=pitch_nm / 1000.0)
    fx, fy = np.meshgrid(f, f)
    shaped = np.real(np.fft.ifft2(np.fft.fft2(noise) * np.exp(-(np.pi * correlation_um) ** 2 * (fx ** 2 + fy ** 2) / 2)))
    return shaped / max(shaped.std(), 1e-300) * rms_nm


def slopes(heights: np.ndarray, pitch_nm: float) -> tuple[np.ndarray, np.ndarray]:
    gy, gx = np.gradient(heights, pitch_nm, pitch_nm)
    return gx, gy


# --------------------------------------------------------------------------- instrument
@dataclass
class Instrument:
    """Oblique illumination and the interferometer."""

    angle_deg: float = 47.5  # global angle of incidence φ0
    wavelength_nm: float = 455.0  # centre of the source spectrum
    bandwidth_nm: float = 20.0  # FWHM (Gaussian)
    source_radius: float = 0.05  # radius of the source disc in direction sines (D_c / 2f)
    na: float = 0.95
    wavelengths: int = 9  # samples of the spectrum
    directions: int = 6  # rings of the source disc
    d_p: complex = 1.0  # p factor of beam splitter, objectives and reference (paper's D)
    d_s: complex = 1.0
    #: the objectives (identical in both arms of the Linnik), per direction of `directions_of`:
    #: (t_p, t_s) – the double pass's field factor for p (radial) and s (tangential), e.g. from an
    #: objective's Jones pupil (`objective_factors`); they act on both arms, so the interference
    #: carries their product (|J|⁴ for one objective passed twice in each arm)
    per_direction: tuple | None = None

    def factors(self, count: int) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
        """(d_p, d_s) of the sample arm and (t_p, t_s) of the objectives per direction."""
        dp = np.full(count, complex(self.d_p))
        ds = np.full(count, complex(self.d_s))
        tp = np.ones(count, dtype=complex)
        ts = np.ones(count, dtype=complex)
        if self.per_direction is not None:
            tp = np.asarray(self.per_direction[0], dtype=complex)
            ts = np.asarray(self.per_direction[1], dtype=complex)
            if tp.shape != (count,) or ts.shape != (count,):
                raise ModelError("the objective's factors do not fit the illumination's directions")
        return dp * tp, ds * ts, tp, ts

    def spectrum(self):
        """(wavelengths nm, weights) – Gaussian, sampled ±2 FWHM equidistant in wavenumber."""
        if self.bandwidth_nm <= 0 or self.wavelengths < 2:
            return np.array([self.wavelength_nm]), np.array([1.0])
        sig = 1 / self.wavelength_nm
        dsig = self.bandwidth_nm / self.wavelength_nm ** 2
        s = sig + np.linspace(-2, 2, self.wavelengths) * dsig
        lam = 1 / s
        w = np.exp(-4 * np.log(2) * ((lam - self.wavelength_nm) / self.bandwidth_nm) ** 2)
        return lam, w / w.sum()

    def directions_of(self) -> tuple[np.ndarray, np.ndarray]:
        """Unit vectors (n, 3) of the illumination (towards +z) over the source disc, equal areas."""
        u0 = np.sin(np.radians(self.angle_deg))
        pts = [(u0, 0.0)]
        rings = max(int(self.directions), 0)
        for k in range(1, rings + 1):
            r = self.source_radius * k / rings
            m = 6 * k
            for j in range(m):
                a = 2 * np.pi * (j + 0.5 * (k % 2)) / m
                pts.append((u0 + r * np.cos(a), r * np.sin(a)))
        u = np.array(pts)
        u = u[np.hypot(u[:, 0], u[:, 1]) <= self.na]
        if not len(u):
            raise ModelError("the illumination lies outside the aperture (angle above asin NA)")
        cz = np.sqrt(1 - (u ** 2).sum(axis=1))
        weights = np.ones(len(u))
        return np.stack([u[:, 0], u[:, 1], cz], axis=1), weights / weights.sum()


# --------------------------------------------------------------------------- response tables
@dataclass
class Table:
    """The interference of one region and one polariser over Δz = z − h and the local slope:
    Γ[gy, gx, Δz] (complex) and the backgrounds of sample and reference arm;
    I = DC_ref + |f|² DC_obj + 2 Re(f Γ), f a factor of the sample's reflection per pixel (a variable
    layer's thickness, `scan`)."""

    dz: np.ndarray  # nm
    gx: np.ndarray
    gy: np.ndarray
    gamma: np.ndarray
    dc_obj: np.ndarray
    dc_ref: np.ndarray

    def at(self, dz: np.ndarray, gx: np.ndarray, gy: np.ndarray, factor=None) -> np.ndarray:
        """I at Δz for the slopes: linear in Δz and bilinear between the slope nodes (clipped to
        them); the background alone outside the Δz range."""
        def axis(nodes, g):
            if len(nodes) < 2:
                z0 = np.zeros_like(g, dtype=int)
                return z0, z0, np.zeros_like(g, dtype=float)
            f = (np.clip(g, nodes[0], nodes[-1]) - nodes[0]) / (nodes[1] - nodes[0])
            j = np.clip(np.floor(f).astype(int), 0, len(nodes) - 2)
            return j, j + 1, f - j
        x0, x1, tx = axis(self.gx, np.asarray(gx, dtype=float))
        y0, y1, ty = axis(self.gy, np.asarray(gy, dtype=float))
        f = (dz - self.dz[0]) / (self.dz[1] - self.dz[0])
        i = np.clip(np.floor(f).astype(int), 0, len(self.dz) - 2)
        t = np.clip(f - i, 0.0, 1.0)

        fac = np.ones_like(f, dtype=complex) if factor is None else np.asarray(factor, dtype=complex)

        def bil(a):
            return (a[y0, x0] * (1 - tx) * (1 - ty) + a[y0, x1] * tx * (1 - ty)
                    + a[y1, x0] * (1 - tx) * ty + a[y1, x1] * tx * ty)

        def node(jy, jx):
            return self.gamma[jy, jx, i] * (1 - t) + self.gamma[jy, jx, i + 1] * t
        g = (node(y0, x0) * (1 - tx) * (1 - ty) + node(y0, x1) * tx * (1 - ty)
             + node(y1, x0) * (1 - tx) * ty + node(y1, x1) * tx * ty)
        dc = bil(self.dc_ref) + np.abs(fac) ** 2 * bil(self.dc_obj)
        inside = (f >= 0) & (f <= len(self.dz) - 1)
        return dc + np.where(inside, 2 * np.real(fac * g), 0.0)


def amplitudes(region: Region, instrument: Instrument, polariser: str, gx: float = 0.0, gy: float = 0.0,
               library=None):
    """Per direction and wavelength: the complex amplitude A of the sample arm through the polariser
    (with the instrument's d_p, d_s), cos θ of the direction, and the weights. Lost directions: 0."""
    dirs, wd = instrument.directions_of()
    lam, wl = instrument.spectrum()
    stack, substrate = region.stack(library)
    normal = np.array([-gx, -gy, 1.0]) / np.sqrt(1 + gx * gx + gy * gy)  # surface z = h(x, y), towards +z
    cos_loc = np.abs(dirs @ normal)
    # azimuth of the local plane of incidence (the part of the direction across the normal)
    tang = dirs - (dirs @ normal)[:, None] * normal[None, :]
    psi = np.arctan2(tang[:, 1], tang[:, 0])
    r_p, r_s = fresnel(stack, substrate, cos_loc[:, None], lam[None, :])
    c2, s2 = np.cos(psi)[:, None] ** 2, np.sin(psi)[:, None] ** 2
    dp, ds, tp, ts = instrument.factors(len(dirs))
    dp, ds, tp, ts = dp[:, None], ds[:, None], tp[:, None], ts[:, None]
    if polariser == "p":
        a = dp * r_p * c2 + ds * r_s * s2
    elif polariser == "s":
        a = dp * r_p * s2 + ds * r_s * c2
    else:
        raise ModelError(f"polariser {polariser!r}: p or s")
    reflected = dirs - 2 * (dirs @ normal)[:, None] * normal[None, :]
    back = np.hypot(reflected[:, 0], reflected[:, 1]) <= instrument.na  # collected by the objective
    a = np.where(back[:, None], a, 0.0)
    # the reference: an ideal mirror (r_p = +1, r_s = −1) under the direction's own azimuth
    psi0 = np.arctan2(dirs[:, 1], dirs[:, 0])
    c0, s0 = np.cos(psi0)[:, None] ** 2, np.sin(psi0)[:, None] ** 2
    ones = np.ones_like(lam)[None, :]
    if polariser == "p":
        a_ref = (tp * c0 - ts * s0) * ones
    else:
        a_ref = (tp * s0 - ts * c0) * ones
    return a, a_ref, dirs[:, 2], wd[:, None] * wl[None, :], lam


def table(region: Region, instrument: Instrument, polariser: str, dz: np.ndarray, gx_nodes, gy_nodes,
          library=None) -> Table:
    """The response table of a region (see `Table`); the reference arm is an ideal mirror."""
    gx_nodes, gy_nodes = np.atleast_1d(gx_nodes), np.atleast_1d(gy_nodes)
    gamma = np.zeros((len(gy_nodes), len(gx_nodes), len(dz)), dtype=complex)
    dc_obj = np.zeros((len(gy_nodes), len(gx_nodes)))
    dc_ref = np.zeros((len(gy_nodes), len(gx_nodes)))
    for jy, gy in enumerate(gy_nodes):
        for jx, gx in enumerate(gx_nodes):
            a, a_ref, cz, w, lam = amplitudes(region, instrument, polariser, float(gx), float(gy), library)
            k = 2 * np.pi / lam  # 1/nm
            carrier = 2 * k[None, :] * cz[:, None]  # (dirs, wl)
            coeff = (w * a * np.conj(a_ref)).reshape(-1)
            gamma[jy, jx] = np.exp(1j * np.outer(dz, carrier.reshape(-1))) @ coeff
            dc_obj[jy, jx] = float((w * np.abs(a) ** 2).sum())
            dc_ref[jy, jx] = float((w * np.abs(a_ref) ** 2).sum())
    return Table(np.asarray(dz, dtype=float), gx_nodes, gy_nodes, gamma, dc_obj, dc_ref)


def thickness_factor(region: Region, instrument: Instrument, polariser: str, thickness: np.ndarray,
                     library=None) -> np.ndarray:
    """Per pixel: the sample's reflection for `polariser` with the variable layer at `thickness`
    over that at the region's nominal thickness, at φ0 and the centre wavelength (the thin layer
    changes amplitude and phase; the envelope hardly)."""
    cos0 = np.array([np.cos(np.radians(instrument.angle_deg))])
    lam = np.array([instrument.wavelength_nm])
    grid = np.linspace(0.0, max(float(np.nanmax(thickness)), region.max_thickness), 801)

    def refl(t):
        rp, rs = fresnel(*region.stack(library, t), cos0, lam)
        return complex((rp if polariser == "p" else rs)[0])
    nominal = refl(region.nominal)
    values = np.array([refl(t) for t in grid]) / nominal
    t = np.where(np.isfinite(thickness), thickness, region.nominal)
    return np.interp(t, grid, values.real) + 1j * np.interp(t, grid, values.imag)


def scan(sample: Sample, instrument: Instrument, polariser: str, z: np.ndarray, library=None,
         slope_max: float = 0.15, slope_nodes: int = 13) -> np.ndarray:
    """Frames (n, ny, nx) of one polariser at the sample positions z (nm; the sample moves by z
    along its normal, away from the objective)."""
    gx, gy = slopes(sample.heights, sample.pitch)
    nodes = np.linspace(-slope_max, slope_max, slope_nodes) if slope_nodes > 1 else np.array([0.0])
    span = float(np.ptp(z)) + float(np.ptp(sample.heights)) + 10.0
    lam_min = float(instrument.spectrum()[0].min())
    dz = np.arange(-span, span + lam_min / 40, lam_min / 40)
    frames = np.zeros((len(z), *sample.labels.shape))
    for idx, region in enumerate(sample.regions):
        mask = sample.labels == idx
        if not mask.any():
            continue
        use_x = nodes if np.abs(gx[mask]).max() > 1e-12 else np.array([0.0])
        use_y = nodes if np.abs(gy[mask]).max() > 1e-12 else np.array([0.0])
        tab = table(region, instrument, polariser, dz, use_x, use_y, library)
        h = sample.heights[mask]
        factor = None
        if region.variable is not None and sample.thickness is not None:
            factor = thickness_factor(region, instrument, polariser, sample.thickness[mask], library)
        for k, zk in enumerate(z):
            # the path of a point at height h changes by 2 (z − h) cos θ when the sample moves by z
            frames[k][mask] = tab.at(zk - h, gx[mask], gy[mask], factor)
    return frames


# --------------------------------------------------------------------------- the objective
def objective_factors(system_file: str, instrument: Instrument, catalogs=(), grid: int = 33):
    """(t_p, t_s) per illumination direction from an objective's Raytatouille system (pinhole side
    → sample, e.g. de10316415_objektiv.rtt.json) at the centre wavelength: its Jones pupil along
    the pupil's x axis gives the radial (p) and tangential (s) transmission J_rad(ρ), J_tan(ρ) of
    one pass; a direction of sine u meets the pupil at ρ = u / NA (aplanatic) and returns at −ρ,
    so the double pass is J_rad(ρ)², J_tan(ρ)². The common phase (the wavefront) is the same in
    both arms of the Linnik and left out; cross-polarisation is neglected."""
    import json
    from pathlib import Path

    try:
        import raytatouille as rt
    except ImportError:
        raise ModelError("the objective's factors need raytatouille") from None
    path = Path(system_file)
    try:
        system = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise ModelError(f"cannot read the objective {system_file}: {e}") from None
    system["wavelengths"] = [{"um": instrument.wavelength_nm / 1000, "reference": True}]
    lib = rt.MaterialLibrary()
    for c in list(catalogs) or sorted(str(p) for p in path.resolve().parent.glob("*.agf")):
        lib.add_catalog(str(c))
    try:
        cs = rt.compile(rt.System.from_json(json.dumps(system)), lib)
        jp = rt.analysis.jones_pupil(cs, rays=f"grid:{int(grid)}", aiming=rt.trace.Aiming.PARAXIAL)
    except Exception as e:  # noqa: BLE001 - raytatouille's errors, named
        raise ModelError(f"the objective's Jones pupil: {e}") from None
    px, py, j = np.asarray(jp.px), np.asarray(jp.py), np.asarray(jp.j)
    axis = (np.asarray(jp.status) == 0) & (np.abs(py) < 0.5 / grid) & (px >= -1e-9)
    order = np.argsort(px[axis])
    rho = px[axis][order]
    j_rad = j[axis][order, 0, 0]
    j_tan = j[axis][order, 1, 1]
    common = np.exp(-1j * np.angle(j_tan))  # the wavefront, the same for p and s
    dirs, _ = instrument.directions_of()
    r = np.clip(np.hypot(dirs[:, 0], dirs[:, 1]) / instrument.na, 0.0, rho.max())

    def at(values):
        return np.interp(r, rho, values.real) + 1j * np.interp(r, rho, values.imag)
    one_rad, one_tan = at(j_rad * common), at(j_tan * common)
    return one_rad ** 2, one_tan ** 2

