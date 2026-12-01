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
    # the scan moves a block along its surface (its drive input); tolerances move poses
    driving = [n for n in model["nodes"] if n.get("type") == SWEEP and _driven(model, n, "drive")]
    if len(driving) == 1:
        return driving[0]
    if not driving:
        raise SetupError("The workflow has no sweep (meta.sweep) that moves a block: link a sweep's drive "
                         "to the sample's drive and its observe input to the camera image.")
    raise SetupError("The workflow has several sweeps that move blocks – choose the scan with a right-click "
                     "on it (White-light interferometry: …).")


def _driven(model: dict, sweep: dict, socket: str = "") -> dict | None:
    """The block a sweep's drive output moves (into `socket`, if given)."""
    for link in model["links"]:
        to = list(link.get("to") or [None, None])
        if list(link.get("from") or []) == [sweep.get("id"), "drive"] and (not socket or to[1] == socket):
            return node(model, to[0])
    return None


RIGOROUS = ("fg.", "hpfem.")  # blocks of rigorous solvers that replace a sample (gratings)


def _rigorous(n: dict) -> bool:
    return str(n.get("type", "")).startswith(RIGOROUS)


def _plain_mirror(n: dict) -> bool:
    return n.get("type") == "rtt.mirror" and grid_term(n) is None


def _sample_like(n: dict) -> bool:
    """A rigorous block (a grating as the sample) or a mirror with a topography (grid sag)."""
    return _rigorous(n) or (n.get("type") == "rtt.mirror" and grid_term(n) is not None)


def scan_mode(model: dict, sweep: dict) -> str:
    """"reference" when the scan moves a plain mirror while a sample (a rigorous block or a mirror
    with a topography) is elsewhere in the workflow, else "sample"."""
    driven = _driven(model, sweep, "drive")
    if driven is not None and _plain_mirror(driven):
        if any(_sample_like(n) for n in model["nodes"] if n is not driven):
            return "reference"
    return "sample"


def sample_of(model: dict, sweep: dict, sample_id: str = "") -> dict:
    """The sample: the block named, else the block the scan moves – or, when it moves the reference,
    the rigorous block or the mirror with a topography."""
    if sample_id:
        found = node(model, sample_id)
        if found is None:
            raise SetupError(f"No block {sample_id!r} in the workflow (panel: Sample).")
        return found
    if scan_mode(model, sweep) == "reference":
        driven = _driven(model, sweep, "drive")
        candidates = [n for n in model["nodes"] if n is not driven and _sample_like(n)]
        candidates.sort(key=lambda n: not _rigorous(n))
        return candidates[0]
    found = _driven(model, sweep, "drive")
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
    """The sample's grid_sag term, or None (also for a block without a Raytatouille surface, e.g. a
    grating)."""
    if sample.get("type") != "rtt.mirror":
        return None
    try:
        surface = _surface(sample)
    except SetupError:
        return None
    terms = (surface.get("shape") or {}).get("terms") or []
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
    from rtt_fusion.graph import builtin_registry, display, meta

    registry = builtin_registry()
    display.register(registry)
    meta.register(registry)
    t = registry.get(type_id)
    if t is None:
        raise SetupError(f"this RTT-Fusion has no block type {type_id}")
    return [s.to_dict() for s in t.sockets]


def _free_id(model: dict, base: str) -> str:
    taken = {str(n.get("id")) for n in model["nodes"]}
    if base not in taken:
        return base
    k = 2
    while f"{base}_{k}" in taken:
        k += 1
    return f"{base}_{k}"


def add_evaluation(model: dict, sweep: dict, sample: dict | None, mode: str = "sample") -> list[str]:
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
    hm = add(kli_blocks.HEIGHT_MAP, "kli_height_map", "Height map", 240, 220, {"scanned": mode})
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


# --------------------------------------------------------------------------- uncertainty (KLI-U)
COMPONENTS = ("dx", "dy", "dz", "rx", "ry", "rz")
#: the panel gives translations in µm and rotations in µrad; the sweep varies mm and rad
UNIT = {"dx": 1e-3, "dy": 1e-3, "dz": 1e-3, "rx": 1e-6, "ry": 1e-6, "rz": 1e-6}
GENERATED = ("kli_tol_", "kli_sens_", "kli_show_sens_")


def _evaluation_params(model: dict) -> dict:
    """The evaluation parameters of the workflow's height map (method, magnification, …)."""
    hm = next((n for n in model["nodes"] if n.get("type") == kli_blocks.HEIGHT_MAP), None)
    if hm is None:
        raise SetupError("Add the evaluation first (Add evaluation): the uncertainty uses the height map's "
                         "method and magnification.")
    params = hm.get("params") or {}
    return {k: params[k] for k in kli_blocks.EVALUATION if k in params}


def _link(model: dict, a: str, out: str, b: str, inp: str) -> None:
    model["links"] = [lk for lk in model["links"] if list(lk.get("to") or []) != [b, inp]]
    model["links"].append({"from": [a, out], "to": [b, inp]})


def _add_node(model: dict, type_id: str, base: str, name: str, position, params: dict) -> str:
    nid = _free_id(model, base)
    model["nodes"].append({"id": nid, "type": type_id, "name": name, "position": list(position),
                           "params": dict(params), "sockets": _sockets(type_id)})
    return nid


def add_uncertainty(model: dict, sweep: dict) -> tuple[str, list[str]]:
    """The kli.uncertainty block behind the scan with its displays (once); returns (its id, the
    names added). Its evaluation parameters follow the height map's."""
    params = _evaluation_params(model)
    found = next((n for n in model["nodes"] if n.get("type") == kli_blocks.UNCERTAINTY), None)
    if found is not None:
        found.setdefault("params", {}).update(params)
        return str(found["id"]), []
    x0, y0 = (list(sweep.get("position") or [0.0, 0.0]) + [0.0, 0.0])[:2]
    uid = _add_node(model, kli_blocks.UNCERTAINTY, "kli_uncertainty", "Uncertainty", (x0 + 240, y0 + 620), params)
    _link(model, str(sweep["id"]), "results", uid, "scan")
    show = _add_node(model, "display.height_map", "kli_show_uncertainty", "Uncertainty (nm)", (x0 + 480, y0 + 580),
                     {"title": "Standard uncertainty of the heights"})
    _link(model, uid, "uncertainty", show, "in")
    plot = _add_node(model, "display.plot", "kli_show_budget", "Uncertainty budget (plot)", (x0 + 480, y0 + 700),
                     {"title": "Uncertainty budget"})
    _link(model, uid, "budget", plot, "in")
    return uid, ["Uncertainty", "Uncertainty (nm)", "Uncertainty budget (plot)"]


def tolerance_rows(rows) -> list[dict]:
    """The panel's table of tolerances, checked: block, component, step and uncertainty (µm or µrad)."""
    out = []
    for k, row in enumerate(rows or []):
        block = str(row.get("block", "")).strip()
        component = str(row.get("component", "")).strip()
        step, u = float(row.get("step", 0.0) or 0.0), float(row.get("uncertainty", 0.0) or 0.0)
        if not block:
            continue
        if component not in COMPONENTS:
            raise SetupError(f"Tolerance {k + 1}: component {component!r} – one of {', '.join(COMPONENTS)}.")
        if step <= 0 or u <= 0:
            raise SetupError(f"Tolerance {k + 1} ({block} {component}): step and uncertainty must be above 0.")
        out.append({"block": block, "component": component, "step": step, "uncertainty": u})
    return out


def add_sensitivities(model: dict, sweep: dict, rows: list[dict]) -> tuple[list[str], int]:
    """For every tolerance a sweep of it around the scan (±step), a kli.sensitivity block (chained:
    each adds its contribution to the budget) and a display of its contribution; the chain ends in
    the uncertainty block. Earlier generated blocks are replaced. Returns (names added, scans)."""
    uid, added = add_uncertainty(model, sweep)
    params = _evaluation_params(model)
    gone = {str(n["id"]) for n in model["nodes"] if str(n.get("id", "")).startswith(GENERATED)}
    model["nodes"] = [n for n in model["nodes"] if str(n.get("id")) not in gone]
    model["links"] = [lk for lk in model["links"]
                      if (lk.get("from") or [None])[0] not in gone and (lk.get("to") or [None])[0] not in gone]
    model["links"] = [lk for lk in model["links"] if list(lk.get("to") or []) != [uid, "tolerances"]]
    x0, y0 = (list(sweep.get("position") or [0.0, 0.0]) + [0.0, 0.0])[:2]
    sid = str(sweep["id"])
    previous = None
    for k, row in enumerate(rows):
        target = node(model, row["block"])
        if target is None:
            raise SetupError(f"Tolerance {k + 1}: no block {row['block']!r} in the workflow.")
        if not any(s.get("name") == "pose" for s in target.get("sockets") or []):
            raise SetupError(f"Tolerance {k + 1}: the block {row['block']!r} cannot be moved (no pose input).")
        if any(list(lk.get("to") or []) == [row["block"], "pose"] for lk in model["links"]):
            raise SetupError(f"Tolerance {k + 1}: the pose of {row['block']!r} is driven already.")
        scale = UNIT[row["component"]]
        unit = "µm" if row["component"].startswith("d") else "µrad"
        label = f"{target.get('name') or row['block']} {row['component']} ±{row['uncertainty']:g} {unit}"
        tol = _add_node(model, "meta.sweep", f"kli_tol_{k + 1}", f"Tolerance: {label}",
                        (x0 + 720, y0 + 880 + 160 * k),
                        {"values": [-row["step"] * scale, row["step"] * scale], "component": row["component"],
                         "measure": "centre"})
        _link(model, tol, "drive", row["block"], "pose")
        _link(model, sid, "results", tol, "observe")
        sens = _add_node(model, kli_blocks.SENSITIVITY, f"kli_sens_{k + 1}", f"Sensitivity: {label}",
                         (x0 + 960, y0 + 880 + 160 * k),
                         {**params, "label": label, "uncertainty": row["uncertainty"] * scale})
        _link(model, tol, "results", sens, "scans")
        if previous is not None:
            _link(model, previous, "budget", sens, "previous")
        show = _add_node(model, "display.height_map", f"kli_show_sens_{k + 1}", f"Contribution: {label}",
                         (x0 + 1200, y0 + 880 + 160 * k), {"title": f"Contribution of {label}"})
        _link(model, sens, "contribution", show, "in")
        added += [f"Tolerance: {label}", f"Sensitivity: {label}"]
        previous = sens
    if previous is not None:
        _link(model, previous, "budget", uid, "tolerances")
    return added, 2 * len(rows)


# --------------------------------------------------------------------------- scanning the reference
#: the drive input of a block (a mirror's, a grating's since RTT-Fusion 0.8)
DRIVE_SOCKET = {"name": "drive", "direction": "in", "kind": "data", "accepts": ["drive"]}


def switch_scan(model: dict, sweep: dict, to: str, sample_id: str = "", reference_id: str = "") -> tuple[dict, dict]:
    """Moves the scan's drive to the reference mirror (`to` "reference") or back to the sample, and
    tells the evaluation blocks (parameter `scanned`). Returns (sample, the block now scanned)."""
    driven = _driven(model, sweep, "drive")
    mode = scan_mode(model, sweep)
    sample = sample_of(model, sweep, sample_id)
    if to == "reference":
        if reference_id:
            target = node(model, reference_id)
            if target is None:
                raise SetupError(f"No block {reference_id!r} in the workflow (panel: Reference).")
        elif mode == "reference" and driven is not None:
            target = driven
        else:
            plain = [n for n in model["nodes"] if _plain_mirror(n) and n is not sample]
            if len(plain) != 1:
                raise SetupError("Name the reference mirror in the panel (Reference): "
                                 f"{len(plain)} plain mirrors besides the sample.")
            target = plain[0]
    elif to == "sample":
        target = sample
        if _rigorous(sample):  # a grating block moves the surface it replaced (RTT-Fusion 0.8: drive, pose)
            sockets = target.get("sockets")
            if sockets and not any(s.get("name") == "drive" for s in sockets):
                sockets.append(dict(DRIVE_SOCKET))  # stored before the block had it
    else:
        raise SetupError(f"scan {to!r}: sample or reference")
    if not any(s.get("name") == "drive" for s in target.get("sockets") or [{"name": "drive"}]):
        raise SetupError(f"The block {target.get('name') or target.get('id')} has no drive input.")
    model["links"] = [lk for lk in model["links"] if list(lk.get("from") or []) != [sweep.get("id"), "drive"]]
    _link(model, str(sweep["id"]), "drive", str(target["id"]), "drive")
    for n in model["nodes"]:
        if n.get("type") in (kli_blocks.HEIGHT_MAP, kli_blocks.UNCERTAINTY, kli_blocks.SENSITIVITY, "eht.evaluate"):
            n.setdefault("params", {})["scanned"] = to
    return sample, target

