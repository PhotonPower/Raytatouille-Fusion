"""EHT on a Linnik system in the workflow engine (RTT-Fusion and Raytatouille, rigorous ray optics
with polarisation through the real objectives): the illumination made oblique, a polariser in
front of the tube lens, a sweep that turns it (0° p, 90° s) around the z-scan of the sample.

- `incidence_scale`: sin(angle of incidence at the sample) per tan(field angle of the source) of a
  Köhler Linnik – traced with Raytatouille (chief rays of the measurement path), linear for an
  aplanatic objective (the user's Linnik with the Zeiss 100×/0.95: 61.2);
- `eht_system`: the system with the source's field points on a disc around the angle that gives φ0
  (its radius in direction sines at the sample: the spatial coherence), the spectrum as weighted
  wavelengths equidistant in wavenumber, and an ideal polariser (axis x: p, the plane of incidence
  is xz) in front of the tube lens on every path;
- `eht_workflow`: the workflow model of it (RTT-Fusion `model_from_raytatouille`) with the z-scan,
  the polariser sweep (pose rz of the polariser, 0 and π/2), `eht.evaluate` and its displays.

The sample stays what the system has (an ideal mirror in the user's Linnik: then R is the
instrument alone); a real material is a Fresnel surface or a coating of the sample's element.
"""

from __future__ import annotations

import copy
import json
import math
from pathlib import Path

import numpy as np

import eht_model as em


class EngineError(ValueError):
    """A system that cannot be set up, with a message for the user."""


def _rt():
    try:
        import raytatouille as rt
    except ImportError:
        raise EngineError("EHT on a Linnik needs raytatouille") from None
    return rt


def rotation(deg) -> np.ndarray:
    """R = Rx·Ry·Rz (intrinsic X → Y → Z), Raytatouille's convention, angles in degrees."""
    a, b, c = (math.radians(float(v)) for v in (list(deg) + [0, 0, 0])[:3])
    rx = np.array([[1, 0, 0], [0, math.cos(a), -math.sin(a)], [0, math.sin(a), math.cos(a)]])
    ry = np.array([[math.cos(b), 0, math.sin(b)], [0, 1, 0], [-math.sin(b), 0, math.cos(b)]])
    rz = np.array([[math.cos(c), -math.sin(c), 0], [math.sin(c), math.cos(c), 0], [0, 0, 1]])
    return rx @ ry @ rz


def _library(catalogs):
    rt = _rt()
    lib = rt.MaterialLibrary()
    for c in catalogs:
        lib.add_catalog(str(c))
    return lib


def _element_of(system: dict, surface: str):
    """(element, its parent's children list) of the element that holds `surface`, at any depth."""
    def walk(node):
        for child in node.get("children", []):
            if any(str(s.get("id")) == surface for s in child.get("surfaces", [])):
                return child, node["children"]
            found = walk(child)
            if found is not None:
                return found
        return None
    found = walk(system["root"])
    if found is None:
        raise EngineError(f"no element with the surface {surface}")
    return found


def sample_surface(system: dict) -> str:
    """The surface the first path reflects on behind the beam splitter's way out – the sample (the
    first reflection that is not a beam splitter)."""
    for e in system["paths"][0]["events"]:
        if e.get("kind") == "reflect":
            element, _ = _element_of(system, str(e["surface"]))
            if element.get("type") == "mirror":
                return str(e["surface"])
    raise EngineError("the first path reflects on no mirror (the sample)")


def incidence_scale(system: dict, catalogs, wavelength_um: float = 0.455) -> float:
    """sin(angle of incidence at the sample) / tan(source field angle), from chief rays at small
    field angles of the first path (start at the system's origin, the field stop of a Köhler
    illumination)."""
    rt = _rt()
    sample = sample_surface(system)
    events = [str(e["surface"]) for e in system["paths"][0]["events"]]
    slot = events.index(sample) + 1  # slot 0 is the start
    values = []
    for theta in (0.1, 0.2):
        d = copy.deepcopy(system)
        d["fields"] = {"type": "angle_deg", "points": [{"x": theta}]}
        d["wavelengths"] = [{"um": wavelength_um, "reference": True}]
        try:
            cs = rt.compile(rt.System.from_json(json.dumps(d)), _library(catalogs))
        except Exception as e:  # noqa: BLE001 - raytatouille's errors, named
            raise EngineError(f"the Linnik cannot be compiled: {e}") from None
        rays = rt.trace.RayBatch(1)
        t = math.radians(theta)
        rays.pos_x[:] = 0.0
        rays.pos_y[:] = 0.0
        rays.pos_z[:] = -1e-3
        rays.dir_x[:] = math.sin(t)
        rays.dir_y[:] = 0.0
        rays.dir_z[:] = math.cos(t)
        rays.wl[:] = 0
        rays.weight[:] = 1.0
        _, paths = rt.trace.trace(cs, rays, path=0, record_path=True)
        pos = np.asarray(paths.position)[0]
        if not np.all(np.isfinite(pos[slot])):
            raise EngineError("the chief ray does not reach the sample")
        v = pos[slot] - pos[slot - 1]
        v = v / np.linalg.norm(v)
        values.append(math.hypot(v[0], v[1]) / math.tan(t))
    return float(np.mean(values))


def eht_system(system: dict, instrument: em.Instrument, scale: float, rings: int = 1) -> dict:
    """The Linnik made an EHT: oblique source points, weighted spectrum, polariser before the tube lens."""
    d = copy.deepcopy(system)
    centre = math.degrees(math.atan(math.sin(math.radians(instrument.angle_deg)) / scale))
    points = [{"x": centre}]
    for k in range(1, max(int(rings), 0) + 1):
        radius = math.degrees(instrument.source_radius * k / max(rings, 1) / scale)
        for j in range(6 * k):
            a = 2 * math.pi * j / (6 * k)
            points.append({"x": centre + radius * math.cos(a), "y": radius * math.sin(a)})
    d["fields"] = {"type": "angle_deg", "points": points}
    lam, w = instrument.spectrum()
    mid = int(np.argmax(w))
    d["wavelengths"] = [{"um": round(float(v) / 1000, 9), "weight": round(float(x) * len(lam), 9),
                         **({"reference": True} if k == mid else {})} for k, (v, x) in enumerate(zip(lam, w, strict=True))]
    # the polariser 5 mm in front of the surface before the detector (the tube lens), facing like it
    last = [str(e["surface"]) for e in d["paths"][0]["events"]]
    tube = last[-2]
    element, siblings = _element_of(d, tube)
    pose = element.get("pose") or {}
    position = np.array(pose.get("position", [0.0, 0.0, 0.0]), dtype=float)
    rot = pose.get("rotation_deg", [0.0, 0.0, 0.0])
    axis = rotation(rot) @ np.array([0.0, 0.0, 1.0])
    pol = {"type": "thin_element", "name": "Polarisator EHT",
           "pose": {"position": [float(v) for v in position - 5.0 * axis], "rotation_deg": list(rot)},
           "surfaces": [{"id": "EHT_POL", "aperture": {"type": "circular", "radius": 25.0},
                         "interaction": {"type": "ideal_polarizer", "transmission_axis": [1.0, 0.0, 0.0]}}]}
    siblings.insert(siblings.index(element), pol)
    for p in d["paths"]:
        events = p["events"]
        names = [str(e["surface"]) for e in events]
        if tube in names:
            events.insert(len(names) - 1 - names[::-1].index(tube), {"surface": "EHT_POL", "kind": "transmit"})
    # weights of wavelengths need schema 0.9; keep a newer one (compare as numbers, not as text)
    version = tuple(int(x) for x in str(d.get("schema_version", "0.9.0")).split(".")[:3] if x.isdigit())
    if version < (0, 9, 0):
        d["schema_version"] = "0.9.0"
    return d


def eht_workflow(system: dict, catalogs, z_nm: np.ndarray, evaluate_params: dict) -> dict:
    """The workflow document: the system's model with the z-scan of the sample, the polariser sweep
    around it, eht.evaluate and displays."""
    import eht_blocks
    from rtt_fusion.graph import io, model_from_raytatouille, workflow

    rt = _rt()
    try:
        model = model_from_raytatouille(rt.System.from_json(json.dumps(system)))
    except Exception as e:  # noqa: BLE001
        raise EngineError(f"no workflow from the system: {e}") from None
    for node in model.nodes.values():
        if node.type_id == "rtt.source":
            node.params["rtt_catalogs"] = [str(c) for c in catalogs]
    registry, _ = workflow.registry()
    doc = workflow.model_document(model, registry)
    m = doc["model"]
    sample_el, _ = _element_of(system, sample_surface(system))
    pol_el, _ = _element_of(system, "EHT_POL")

    def block_of(element):
        name = str(element.get("name"))
        found = next((n for n in m["nodes"] if str(n.get("name")) == name), None)
        if found is None:
            raise EngineError(f"no block for the element {name}")
        return str(found["id"])
    sample_id, pol_id = block_of(sample_el), block_of(pol_el)
    camera = next((n for n in m["nodes"] if n.get("type") == "rtt.detector"), None)
    if camera is None:
        raise EngineError("the system has no detector (the camera)")
    sweep_type = registry.get("meta.sweep")

    def add(nid, type_id, name, params, x, y):
        t = registry.get(type_id) or next(t for t in eht_blocks.node_types() if t.type_id == type_id)
        m["nodes"].append({"id": nid, "type": type_id, "name": name, "position": [x, y], "params": params,
                           "sockets": [s.to_dict() for s in t.sockets]})
    assert sweep_type is not None
    y0 = max(float((n.get("position") or [0, 0])[1]) for n in m["nodes"]) + 300.0
    add("eht_zscan", "meta.sweep", "z-scan of the sample", {"values": [float(v) * 1e-6 for v in z_nm],
                                                             "measure": "centre"}, 0.0, y0)
    add("eht_polariser", "meta.sweep", "polariser p / s", {"values": [0.0, math.pi / 2], "component": "rz",
                                                           "measure": "centre"}, 240.0, y0)
    add("eht_evaluate", eht_blocks.EVALUATE, "EHT evaluation", dict(evaluate_params), 480.0, y0)
    links = m.setdefault("links", [])
    links += [{"from": ["eht_zscan", "drive"], "to": [sample_id, "drive"]},
              {"from": [str(camera["id"]), "image"], "to": ["eht_zscan", "observe"]},
              {"from": ["eht_polariser", "drive"], "to": [pol_id, "pose"]},
              {"from": ["eht_zscan", "results"], "to": ["eht_polariser", "observe"]},
              {"from": ["eht_polariser", "results"], "to": ["eht_evaluate", "scans"]}]
    from rtt_fusion.graph import display

    disp = display  # noqa: F841 - registered in workflow.registry
    for k, (out, kind, title) in enumerate((("psi", "display.image", "Ψ map"), ("delta", "display.image", "Δ map"),
                                            ("height", "display.height_map", "Height h"),
                                            ("raw_height", "display.height_map", "Height H"))):
        add(f"eht_show_{out}", kind, title, {"title": title}, 720.0, y0 - 120 + 90 * k)
        links.append({"from": ["eht_evaluate", out], "to": [f"eht_show_{out}", "in"]})
    io.model_from_dict(m, _registry_with_eht(registry))  # it reads back
    return doc


def _registry_with_eht(registry):
    import eht_blocks

    for t in eht_blocks.node_types():
        if registry.get(t.type_id) is None:
            registry.add(t)
    return registry


def catalogs_next_to(path: str) -> list[str]:
    return sorted(str(p) for p in Path(path).resolve().parent.glob("*.agf"))
