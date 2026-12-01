"""Confocal plugin: a point-scanning confocal microscope with a z-scan on an objective's
Raytatouille system.

References, independent of the plugin: an objective of ideal lenses (Raytatouille ADR 0031: a
collinear map, the focus exact) whose confocal response for a plane mirror is the 1D integral
U(δ) = ∫₀¹ exp(2ikδ/√(1 + (ρ tan θm)²)) 2ρ dρ over equal-area pupil rings (the rays carry equal
power), I = |U|² – the reference of the pupil model; a tilted plane's heights are a plane of known
slope; a shifted response peaks at its shift. The double pass needs elements whose optical path is
the same both ways: an ideal lens is exact only in its design direction, so the ray model is
checked on an objective of glass (a plano-convex N-BK7 lens at NA 0.06, well corrected) against
the pupil model, which uses only the forward pass – for a well-corrected objective both must agree,
for defocus and tilt; at NA 0.15 the same lens is aberrated (above λ/14) and they part. Needs numpy, scipy, raytatouille and RTT-Fusion with height
maps (skips with 77 otherwise).
"""

import json
import math
import sys
import tempfile
import warnings
from pathlib import Path

try:
    import numpy as np
    import raytatouille  # noqa: F401
    import scipy  # noqa: F401
    from rtt_fusion.graph.heightmap import HeightMap
except ImportError:
    sys.exit(77)

root = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(root / "python"))
sys.path.insert(0, str(root / "python" / "plugins" / "confocal"))
sys.path.insert(0, str(root / "python" / "plugins" / "kli"))

from nfcad import UserError  # noqa: E402
from rtt_fusion.graph import Graph, Node, workflow  # noqa: E402
from rtt_fusion.graph import io as graph_io  # noqa: E402
from rtt_fusion.graph.execute import Context  # noqa: E402
from rtt_fusion.graph.model import NodeType  # noqa: E402
from rtt_fusion.graph.remote import RemoteEvaluator  # noqa: E402

import cf_blocks  # noqa: E402
import cf_optics as co  # noqa: E402
import cf_signal as cs  # noqa: E402
import kli_blocks  # noqa: E402
from confocal_plugin import ConfocalPlugin  # noqa: E402

warnings.simplefilter("ignore")  # Raytatouille's notes on grid sags reaching beyond their aperture

def assert_checkable(model: dict, types: list) -> None:
    """Every block type has unique socket names, and the workflow has no loop on the socket level
    (#216: an input and an output of the same name made every workflow with the block a loop)."""
    import collections

    from rtt_fusion.graph.validate import validate

    for t in types:
        twice = [n for n, k in collections.Counter(s.name for s in t.sockets).items() if k > 1]
        assert not twice, (t.type_id, twice)
    registry, _ = workflow.registry()
    for t in types:
        registry.add(t)
    m = graph_io.model_from_dict(model, registry)
    g = Graph()
    for n in m.nodes.values():
        g.add(n)
    g.links = list(m.links)
    bad = [d for d in validate(g, registry) if d.code in ("graph.cycle", "graph.socket_duplicate")]
    assert not bad, bad

NM = 1e-6
LAM_UM = 0.5
F_OBJ = 2.0
TAN_M = 0.75  # sin θm = 0.6
SYSTEM = {
    "schema_version": "0.11.0", "name": "ideal confocal objective", "units": {"length": "mm", "wavelength": "um"},
    "object": {"at_infinity": False, "distance": 164.5},
    "wavelengths": [{"um": LAM_UM, "reference": True}],
    "aperture": {"type": "object_na", "value": TAN_M * F_OBJ / 164.5},
    "fields": {"type": "object_height", "points": [{}]},
    "root": {"type": "assembly", "name": "microscope", "children": [
        {"type": "thin_element", "name": "tube lens", "surfaces": [{
            "id": "TL", "aperture": {"type": "circular", "radius": 15.0},
            "interaction": {"type": "ideal_lens", "focal_length": 164.5, "object_distance": 164.5}}]},
        {"type": "stop", "name": "stop", "pose": {"position": [0.0, 0.0, 99.99]},
         "surfaces": [{"id": "STO", "aperture": {"type": "circular", "radius": 5.0}}]},
        {"type": "thin_element", "name": "objective", "pose": {"position": [0.0, 0.0, 100.0]}, "surfaces": [{
            "id": "OB", "aperture": {"type": "circular", "radius": 5.0},
            "interaction": {"type": "ideal_lens", "focal_length": F_OBJ}}]},
        {"type": "detector", "name": "sample plane", "pose": {"position": [0.0, 0.0, 100.0 + F_OBJ]},
         "surfaces": [{"id": "IMG", "aperture": {"type": "circular", "radius": 0.5}}]}]},
    "paths": [{"name": "main", "events": [{"surface": "TL", "kind": "transmit"}, {"surface": "STO"},
                                          {"surface": "OB", "kind": "transmit"},
                                          {"surface": "IMG"}]}],
}
K = 2 * math.pi / (LAM_UM * 1e-3)
CATALOG = ("NM N-BK7 2 517642.251 1.5168 64.17 0 1\n"
           "CD 1.03961212 6.00069867E-03 0.231792344 2.00179144E-02 1.01046945 103.560653 0 0\n"
           "LD 0.3 2.5\n")
GLASS = json.loads(json.dumps(SYSTEM))
GLASS["aperture"]["value"] = 0.6 / 164.5  # beam radius 0.6 mm on a 10 mm lens: NA ≈ 0.06
# the stop limits both ways (as in a real objective): a tilted mirror's return is cut by it
GLASS["root"]["children"][1]["surfaces"][0]["aperture"]["radius"] = 0.6005
GLASS["root"]["children"][2:] = [
    {"type": "lens", "name": "lens", "material": "TEST:N-BK7", "pose": {"position": [0.0, 0.0, 100.0]}, "surfaces": [
        {"id": "L.1", "shape": {"base": {"type": "conic", "radius": 5.17}}, "aperture": {"type": "circular", "radius": 3.0}},
        {"id": "L.2", "pose": {"position": [0.0, 0.0, 3.0]}, "aperture": {"type": "circular", "radius": 3.0}}]},
    {"type": "detector", "name": "sample plane", "pose": {"position": [0.0, 0.0, 103.0 + 8.02]},
     "surfaces": [{"id": "IMG", "aperture": {"type": "circular", "radius": 0.5}}]}]
GLASS["paths"][0]["events"] = [{"surface": "TL", "kind": "transmit"}, {"surface": "STO"}, {"surface": "L.1"},
                               {"surface": "L.2"}, {"surface": "IMG"}]


def closed_form(delta):
    """I(δ) of a plane mirror, ideal pinhole, by quadrature over ρ² (equal areas)."""
    s = (np.arange(20000) + 0.5) / 20000  # ρ²
    cos_t = 1 / np.sqrt(1 + s * TAN_M ** 2)
    return np.abs(np.exp(2j * K * np.outer(np.atleast_1d(delta), cos_t)).mean(axis=1)) ** 2


obj = co.load(json.loads(json.dumps(SYSTEM)), [], 0.0, 121)

# ---- the objective: aperture, focus, no wavefront error, no losses
assert abs(obj.na - 0.6) < 2e-3, obj.na
assert abs(obj.zf - (100.0 + F_OBJ)) < 2e-6, obj.zf
assert np.abs(obj.W).max() * K < 1e-3 and np.allclose(obj.T, 1.0)
assert obj.count == obj.W.size
back = co.Objective.from_dict(obj.to_dict())
assert back.zf == obj.zf and np.array_equal(back.W, obj.W) and back.count == obj.count

# ---- a plane mirror: the pupil model against the integral
deltas = np.array([0.0, 0.2, 0.4, 0.6, 0.9, 1.4]) * 1e-3
ref = closed_form(deltas)
pupil = obj.response(deltas, [0.0])[0]
assert np.abs(pupil - ref).max() < 0.01, (pupil, ref)
fwhm_ref = 2 * float(np.interp(0.5, closed_form(np.linspace(0, 2e-3, 2001))[::-1], np.linspace(0, 2e-3, 2001)[::-1]))
assert abs(obj.fwhm / fwhm_ref - 1) < 0.02, (obj.fwhm, fwhm_ref)

assert obj.response([0.0], [2.0])[0, 0] == 0.0  # steeper than the aperture: nothing returns
assert obj.response([0.0], [0.2])[0, 0] < obj.response([0.0], [0.1])[0, 0] < closed_form(0.0)[0]

# ---- the double pass on a glass objective equals the pupil model (reciprocity): defocus and tilt
tmp = Path(tempfile.mkdtemp())
(tmp / "test.agf").write_text(CATALOG, encoding="utf-8")
(tmp / "glass.rtt.json").write_text(json.dumps(GLASS), encoding="utf-8")
glass = co.load(str(tmp / "glass.rtt.json"), [], 0.0, 81)
assert glass.catalogs == [str((tmp / "test.agf").resolve())] and abs(glass.na - 0.06) < 0.005, glass.na
assert glass.wavefront_rms < 1 / 14, glass.wavefront_rms
wide = json.loads(json.dumps(GLASS))
wide["aperture"]["value"] = 1.5 / 164.5
wide["root"]["children"][1]["surfaces"][0]["aperture"]["radius"] = 1.5005
(tmp / "wide.rtt.json").write_text(json.dumps(wide), encoding="utf-8")
assert co.load(str(tmp / "wide.rtt.json"), [], 0.0, 41).wavefront_rms > 1 / 14  # NA 0.15: aberrated
g_fwhm = glass.fwhm
g_peak = glass.response([0.0], [0.0])[0, 0]
# the main lobe: the same peak within 3 %, the same shape within 10 % of the peak once the peaks are
# aligned (the double pass through a lens without the sine condition is slightly skew, the pupil
# model symmetric); the two models put the focus a little apart (a constant offset of a few per cent
# of the FWHM – it cancels in relative heights; for the Zeiss 100×/0.95: 20 nm of 377 nm)
dz_g = np.linspace(-0.7, 0.7, 29) * g_fwhm
model = glass.response(dz_g, [0.0])[0]
traced = np.array([glass.double_pass(float(d)) for d in dz_g])


def vertex(y):
    c = np.polyfit(dz_g, y, 4)
    fine = np.linspace(dz_g[0], dz_g[-1], 2001)
    return fine[np.argmax(np.polyval(c, fine))]


offset = vertex(traced) - vertex(model)
assert abs(offset) < 0.08 * g_fwhm, offset / g_fwhm
aligned = np.interp(dz_g, dz_g - offset, traced)
inner = np.abs(dz_g) < 0.6 * g_fwhm
assert abs(model.max() - traced.max()) < 0.03 * g_peak, (model.max(), traced.max())
assert np.abs(model - aligned)[inner].max() < 0.10 * g_peak, ((model - aligned) / g_peak)[inner]
for slope in (0.01, 0.02):
    h, ext = cs.topography("tilt", 41, 400.0, slope=slope * 1000)  # nm per µm = slope × 1000
    model = glass.response([0.0], [slope])[0, 0]
    traced = glass.double_pass(0.0, cs.grid_term(h, ext))
    assert abs(model - traced) < 0.03 * g_peak and model < 0.95 * g_peak, (slope, model / g_peak, traced / g_peak)

# ---- evaluation: a response shifted by δ* peaks at δ* (every method)
z = np.arange(-1.5e-3, 1.5e-3 + 1e-9, fwhm_ref / 8)
shifts = np.array([[0.0, 37e-6, -91e-6], [150e-6, -220e-6, 5e-6]])
frames = closed_form((z[:, None, None] - shifts[None]).reshape(-1)).reshape(len(z), 2, 3)
for method, tol in (("parabola", 3.0), ("centroid", 1.0), ("sinc2", 2.0), ("peak", fwhm_ref / 16 / NM)):
    ev = cs.evaluate(z, frames, method, fwhm=fwhm_ref)
    assert ev.valid.all() and np.abs(ev.zero - shifts).max() < tol * NM, (method, (ev.zero - shifts) / NM)
dark = frames.copy()
dark[:, 0, 0] = 0.0
dark[:, 1, 2] *= 0.01
dark[:, 0, 1] = closed_form(z - z[-1])  # peak at the end of the scan
ev = cs.evaluate(z, dark, "parabola")
assert ev.dropped == {"no signal": 1, "weak (steep or off the sample)": 1, "peak at an end of the scan": 1}
assert "without height" in ev.note()

# ---- local model: a tilted plane gives its slope; the bump and groove within a few nm
tab = cs.table(obj, 2.5e-3)
h, ext = cs.topography("tilt", 41, 20.0, slope=30.0)  # 30 nm per µm
z = cs.auto_deltas(h, obj.fwhm)
ev = cs.evaluate(z, cs.scan_local(tab, h, ext, z), "parabola")
ok = ev.valid
xx = np.meshgrid(*[(np.arange(41) - 20) * 20.0 / 41 * 1e-3] * 2)[0]
fit = np.polyfit(xx[ok], ev.zero[ok], 1)[0]
assert abs(fit / 0.03 - 1) < 0.01, fit
h, ext = cs.topography("bump_and_groove", 61, 30.0)
z = cs.auto_deltas(h, obj.fwhm)
ev = cs.evaluate(z, cs.scan_local(tab, h, ext, z), "parabola")
d = (ev.zero - h)[ev.valid]
assert ev.valid.all() and np.abs(d - d.mean()).max() < 5 * NM, np.abs(d - d.mean()).max() / NM

# ---- rays along a line on a tilted plane (glass objective): the slope within 1 %
h, ext = cs.topography("tilt", 81, 2000.0, slope=1.0)  # 1 nm per µm over 2 mm
xs = np.linspace(-0.4, 0.4, 5)
z = cs.auto_deltas(np.array([[-0.4e-3, 0.4e-3]]), g_fwhm, g_fwhm / 8, 1.5 * g_fwhm)
z_line = cs.evaluate(z, cs.scan_rays(glass, h, ext, xs, z), "centroid").zero[0]  # small heights: unbiased
assert abs(np.polyfit(xs, z_line, 1)[0] / 0.001 - 1) < 0.01, np.polyfit(xs, z_line, 1)[0]

# ---- blocks: catalogue, through the engine's remote evaluator, comparison with kli.compare
plugin = ConfocalPlugin()
catalogue = plugin.blocks()
assert [c["type"] for c in catalogue] == list(cf_blocks.TYPES)
for entry in catalogue:
    assert entry["representations"] == [] and all(s.kind.value == "data" for s in NodeType.from_dict(entry).sockets)
with tempfile.TemporaryDirectory() as d:
    path = Path(d) / "objective.rtt.json"
    path.write_text(json.dumps(SYSTEM), encoding="utf-8")
    g = Graph()
    g.add(Node("o", cf_blocks.OBJECTIVE, params={"file": str(path), "grid": 61}))
    g.add(Node("s", cf_blocks.SCAN, params={"shape": "bump_and_groove", "points": 41, "size": 30.0}))
    g.add(Node("h", cf_blocks.HEIGHT_MAP, params={"method": "parabola"}))
    remote = RemoteEvaluator("confocal", lambda _p, r: plugin.evaluate_block(r), frozenset(), Path(d) / "x")
    o = remote(Context(g, shared={}), g.nodes["o"], "objective", {})
    result = remote(Context(g, shared={}), g.nodes["s"], "scan", {"objective": [o]})
    topo = remote(Context(g, shared={}), g.nodes["s"], "topography", {"objective": [o]})
    hm = remote(Context(g, shared={}), g.nodes["h"], "height", {"scan": [result]})
    peak = remote(Context(g, shared={}), g.nodes["h"], "peak", {"scan": [result]})
    assert isinstance(hm, HeightMap) and isinstance(topo, HeightMap) and hm.heights.shape == (41, 41)
    assert peak.unit == "of the source" and len(result.results) == len(result.values) == len(result.measures)
    _, profile, stats = kli_blocks.compare({}, hm, (topo.heights, topo.extent))
    assert stats["rms"] < 3.0 and stats["valid"] == 1.0, stats
    # a missing objective is the user's to fix
    bad = plugin.evaluate_block({"node": {"id": "o", "type": cf_blocks.OBJECTIVE, "params": {}}, "socket": "objective",
                                 "inputs": {}, "folders": {}, "out": str(Path(d) / "y")})
    assert not bad["ok"] and "choose the objective" in bad["error"]

    # ---- the set-up action on a workflow with an interferometer's sample (its grid sag is measured)
    grid = cs.grid_term(*cs.topography("bump_and_groove", 41, 30.0))
    wf = {"model": {"format": "rtt-fusion-graph", "version": 2, "nodes": [
        {"id": "Probe", "type": "rtt.mirror", "name": "Probe", "position": [1100.0, 0.0], "params": {
            "surfaces": ["SPM"], "rtt": {"/root/children/4": {"type": "mirror", "surfaces": [{
                "id": "SPM", "shape": {"base": {"type": "plane"}, "terms": [grid]}}]}}}}], "links": [],
        "connections": []}}

    class Ctx:
        def __init__(self, wf, params):
            self.wf, self.params, self.target = wf, plugin.convert_params(params), {}

        def workflow(self):
            return json.loads(json.dumps(self.wf))

        def set_workflow(self, w):
            self.wf = w

    ctx = Ctx(wf, {"objective": str(path), "grid": 61})
    assert "topography of Probe" in plugin.set_up(ctx)
    model = ctx.wf["model"]
    types = {n["type"] for n in model["nodes"]}
    assert {cf_blocks.OBJECTIVE, cf_blocks.SCAN, cf_blocks.HEIGHT_MAP, "kli.compare", "display.height_map",
            "display.plot", "display.image"} <= types
    scans = [n for n in model["nodes"] if n["type"] == cf_blocks.SCAN]
    assert sorted(n["params"]["model"] for n in scans) == ["local", "rays"]
    assert all(json.loads(n["params"]["grid"]) == grid for n in scans)
    by_id = {n["id"]: n for n in model["nodes"]}
    for link in model["links"]:
        (a, out), (b, inp) = link["from"], link["to"]
        so = next(s for s in by_id[a]["sockets"] if s["name"] == out)
        si = next(s for s in by_id[b]["sockets"] if s["name"] == inp)
        assert so["accepts"] == si["accepts"], link
    registry, _ = workflow.registry()
    for t in cf_blocks.node_types() + kli_blocks.node_types():
        registry.add(t)
    graph_io.model_from_dict({**model, "nodes": [n for n in model["nodes"] if n["type"] != "rtt.mirror"],
                              "links": model["links"]}, registry)
    assert_checkable(model, cf_blocks.node_types() + kli_blocks.node_types())
    # the set-up stores the objective in the workflow: no file is named, the document computes without it
    held = by_id["cf_objective"]["params"]
    assert held["file"] == "" and held["system_data"] == SYSTEM and held["catalog_data"] == []

    try:
        plugin.set_up(Ctx(ctx.wf, {"objective": str(path)}))
        raise AssertionError("twice")
    except UserError as e:
        assert "already" in str(e)
    try:
        plugin.set_up(Ctx(wf, {}))
        raise AssertionError("no objective")
    except UserError as e:
        assert "Choose the objective" in str(e)

# ---- an objective of glass held by the workflow with its catalogue: computes after the files are gone
with tempfile.TemporaryDirectory() as d:
    path = Path(d) / "glass.rtt.json"
    path.write_text(json.dumps(GLASS), encoding="utf-8")
    (Path(d) / "test.agf").write_text(CATALOG, encoding="utf-8")
    import cf_setup  # noqa: E402

    held = cf_setup.embedded_objective(str(path))
    assert [c["name"] for c in held["catalog_data"]] == ["TEST"] and held["system_data"] == GLASS
    from_file = cf_blocks.objective({"file": str(path), "grid": 41})
    file_pass = from_file.double_pass(0.0)
assert not path.exists()
for params in ({**held, "grid": 41}, {**held, "system_data": json.dumps(GLASS), "grid": 41}):
    from_doc = cf_blocks.objective(params)
    assert abs(from_doc.na - from_file.na) < 1e-12 and abs(from_doc.fwhm - from_file.fwhm) < 1e-12
    assert abs(from_doc.double_pass(0.0) - file_pass) < 1e-9  # the rays use the held catalogue
    again = co.Objective.from_dict(from_doc.to_dict())  # as the scan block gets it
    assert abs(again.double_pass(0.0) - file_pass) < 1e-9
try:
    cf_setup.embedded_objective(str(path))
    raise AssertionError("gone")
except cf_setup.SetupError as e:
    assert "Cannot read the objective" in str(e)

print("confocal plugin: ok")
