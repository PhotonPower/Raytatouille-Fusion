"""White-light interferometry plugin (concept KL-Interferometrie, RTT-Fusion
docs/konzept-plugin-kl-interferometrie.md; reference cases a–e of its section 8).

References: closed forms of two-beam short-coherence interferometry, independent of the plugin –
I(z) = Σ w [1 + cos(4π (z − z*) cos θ / λ)] per pixel with a known z* (cases a–c, e), the fringe
period λ/(2 cos θ) (d, e), the repetition 1/(2 Δσ) of equidistant wavenumbers, the definition of
weights (S(λ) λ², mean 1); and a Michelson computed by the real RTT-Fusion/Raytatouille engine with
a tilted mirror (a plane of known slope). The blocks are run through the engine's remote
evaluator (as in the app) and in the plugin, the actions on a workflow like the user's Linnik.
Needs numpy and RTT-Fusion with height maps (graph.heightmap; skips with 77 otherwise).
"""

import json
import math
import sys
import tempfile
import warnings
from pathlib import Path

try:
    import numpy as np
    from rtt_fusion.graph.heightmap import HeightMap
except ImportError:
    sys.exit(77)

root = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(root / "python"))
sys.path.insert(0, str(root / "python" / "plugins" / "kli"))

from nfcad import UserError  # noqa: E402
from rtt_fusion.graph import Graph, Node, builtin_registry, display, workflow  # noqa: E402
from rtt_fusion.graph import io as graph_io  # noqa: E402
from rtt_fusion.graph.execute import Context  # noqa: E402
from rtt_fusion.graph.imaging import Image  # noqa: E402
from rtt_fusion.graph.meta import MetaResult  # noqa: E402
from rtt_fusion.graph.model import NodeType  # noqa: E402
from rtt_fusion.graph.remote import RemoteEvaluator  # noqa: E402

import kli_blocks  # noqa: E402
import kli_setup  # noqa: E402
import kli_signal as ks  # noqa: E402
import kli_uncertainty as ku  # noqa: E402
from kli_plugin import WhiteLightPlugin  # noqa: E402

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


NM = 1e-6  # mm


def synthetic(zstar, z, lam_nm, weights, cos_t=(1.0,), contrast=1.0, background=None):
    """Frames I(z) = Σ w [b + c b cos(4π (z − z*) cos θ / λ)] averaged over cos θ (z, z* in mm)."""
    lam = np.asarray(lam_nm, dtype=float) * NM
    w = np.asarray(weights, dtype=float)
    ct = np.asarray(cos_t, dtype=float)
    b = np.ones_like(zstar) if background is None else background
    out = []
    for k, zz in enumerate(z):
        ph = 4 * np.pi * (zz - zstar)[..., None, None] * ct[None, None, None, :] / lam[None, None, :, None]
        bk = b[k] if b.ndim == 3 else b
        fr = (bk[..., None] * (1 + contrast * np.cos(ph).mean(-1)) * w).sum(-1)
        out.append(fr)
    return out


LAM, W = ks.sample_spectrum("gaussian", 15, ks.band_of("gaussian", centre=560, fwhm=120), centre=560, fwhm=120)
Z = np.arange(-1.6e-3, 1.6e-3 + 1e-9, 40e-6)
EXTENT = (-0.12, 0.12, -0.09, 0.09)
NY, NX = 18, 24
YY, XX = np.mgrid[0:NY, 0:NX]


def heights(scan, method, **kw):
    e = ks.evaluate(scan, method, **kw)
    return -e.zero, e  # here h is the sag: equal paths at z* = −sag


# ---- spectrum: equidistant wavenumbers, weights S(λ) λ² with mean 1
assert np.allclose(np.diff(1 / LAM), np.diff(1 / LAM)[0], rtol=1e-9)
dens = ks.spectrum_density("gaussian", LAM, centre=560, fwhm=120) * LAM ** 2
assert np.allclose(W, dens / dens.mean(), rtol=1e-12) and abs(W.mean() - 1) < 1e-12
lo, hi = ks.band_of("gaussian", centre=560, fwhm=120)
assert abs((lo + hi) / 2 - 560) < 1.0 and abs(hi - lo - 2 * 120 / (2 * math.sqrt(2 * math.log(2))) * math.sqrt(
    2 * math.log(100))) < 1.0  # Gaussian down to 1 %
bb = ks.spectrum_density("blackbody", np.array([500.0, 1000.0]), temperature=3200.0)
x = 1.438776877e7 / (np.array([500.0, 1000.0]) * 3200.0)
assert np.allclose(bb[0] / bb[1], (500.0 ** -5 / np.expm1(x[0])) / (1000.0 ** -5 / np.expm1(x[1])), rtol=1e-12)

# ---- the repetition of the correlogram: 1/(2 Δσ) in z for equidistant wavenumbers
lam9, w9 = ks.sample_spectrum("gaussian", 9, (450.0, 700.0), centre=560, fwhm=120)
dsig = (1 / lam9[0] - 1 / lam9[-1]) / 8  # 1/nm
plan = ks.plan_scan(lam9 / 1000, w9, 0.0, (0.0, 0.0))
assert abs(plan.repeat - 1 / (2 * dsig) / 1000) < 0.6 / 16 * 1.01, (plan.repeat, 1 / (2 * dsig) / 1000)
assert plan.step <= lam9.min() / 4 / 1000 and plan.step == math.floor(lam9.min() / 8 / 5) * 5 / 1000
long = ks.plan_scan(lam9 / 1000, w9, 0.0, (-3000.0, 3000.0))
assert any("repetition" in w for w in long.warnings)
assert ks.check_scan(np.arange(0, 2.0, 0.2), lam9 / 1000, w9, 0.0)  # 200 nm steps: above λ_min/4
assert not ks.check_scan(np.arange(-1.0, 1.0, 0.05), LAM / 1000, W, 0.0)

# ---- case a: plane mirror, height 0 everywhere (1 nm)
flat = ks.scan_of(Z, synthetic(np.zeros((NY, NX)), Z, LAM, W), EXTENT)
for method in ks.METHODS:
    h, e = heights(flat, method)
    assert e.valid.all(), (method, e.dropped)
    assert np.abs(h).max() < 1 * NM, (method, np.abs(h).max() / NM)

# ---- case b: tilted plane, slope within 1 %
slope = 20 * NM / 0.01  # 20 nm per 10 µm (pixel pitch 10 µm)
tilt = slope * (XX - NX / 2) * 0.01
scan_b = ks.scan_of(Z, synthetic(-tilt, Z, LAM, W), EXTENT)
for method in ks.METHODS:
    h, e = heights(scan_b, method)
    fit = np.polyfit(XX[e.valid] * 0.01, h[e.valid], 1)[0]
    assert abs(fit / slope - 1) < 0.01, (method, fit / slope)

# ---- case c: bump and groove (200 nm bump, 100 nm groove)
topo = 200 * NM * np.exp(-((XX - 14) ** 2 + (YY - 9) ** 2) / 12.0) - 100 * NM * (np.abs(XX - 5) < 1.5)
scan_c = ks.scan_of(Z, synthetic(-topo, Z, LAM, W), EXTENT)
limits = {"envelope_centroid": 8, "envelope_peak": 5, "phase": 0.05, "envelope_phase": 0.05}  # nm, max error
for method, limit in limits.items():
    h, e = heights(scan_c, method)
    err = np.abs(h - topo)[e.valid] / NM
    assert e.valid.all() and err.max() < limit, (method, err.max())

# ---- case d: one wavelength, on axis: fringe period λ/2 (275 nm at 550 nm)
z_d = np.arange(0, 64) * 25e-6
one = ks.scan_of(z_d, synthetic(np.full((1, 1), 0.4e-3), z_d, [550.0], [1.0]), (0, 1, 0, 1))
phase = np.unwrap(np.angle(ks.analytic((one.frames[:, 0, 0] - one.frames[:, 0, 0].mean())[:, None])[:, 0]))
mid = slice(len(z_d) // 4, 3 * len(z_d) // 4)  # away from the ends of the transform
period = 2 * np.pi / abs(np.polyfit(z_d[mid], phase[mid], 1)[0])
assert abs(period / NM - 275.0) < 1.0, period / NM

# ---- case e: a ring of source points at θ: period λ/(2 cos θ); the phase methods need no factor
theta = math.radians(40.0)
ring = ks.scan_of(Z, synthetic(-topo, Z, LAM, W, cos_t=(math.cos(theta),)), EXTENT)
h, e = heights(ring, "phase")  # the wider envelope (1/cos θ) is cut a little by the scan: 0.5 nm
assert e.valid.all() and np.abs(h - topo)[e.valid].max() < 0.5 * NM
# the measured fringe frequency is cos θ times the nominal one: an evaluation with the nominal wavelength
# would be off by (1/cos θ − 1), 61 nm on the bump
sig = ring.frames[:, 9, 14] - ring.frames[:, 9, 14].mean()
spec = np.abs(np.fft.rfft(sig)) ** 2
qq = np.fft.rfftfreq(len(Z), d=40e-6)
q0 = (qq * spec).sum() / spec.sum()
q_nominal = 2 * ((1 / (LAM * NM)) * W).sum() / W.sum()  # 2/λ in cycles per mm, weighted
assert abs(q0 / q_nominal - math.cos(theta)) < 0.01, (q0 / q_nominal, math.cos(theta))
_, e_na = heights(ks.scan_of(Z, synthetic(-topo, Z, LAM, W, cos_t=np.sqrt(1 - (np.arange(6) + 0.5) / 6 * 0.8 ** 2)),
                             EXTENT), "envelope_phase")
assert e_na.valid.all()
assert abs(ks.mean_cos(0.8) - (2 / 3) * (1 - 0.6 ** 3) / 0.64) < 1e-12 and ks.mean_cos(0.0) == 1.0

# ---- pixels without height: dark, at the edge of the light, fringes at the scan's end, not lit in
# every position, low contrast, fringe order uncertain (phase methods)
bg = np.ones((len(Z), NY, NX))
bg[:, :, 0] = 0.0  # dark column
bg[:, 1, :] = np.linspace(1.0, 0.65, len(Z))[:, None]  # row 1: the light falls by 35 % over the scan
bg[:, 12, 12] = 0.5  # half as bright as its neighbours: cut by the edge of the light
zs = np.zeros((NY, NX))
zs[5, 5] = Z[-1]  # equal paths at the very end
frames = synthetic(zs, Z, LAM, W, background=bg)
frames = [f.copy() for f in frames]
low = synthetic(np.zeros((1, 1)), Z, LAM, W, contrast=0.2)
flipped = synthetic(np.zeros((1, 1)), Z, LAM, W, contrast=-1.0)  # a phase jump of π: same envelope
for f, g, h in zip(frames, low, flipped):
    f[7, 7] = g[0, 0]
    f[15, 15] = h[0, 0]
scan_v = ks.scan_of(Z, frames, EXTENT)
ev = ks.evaluate(scan_v, "envelope_centroid")
assert not ev.valid[:, 0].any() and not ev.valid[1, :].any() and not ev.valid[5, 5] and not ev.valid[7, 7]
assert not ev.valid[12, 12] and ev.valid[15, 15] and ev.valid[11, 12] and ev.valid[2, 3]
assert ev.dropped["dark"] == NY - 1 and ev.dropped["not lit in every position"] == NX  # (1, 0) falls
assert ev.dropped["at the edge of the light"] == 1 and ev.dropped["low contrast"] == 1
assert ev.dropped["fringes at the end of the scan"] == 1 and ev.dropped["fringe order uncertain"] == 0
assert abs(ev.contrast[7, 7] - 0.2) < 0.02 and abs(ev.contrast[3, 3] - 1.0) < 0.02
assert "without height" in ev.note() and np.isnan(ev.zero[7, 7])
for method in ("phase", "envelope_phase"):  # the phase is off by half a fringe from the envelope
    ev = ks.evaluate(scan_v, method)
    assert not ev.valid[15, 15] and ev.dropped["fringe order uncertain"] == 1, (method, ev.dropped)
assert ks.evaluate(scan_v, "phase", edge=0.4).dropped["not lit in every position"] == 0

# ---- camera → sample: magnification −2 turns both axes, mirror x
vals = np.arange(6.0).reshape(2, 3)
out, ext = ks.to_sample(vals, (-3.0, 3.0, -1.0, 1.0), -2.0)
assert np.array_equal(out, vals[::-1, ::-1]) and ext == (-1.5, 1.5, -0.5, 0.5)
out, ext = ks.to_sample(vals, (0.0, 3.0, 0.0, 1.0), 1.0, flip_x=True)
assert np.array_equal(out, vals[:, ::-1]) and ext == (-3.0, 0.0, 0.0, 1.0)

# ---- scans that cannot be evaluated
for z_bad, fr, why in ((Z[:5], [np.ones((2, 2))] * 5, "at least 8"),
                       (np.r_[Z[:-1], Z[-1] + 1e-3], [np.ones((2, 2))] * len(Z), "evenly spaced"),
                       (Z, [np.ones((2, 2))] * (len(Z) - 1) + [np.ones((3, 3))], "one size")):
    try:
        ks.scan_of(z_bad, fr, EXTENT)
        raise AssertionError(why)
    except ks.SignalError as err:
        assert why in str(err), err

# ---- blocks: catalogue, through the engine's remote evaluator equal to the plugin, displays
plugin = WhiteLightPlugin()
catalogue = plugin.blocks()
assert [c["type"] for c in catalogue] == list(kli_blocks.TYPES) and len(catalogue) == 5
for entry in catalogue:
    t = NodeType.from_dict(entry)
    assert entry["representations"] == [] and all(s.kind.value == "data" for s in t.sockets)
types = {c["type"]: NodeType.from_dict(c) for c in catalogue}
assert types[kli_blocks.HEIGHT_MAP].sockets[1].accepts == frozenset({"height_map"})

images = [Image(f, EXTENT) for f in synthetic(-topo, Z, LAM, W)]
sweep_result = MetaResult("Probe.drive", list(Z), images, [0.0] * len(Z), "centre")
params = {"method": "phase", "magnification": -2.0, "sign": "sag"}
g = Graph()
for t in types.values():
    g.add(Node(t.type_id.replace(".", "_"), t.type_id, params=dict(params) if t.type_id == kli_blocks.HEIGHT_MAP
               else {}))
with tempfile.TemporaryDirectory() as d:
    remote = RemoteEvaluator("kli", lambda _p, r: plugin.evaluate_block(r), frozenset(), d)
    far = remote(Context(g, shared={}), g.nodes["kli_height_map"], "height", {"scan": [sweep_result]})
    contrast_view = remote(Context(g, shared={}), g.nodes["kli_height_map"], "contrast", {"scan": [sweep_result]})
    curves = remote(Context(g, shared={}), g.nodes["kli_correlogram"], "curves", {"scan": [sweep_result]})
near, view, _ = kli_blocks.height_map(params, ks.scan_of_result(sweep_result))
assert isinstance(far, HeightMap) and np.array_equal(far.heights, near.heights, equal_nan=True)
expected, ext = ks.to_sample(topo, EXTENT, -2.0)
assert far.extent == ext and np.nanmax(np.abs(far.heights - expected)) < 0.05 * NM
assert contrast_view.unit == "1" and contrast_view.image.values.shape == (NY, NX)
assert [c.name for c in curves.curves] == ["signal", "envelope", "envelope (lower)"] and curves.x_label == "z (µm)"
assert len(curves.curves[0].x) == len(Z) and abs(curves.curves[0].x[0] - Z[0] * 1000) < 1e-9

reg = builtin_registry()
evaluators = display.register(reg)
shown = evaluators["display.height_map"](Context(Graph()), Node("d", "display.height_map"), "view", {"in": far})
assert shown.unit == "nm" and np.nanmax(np.abs(shown.image.values - expected / NM)) < 0.05
plotted = evaluators["display.plot"](Context(Graph()), Node("p", "display.plot"), "view", {"in": curves})
assert plotted.kind == "curves" and len(plotted.curves) == 3

# the comparison: the sample's topography as a grid_sag term (on the sample: magnification −2 above)
spacing = (EXTENT[1] - EXTENT[0]) / NX / 2  # mm on the sample
term = {"type": "grid_sag", "nx": NX, "ny": NY, "spacing_x": spacing, "spacing_y": spacing,
        "sag": list(expected.reshape(-1))}
ref = kli_blocks.grid_of(term)
assert ref[1] == ext and np.array_equal(ref[0], expected)
diff, profile, stats = kli_blocks.compare({"sign": "sag"}, far, ref)
assert stats["rms"] < 0.05 and stats["valid"] == 1.0, stats
assert profile.unit == "nm" and [c.name for c in profile.curves] == ["measured", "topography"]
assert "rms" in profile.title
with tempfile.TemporaryDirectory() as d:
    remote = RemoteEvaluator("kli", lambda _p, r: plugin.evaluate_block(r), frozenset(), d)
    g.nodes["kli_compare"].params.update(grid=json.dumps(term), sign="sag")
    far_diff = remote(Context(g, shared={}), g.nodes["kli_compare"], "difference", {"height": [far]})
assert np.array_equal(far_diff.heights, diff.heights, equal_nan=True)
# a piston and a tilt of the measurement go with piston (always) and tilt (on request)
xx, yy = np.meshgrid(*far.centres())
moved = HeightMap(far.heights + 30 * NM + 4e-4 * xx, far.extent)
assert kli_blocks.compare({}, moved, ref)[2]["rms"] > 1.0
assert kli_blocks.compare({"tilt": True}, moved, ref)[2]["rms"] < 0.05
# the default convention: heights towards the light, −sag – the same map with the other sign, and
# a comparison with the sample's grid (a sag) in that convention matches it
toward, _, _ = kli_blocks.height_map({**params, "sign": "minus_sag"}, ks.scan_of_result(sweep_result))
assert np.array_equal(toward.heights, -far.heights, equal_nan=True)
grid_ref = kli_blocks.reference_of({"grid": json.dumps(term)}, {})
assert np.array_equal(grid_ref[0], -expected)
assert kli_blocks.compare({}, toward, grid_ref)[2]["rms"] < 0.05
# a file reference (nm, centred, pitch µm)
with tempfile.TemporaryDirectory() as d:
    np.save(Path(d) / "topo.npy", expected / NM)
    file_ref = kli_blocks.reference_of({"file": str(Path(d) / "topo.npy"), "pitch": spacing * 1000}, {})
    assert np.allclose(file_ref[0], expected) and np.allclose(file_ref[1], ext)
    saved = Path(d) / "run" / "map"
    kli_blocks.height_map({**params, "file": str(saved)}, ks.scan_of_result(sweep_result))
    npz = np.load(str(saved) + ".npz")
    assert npz["frames"].shape == (len(Z), NY, NX) and np.allclose(npz["heights_nm"], near.heights / NM, equal_nan=True)
try:
    kli_blocks.reference_of({}, {})
    raise AssertionError("no reference")
except kli_blocks.BlockError as err:
    assert "Set topography" in str(err)
assert not plugin.evaluate_block({"node": {"id": "x", "type": kli_blocks.HEIGHT_MAP, "params": {}},
                                  "socket": "height", "inputs": {}, "folders": {}, "out": "."})["ok"]

# ---- the actions on a workflow like the user's Linnik (source, sample driven by a sweep, camera)
def linnik_workflow():
    system = {"schema_version": "0.9.0", "name": "Linnik", "units": {"length": "mm", "wavelength": "um"},
              "wavelengths": [{"um": 0.55, "reference": True}], "aperture": {"type": "epd", "value": 1.0},
              "fields": {"type": "angle_deg", "points": [{}]}}
    sample = {"id": "Probe", "type": "rtt.mirror", "name": "Probe", "position": [1100.0, 0.0],
              "sockets": [{"name": "drive", "direction": "in", "kind": "data", "accepts": ["drive"]},
                          {"name": "pose", "direction": "in", "kind": "data", "accepts": ["drive"]}],
              "params": {"surfaces": ["SPM"], "rtt": {"/root/children/4": {
                  "type": "mirror", "name": "Probe", "surfaces": [{
                      "id": "SPM", "aperture": {"type": "circular", "radius": 0.025},
                      "interaction": {"type": "ideal_mirror"}, "shape": {"base": {"type": "plane"}}}]}}}}
    return {"model": {"format": "rtt-fusion-graph", "version": 2, "nodes": [
        {"id": "source", "type": "rtt.source", "name": "Source", "params": {"rtt_system": system}},
        sample,
        {"id": "z_Scan", "type": "meta.sweep", "name": "z-Scan", "position": [1540.0, 260.0],
         "params": {"measure": "centre", "values": [-1e-3, 0.0, 1e-3]}},
    ], "links": [{"from": ["z_Scan", "drive"], "to": ["Probe", "drive"]}], "connections": []}}


class Ctx:
    def __init__(self, wf, params=None, target=None):
        self.wf, self.target, self.written, self.logged = wf, target or {}, None, []
        self.params = plugin.convert_params(dict(params or {}))

    def workflow(self):
        return json.loads(json.dumps(self.wf))

    def set_workflow(self, wf):
        self.written = wf
        self.wf = wf

    def log(self, text):
        self.logged.append(text)


ctx = Ctx(linnik_workflow(), {"count": 11})
msg = plugin.set_spectrum(ctx)
source = kli_setup.source_of(ctx.written["model"])
lam_um, weights = kli_setup.wavelengths_of(source)
assert len(lam_um) == 11 and "11 wavelengths" in msg and "repeats after" in msg
refs = [e for e in source["params"]["rtt_system"]["wavelengths"] if e.get("reference")]
assert len(refs) == 1 and abs(refs[0]["um"] - 0.56) < 0.02

msg = plugin.set_topography(ctx)  # bump and groove over the sample's aperture (field 0)
probe = kli_setup.node(ctx.written["model"], "Probe")
term = kli_setup.grid_term(probe)
sag = np.asarray(term["sag"]).reshape(term["ny"], term["nx"])
# a bump of 200 nm towards the light is a sag of −200 nm (as in the user's Linnik), the groove +100
assert term["nx"] == 121 and abs(sag.min() / NM + 200) < 1 and abs(sag.max() / NM - 100) < 1, msg
assert abs((term["nx"] - 1) * term["spacing_x"] - 0.048) < 1e-9  # 96 % of the 50 µm aperture
lo_nm, hi_nm = kli_setup.sag_nm(probe)

msg = plugin.plan_scan(ctx)
sweep = kli_setup.node(ctx.written["model"], "z_Scan")
values = np.asarray(sweep["params"]["values"])
assert len(values) > 20 and np.allclose(np.diff(values), np.diff(values)[0], atol=1e-12)
assert values[0] < -hi_nm * NM and values[-1] > -lo_nm * NM, (values[0], values[-1])  # z* = −sag inside
assert "positions" in msg

msg = plugin.add_evaluation(ctx)
model = ctx.written["model"]
added = {n["type"] for n in model["nodes"]} - {"rtt.source", "rtt.mirror", "meta.sweep"}
assert added == {kli_blocks.HEIGHT_MAP, kli_blocks.CORRELOGRAM, kli_blocks.COMPARE, "display.height_map",
                 "display.image", "display.plot"}, added
assert kli_blocks.UNCERTAINTY not in added  # the uncertainty is added on request (it takes a while)
cmp_node = next(n for n in model["nodes"] if n["type"] == kli_blocks.COMPARE)
assert json.loads(cmp_node["params"]["grid"]) == term
# every new link joins sockets of the same data type
by_id = {n["id"]: n for n in model["nodes"]}
for link in model["links"][1:]:
    (a, out), (b, inp) = link["from"], link["to"]
    if a == "z_Scan":
        assert out == "results"
        continue
    so = next(s for s in by_id[a]["sockets"] if s["name"] == out)
    si = next(s for s in by_id[b]["sockets"] if s["name"] == inp)
    assert so["accepts"] == si["accepts"] and so["direction"] == "out" and si["direction"] == "in", link
# a second evaluation gets new ids; a new topography reaches the comparison blocks
twice = Ctx(ctx.written, target={"block": "z_Scan"})
plugin.add_evaluation_here(twice)
ids = [n["id"] for n in twice.written["model"]["nodes"]]
assert len(ids) == len(set(ids)) and "kli_height_map_2" in ids
ctx2 = Ctx(ctx.written, {"topography": "tilt", "slope": 2.0, "size": 40.0, "points": 41})
plugin.set_topography(ctx2)
grids = [json.loads(n["params"]["grid"]) for n in ctx2.written["model"]["nodes"] if n["type"] == kli_blocks.COMPARE]
assert len(grids) == 1 and grids[0]["nx"] == 41
assert "fit the spectrum" in plugin.check_scan(Ctx(ctx.written))
try:
    plugin.add_evaluation(Ctx({"model": {"nodes": [], "links": []}}))
    raise AssertionError("no sweep")
except UserError as err:
    assert "no sweep" in str(err)
# the model reads back with every block type known
registry, _ = workflow.registry()
for t in kli_blocks.node_types():
    registry.add(t)
back = graph_io.model_from_dict(ctx.written["model"], registry)
assert sum(1 for n in back.nodes.values() if n.type_id.startswith("kli.")) == 3

# ---- uncertainty (KLI-U): the actions add the uncertainty and the tolerances around the scan
hm_node = next(n for n in ctx.written["model"]["nodes"] if n["type"] == kli_blocks.HEIGHT_MAP)
hm_node.setdefault("params", {}).update(method="phase", magnification=-100.0)
u_ctx = Ctx(ctx.written)
assert "Uncertainty" in plugin.add_uncertainty(u_ctx)
unc = next(n for n in u_ctx.written["model"]["nodes"] if n["type"] == kli_blocks.UNCERTAINTY)
assert unc["params"]["method"] == "phase" and unc["params"]["magnification"] == -100.0
tol_ctx = Ctx(u_ctx.written, {"tolerances": [{"block": "Probe", "component": "rx", "step": 20.0, "uncertainty": 10.0},
                                             {"block": "Probe", "component": "dz", "step": 1.0, "uncertainty": 0.5}]})
try:
    plugin.compute_sensitivities(tol_ctx)
    raise AssertionError("one pose, two drivers")
except UserError as err:
    assert "driven already" in str(err)
tol_ctx = Ctx(u_ctx.written, {"tolerances": [{"block": "Probe", "component": "rx", "step": 20.0, "uncertainty": 10.0}]})
msg = plugin.compute_sensitivities(tol_ctx)
assert "2 more scans" in msg, msg
m2 = tol_ctx.written["model"]
tol = next(n for n in m2["nodes"] if n["id"] == "kli_tol_1")
sens = next(n for n in m2["nodes"] if n["id"] == "kli_sens_1")
assert np.allclose(tol["params"]["values"], [-20e-6, 20e-6], rtol=1e-12) and tol["params"]["component"] == "rx"
assert abs(sens["params"]["uncertainty"] - 10e-6) < 1e-18 and sens["params"]["magnification"] == -100.0
links = {(tuple(lk["from"]), tuple(lk["to"])) for lk in m2["links"]}
assert (("kli_tol_1", "drive"), ("Probe", "pose")) in links and (("z_Scan", "results"), ("kli_tol_1", "observe")) in links
assert (("kli_sens_1", "budget"), (unc["id"], "tolerances")) in links
assert_checkable(m2, kli_blocks.node_types())
two = json.loads(json.dumps(u_ctx.written))  # a second movable block: the reference mirror
two["model"]["nodes"].append({"id": "Mirror2", "type": "rtt.mirror", "name": "Mirror2", "position": [900.0, 0.0],
                              "sockets": [{"name": "pose", "direction": "in", "kind": "data", "accepts": ["drive"]}],
                              "params": {}})
chain = Ctx(two, {"tolerances": [{"block": "Probe", "component": "rx", "step": 20.0, "uncertainty": 10.0},
                                 {"block": "Mirror2", "component": "dz", "step": 1.0, "uncertainty": 0.5}]})
plugin.compute_sensitivities(chain)  # two sensitivities, chained: budget -> previous
m3 = chain.written["model"]
links3 = {(tuple(lk["from"]), tuple(lk["to"])) for lk in m3["links"]}
assert (("kli_sens_1", "budget"), ("kli_sens_2", "previous")) in links3
assert (("kli_sens_2", "budget"), (unc["id"], "tolerances")) in links3
assert_checkable(m3, kli_blocks.node_types())
again = Ctx(tol_ctx.written, {"tolerances": [{"block": "Probe", "component": "ry", "step": 5.0, "uncertainty": 2.0}]})
plugin.compute_sensitivities(again)  # replaces the generated blocks
assert sum(1 for n in again.written["model"]["nodes"] if str(n["id"]).startswith("kli_tol_")) == 1
assert len([lk for lk in again.written["model"]["links"] if lk["to"] == ["Probe", "pose"]]) == 1
registry2, _ = workflow.registry()
for t in kli_blocks.node_types():
    registry2.add(t)
graph_io.model_from_dict(again.written["model"], registry2)
try:
    plugin.compute_sensitivities(Ctx(u_ctx.written, {"tolerances": [{"block": "Nowhere", "component": "rx",
                                                                     "step": 1.0, "uncertainty": 1.0}]}))
    raise AssertionError("no such block")
except UserError as err:
    assert "no block" in str(err)

# ---- scanning the reference: a rigorous sample (a grating block) stays still
mirror_sockets = [{"name": "drive", "direction": "in", "kind": "data", "accepts": ["drive"]},
                  {"name": "pose", "direction": "in", "kind": "data", "accepts": ["drive"]}]
ref_wf = {"model": {"format": "rtt-fusion-graph", "version": 2, "nodes": [
    {"id": "source", "type": "rtt.source", "name": "Source", "params": {"rtt_system": {
        "wavelengths": [{"um": 0.55, "reference": True}]}}},
    {"id": "Probe", "type": "fg.grating", "name": "Probe", "params": {"config": {}}},
    {"id": "Referenzspiegel", "type": "rtt.mirror", "name": "Referenzspiegel", "sockets": mirror_sockets,
     "params": {"surfaces": ["REF"], "rtt": {"/root/children/6": {"type": "mirror", "surfaces": [{"id": "REF"}]}}}},
    {"id": "z_Scan", "type": "meta.sweep", "name": "z-Scan", "position": [0.0, 0.0],
     "params": {"values": [-1e-3, 0.0, 1e-3]}}],
    "links": [{"from": ["z_Scan", "drive"], "to": ["Referenzspiegel", "drive"]}], "connections": []}}
ref_model = ref_wf["model"]
ref_sweep = kli_setup.sweep_of(ref_model)
assert kli_setup.scan_mode(ref_model, ref_sweep) == "reference"
assert kli_setup.sample_of(ref_model, ref_sweep)["id"] == "Probe"
assert kli_setup.grid_term(kli_setup.node(ref_model, "Probe")) is None
r_ctx = Ctx(ref_wf)
msg = plugin.add_evaluation(r_ctx)
assert "no comparison" in msg and not any(n["type"] == kli_blocks.COMPARE for n in r_ctx.written["model"]["nodes"])
hm_r = next(n for n in r_ctx.written["model"]["nodes"] if n["type"] == kli_blocks.HEIGHT_MAP)
assert hm_r["params"]["scanned"] == "reference"
assert "positions" in plugin.plan_scan(Ctx(r_ctx.written, {"height": 50.0}))
# a grating sample moves too (RTT-Fusion 0.8: it moves the surface it replaced); a block that stored
# its sockets before it had the drive input gets it
stored = json.loads(json.dumps(r_ctx.written))
probe = next(n for n in stored["model"]["nodes"] if n["id"] == "Probe")
probe["sockets"] = [{"name": "in", "direction": "in", "kind": "light", "accepts": ["R", "H", "S"]}]
g_ctx = Ctx(stored)
assert "now moves Probe" in plugin.scan_sample(g_ctx)
g_model = g_ctx.written["model"]
assert [lk["to"] for lk in g_model["links"] if lk["from"] == ["z_Scan", "drive"]] == [["Probe", "drive"]]
assert any(s["name"] == "drive" for s in next(n for n in g_model["nodes"] if n["id"] == "Probe")["sockets"])
assert all(n["params"]["scanned"] == "sample" for n in g_model["nodes"] if n["type"] == kli_blocks.HEIGHT_MAP)
try:
    plugin.set_topography(Ctx(r_ctx.written))
    raise AssertionError("a grating's topography is its own")
except UserError as err:
    assert "no Raytatouille mirror" in str(err)
# a mirror sample with a topography: switch the scan to the reference and back
sw = json.loads(json.dumps(tol_ctx.written))
sw["model"]["nodes"].append({"id": "Referenzspiegel", "type": "rtt.mirror", "name": "Referenzspiegel",
                             "sockets": mirror_sockets, "params": {"surfaces": ["REF"], "rtt": {"/r": {
                                 "type": "mirror", "surfaces": [{"id": "REF"}]}}}})
s_ctx = Ctx(sw)
assert "now moves Referenzspiegel" in plugin.scan_reference(s_ctx)
m_sw = s_ctx.written["model"]
assert [lk["to"] for lk in m_sw["links"] if lk["from"] == ["z_Scan", "drive"]] == [["Referenzspiegel", "drive"]]
assert all(n["params"].get("scanned") == "reference" for n in m_sw["nodes"]
           if n["type"] in (kli_blocks.HEIGHT_MAP, kli_blocks.UNCERTAINTY, kli_blocks.SENSITIVITY))
assert kli_setup.scan_mode(m_sw, kli_setup.sweep_of(m_sw)) == "reference"
assert "now moves Probe" in plugin.scan_sample(Ctx(s_ctx.written))
# the plan follows the scanned mirror: equal paths at −sag (sample) or +sag (reference)
p_s = ks.plan_scan([0.55], [1.0], 0.0, (-200.0, 100.0))
p_r = ks.plan_scan([0.55], [1.0], 0.0, (-200.0, 100.0), reference=True)
assert abs((p_s.start + p_s.stop) / 2 - 0.05) < 0.03 and abs((p_r.start + p_r.stop) / 2 + 0.05) < 0.03

# the scan at shifted positions equals the closed form there (band-limited interpolation)
zs_u = -topo
scan_u = ks.scan_of(Z, synthetic(zs_u, Z, LAM, W), EXTENT)
shifter = ku.Shifter(scan_u)
assert np.allclose(shifter.at(Z), scan_u.frames, atol=1e-9 * scan_u.frames.max())
dz_true = Z + np.random.default_rng(3).normal(0, 2e-6, len(Z))
exact = np.array(synthetic(zs_u, dz_true, LAM, W))
assert np.abs(shifter.at(dz_true) - exact).max() < 1e-3 * exact.max(), np.abs(shifter.at(dz_true) - exact).max()

# photon noise alone: the phase method's spread against the Cramér–Rao bound of a phase in
# Gaussian noise, σ_φ² = Σσ_k² … for one pixel: σ_h = 1 / (q0 · sqrt(Σ_k (∂I_k/∂z*)² / σ_k²))
flat1 = ks.scan_of(Z, synthetic(np.zeros((2, 2)), Z, LAM, W), (0, 1, 0, 1))
settings = ku.Settings(runs=400, seed=5, full_well=10_000.0, read_noise=0.0, bits=24, z_jitter_nm=0.0,
                       source_noise=0.0, source_drift=0.0)
gain = settings.exposure * settings.full_well / flat1.frames.max()
budget = ku.monte_carlo(flat1, settings, kli_blocks._zero({"method": "phase"}))
eps = 1e-9
d_i = (np.array(synthetic(np.full((2, 2), eps), Z, LAM, W)) - flat1.frames) / eps  # ∂I/∂z*
fisher = (d_i[:, 0, 0] * gain) ** 2 / (flat1.frames[:, 0, 0] * gain)  # Poisson: σ² = mean (electrons)
crb = 1 / np.sqrt(fisher.sum())
u_cam = np.nanmedian(budget.maps["camera"])
assert crb <= u_cam < 1.5 * crb, (u_cam / NM, crb / NM)  # the estimator is near the bound, never below
# scan jitter scales with its size; no contribution, no uncertainty
half = ku.monte_carlo(flat1, ku.Settings(runs=200, seed=2, full_well=0.0, z_jitter_nm=0.5, source_noise=0.0,
                                         source_drift=0.0), kli_blocks._zero({"method": "phase"}))
full = ku.monte_carlo(flat1, ku.Settings(runs=200, seed=2, full_well=0.0, z_jitter_nm=1.0, source_noise=0.0,
                                         source_drift=0.0), kli_blocks._zero({"method": "phase"}))
ratio = np.nanmedian(full.total) / np.nanmedian(half.total)
assert abs(ratio - 2) < 0.05, ratio
none = ku.monte_carlo(flat1, ku.Settings(runs=3, full_well=0.0, z_jitter_nm=0.0, source_noise=0.0, source_drift=0.0),
                      kli_blocks._zero({"method": "phase"}))
assert np.all(none.total == 0) and not none.maps

# sensitivity: heights that move with p by a known gradient map g, z*(p) = z0 + p g
g_map = 1e-3 * (XX - NX / 2) * 0.01  # mm per unit of p
scans_p = [ks.scan_of(Z, synthetic(-topo + p * g_map, Z, LAM, W), EXTENT) for p in (-0.05, 0.05)]
slope, ok = ku.sensitivity([-0.05, 0.05], scans_p, kli_blocks._zero({"method": "phase"}), "none")
assert ok.all() and np.abs(slope - g_map).max() < 1e-3 * np.abs(g_map).max()
slope_p, _ = ku.sensitivity([-0.05, 0.05], scans_p, kli_blocks._zero({"method": "phase"}), "piston")
assert np.abs(slope_p - (g_map - np.median(g_map))).max() < 2e-3 * np.abs(g_map).max()
slope_pl, _ = ku.sensitivity([-0.05, 0.05], scans_p, kli_blocks._zero({"method": "phase"}), "plane")
assert np.abs(slope_pl).max() < 2e-3 * np.abs(g_map).max()  # a tilt only: nothing left

# the blocks through the engine's remote evaluator: uncertainty with a tolerance (root sum of squares)
results_p = [MetaResult("Probe.drive", list(Z), [Image(f, EXTENT) for f in sc.frames], [0.0] * len(Z), "centre")
             for sc in scans_p]
swept = MetaResult("Probe.pose_by_tol[3]", [-0.05, 0.05], results_p, [0.0, 0.0], "centre")
u_params = {"method": "phase", "runs": 6, "z_jitter": 1.0, "label": "tilt", "uncertainty": 0.01, "remove": "none"}
g2 = Graph()
g2.add(Node("u", kli_blocks.UNCERTAINTY, params=dict(u_params)))
g2.add(Node("s", kli_blocks.SENSITIVITY, params=dict(u_params)))
with tempfile.TemporaryDirectory() as d:
    remote = RemoteEvaluator("kli", lambda _p, r: plugin.evaluate_block(r), frozenset(), d)
    contribution = remote(Context(g2, shared={}), g2.nodes["s"], "contribution", {"scans": [swept]})
    budget_in = remote(Context(g2, shared={}), g2.nodes["s"], "budget", {"scans": [swept]})
    u_far = remote(Context(g2, shared={}), g2.nodes["u"], "uncertainty", {"scan": [results_p[0]], "tolerances": [budget_in]})
    u_view = remote(Context(g2, shared={}), g2.nodes["u"], "budget", {"scan": [results_p[0]], "tolerances": [budget_in]})
    u_alone = remote(Context(g2, shared={}), g2.nodes["u"], "uncertainty", {"scan": [results_p[0]]})
assert isinstance(contribution, HeightMap) and set(budget_in) == {"tilt"}
assert np.nanmax(np.abs(contribution.heights - 0.01 * g_map)) < 1e-3 * np.abs(0.01 * g_map).max()
assert np.allclose(u_far.heights ** 2, u_alone.heights ** 2 + contribution.heights ** 2, rtol=1e-9, equal_nan=True)
assert [c.name for c in u_view.curves][-1] == "total" and "tilt" in [c.name for c in u_view.curves]
assert u_view.unit == "nm" and "median" in u_view.title

# ---- the real engine: a Michelson (Raytatouille's reference, MIT) with a tilted test mirror
try:
    import raytatouille as rt
    from rtt_fusion.graph import backend_rtt, graph_from_raytatouille
    from rtt_fusion.graph.execute import Executor
except ImportError:
    rt = None
if rt is not None:
    michelson = {
        "schema_version": "0.9.0", "name": "Michelson", "units": {"length": "mm", "wavelength": "um"},
        "wavelengths": [], "aperture": {"type": "epd", "value": 5.0}, "fields": {"points": [{}]},
        "root": {"type": "assembly", "name": "interferometer", "children": [
            {"type": "thin_element", "name": "beam splitter",
             "pose": {"position": [0.0, 0.0, 50.0], "rotation_deg": [45.0, 0.0, 0.0]},
             "surfaces": [{"id": "BS", "aperture": {"type": "circular", "radius": 12.5},
                           "interaction": {"type": "ideal_beam_splitter"}}]},
            {"type": "mirror", "name": "reference mirror", "pose": {"position": [0.0, 0.0, 100.0]},
             "surfaces": [{"id": "M1", "aperture": {"type": "circular", "radius": 12.5},
                           "interaction": {"type": "ideal_mirror"}}]},
            {"type": "mirror", "name": "test mirror",
             "pose": {"position": [0.0, 50.0, 50.0], "rotation_deg": [-90.0, 0.0, 0.0]},
             "surfaces": [{"id": "M2", "aperture": {"type": "circular", "radius": 12.5},
                           "interaction": {"type": "ideal_mirror"}}]},
            {"type": "detector", "name": "camera",
             "pose": {"position": [0.0, -50.0, 50.0], "rotation_deg": [-90.0, 0.0, 0.0]},
             "surfaces": [{"id": "DET", "aperture": {"type": "rectangular", "half_width_x": 4.0,
                                                     "half_width_y": 3.0}}]}]},
        "paths": [
            {"name": "reference arm", "events": [{"surface": "BS", "kind": "transmit"},
                                                 {"surface": "M1", "kind": "reflect"},
                                                 {"surface": "BS", "kind": "reflect"},
                                                 {"surface": "DET", "kind": "transmit"}]},
            {"name": "test arm", "events": [{"surface": "BS", "kind": "reflect"},
                                            {"surface": "M2", "kind": "reflect"},
                                            {"surface": "BS", "kind": "transmit"},
                                            {"surface": "DET", "kind": "transmit"}]}]}
    lam_e, w_e = ks.sample_spectrum("gaussian", 11, (470.0, 680.0), centre=560, fwhm=120)
    michelson["wavelengths"] = [{"um": float(v) / 1000, "weight": float(x), **({"reference": True} if k == 5 else {})}
                                for k, (v, x) in enumerate(zip(lam_e, w_e))]
    alpha = 1e-4  # rad: the test mirror tilted about x
    mirror = michelson["root"]["children"][2]
    mirror["pose"]["rotation_deg"][0] = -90.0 + math.degrees(alpha)
    z_e = np.arange(-1.2e-3, 1.2e-3 + 1e-9, 40e-6)
    shots = []
    for dz in z_e:  # the test mirror moved back by dz: the path difference grows by 2 dz
        mirror["pose"]["position"][1] = {"value": 50.0 + float(dz), "variable": True}
        g_e = graph_from_raytatouille(michelson)
        ex = Executor(g_e, builtin_registry(), dict(backend_rtt.EVALUATORS),
                      {"system": rt.System.from_json(json.dumps(michelson)), "rtt_execution": "paths",
                       "rings": 8, "pixels": [32, 24]})
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            shots.append(ex.evaluate("camera", "image"))
    result = MetaResult("test mirror.y", list(z_e), shots, [0.0] * len(z_e), "centre")
    hm, _, ev = kli_blocks.height_map({"method": "phase", "min_contrast": 0.3}, ks.scan_of_result(result))
    ok = np.isfinite(hm.heights)
    u, v = hm.centres()
    uu, vv = np.meshgrid(u, v)
    assert ok.sum() > 0.5 * np.pi * 2.5 ** 2 / (8 * 6 / (32 * 24)), ev.dropped  # most of the lit disc
    a = np.stack([np.ones(ok.sum()), uu[ok], vv[ok]], axis=1)
    coef, *_ = np.linalg.lstsq(a, hm.heights[ok], rcond=None)
    gradient = math.hypot(coef[1], coef[2])
    residual = hm.heights[ok] - a @ coef
    assert abs(gradient / math.tan(alpha) - 1) < 0.01, gradient / math.tan(alpha)
    assert np.abs(residual).max() < 1 * NM, np.abs(residual).max() / NM
    assert abs(coef[0]) < 1 * NM, coef[0] / NM  # equal paths at dz = 0 in the centre

    # the same tilted test mirror with the reference scanned: the same heights (the sign follows)
    ref_m = michelson["root"]["children"][1]
    shots_r = []
    mirror["pose"]["position"][1] = 50.0
    for dz in z_e:  # the reference moved back by dz
        ref_m["pose"]["position"][2] = {"value": 100.0 + float(dz), "variable": True}
        g_e = graph_from_raytatouille(michelson)
        ex = Executor(g_e, builtin_registry(), dict(backend_rtt.EVALUATORS),
                      {"system": rt.System.from_json(json.dumps(michelson)), "rtt_execution": "paths",
                       "rings": 8, "pixels": [32, 24]})
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            shots_r.append(ex.evaluate("camera", "image"))
    ref_m["pose"]["position"][2] = 100.0
    result_r = MetaResult("reference mirror.z", list(z_e), shots_r, [0.0] * len(z_e), "centre")
    hm_s, _, _ = kli_blocks.height_map({"method": "phase", "min_contrast": 0.3}, ks.scan_of_result(result))
    hm_rr, _, _ = kli_blocks.height_map({"method": "phase", "min_contrast": 0.3, "scanned": "reference"},
                                        ks.scan_of_result(result_r))
    both = np.isfinite(hm_s.heights) & np.isfinite(hm_rr.heights)
    diff_sr = (hm_rr.heights - hm_s.heights)[both]
    assert both.sum() > 100 and np.ptp(diff_sr) < 1 * NM, np.ptp(diff_sr) / NM

    # a tilt α of the reference mirror around the scan: equal paths move by α times the distance
    # from the tilt axis – ∂z*/∂α is that distance (mm per rad); with the piston removed
    from rtt_fusion.graph import meta as graph_meta

    try:
        graph_meta.measure_of(MetaResult("x", [0.0], [1.0], [1.0]), "peak")
        nested = True
    except Exception:  # noqa: BLE001 - an RTT-Fusion before W108
        nested = False
    if nested:
        mirror["pose"]["rotation_deg"][0] = -90.0  # the test mirror untilted again
        mirror["pose"]["position"][1] = 50.0
        g_n = graph_from_raytatouille(michelson)
        reg_n = builtin_registry()
        ev_n = dict(backend_rtt.EVALUATORS)
        ev_n.update(graph_meta.register(reg_n))
        test_m = next(n.id for n in g_n.nodes.values() if "test" in n.id)
        ref_m = next(n.id for n in g_n.nodes.values() if "reference" in n.id)
        cam_n = next(n.id for n in g_n.nodes.values() if n.type_id == "rtt.detector")
        g_n.add(Node("scan", "meta.sweep", params={"values": [float(v) for v in z_e], "component": "dz"}))
        g_n.connect(("scan", "drive"), (test_m, "drive"))
        g_n.connect((cam_n, "image"), ("scan", "observe"))
        g_n.add(Node("tol", "meta.sweep", params={"values": [-1e-4, 1e-4], "component": "rx"}))
        g_n.connect(("tol", "drive"), (ref_m, "pose"))
        g_n.connect(("scan", "results"), ("tol", "observe"))
        ex_n = Executor(g_n, reg_n, ev_n, {"system": rt.System.from_json(json.dumps(michelson)),
                                           "rtt_execution": "paths", "rings": 8, "pixels": [32, 24]})
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            around = ex_n.evaluate("tol", "results")
        contrib, _ = kli_blocks.sensitivity({"method": "phase", "min_contrast": 0.3, "uncertainty": 1.0,
                                             "remove": "piston"}, around)
        okn = np.isfinite(contrib.heights)
        un, vn = np.meshgrid(*contrib.centres())
        fit = np.linalg.lstsq(np.stack([np.ones(okn.sum()), un[okn], vn[okn]], axis=1), contrib.heights[okn],
                              rcond=None)[0]
        assert abs(math.hypot(fit[1], fit[2]) - 1.0) < 0.02, fit  # ∂z*/∂α = distance from the axis

# ---- a rigorous sample: a subwavelength lamellar grating (FourierGrating) in place of the test
# mirror, the reference scanned. Only the zeroth order propagates, so the grating is a mirror with
# the reflection r0(λ): the height it shows, relative to the plain substrate, is −Δφ(q0)/q0 of the
# phase of r0 at the spectrum's centroid. The source is unpolarised: RTT-Fusion (from 0.9) traces
# it as two orthogonal polarisations, x (across the grooves, TM) and y (TE), whose correlograms
# add in intensity – the fringe term per wavelength is the sum over both of r(d)/r(0) (the
# reference mirror the same for both). Reference: FourierGrating directly, without engine and
# plugin (jones_table.direct_jones); TM alone would give −16.7 / −35.0 nm, TE −11.5 / −14.0 nm.
try:
    from rtt_fusion.adapters import fouriergrating as fga
    from rtt_fusion.couplings import jones_table as jt
    from rtt_fusion.graph import grating as graph_grating
    from rtt_fusion.graph import meta as graph_meta
    from rtt_fusion.graph import replace_block
except ImportError:
    fga = None
if rt is not None and fga is not None:
    def lamellar(depth_um):
        layers = [] if depth_um == 0 else [{"type": "lamellar1d", "thickness_um": depth_um,
                                            "breakpoints_um": [0.0, 0.15, 0.3], "materials": ["glass", "air"]}]
        return {"dimension": "1D", "solver": "rcwa", "truncation": {"Nx": 12, "Nz": 0}, "period_um": {"x": 0.3, "z": 0.0},
                "materials": {"air": {"n": 1.0}, "glass": {"n": 2.1}}, "superstrate": "air", "substrate": "glass",
                "layers": layers}

    z_g = np.arange(-1.2e-3, 1.2e-3 + 1e-9, 40e-6)

    def grating_heights(depth_um):
        g_g = graph_from_raytatouille(michelson)
        reg_g = builtin_registry()
        ev_g = dict(backend_rtt.EVALUATORS)
        ev_g.update(graph_grating.register(reg_g))
        ev_g.update(graph_meta.register(reg_g))
        test_id = next(n.id for n in g_g.nodes.values() if "test" in n.id)
        ref_id = next(n.id for n in g_g.nodes.values() if "reference" in n.id)
        cam_id = next(n.id for n in g_g.nodes.values() if n.type_id == "rtt.detector")
        replace_block(g_g, reg_g, test_id, Node(test_id, "fg.grating", params={
            "config": lamellar(depth_um), "side": "reflected", "orders": [0]}))
        g_g.add(Node("scan", "meta.sweep", params={"values": [float(v) for v in z_g]}))
        g_g.connect(("scan", "drive"), (ref_id, "drive"))
        g_g.connect((cam_id, "image"), ("scan", "observe"))
        ex_g = Executor(g_g, reg_g, ev_g, {"system": rt.System.from_json(json.dumps(michelson)),
                                           "rtt_execution": "paths", "rings": 6, "pixels": [16, 12]})
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            hm_g, _, _ = kli_blocks.height_map({"method": "phase", "min_contrast": 0.2, "scanned": "reference"},
                                               ks.scan_of_result(ex_g.evaluate("scan", "results")))
        return float(np.nanmedian(hm_g.heights)), float(np.nanmax(hm_g.heights) - np.nanmin(hm_g.heights))

    def fg_height(depth_um):
        lam_mm = lam_e * 1e-6
        handles = [fga.prepare(fga.Structure(lamellar(d)), tuple(lam_e / 1000)) for d in (0.0, depth_um)]
        jones = [[jt.direct_jones(h, float(v) / 1000, 0.0, 0.0, "reflected")[0] for v in lam_e]
                 for h in handles]
        c = sum(np.array([j1[i, i] / j0[i, i] for j0, j1 in zip(*jones)]) for i in (0, 1))
        dphi = np.unwrap(np.angle(c))
        q = 4 * np.pi / lam_mm
        power = (w_e * np.abs(c)) ** 2
        q0 = (q * power).sum() / power.sum()
        return -np.polyval(np.polyfit(q, dphi, 1, w=np.sqrt(power)), q0) / q0

    flat_h, flat_spread = grating_heights(0.0)
    assert flat_spread < 0.01 * NM  # a plane wave on a periodic sample: one height
    for depth in (0.03, 0.06):
        h_g, spread = grating_heights(depth)
        expected = fg_height(depth)
        assert spread < 0.01 * NM and abs((h_g - flat_h) - expected) < 0.3 * NM, ((h_g - flat_h) / NM, expected / NM)

print("kli plugin: ok")
