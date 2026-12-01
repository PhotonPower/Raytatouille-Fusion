"""Blocks of the confocal plugin for the node workflow (ADR 0010):

- `confocal.objective`: an objective from a Raytatouille system (e.g. DE 103 16 415 A1, "nur
  Objektiv, rückwärts") → its pupil for the models (port data: a dict of arrays),
- `confocal.scan`: a z-scan of a topography → the confocal signal over z (a `meta.MetaResult` of
  images, as a sweep gives it) and the topography on the scan's grid (`height_map`, for the
  comparison); model `local` (pupil model, the whole field) or `rays` (double pass, one line),
- `confocal.height_map`: the scan → the heights (`height_map`) and the peak signal (an image).

The comparison with the topography is the white-light plugin's `kli.compare` (any height map).
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import numpy as np

import cf_optics as co
import cf_signal as cs

OBJECTIVE = "confocal.objective"
SCAN = "confocal.scan"
HEIGHT_MAP = "confocal.height_map"
TYPES = (OBJECTIVE, SCAN, HEIGHT_MAP)


class BlockError(ValueError):
    """A block that cannot be evaluated, with a message for the user."""


def available() -> bool:
    try:
        import raytatouille  # noqa: F401
        from rtt_fusion.graph.heightmap import HeightMap  # noqa: F401
        from rtt_fusion.graph.model import DATA_TYPES
    except ImportError:
        return False
    return "height_map" in DATA_TYPES


def _first(value):
    if isinstance(value, list):
        return value[0] if value else None
    return value


class _Memo:
    def __init__(self) -> None:
        self.store: dict[str, object] = {}

    def get(self, key, make):
        if key not in self.store:
            if len(self.store) > 4:
                self.store.pop(next(iter(self.store)))
            self.store[key] = make()
        return self.store[key]


_MEMO = _Memo()


def _key(*parts) -> str:
    h = hashlib.sha1()
    for p in parts:
        if isinstance(p, np.ndarray):
            h.update(np.ascontiguousarray(p).tobytes())
        else:
            h.update(json.dumps(p, sort_keys=True, default=str).encode())
    return h.hexdigest()


# --------------------------------------------------------------------------- objective
def objective(params: dict) -> co.Objective:
    """The objective of a confocal.objective block: the system file it names, else the copy the
    workflow holds (`system_data`, `catalog_data` – Set up confocal scan stores them, so that the
    document computes without further files)."""
    path = str(params.get("file", "") or "").strip()
    wavelength, grid = float(params.get("wavelength", 0.0) or 0.0), int(params.get("grid", 81))
    if not path:
        held = params.get("system_data")
        if isinstance(held, str) and held.strip():
            held = json.loads(held)
        if not held:
            raise BlockError("choose the objective: a Raytatouille system (.rtt.json) that images the pinhole into "
                             "the sample plane, e.g. de10316415_objektiv.rtt.json")
        catalogs = [dict(c) for c in params.get("catalog_data") or []]
        key = _key("objective held", held, catalogs, wavelength, grid)
        try:
            return _MEMO.get(key, lambda: co.load(held, catalogs, wavelength, grid))
        except co.OpticsError as e:
            raise BlockError(str(e)) from None
    catalogs = [str(c) for c in params.get("catalogs") or [] if str(c).strip()] or co.catalogs_next_to(path)
    try:
        stamp = Path(path).stat().st_mtime
    except OSError:
        raise BlockError(f"no objective file {path}") from None
    key = _key("objective", path, stamp, catalogs, params.get("wavelength", 0.0), params.get("grid", 81))
    try:
        return _MEMO.get(key, lambda: co.load(path, catalogs, float(params.get("wavelength", 0.0) or 0.0),
                                              int(params.get("grid", 81))))
    except co.OpticsError as e:
        raise BlockError(str(e)) from None


def _evaluate_objective(ctx, node, socket, inputs):
    obj = objective(dict(node.params))
    if isinstance(getattr(ctx, "log", None), list):
        ctx.log.append(f"{node.name or node.id}: NA {obj.na:.4f}, λ {obj.wavelength_um * 1000:.1f} nm, axial FWHM "
                       f"{obj.fwhm * 1e6:.0f} nm (plane mirror, ideal pinhole), wavefront {obj.wavefront_rms:.3f} λ rms")
        if obj.wavefront_rms > 1 / 14:
            ctx.log.append(f"warning: {node.name or node.id}: the wavefront error is above λ/14 – the pupil model "
                           "(model local) assumes a well-corrected objective; use the ray model")
    return obj.to_dict()


# --------------------------------------------------------------------------- scan
def topography_of(params: dict, inputs: dict):
    """(heights towards the light mm, extent mm) from the input or the block's parameters."""
    given = _first(inputs.get("sample", inputs.get("topography")))  # "topography" before #216
    if given is not None:
        return np.asarray(given.heights, dtype=float), tuple(given.extent)
    shape = str(params.get("shape", "bump_and_groove"))
    try:
        if shape == "grid":
            text = str(params.get("grid", "") or "")
            if not text.strip():
                raise BlockError("shape grid: no grid sag stored (Set up confocal scan takes the workflow's sample)")
            return cs.topography("grid", grid=json.loads(text))
        if shape == "file":
            path = str(params.get("file", "") or "").strip()
            if not path:
                raise BlockError("shape file: choose the topography file (heights in nm)")
            h = np.load(path) if path.lower().endswith(".npy") else np.loadtxt(path, ndmin=2)
            return cs.topography("file", heights_nm=h, pitch_um=float(params.get("pitch", 0.5)))
        return cs.topography(shape, int(params.get("points", 121)), float(params.get("size", 60.0)),
                             height_nm=float(params.get("height", 200.0)), width_um=float(params.get("width", 4.0)),
                             depth_nm=float(params.get("depth", 100.0)), groove_um=float(params.get("groove", 3.0)),
                             slope=float(params.get("slope", 0.0)), bump_x_um=float(params.get("bump_x", 4.0)),
                             groove_x_um=float(params.get("groove_x", -5.0)))
    except (cs.SignalError, OSError, ValueError, KeyError) as e:
        raise BlockError(f"topography: {e}") from None


def scan(params: dict, obj: co.Objective, heights: np.ndarray, extent, report=None):
    """(MetaResult over z of signal images, HeightMap of the topography on the scan grid)."""
    from rtt_fusion.graph.heightmap import HeightMap
    from rtt_fusion.graph.imaging import Image
    from rtt_fusion.graph.meta import MetaResult

    fwhm = obj.fwhm
    deltas = cs.auto_deltas(heights, fwhm, float(params.get("step", 0.0)) * 1e-6,
                            float(params.get("margin", 0.0)) * 1e-3)
    model = str(params.get("model", "local"))
    if model == "rays":
        u0, u1, v0, v1 = extent
        a = float(params.get("x_from", 0.0)) * 1e-3
        b = float(params.get("x_to", 0.0)) * 1e-3
        if a == b:
            a, b = u0 + (u1 - u0) * 0.05, u1 - (u1 - u0) * 0.05
        n = max(int(params.get("points_line", 61)), 2)
        xs = np.linspace(a, b, n)
        y = float(params.get("y", 0.0)) * 1e-3
        frames = cs.scan_rays(obj, heights, extent, xs, deltas, y, report)
        dx = (b - a) / (n - 1)
        line_extent = (a - dx / 2, b + dx / 2, y - dx / 2, y + dx / 2)
        ny, nx = heights.shape
        iy = int(np.clip(np.floor((y - v0) / (v1 - v0) * ny), 0, ny - 1))
        cols = (np.arange(nx) + 0.5) * (u1 - u0) / nx + u0
        truth = np.interp(xs, cols, heights[iy])[None, :]
        topo = HeightMap(truth, line_extent)
        image_extent = line_extent
    elif model == "local":
        width = float(params.get("slopes", 25))
        tab = cs.table(obj, float(np.max(np.abs(deltas))) + float(np.ptp(heights)) + 4 * fwhm, n_slopes=int(width))
        frames = cs.scan_local(tab, heights, extent, deltas)
        topo = HeightMap(heights, tuple(extent))
        image_extent = tuple(extent)
    else:
        raise BlockError(f"model {model!r}: local or rays")
    images = [Image(f, image_extent) for f in frames]
    centre = [float(f[f.shape[0] // 2, f.shape[1] // 2]) for f in frames]
    result = MetaResult("sample.dz", [float(d) for d in deltas], images, centre, "centre")
    return result, topo


def _evaluate_scan(ctx, node, socket, inputs):
    params = dict(node.params)
    raw = _first(inputs.get("objective"))
    if raw is None:
        raise BlockError("connect a confocal.objective to Objective")
    obj = co.Objective.from_dict(raw)
    heights, extent = topography_of(params, inputs)
    key = _key("scan", params, raw.get("system"), float(raw.get("wavelength_um", 0)), int(raw.get("grid", 0)),
               heights, list(extent))
    result, topo = _MEMO.get(key, lambda: scan(params, obj, heights, extent, getattr(ctx, "report", None)))
    return topo if socket == "topography" else result


# --------------------------------------------------------------------------- height map
def _fwhm_of(z, frames) -> float:
    """The axial FWHM of the brightest pixel's response (mm)."""
    sig = frames.reshape(frames.shape[0], -1)
    c = int(np.argmax(sig.max(axis=0)))
    s = sig[:, c]
    k = int(np.argmax(s))
    half = s[k] / 2

    def cross(direction):
        i = k
        while 0 < i < len(s) - 1 and s[i] > half:
            i += direction
        a, b = s[i - direction], s[i]
        t = (a - half) / (a - b) if a != b else 0.0
        return z[i - direction] + t * (z[i] - z[i - direction])
    return float(cross(1) - cross(-1))


def height_map(params: dict, result):
    """(HeightMap, peak view, evaluation) of a confocal scan."""
    from rtt_fusion.graph.display import View
    from rtt_fusion.graph.heightmap import HeightMap
    from rtt_fusion.graph.imaging import Image

    images = list(getattr(result, "results", None) or [])
    if len(images) < 5 or not all(hasattr(i, "values") for i in images):
        raise BlockError("connect the scan of a confocal.scan (or a sweep of a confocal set-up)")
    z = np.asarray(result.values, dtype=float)
    frames = np.stack([np.asarray(i.values, dtype=float) for i in images])
    order = np.argsort(z)
    z, frames = z[order], frames[order]
    method = str(params.get("method", "parabola"))
    try:
        fwhm = _fwhm_of(z, frames) if method == "sinc2" else 0.0
        ev = cs.evaluate(z, frames, method, float(params.get("threshold", 0.5)), float(params.get("min_signal", 0.05)),
                         fwhm)
    except cs.SignalError as e:
        raise BlockError(str(e)) from None
    extent = tuple(images[0].extent)
    hm = HeightMap(ev.zero, extent, quality=ev.peak / max(float(np.nanmax(ev.peak)), 1e-300), note=ev.note())
    view = View("image", "confocal peak signal", image=Image(ev.peak, extent), x_label="x (mm)", y_label="y (mm)",
                unit="of the source")
    return hm, view, ev


_HM = _Memo()


def _evaluate_height_map(ctx, node, socket, inputs):
    params = dict(node.params)
    result = _first(inputs.get("scan"))
    if result is None:
        raise BlockError("connect the scan of a confocal.scan")
    key = _key("hm", params, np.asarray(result.values, dtype=float),
               *[np.asarray(i.values) for i in getattr(result, "results", [])[:1]], len(getattr(result, "results", [])))
    hm, view, ev = _HM.get(key, lambda: height_map(params, result))
    note = ev.note()
    if note and isinstance(getattr(ctx, "log", None), list) and socket == "height":
        ctx.log.append(f"{node.name or node.id}: {note}")
    return view if socket == "peak" else hm


# --------------------------------------------------------------------------- catalogue
def _wrap(f):
    def run(ctx, node, socket, inputs):
        try:
            return f(ctx, node, socket, inputs)
        except (BlockError, co.OpticsError, cs.SignalError) as e:
            raise ValueError(str(e)) from None
    run.representations = frozenset()
    return run


def node_types() -> list:
    from rtt_fusion.graph.model import Category, NodeType, ParamSpec, data_in, data_out

    return [
        NodeType(OBJECTIVE, Category.DATA, (data_out("objective", "result", "objective"),), (
            ParamSpec("file", "file", "", label="Objective (.rtt.json)",
                      description="a Raytatouille system that images its object point (the pinhole) into the "
                                  "sample plane, its first path, e.g. de10316415_objektiv.rtt.json; empty: the "
                                  "copy the workflow holds"),
            ParamSpec("catalogs", "files", [], label="Glass catalogues",
                      description="empty: the .agf files next to the system file"),
            ParamSpec("system_data", "data", {},
                      description="the objective's system held by the workflow (Set up confocal scan stores it); "
                                  "used when no file is named"),
            ParamSpec("catalog_data", "data", [],
                      description="the glass catalogues held by the workflow ({name, file, base64} each)"),
            ParamSpec("wavelength", "number", 0.0, unit="nm", minimum=0.0, label="Wavelength",
                      description="0: the system's reference wavelength"),
            ParamSpec("grid", "integer", 121, minimum=11, maximum=401, label="Pupil grid",
                      description="rays per pupil diameter (121: converged for NA 0.95 within a few nm)"),),
            description="Confocal: an objective and its pupil (pinhole on axis, sample in the image plane)"),
        NodeType(SCAN, Category.DATA, (data_in("objective", "result", "objective"),
                                       data_in("sample", "height_map", "sample topography"),
                                       data_out("scan", "result", "scan"),
                                       data_out("topography", "height_map", "topography")), (
            ParamSpec("model", "choice", "local", options=("local", "rays"), label="Model",
                      description="local: pupil model, each pixel a plane at its height and slope (the whole "
                                  "field, seconds); rays: the double pass over the topography along a line "
                                  "(curvature and edges in, about 0.07 s per point and position)"),
            ParamSpec("shape", "choice", "bump_and_groove", options=cs.SHAPES, label="Topography",
                      description="without a sample topography input"),
            ParamSpec("height", "number", 200.0, unit="nm", label="Height (bump, step)"),
            ParamSpec("width", "number", 4.0, unit="µm", minimum=0.01, label="Bump FWHM"),
            ParamSpec("bump_x", "number", 4.0, unit="µm", label="Bump at x"),
            ParamSpec("depth", "number", 100.0, unit="nm", label="Groove depth"),
            ParamSpec("groove", "number", 3.0, unit="µm", minimum=0.01, label="Groove FWHM"),
            ParamSpec("groove_x", "number", -5.0, unit="µm", label="Groove at x"),
            ParamSpec("slope", "number", 0.0, unit="nm/µm", label="Slope (tilt)"),
            ParamSpec("size", "number", 60.0, unit="µm", minimum=0.1, label="Field"),
            ParamSpec("points", "integer", 121, minimum=3, maximum=2001, label="Points per edge"),
            ParamSpec("file", "file", "", label="Topography file", description="heights in nm, rows y"),
            ParamSpec("pitch", "number", 0.5, unit="µm", minimum=1e-4, label="Pitch of the file"),
            ParamSpec("grid", "text", "", label="Grid sag (shape grid)",
                      description="a Raytatouille grid_sag as JSON, e.g. of the workflow's sample"),
            ParamSpec("step", "number", 0.0, unit="nm", minimum=0.0, label="z step", description="0: FWHM/8"),
            ParamSpec("margin", "number", 0.0, unit="µm", minimum=0.0, label="z margin", description="0: 3 FWHM"),
            ParamSpec("points_line", "integer", 61, minimum=2, maximum=2001, label="Points (rays)"),
            ParamSpec("x_from", "number", 0.0, unit="µm", label="Line from x (rays)"),
            ParamSpec("x_to", "number", 0.0, unit="µm", label="Line to x (rays)", description="from = to: the field"),
            ParamSpec("y", "number", 0.0, unit="µm", label="Line at y (rays)"),
            ParamSpec("slopes", "integer", 25, minimum=3, maximum=200, label="Slopes in the table (local)"),),
            description="Confocal: z-scan of a topography (pupil model or rays)"),
        NodeType(HEIGHT_MAP, Category.DATA, (data_in("scan", "result", "scan"),
                                             data_out("height", "height_map", "height"),
                                             data_out("peak", "result", "peak")), (
            ParamSpec("method", "choice", "parabola", options=cs.METHODS, label="Method",
                      description="parabola: through the peak and its neighbours (log); centroid: above the "
                                  "threshold; peak: the largest sample; sinc2: fit of the ideal response"),
            ParamSpec("threshold", "number", 0.5, minimum=0.01, maximum=0.99, label="Threshold",
                      description="centroid and sinc² fit: share of the peak"),
            ParamSpec("min_signal", "number", 0.05, minimum=0.0, maximum=1.0, label="Minimum signal",
                      description="share of the median peak below which a pixel gets no height"),),
            description="Confocal: the height map from a z-scan"),
    ]


def provider():
    if not available():
        return None
    from rtt_fusion.graph.remote import BlockProvider

    return BlockProvider(node_types(), {OBJECTIVE: _wrap(_evaluate_objective), SCAN: _wrap(_evaluate_scan),
                                        HEIGHT_MAP: _wrap(_evaluate_height_map)})
