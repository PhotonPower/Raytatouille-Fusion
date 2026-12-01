"""The objective of a point-scanning confocal microscope: its pupil from a Raytatouille system, the
axial response of a tilted plane mirror (pupil model) and the double pass over a real topography
(ray model).

Both models describe an ideal point pinhole in the scalar Debye approximation. Rays start at the
pinhole (the object point of the system, on axis) and are sampled in equal areas of the entrance
pupil, so every ray carries the same power. For an aplanatic objective the focused field is then
the plain sum of the rays' plane waves, and the amplitude the pinhole receives back is the
coherent sum of the returning rays (each weighted with the square root of its transmission):

    U = Σ_i √(T_i T_r(i)) · exp(i k [W_i + W_r(i) + δ (cos θ_i + cos θ'_i)]) / N.

- **Pupil model** (`Objective.response`): one forward trace gives for every pupil cell the
  direction at the sample, the transmission T and the wavefront W (relative to the best focus). A
  plane mirror at defocus δ, tilted by the slope g, reflects ray i into the direction d'; it
  returns through the pupil cell r(i) whose forward direction is −d' (lost when there is none).
  The table R(δ, g) is computed once; a topography is then imaged pixel by pixel from its local
  height and slope (`cf_signal.scan_local`) – seconds for a field, the lateral resolution only
  approximated (each pixel sees a plane).
- **Ray model** (`Objective.double_pass`): the sample with its topography (a grid sag, shifted
  under the focus for each scan point) is put into the system as a mirror, and every ray is traced
  to it and back to the pinhole plane; its plane wave is evaluated at the pinhole. Slopes,
  curvature and edges within the focal spot are in; a ray that misses comes back with nothing.
  About 30 ms per scan point and z position.

The pupil model assumes that the way back sees the wavefront of the way there: a defocused or
tilted mirror sends a ray back through other zones of the objective, which only a well-corrected
objective forgives (Maréchal: wavefront rms below λ/14, `Objective.wavefront_rms`). For the
Zeiss 100×/0.95 (0.017 λ) both models agree for a plane mirror; for an aberrated single lens they
do not – use the ray model there. A lens that is corrected but violates the sine condition (coma)
keeps the main lobe and its peak, but the side lobes differ by some per cent of the peak. The ray model needs elements whose optical path is the same both
ways: Raytatouille's ideal lens is exact only in its design direction. Lengths in mm.
"""

from __future__ import annotations

import base64
import copy
import json
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np


class OpticsError(ValueError):
    """An objective that cannot be used, with a message for the user."""


def _rt():
    try:
        import raytatouille as rt
    except ImportError:
        raise OpticsError("the confocal plugin needs raytatouille in the plugin environment") from None
    return rt


@dataclass
class Objective:
    """The forward trace of an objective on axis and what the models need of it."""

    system: dict
    catalogs: list[str]
    wavelength_um: float
    zf: float  # z of the best focus (mm, global)
    pinhole: np.ndarray  # the object point (mm, global)
    k: float  # 2π/λ (1/mm)
    ux: np.ndarray
    uy: np.ndarray
    uz: np.ndarray  # direction cosines at the sample
    W: np.ndarray  # wavefront relative to the best focus (mm)
    T: np.ndarray  # transmission of the single pass
    na: float
    grid: int
    count: int  # rays started (the ones lost in the objective count as lost power)
    _interp: object = field(default=None, repr=False)
    _single: object = field(default=None, repr=False)

    # ------------------------------------------------------------------ portable form (port data)
    def to_dict(self) -> dict:
        return {"system": json.dumps(self.system), "catalogs": list(self.catalogs),
                "wavelength_um": self.wavelength_um, "zf": self.zf, "pinhole": np.asarray(self.pinhole),
                "ux": self.ux, "uy": self.uy, "uz": self.uz, "W": self.W, "T": self.T, "na": self.na,
                "grid": self.grid, "count": self.count}

    @staticmethod
    def from_dict(d: dict) -> Objective:
        try:
            return Objective(json.loads(d["system"]), list(d["catalogs"]), float(d["wavelength_um"]),
                             float(d["zf"]), np.asarray(d["pinhole"], dtype=float),
                             2 * np.pi / (float(d["wavelength_um"]) * 1e-3),
                             *(np.asarray(d[k], dtype=float) for k in ("ux", "uy", "uz", "W", "T")),
                             float(d["na"]), int(d["grid"]), int(d["count"]))
        except (KeyError, TypeError, ValueError) as e:
            raise OpticsError(f"not an objective of the confocal plugin ({e})") from None

    @property
    def wavefront_rms(self) -> float:
        """Wavefront error of the single pass at the best focus, in waves (rms over the rays)."""
        return float(np.std(self.W) / (self.wavelength_um * 1e-3))

    @property
    def fwhm(self) -> float:
        """Axial FWHM of the plane-mirror response (mm), from the table (searched over ±4 times the
        Debye estimate 0.45 λ / (1 − cos θ))."""
        lam = self.wavelength_um * 1e-3
        guess = 0.45 * lam / max(1.0 - np.sqrt(1.0 - min(self.na, 0.999) ** 2), 1e-6)
        dz = np.linspace(-4, 4, 1601) * guess
        r = self.response(dz, [0.0])[0]
        above = dz[r >= 0.5 * r.max()]
        return float(above.max() - above.min())

    # ------------------------------------------------------------------ pupil model
    def _back(self, g: float) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        """For a mirror of slope g along x: (W, T of the return cell, cos θ' of the return) per ray;
        NaN where the reflected ray misses the pupil."""
        from scipy.interpolate import LinearNDInterpolator

        if self._interp is None:
            pts = np.stack([self.ux, self.uy], axis=1)
            self._interp = LinearNDInterpolator(pts, np.stack([self.W, self.T], axis=1), fill_value=np.nan)
        n = np.array([g, 0.0, -1.0]) / np.sqrt(1.0 + g * g)  # normal of the surface towards the objective
        d = np.stack([self.ux, self.uy, self.uz], axis=1)
        r = d - 2.0 * (d @ n)[:, None] * n[None, :]  # reflected, travelling back (−z)
        wt = self._interp(-r[:, 0], -r[:, 1])  # the forward cell with direction −r
        wt[r[:, 2] >= 0] = np.nan  # reflected away from the objective: lost
        return wt[:, 0], wt[:, 1], -r[:, 2]

    def response(self, deltas, slopes) -> np.ndarray:
        """R[slope, delta]: the power at the pinhole (relative to the source) for a plane mirror at
        defocus δ (mm, from the best focus) with the slope |∇z| (tan of its tilt)."""
        deltas = np.asarray(deltas, dtype=float)
        out = np.zeros((len(slopes), deltas.size))
        for j, g in enumerate(slopes):
            w_r, t_r, c_r = self._back(float(g))
            ok = np.isfinite(w_r)
            if not ok.any():
                continue
            amp = np.sqrt(self.T[ok] * t_r[ok])
            phase0 = self.k * (self.W[ok] + w_r[ok])
            cz = self.uz[ok] + c_r[ok]
            u = (amp[None, :] * np.exp(1j * (phase0[None, :] + self.k * np.outer(deltas, cz)))).sum(axis=1)
            out[j] = np.abs(u / self.count) ** 2
        return out

    # ------------------------------------------------------------------ ray model
    def double_system(self, delta: float, sag_term: dict | None = None, aperture: float = 0.0) -> dict:
        """The system of the double pass: the objective, the sample (a mirror at the best focus + δ,
        with `sag_term` – a Raytatouille grid sag – if given) and the pinhole plane."""
        d = copy.deepcopy(self.system)
        if sag_term is not None and _version(d.get("schema_version", "0")) < (0, 11):
            d["schema_version"] = "0.11.0"  # grid sag (Raytatouille ADR 0051)
        kids = d["root"]["children"]
        events = [dict(e) for e in d["paths"][0]["events"]]
        last = str(events[-1].get("surface"))
        # the image surface of the single pass is replaced by the sample
        for k, child in enumerate(kids):
            if any(str(s.get("id")) == last for s in child.get("surfaces", [])):
                kids.pop(k)
                break
        radius = aperture or 0.5
        surf = {"id": "CF_SAMPLE", "aperture": {"type": "circular", "radius": radius},
                "interaction": {"type": "ideal_mirror"}}
        if sag_term is not None:
            surf["shape"] = {"base": {"type": "plane"}, "terms": [sag_term]}
        kids.append({"type": "mirror", "name": "sample", "pose": {"position": [0.0, 0.0, self.zf + delta]},
                     "surfaces": [surf]})
        kids.append({"type": "detector", "name": "pinhole",
                     "pose": {"position": [float(self.pinhole[0]), float(self.pinhole[1]), float(self.pinhole[2])]},
                     "surfaces": [{"id": "CF_PINHOLE", "aperture": {"type": "circular", "radius": 50.0}}]})
        forward = events[:-1]
        d["paths"] = [{"name": "confocal", "events": forward + [{"surface": "CF_SAMPLE", "kind": "reflect"}]
                       + [dict(e) for e in reversed(forward)] + [{"surface": "CF_PINHOLE"}]}]
        return d

    def start_rays(self):
        """The rays from the pinhole, aimed through the objective of the single pass."""
        rt = _rt()
        if self._single is None:
            self._single = rt.compile(rt.System.from_json(json.dumps(self.system)), _library(self.catalogs))
        return _start_rays(rt, self._single, self.grid)

    def double_pass(self, delta: float, sag_term: dict | None = None) -> float:
        """The power at the pinhole for the sample at the best focus + δ (ray model)."""
        rt = _rt()
        cs = rt.compile(rt.System.from_json(json.dumps(self.double_system(delta, sag_term))), _library(self.catalogs))
        rays = self.start_rays()  # aimed in the single pass: a grid sag has no paraxial model
        rt.trace.trace(cs, rays)
        ok = rays.status == rt.trace.RayStatus.ALIVE
        if not ok.any():
            return 0.0
        p = np.stack([rays.pos_x, rays.pos_y, rays.pos_z], axis=1)[ok]
        d = np.stack([rays.dir_x, rays.dir_y, rays.dir_z], axis=1)[ok]
        phase = rays.opl[ok] + ((self.pinhole[None, :] - p) * d).sum(axis=1)
        phase -= phase.mean()
        u = (np.sqrt(rays.weight[ok]) * np.exp(1j * self.k * phase)).sum() / rays.size
        return float(abs(u) ** 2)


def _version(text: str) -> tuple[int, ...]:
    try:
        return tuple(int(x) for x in str(text).split(".")[:3])
    except ValueError:
        return (0,)


def _library(catalogs):
    """A material library of glass catalogues: file paths, or catalogues held by the workflow
    ({"name", "file", "base64"}, as `read_catalog` gives them and RTT-Fusion's `graph.embedded`
    stores a source's catalogues)."""
    rt = _rt()
    lib = rt.MaterialLibrary()
    for c in catalogs:
        try:
            if isinstance(c, dict):
                lib.add_catalog_text(base64.b64decode(str(c["base64"])), str(c["name"]),
                                     source=str(c.get("file") or c["name"]))
            else:
                lib.add_catalog(str(c))
        except Exception as e:  # noqa: BLE001 - name the file
            name = c.get("file") or c.get("name") if isinstance(c, dict) else c
            raise OpticsError(f"glass catalogue {name}: {e}") from None
    return lib


def read_catalog(path: str) -> dict:
    """A glass catalogue file as the workflow holds it: {"name", "file", "base64"}; the name is the
    one Raytatouille gives the file (its stem in capitals)."""
    p = Path(path)
    return {"name": p.stem.upper(), "file": p.name, "base64": base64.b64encode(p.read_bytes()).decode("ascii")}


def _start_rays(rt, cs, grid: int):
    return rt.trace.make_rays(cs, rt.trace.GridPupil(n=int(grid)), fields=[0], wavelength=0,
                              aiming=rt.trace.Aiming.PARAXIAL)


def catalogs_next_to(path: str) -> list[str]:
    """The glass catalogues (.agf) in the folder of a system file."""
    return sorted(str(p) for p in Path(path).resolve().parent.glob("*.agf"))


def load(system: dict | str, catalogs=(), wavelength_nm: float = 0.0, grid: int = 41) -> Objective:
    """The objective of a Raytatouille system that images a point on axis (the pinhole, its object)
    into its image plane (the sample), e.g. DE 103 16 415 A1 "nur Objektiv, rückwärts": its first
    path, at `wavelength_nm` (0: the reference wavelength), sampled on a grid × grid pupil."""
    rt = _rt()
    if isinstance(system, str):
        path = system
        try:
            system = json.loads(Path(path).read_text(encoding="utf-8"))
        except (OSError, ValueError) as e:
            raise OpticsError(f"cannot read the objective {path}: {e}") from None
        catalogs = list(catalogs) or catalogs_next_to(path)
    system = copy.deepcopy(system)
    if not system.get("paths"):
        raise OpticsError("the objective's system has no path")
    entries = system.get("wavelengths") or []
    if wavelength_nm and wavelength_nm > 0:
        lam = float(wavelength_nm) / 1000
    else:
        ref = next((e for e in entries if e.get("reference")), entries[0] if entries else None)
        if ref is None:
            raise OpticsError("the objective's system has no wavelength")
        lam = float(ref["um"])
    system["wavelengths"] = [{"um": lam, "reference": True}]
    system["paths"] = system["paths"][:1]
    try:
        cs = rt.compile(rt.System.from_json(json.dumps(system)), _library(catalogs))
        rays = _start_rays(rt, cs, grid)
    except Exception as e:  # noqa: BLE001 - raytatouille's compile and aiming errors
        raise OpticsError(f"the objective cannot be traced: {e}") from None
    pinhole = np.array([float(rays.pos_x[0]), float(rays.pos_y[0]), float(rays.pos_z[0])])
    rt.trace.trace(cs, rays)
    ok = rays.status == rt.trace.RayStatus.ALIVE
    if ok.sum() < 20:
        raise OpticsError(f"only {int(ok.sum())} of {rays.size} rays pass the objective")
    p = np.stack([rays.pos_x, rays.pos_y, rays.pos_z], axis=1)[ok]
    d = np.stack([rays.dir_x, rays.dir_y, rays.dir_z], axis=1)[ok]
    opl, weight = rays.opl[ok], rays.weight[ok]
    k = 2 * np.pi / (lam * 1e-3)

    def strehl(z: float) -> float:
        ph = opl + ((np.array([0.0, 0.0, z]) - p) * d).sum(axis=1)
        return float(abs(np.exp(1j * k * (ph - ph.mean())).sum()))

    # the best focus near the image plane: coarse, then fine
    z0 = float(np.median(p[:, 2]))
    span = 400 * lam * 1e-3  # spherical aberration may move the best focus far from the image plane
    for _ in range(4):
        zs = np.linspace(z0 - span, z0 + span, 81)
        z0 = float(zs[int(np.argmax([strehl(z) for z in zs]))])
        span /= 20
    phase = opl + ((np.array([0.0, 0.0, z0]) - p) * d).sum(axis=1)
    W = phase - phase.mean()
    na = float(np.hypot(d[:, 0], d[:, 1]).max())
    return Objective(system, [c if isinstance(c, dict) else str(c) for c in catalogs], lam, z0, pinhole, k, d[:, 0], d[:, 1], d[:, 2],
                     W, weight, na, int(grid), int(rays.size))
