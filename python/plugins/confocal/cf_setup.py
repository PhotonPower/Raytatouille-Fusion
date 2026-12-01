"""The confocal set-up in the node workflow: objective, an area scan with the pupil model, a line
scan with rays, their height maps and the comparison with the topography (`kli.compare` of the
white-light plugin)."""

from __future__ import annotations

import json
from pathlib import Path

import cf_blocks
import cf_optics as co

COMPARE = "kli.compare"
#: sockets of the white-light plugin's comparison (it lives in another plugin's process)
_COMPARE_SOCKETS = [
    {"name": "height", "direction": "in", "kind": "data", "accepts": ["height_map"], "label": "height"},
    {"name": "reference", "direction": "in", "kind": "data", "accepts": ["height_map"], "label": "reference"},
    {"name": "difference", "direction": "out", "kind": "data", "accepts": ["height_map"], "label": "difference"},
    {"name": "profile", "direction": "out", "kind": "data", "accepts": ["result"], "label": "profile"},
]


class SetupError(ValueError):
    """The workflow lacks what an action needs; the message tells the user what to do."""


def _sockets(type_id: str) -> list[dict]:
    if type_id.startswith("confocal."):
        t = next(t for t in cf_blocks.node_types() if t.type_id == type_id)
        return [s.to_dict() for s in t.sockets]
    if type_id == COMPARE:
        return [dict(s) for s in _COMPARE_SOCKETS]
    from rtt_fusion.graph import builtin_registry, display

    registry = builtin_registry()
    display.register(registry)
    t = registry.get(type_id)
    if t is None:
        raise SetupError(f"this RTT-Fusion has no block type {type_id}")
    return [s.to_dict() for s in t.sockets]


def sample_grid(model: dict) -> tuple[str, dict] | None:
    """(name, grid sag) of the first mirror block of the workflow whose surface has a grid sag – the
    sample of an interferometer, to measure the same topography confocally."""
    for n in model.get("nodes", []):
        if n.get("type") != "rtt.mirror":
            continue
        elements = (n.get("params") or {}).get("rtt") or {}
        if isinstance(elements, str):
            elements = json.loads(elements)
        for element in elements.values():
            for surface in element.get("surfaces", []):
                for term in (surface.get("shape") or {}).get("terms") or []:
                    if isinstance(term, dict) and term.get("type") == "grid_sag":
                        return str(n.get("name") or n.get("id")), term
    return None


def embedded_objective(path: str) -> dict:
    """The objective's system and its glass catalogues (the .agf files next to it) as the workflow
    holds them: {"system_data", "catalog_data"} – a document with the set-up computes without the
    files."""
    try:
        system = json.loads(Path(path).read_text(encoding="utf-8"))
        catalogs = [co.read_catalog(c) for c in co.catalogs_next_to(path)]
    except (OSError, ValueError) as e:
        raise SetupError(f"Cannot read the objective {path}: {e}") from None
    return {"system_data": system, "catalog_data": catalogs}


def set_up(workflow: dict, objective_file: str, wavelength_nm: float = 0.0, grid: int = 121,
           line_points: int = 61) -> tuple[dict, list[str]]:
    """Adds the confocal blocks to `workflow` (created if empty); returns (workflow, notes)."""
    wf = dict(workflow or {})
    model = wf.get("model") or {"format": "rtt-fusion-graph", "version": 2, "nodes": [], "links": [],
                                "connections": []}
    wf["model"] = model
    model.setdefault("nodes", [])
    model.setdefault("links", [])
    taken = {str(n.get("id")) for n in model["nodes"]}
    if any(i.startswith("cf_") for i in taken):
        raise SetupError("The workflow has a confocal set-up already (blocks cf_…); delete it first.")
    y0 = max([float((n.get("position") or [0, 0])[1]) for n in model["nodes"]] + [-400.0]) + 400.0
    notes = []
    found = sample_grid(model)
    topo = {"shape": "grid", "grid": json.dumps(found[1])} if found else {"shape": "bump_and_groove"}
    notes.append(f"topography of {found[0]}" if found else "topography: bump and groove as the white-light example")

    def add(nid, type_id, name, x, y, params=None):
        model["nodes"].append({"id": nid, "type": type_id, "name": name, "position": [x, y0 + y],
                               "params": dict(params or {}), "sockets": _sockets(type_id)})

    def link(a, out, b, inp):
        model["links"].append({"from": [a, out], "to": [b, inp]})

    held = embedded_objective(objective_file)
    notes.append(f"objective {Path(objective_file).name} stored in the workflow"
                 + (f" with {len(held['catalog_data'])} glass catalogue(s)" if held["catalog_data"] else ""))
    add("cf_objective", cf_blocks.OBJECTIVE, "Objective", 0, 0,
        {"file": "", **held, "wavelength": float(wavelength_nm), "grid": int(grid)})
    for k, (model_name, label) in enumerate((("local", "area, pupil model"), ("rays", "line, rays"))):
        y = 260 * k
        scan_id, hm_id, cmp_id = f"cf_scan_{model_name}", f"cf_height_{model_name}", f"cf_compare_{model_name}"
        add(scan_id, cf_blocks.SCAN, f"Confocal scan ({label})", 240, y,
            {**topo, "model": model_name, "points_line": int(line_points)})
        link("cf_objective", "objective", scan_id, "objective")
        add(hm_id, cf_blocks.HEIGHT_MAP, f"Height map ({label})", 480, y)
        link(scan_id, "scan", hm_id, "scan")
        add(f"cf_show_height_{model_name}", "display.height_map", f"Confocal height ({label})", 720, y - 60,
            {"title": f"Confocal height map ({label})"})
        link(hm_id, "height", f"cf_show_height_{model_name}", "in")
        add(f"cf_show_response_{model_name}", "display.plot", f"Axial response ({label})", 480, y + 120,
            {"title": f"Confocal signal over z at the centre ({label})"})
        link(scan_id, "scan", f"cf_show_response_{model_name}", "in")
        add(cmp_id, COMPARE, f"Comparison ({label})", 720, y + 60)
        link(hm_id, "height", cmp_id, "height")
        link(scan_id, "topography", cmp_id, "reference")
        add(f"cf_show_profile_{model_name}", "display.plot", f"Profile ({label})", 960, y + 60,
            {"title": f"Confocal profile ({label})"})
        link(cmp_id, "profile", f"cf_show_profile_{model_name}", "in")
        if model_name == "local":
            add("cf_show_peak", "display.image", "Peak signal (area)", 720, y + 180, {"title": "Confocal peak signal"})
            link(hm_id, "peak", "cf_show_peak", "in")
            add("cf_show_deviation", "display.height_map", "Deviation (area)", 960, y - 60,
                {"title": "Confocal deviation from the topography"})
            link(cmp_id, "difference", "cf_show_deviation", "in")
    return wf, notes
