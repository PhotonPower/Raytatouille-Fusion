"""Blocks of the white-light interferometry plugin for the node workflow (ADR 0010; concept
KL-Interferometrie, RTT-Fusion docs/konzept-plugin-kl-interferometrie.md, section 4).

- `kli.height_map`: the results of a sweep of the sample (camera images over z) → the height map
  (data type `height_map`) and the fringe contrast (an image view),
- `kli.correlogram`: the signal and its envelope at one place of the camera, for `display.plot`,
- `kli.compare`: a height map against the sample's topography → the difference (height map,
  piston removed, tilt on request) and a profile through both with rms and peak-to-valley.

Values cross to the engine as RTT-Fusion port data, so they are RTT-Fusion classes:
`graph.heightmap.HeightMap` (needs RTT-Fusion with V2), `graph.display.View`/`Curve`.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import numpy as np

import kli_signal as ks

HEIGHT_MAP = "kli.height_map"
CORRELOGRAM = "kli.correlogram"
COMPARE = "kli.compare"
TYPES = (HEIGHT_MAP, CORRELOGRAM, COMPARE)


class BlockError(ValueError):
    """A block that cannot be evaluated, with a message for the user."""


def available() -> bool:
    """RTT-Fusion with the data type height_map and its class (V2, RTT-Fusion after 0.6.1)."""
    try:
        from rtt_fusion.graph.heightmap import HeightMap  # noqa: F401
        from rtt_fusion.graph.model import DATA_TYPES
    except ImportError:
        return False
    return "height_map" in DATA_TYPES


# --------------------------------------------------------------------------- reference grids
def grid_of(term: dict) -> tuple[np.ndarray, tuple[float, float, float, float]]:
    """A Raytatouille `grid_sag` term as (sag in mm (ny, nx), extent in mm): points at
    x_i = decenter_x + (i − (nx − 1)/2) spacing_x, value k = j nx + i."""
    nx, ny = int(term["nx"]), int(term["ny"])
    sx, sy = float(term["spacing_x"]), float(term["spacing_y"])
    cx, cy = float(term.get("decenter_x", 0.0)), float(term.get("decenter_y", 0.0))
    sag = np.asarray(term["sag"], dtype=float).reshape(ny, nx)
    # the grid's points are pixel centres: the extent reaches half a spacing beyond them
    return sag, (cx - nx * sx / 2, cx + nx * sx / 2, cy - ny * sy / 2, cy + ny * sy / 2)


def read_reference(path: str, pitch_um: float) -> tuple[np.ndarray, tuple[float, float, float, float]]:
    """A height map from a file: `.npy` or a text grid (rows are y), heights in nm, centred, the
    points `pitch_um` apart. Returns (heights in mm, extent in mm)."""
    p = Path(path)
    if not p.is_file():
        raise BlockError(f"no reference file {path}")
    h = np.load(p) if p.suffix.lower() == ".npy" else np.loadtxt(p, ndmin=2)
    h = np.asarray(h, dtype=float)
    if h.ndim != 2:
        raise BlockError(f"{p.name}: a 2D grid of heights is expected")
    if pitch_um <= 0:
        raise BlockError("the reference needs the pitch of its points (µm)")
    ny, nx = h.shape
    d = pitch_um * 1e-3
    return h * 1e-6, (-nx * d / 2, nx * d / 2, -ny * d / 2, ny * d / 2)


def sample_at(values: np.ndarray, extent, x: np.ndarray, y: np.ndarray) -> np.ndarray:
    """Bilinear interpolation of a grid (pixel centres inside `extent`) at points (x, y); NaN
    outside the outermost centres."""
    ny, nx = values.shape
    x0, x1, y0, y1 = extent
    fx = (np.asarray(x) - x0) / (x1 - x0) * nx - 0.5
    fy = (np.asarray(y) - y0) / (y1 - y0) * ny - 0.5
    outside = (fx < 0) | (fx > nx - 1) | (fy < 0) | (fy > ny - 1)
    i = np.clip(np.floor(fx).astype(int), 0, max(nx - 2, 0))
    j = np.clip(np.floor(fy).astype(int), 0, max(ny - 2, 0))
    tx = np.clip(fx - i, 0.0, 1.0) if nx > 1 else np.zeros_like(fx)
    ty = np.clip(fy - j, 0.0, 1.0) if ny > 1 else np.zeros_like(fy)
    i1 = np.minimum(i + 1, nx - 1)
    j1 = np.minimum(j + 1, ny - 1)
    out = (values[j, i] * (1 - tx) * (1 - ty) + values[j, i1] * tx * (1 - ty)
           + values[j1, i] * (1 - tx) * ty + values[j1, i1] * tx * ty)
    return np.where(outside, np.nan, out)


def remove_plane(diff: np.ndarray, x: np.ndarray, y: np.ndarray, tilt: bool) -> np.ndarray:
    """`diff` minus its mean (piston) – or minus the least-squares plane with `tilt` – over the
    valid pixels."""
    ok = np.isfinite(diff)
    if not ok.any():
        return diff
    if not tilt:
        return diff - diff[ok].mean()
    a = np.stack([np.ones(ok.sum()), x[ok], y[ok]], axis=1)
    coef, *_ = np.linalg.lstsq(a, diff[ok], rcond=None)
    return diff - (coef[0] + coef[1] * x + coef[2] * y)


# --------------------------------------------------------------------------- evaluation
def _first(value):
    if isinstance(value, list):
        return value[0] if value else None
    return value


class Memo:
    """The last evaluation of a height-map block (its two outputs are asked for separately)."""

    def __init__(self) -> None:
        self.key = ""
        self.value = None


_MEMO = Memo()


def _scan_key(scan: ks.Scan, params: dict) -> str:
    h = hashlib.sha1()
    h.update(np.ascontiguousarray(scan.z).tobytes())
    h.update(np.ascontiguousarray(scan.frames).tobytes())
    h.update(json.dumps(scan.extent).encode())
    h.update(json.dumps(params, sort_keys=True, default=str).encode())
    return h.hexdigest()


def _scan(inputs: dict, socket: str = "scan") -> ks.Scan:
    value = _first(inputs.get(socket))
    if value is None:
        raise BlockError("connect the results of a sweep (meta.sweep) of the sample")
    try:
        return ks.scan_of_result(value)
    except ks.SignalError as e:
        raise BlockError(str(e)) from None


def height_map(params: dict, scan: ks.Scan):
    """(HeightMap on the sample, contrast view, evaluation) of a scan for the block's parameters."""
    from rtt_fusion.graph.display import View
    from rtt_fusion.graph.heightmap import HeightMap
    from rtt_fusion.graph.imaging import Image

    method = str(params.get("method", "envelope_centroid"))
    sign = ks.SIGNS.get(str(params.get("sign", "minus_sag")), 1.0)
    try:
        ev = ks.evaluate(scan, method, float(params.get("threshold", 0.25)),
                         float(params.get("min_contrast", 0.5)), float(params.get("edge", 0.3)))
        magnification = float(params.get("magnification", 1.0))
        flip = bool(params.get("flip_x", False))
        heights, extent = ks.to_sample(sign * ev.zero, scan.extent, magnification, flip)
        contrast, _ = ks.to_sample(ev.contrast, scan.extent, magnification, flip)
    except ks.SignalError as e:
        raise BlockError(str(e)) from None
    note = ev.note()
    hm = HeightMap(heights, extent, quality=contrast, note=note)
    view = View("image", "fringe contrast", image=Image(contrast, extent), x_label="x (mm)",
                y_label="y (mm)", unit="1")
    path = str(params.get("file", "") or "").strip()
    if path:
        save(path, hm, scan)
    return hm, view, ev


def save(path: str, hm, scan: ks.Scan) -> None:
    """Height map (nm) and image stack as `.npz`: heights_nm, contrast, extent_mm (sample),
    z_mm, frames, camera_extent_mm."""
    p = Path(path)
    if p.suffix.lower() != ".npz":
        p = p.with_suffix(".npz")
    p.parent.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(p, heights_nm=hm.heights * 1e6, contrast=hm.quality, extent_mm=np.asarray(hm.extent),
                        z_mm=scan.z, frames=scan.frames, camera_extent_mm=np.asarray(scan.extent))


def _evaluate_height_map(ctx, node, socket, inputs):
    params = dict(node.params)
    scan = _scan(inputs)
    key = _scan_key(scan, params)
    if _MEMO.key != key:
        _MEMO.value = height_map(params, scan)
        _MEMO.key = key
        note = _MEMO.value[2].note()
        if note and isinstance(getattr(ctx, "log", None), list):
            ctx.log.append(f"{node.name or node.id}: {note}")
    hm, view, _ = _MEMO.value
    return view if socket == "contrast" else hm


def correlogram_view(params: dict, scan: ks.Scan):
    from rtt_fusion.graph.display import Curve, View

    z, sig, upper, lower, (i, j) = ks.correlogram(scan, float(params.get("u", 0.0)), float(params.get("v", 0.0)),
                                                  int(params.get("size", 1)))
    zu = [float(v) * 1000 for v in z]
    size = max(int(params.get("size", 1)), 1)
    where = f"pixel ({i}, {j})" + (f", {size}×{size} averaged" if size > 1 else "")
    return View("curves", f"correlogram at {where}", curves=[
        Curve("signal", zu, [float(v) for v in sig]),
        Curve("envelope", zu, [float(v) for v in upper]),
        Curve("envelope (lower)", zu, [float(v) for v in lower]),
    ], x_label="z (µm)", y_label="intensity (W/mm²)")


def _evaluate_correlogram(ctx, node, socket, inputs):
    return correlogram_view(dict(node.params), _scan(inputs))


def reference_of(params: dict, inputs: dict):
    """The sample's topography: the input `reference`, a grid written by the plugin's actions
    (parameter `grid`, a Raytatouille grid_sag term as JSON: its sag turned into heights by
    `sign`) or a file of heights. (heights mm, extent mm)."""
    ref = _first(inputs.get("reference"))
    if ref is not None:
        return np.asarray(ref.heights, dtype=float), tuple(ref.extent)
    text = str(params.get("grid", "") or "").strip()
    if text:
        try:
            sag, extent = grid_of(json.loads(text))
            return -ks.SIGNS.get(str(params.get("sign", "minus_sag")), 1.0) * sag, extent
        except (ValueError, KeyError, TypeError) as e:
            raise BlockError(f"the stored topography cannot be read ({e}); run Set topography again") from None
    path = str(params.get("file", "") or "").strip()
    if path:
        return read_reference(path, float(params.get("pitch", 0.5)))
    raise BlockError("no topography to compare with: connect a height map to Reference, choose a file, "
                     "or run Set topography")


def compare(params: dict, measured, reference):
    """(difference HeightMap, profile view, statistics in nm) of a measured height map against
    a reference grid (heights mm, extent mm)."""
    from rtt_fusion.graph.display import Curve, View
    from rtt_fusion.graph.heightmap import HeightMap

    ref_h, ref_extent = reference
    u, v = measured.centres()
    xx, yy = np.meshgrid(u, v)
    ref_on = sample_at(ref_h, ref_extent, xx, yy)
    tilt = bool(params.get("tilt", False))
    diff = remove_plane(np.asarray(measured.heights) - ref_on, xx, yy, tilt)
    hm = HeightMap(diff, measured.extent)
    stats = {k: (v * 1e6 if k != "valid" else v) for k, v in hm.statistics().items()}
    # the profile: a row (or column) through the middle; measured without the removed plane
    measured_aligned = diff + ref_on
    axis = str(params.get("profile", "x"))
    if axis == "y":
        k = len(u) // 2
        pos, m, r = v, measured_aligned[:, k], ref_on[:, k]
        label = "y (mm)"
    else:
        k = len(v) // 2
        pos, m, r = u, measured_aligned[k, :], ref_on[k, :]
        label = "x (mm)"
    def curve(name, values):
        ok = np.isfinite(values)
        return Curve(name, [float(p) for p in pos[ok]], [float(h) * 1e6 for h in values[ok]])
    title = (f"profile: rms {stats['rms']:.2f} nm, peak-to-valley {stats['pv']:.1f} nm "
             f"({stats['valid'] * 100:.0f} % of the pixels)")
    view = View("curves", title, curves=[curve("measured", m), curve("topography", r)], x_label=label,
                y_label="height (nm)", unit="nm")
    return hm, view, stats


def _evaluate_compare(ctx, node, socket, inputs):
    measured = _first(inputs.get("height"))
    if measured is None:
        raise BlockError("connect a height map (kli.height_map) to Height")
    hm, view, stats = compare(dict(node.params), measured, reference_of(dict(node.params), inputs))
    if isinstance(getattr(ctx, "log", None), list) and socket == "difference":
        ctx.log.append(f"{node.name or node.id}: rms {stats['rms']:.2f} nm, peak-to-valley {stats['pv']:.1f} nm")
    return view if socket == "profile" else hm


def _wrap(f):
    def run(ctx, node, socket, inputs):
        try:
            return f(ctx, node, socket, inputs)
        except BlockError as e:
            raise ValueError(str(e)) from None
    run.representations = frozenset()  # data blocks: no light
    return run


def node_types() -> list:
    from rtt_fusion.graph.model import Category, NodeType, ParamSpec, data_in, data_out

    scan_in = data_in("scan", "result", "scan")
    return [
        NodeType(HEIGHT_MAP, Category.DATA, (scan_in, data_out("height", "height_map", "height"),
                                             data_out("contrast", "result", "contrast")), (
            ParamSpec("method", "choice", "envelope_centroid", options=ks.METHODS, label="Method",
                      description="envelope_centroid / envelope_peak: the envelope of the fringes; phase: "
                                  "frequency domain (slope and phase); envelope_phase: the envelope for the "
                                  "fringe order, the phase for the fine value"),
            ParamSpec("threshold", "number", 0.25, minimum=0.01, maximum=0.99, label="Threshold",
                      description="share of the envelope's peak (power) above which a position counts "
                                  "(centroid; for the phase methods: of the spectrum's peak)"),
            ParamSpec("min_contrast", "number", 0.5, minimum=0.0, maximum=1.0, label="Minimum contrast",
                      description="pixels whose fringe contrast is lower get no height"),
            ParamSpec("edge", "number", 0.3, minimum=0.0, maximum=1.0, label="Edge",
                      description="pixels whose background falls somewhere in the scan by more than this share "
                                  "of its maximum (not lit in every position) get no height"),
            ParamSpec("magnification", "number", 1.0, label="Magnification",
                      description="camera → sample; negative for an inverted image (e.g. −100)"),
            ParamSpec("flip_x", "boolean", False, label="Mirror x",
                      description="the image is mirrored (e.g. by a beam splitter)"),
            ParamSpec("sign", "choice", "minus_sag", options=tuple(ks.SIGNS), label="Height",
                      description="minus_sag: towards the light (−sag of Raytatouille's mirrors, +z of "
                                  "equal paths); sag: as the surface's sag"),
            ParamSpec("file", "file", "", label="Save to (.npz)",
                      description="optional: height map (nm) and image stack after every evaluation"),),
            description="White-light interferometry: the height map from the scan of a sample"),
        NodeType(CORRELOGRAM, Category.DATA, (scan_in, data_out("curves", "result", "correlogram")), (
            ParamSpec("u", "number", 0.0, unit="mm", label="u on the camera"),
            ParamSpec("v", "number", 0.0, unit="mm", label="v on the camera"),
            ParamSpec("size", "integer", 1, minimum=1, maximum=101, label="Pixels averaged",
                      description="the mean over size × size pixels around the place"),),
            description="White-light interferometry: signal and envelope at one place of the camera"),
        NodeType(COMPARE, Category.DATA, (data_in("height", "height_map", "height"),
                                          data_in("reference", "height_map", "reference"),
                                          data_out("difference", "height_map", "difference"),
                                          data_out("profile", "result", "profile")), (
            ParamSpec("sign", "choice", "minus_sag", options=tuple(ks.SIGNS), label="Height",
                      description="as in the height map: minus_sag (towards the light) or sag – turns the "
                                  "sample's grid into heights"),
            ParamSpec("tilt", "boolean", False, label="Remove tilt",
                      description="remove the best plane, not only the mean"),
            ParamSpec("profile", "choice", "x", options=("x", "y"), label="Profile along"),
            ParamSpec("file", "file", "", label="Topography file",
                      description="without a reference input: heights in nm (.npy or text grid), centred"),
            ParamSpec("pitch", "number", 0.5, unit="µm", minimum=1e-6, label="Pitch of the file"),
            ParamSpec("grid", "text", "", label="Topography (from Set topography)",
                      description="written by the plugin's actions: the sample's grid_sag"),),
            description="White-light interferometry: a height map against the sample's topography"),
    ]


def provider():
    """The BlockProvider of these blocks (None without RTT-Fusion's height maps)."""
    if not available():
        return None
    from rtt_fusion.graph.remote import BlockProvider

    return BlockProvider(node_types(), {HEIGHT_MAP: _wrap(_evaluate_height_map),
                                        CORRELOGRAM: _wrap(_evaluate_correlogram),
                                        COMPARE: _wrap(_evaluate_compare)})
