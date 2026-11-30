"""The interferometer in the node workflow: find its source, sample and scan, and change them –
spectrum, topography, scan, evaluation blocks (concept KL-Interferometrie, section 5).

Works on the workflow model as `ctx.workflow()` gives it ({"model": {"nodes", "links", …}}); the
functions change it in place and the plugin writes it back with `ctx.set_workflow` (one undo
step). The Raytatouille system of a workflow is spread over its blocks: the source holds
wavelengths and fields (`rtt_system`), every element block its element (`rtt`: location →
element JSON).
"""

from __future__ import annotations

import json

import numpy as np

import kli_blocks
import kli_signal as ks

SWEEP = "meta.sweep"
SOURCE = "rtt.source"


class SetupError(ValueError):
    """The workflow lacks what an action needs; the message tells the user what to do."""


def model_of(workflow: dict) -> dict:
    model = (workflow or {}).get("model")
    if not model:
        raise SetupError("The document has no node workflow (load an interferometer first, e.g. with the "
                         "Raytracer plugin).")
    model.setdefault("nodes", [])
    model.setdefault("links", [])
    return model


def node(model: dict, node_id: str) -> dict | None:
    return next((n for n in model["nodes"] if str(n.get("id")) == str(node_id)), None)


def sweep_of(model: dict, target: dict | None = None) -> dict:
    """The scan: the sweep the action was chosen on, else the only sweep that drives a block."""
    if target and target.get("block"):
        found = node(model, target["block"])
        if found is None or found.get("type") != SWEEP:
            raise SetupError(f"The block {target['block']} is not a sweep (meta.sweep).")
        return found
    driving = [n for n in model["nodes"] if n.get("type") == SWEEP and _driven(model, n)]
    if len(driving) == 1:
        return driving[0]
    if not driving:
        raise SetupError("The workflow has no sweep (meta.sweep) that moves a block: link a sweep's drive "
                         "to the sample's drive and its observe input to the camera image.")
    raise SetupError("The workflow has several sweeps that move blocks – choose the scan with a right-click "
                     "on it (White-light interferometry: …).")


def _driven(model: dict, sweep: dict) -> dict | None:
    for link in model["links"]:
        if list(link.get("from") or []) == [sweep.get("id"), "drive"]:
            return node(model, (link.get("to") or [None])[0])
    return None


def sample_of(model: dict, sweep: dict) -> dict:
    found = _driven(model, sweep)
    if found is None:
        raise SetupError(f"The sweep {sweep.get('name') or sweep.get('id')} moves no block: link its drive "
                         "output to the drive input of the sample.")
    return found


def source_of(model: dict) -> dict:
    found = [n for n in model["nodes"] if n.get("type") == SOURCE]
    if not found:
        raise SetupError("The workflow has no Raytatouille source (rtt.source).")
    return found[0]


def _system(source: dict) -> dict:
    raw = (source.get("params") or {}).get("rtt_system")
    system = json.loads(raw) if isinstance(raw, str) else raw
    if not isinstance(system, dict):
        raise SetupError("The source holds no Raytatouille system.")
    return system


def _store_system(source: dict, system: dict) -> None:
    params = source.setdefault("params", {})
    params["rtt_system"] = json.dumps(system) if isinstance(params.get("rtt_system"), str) else system


def wavelengths_of(source: dict) -> tuple[list[float], list[float]]:
    """(wavelengths in µm, weights) of the source's system."""
    entries = _system(source).get("wavelengths") or []
    lam = [float(e["um"]) for e in entries if isinstance(e, dict) and "um" in e]
    if not lam:
        raise SetupError("The source's system has no wavelengths.")
    weights = [float(e.get("weight", 1.0)) for e in entries if isinstance(e, dict) and "um" in e]
    return lam, weights


def set_spectrum(source: dict, lam_nm, weights) -> None:
    """Writes wavelengths (nm → µm) and weights into the source; the reference is the one next to
    the spectrum's centroid in wavenumber."""
    lam_nm = np.asarray(lam_nm, dtype=float)
    w = np.asarray(weights, dtype=float)
    sigma = 1 / lam_nm
    centre = float((sigma * w).sum() / w.sum())
    ref = int(np.argmin(np.abs(sigma - centre)))
    system = _system(source)
    system["wavelengths"] = [
        {"um": round(float(nm) / 1000, 9), "weight": round(float(x), 9), **({"reference": True} if k == ref else {})}
        for k, (nm, x) in enumerate(zip(lam_nm, w, strict=True))
    ]
    _store_system(source, system)


# --------------------------------------------------------------------------- the sample's surface
def _surface(sample: dict) -> dict:
    """The (first) surface of the sample block's element, as stored in its params."""
    params = sample.get("params") or {}
    elements = params.get("rtt") or {}
    if isinstance(elements, str):
        elements = json.loads(elements)
        params["rtt"] = elements
    names = [str(s) for s in params.get("surfaces", [])]
    for element in elements.values():
        for surface in element.get("surfaces", []):
            if not names or str(surface.get("id")) in names:
                return surface
    raise SetupError(f"The sample {sample.get('name') or sample.get('id')} has no surface in its block.")


def grid_term(sample: dict) -> dict | None:
    """The sample's grid_sag term, or None."""
    terms = (_surface(sample).get("shape") or {}).get("terms") or []
    return next((t for t in terms if isinstance(t, dict) and t.get("type") == "grid_sag"), None)


def set_grid(sample: dict, sag_mm: np.ndarray, spacing_mm: float) -> dict:
    """Puts a centred grid_sag (heights in mm, rows y) onto the sample's surface; other terms
    stay, an older grid is replaced. Returns the term."""
    surface = _surface(sample)
    shape = surface.setdefault("shape", {})
    shape.setdefault("base", {"type": "plane"})
    ny, nx = sag_mm.shape
    term = {"type": "grid_sag", "nx": int(nx), "ny": int(ny), "spacing_x": float(spacing_mm),
            "spacing_y": float(spacing_mm), "sag": [round(float(v), 12) for v in sag_mm.reshape(-1)]}
    shape["terms"] = [t for t in shape.get("terms") or [] if t.get("type") != "grid_sag"] + [term]
    return term


def aperture_radius(sample: dict) -> float | None:
    aperture = _surface(sample).get("aperture") or {}
    r = aperture.get("radius")
    return float(r) if r is not None else None


def topography(shape: str, points: int, size_um: float, *, height_nm: float = 200.0, width_um: float = 8.0,
               depth_nm: float = 100.0, slope: float = 1.0, file_heights=None) -> tuple[np.ndarray, float]:
    """A sample topography: (heights in mm (ny, nx), spacing in mm) on `points` × `points` over
    (heights towards the light: the sag is their negative for Raytatouille's mirrors)
    `size_um`. Shapes: plane; tilt (`slope` nm per µm along x); bump_and_groove (a Gaussian bump
    of `height_nm` with 1/e² radius `width_um` at the centre, a groove `depth_nm` deep and
    `width_um`/2 wide at a quarter of the field, as in the example); step (`height_nm` for x > 0);
    file (`file_heights` in nm, its own grid; `size_um` is then its pitch)."""
    if shape == "file":
        h = np.asarray(file_heights, dtype=float)
        if h.ndim != 2:
            raise SetupError("The topography file needs a 2D grid of heights (nm).")
        return h * 1e-6, size_um * 1e-3
    n = max(int(points), 3)
    spacing = size_um / (n - 1)
    c = (np.arange(n) - (n - 1) / 2) * spacing  # µm
    x, y = np.meshgrid(c, c)
    if shape == "plane":
        h = np.zeros_like(x)
    elif shape == "tilt":
        h = slope * x
    elif shape == "bump_and_groove":
        r2 = x * x + y * y
        h = height_nm * np.exp(-2 * r2 / max(width_um, 1e-9) ** 2)
        h -= depth_nm * (np.abs(x + size_um / 4) <= width_um / 4)
    elif shape == "step":
        h = np.where(x > 0, height_nm, 0.0)
    else:
        raise SetupError(f"topography {shape!r}: plane, tilt, bump_and_groove, step or file")
    return h * 1e-6, spacing * 1e-3


def set_compare_references(model: dict, term: dict | None) -> int:
    """Writes the sample's grid into every kli.compare block (parameter grid); returns how many."""
    count = 0
    for n in model["nodes"]:
        if n.get("type") == kli_blocks.COMPARE:
            n.setdefault("params", {})["grid"] = json.dumps(term) if term else ""
            count += 1
    return count


# --------------------------------------------------------------------------- the scan
def sag_nm(sample: dict) -> tuple[float, float]:
    term = grid_term(sample)
    if term is None:
        return 0.0, 0.0
    sag = np.asarray(term["sag"], dtype=float) * 1e6
    return float(sag.min()), float(sag.max())


def sweep_values(sweep: dict) -> list[float]:
    params = sweep.get("params") or {}
    values = params.get("values") or []
    if values:
        return [float(v) for v in values]
    start, stop = float(params.get("start", 0.0)), float(params.get("stop", 1.0))
    return [float(v) for v in np.linspace(start, stop, max(int(params.get("count", 11)), 1))]


def set_scan(sweep: dict, plan: ks.Plan) -> None:
    """The sweep's values from a plan (µm → mm), evenly spaced; measure: centre."""
    params = sweep.setdefault("params", {})
    values = plan.start + np.arange(plan.count) * plan.step
    params["values"] = [round(float(v) / 1000, 12) for v in values]
    params.setdefault("measure", "centre")


# --------------------------------------------------------------------------- evaluation blocks
def _sockets(type_id: str) -> list[dict]:
    if type_id.startswith("kli."):
        t = next(t for t in kli_blocks.node_types() if t.type_id == type_id)
        return [s.to_dict() for s in t.sockets]
    from rtt_fusion.graph import builtin_registry, display

    registry = builtin_registry()
    display.register(registry)
    return [s.to_dict() for s in registry.get(type_id).sockets]


def _free_id(model: dict, base: str) -> str:
    taken = {str(n.get("id")) for n in model["nodes"]}
    if base not in taken:
        return base
    k = 2
    while f"{base}_{k}" in taken:
        k += 1
    return f"{base}_{k}"


def add_evaluation(model: dict, sweep: dict, sample: dict | None) -> list[str]:
    """Adds the evaluation behind a sweep: height map, contrast, correlogram, comparison with the
    sample's topography (if it has a grid) and their displays. Returns the names added."""
    x0, y0 = (list(sweep.get("position") or [0.0, 0.0]) + [0.0, 0.0])[:2]
    added: list[str] = []

    def add(type_id: str, base: str, name: str, dx: float, dy: float, params: dict | None = None) -> str:
        nid = _free_id(model, base)
        model["nodes"].append({"id": nid, "type": type_id, "name": name, "position": [x0 + dx, y0 + dy],
                               "params": dict(params or {}), "sockets": _sockets(type_id)})
        added.append(name)
        return nid

    def link(a: str, out: str, b: str, inp: str) -> None:
        model["links"].append({"from": [a, out], "to": [b, inp]})

    sid = str(sweep["id"])
    hm = add(kli_blocks.HEIGHT_MAP, "kli_height_map", "Height map", 240, 220)
    link(sid, "results", hm, "scan")
    show = add("display.height_map", "kli_show_height", "Height map (nm)", 480, 160, {"title": "Height map"})
    link(hm, "height", show, "in")
    contrast = add("display.image", "kli_show_contrast", "Fringe contrast", 480, 280, {"title": "Fringe contrast"})
    link(hm, "contrast", contrast, "in")
    corr = add(kli_blocks.CORRELOGRAM, "kli_correlogram", "Correlogram", 240, 420)
    link(sid, "results", corr, "scan")
    plot = add("display.plot", "kli_show_correlogram", "Correlogram (plot)", 480, 420, {"title": "Correlogram"})
    link(corr, "curves", plot, "in")
    term = grid_term(sample) if sample is not None else None
    if term is not None:
        cmp_id = add(kli_blocks.COMPARE, "kli_compare", "Comparison", 720, 220, {"grid": json.dumps(term)})
        link(hm, "height", cmp_id, "height")
        diff = add("display.height_map", "kli_show_difference", "Deviation (nm)", 960, 160,
                   {"title": "Deviation from the topography"})
        link(cmp_id, "difference", diff, "in")
        prof = add("display.plot", "kli_show_profile", "Profile (plot)", 960, 280, {"title": "Profile"})
        link(cmp_id, "profile", prof, "in")
    return added
