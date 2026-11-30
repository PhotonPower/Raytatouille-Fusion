"""The EHT set-up in the node workflow: sample scan, calibration scan of a normal, evaluation,
comparison of the corrected height with the topography (kli.compare) and the displays."""

from __future__ import annotations

import eht_blocks

COMPARE = "kli.compare"
_COMPARE_SOCKETS = [
    {"name": "height", "direction": "in", "kind": "data", "accepts": ["height_map"], "label": "height"},
    {"name": "reference", "direction": "in", "kind": "data", "accepts": ["height_map"], "label": "reference"},
    {"name": "difference", "direction": "out", "kind": "data", "accepts": ["height_map"], "label": "difference"},
    {"name": "profile", "direction": "out", "kind": "data", "accepts": ["result"], "label": "profile"},
]


class SetupError(ValueError):
    """The workflow lacks what an action needs."""


def _sockets(type_id: str) -> list[dict]:
    if type_id.startswith("eht."):
        t = next(t for t in eht_blocks.node_types() if t.type_id == type_id)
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


def set_up(workflow: dict, instrument: dict, normal: str = "quartz", sample: str = "gold_bars") -> tuple[dict, list[str]]:
    """Adds the EHT blocks (sample: the paper's gold bars or its Silitec surface) with the
    instrument parameters given."""
    wf = dict(workflow or {})
    model = wf.get("model") or {"format": "rtt-fusion-graph", "version": 2, "nodes": [], "links": [], "connections": []}
    wf["model"] = model
    model.setdefault("nodes", [])
    model.setdefault("links", [])
    if any(str(n.get("id", "")).startswith("eht_") for n in model["nodes"]):
        raise SetupError("The workflow has an EHT set-up already (blocks eht_…); delete it first.")
    y0 = max([float((n.get("position") or [0, 0])[1]) for n in model["nodes"]] + [-400.0]) + 400.0
    added = []

    def add(nid, type_id, name, x, y, params=None):
        model["nodes"].append({"id": nid, "type": type_id, "name": name, "position": [x, y0 + y],
                               "params": dict(params or {}), "sockets": _sockets(type_id)})
        added.append(name)

    def link(a, out, b, inp):
        model["links"].append({"from": [a, out], "to": [b, inp]})

    title = {"gold_bars": "gold bars", "silitec": "Silitec surface"}.get(sample, sample)
    add("eht_scan", eht_blocks.SCAN, f"EHT scan ({title})", 0, 0, {"sample": sample, **instrument})
    add("eht_normal", eht_blocks.SCAN, f"EHT scan of the normal ({normal})", 0, 200,
        {"sample": "uniform", "substrate": normal, "points": 16, "field": 5.0, **instrument})
    add("eht_evaluate", eht_blocks.EVALUATE, "EHT evaluation", 260, 60, {"calibration": "normal", "normal": normal})
    link("eht_scan", "scans", "eht_evaluate", "scans")
    link("eht_scan", "setup", "eht_evaluate", "setup")
    link("eht_normal", "scans", "eht_evaluate", "calibration")
    views = (("psi", "display.image", "Ψ map"), ("delta", "display.image", "Δ map"),
             ("height", "display.height_map", "Height h (corrected)"), ("raw_height", "display.height_map", "Height H"),
             ("materials", "display.image", "Material map"), ("diagram", "display.image", "Ψ–Δ diagram"))
    if sample == "silitec":
        views += (("thickness", "display.height_map", "Oxide thickness"),)
    for k, (out, kind, title) in enumerate(views):
        nid = f"eht_show_{out}"
        add(nid, kind, title, 520, -120 + 90 * k, {"title": title})
        link("eht_evaluate", out, nid, "in")
    add("eht_compare", COMPARE, "Comparison (h)", 520, 440)
    link("eht_evaluate", "height", "eht_compare", "height")
    link("eht_scan", "topography", "eht_compare", "reference")
    add("eht_show_profile", "display.plot", "Profile (h)", 780, 440, {"title": "EHT: corrected height"})
    link("eht_compare", "profile", "eht_show_profile", "in")
    return wf, added
