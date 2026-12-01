"""Ellipso-height topometry plugin (EHT, Leonhardt, Optik 121 (2010) 623–632).

References, independent of the plugin's evaluation:
- Fresnel's equations in closed form: Ψ = 0 at Brewster's angle; a quarter-wave layer of index
  √(n_s) reflects nothing at normal incidence; the paper's values for quartz glass and gold at 47.5°
  and 455 nm (Section 6: Ψ ≈ 13°, Δ ≈ 180°; Ψ ≈ 34.8°, Δ ≈ 148°);
- the coherence of the off-axis source: the envelope of a monochromatic correlogram from a fine
  integral over the source disc (not the plugin's rings), the narrowing at oblique incidence and
  none at normal incidence (paper, Eq. 1);
- the height error of a plain white-light evaluation on gold next to quartz: the difference of the
  s-reflection phases, λ Δarg(r_s) / (4π cos φ0) (Eq. 20), and the corrected height = the truth.
Needs numpy and RTT-Fusion with height maps (skips with 77 otherwise).
"""

import json
import math
import sys
import tempfile
from pathlib import Path

try:
    import numpy as np
    from rtt_fusion.graph.heightmap import HeightMap
except ImportError:
    sys.exit(77)

root = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(root / "python"))
sys.path.insert(0, str(root / "python" / "plugins" / "eht"))
sys.path.insert(0, str(root / "python" / "plugins" / "kli"))

from nfcad import UserError  # noqa: E402
from rtt_fusion.graph import Graph, Node, workflow  # noqa: E402
from rtt_fusion.graph import io as graph_io  # noqa: E402
from rtt_fusion.graph.execute import Context  # noqa: E402
from rtt_fusion.graph.model import NodeType  # noqa: E402
from rtt_fusion.graph.remote import RemoteEvaluator  # noqa: E402

import eht_blocks  # noqa: E402
import eht_engine  # noqa: E402
import eht_model as em  # noqa: E402
import eht_signal as es  # noqa: E402
import kli_blocks  # noqa: E402
import kli_signal as ks  # noqa: E402
from eht_plugin import EhtPlugin  # noqa: E402

PHI = 47.5
LAM = 455.0
COS = math.cos(math.radians(PHI))

# ---- Fresnel: the paper's materials, Brewster's angle, an antireflection layer
quartz = em.Region("quartz", "quartz")
gold = em.Region("gold", "quartz", [("gold", 180.0), ("titanium", 5.0)], 185.0)
for region, (psi0, delta0) in ((quartz, (12.6, 180.0)), (gold, (35.1, 147.7))):
    stack, sub = region.stack()
    rp, rs = em.fresnel(stack, sub, np.array([COS]), np.array([LAM]))
    p, d = em.psi_delta(rp, rs)
    assert abs(p[0] - psi0) < 0.1 and abs(d[0] - delta0) < 0.1, (region.name, p, d)
brewster = math.atan(1.465)
rp, rs = em.fresnel([], 1.465, np.array([math.cos(brewster)]), np.array([LAM]))
assert abs(rp[0]) < 1e-12 and abs(rs[0]) > 0.1
ns = 2.25
rp, rs = em.fresnel([(math.sqrt(ns), LAM / (4 * math.sqrt(ns)))], ns, np.array([1.0]), np.array([LAM]))
assert abs(rs[0]) < 1e-12 and abs(rp[0]) < 1e-12
rp0, rs0 = em.fresnel([("sio2", 0.0)][:0], em.index("silicon"), np.array([COS]), np.array([LAM]))
rp1, rs1 = em.fresnel([(em.index("sio2"), 0.0)], em.index("silicon"), np.array([COS]), np.array([LAM]))
assert abs(rp0[0] - rp1[0]) < 1e-12 and abs(rs0[0] - rs1[0]) < 1e-12  # a layer of no thickness is none
try:
    em.index("unobtainium")
    raise AssertionError("unknown material")
except em.ModelError as e:
    assert "unknown material" in str(e)


# ---- coherence of the off-axis source: the envelope against a fine integral over the disc
def envelope_fwhm(z, signal):
    env = np.abs(ks.analytic((signal - signal.mean())[:, None]))[:, 0]
    above = z[env >= env.max() / 2]
    return float(above.max() - above.min())


def fine_disc(angle, radius, z):
    """Monochromatic correlogram of a uniform disc of directions (fine Cartesian grid)."""
    g = np.linspace(-radius, radius, 401)
    ux, uy = np.meshgrid(g, g)
    inside = ux ** 2 + uy ** 2 <= radius ** 2
    u = np.hypot(ux[inside] + math.sin(math.radians(angle)), uy[inside])
    cz = np.sqrt(1 - u ** 2)
    return np.cos(2 * (2 * math.pi / LAM) * np.outer(z, cz)).mean(axis=1)


z_c = np.arange(-8000.0, 8000.0, 10.0)
conductor = em.Region("conductor", "1000")  # reflects alike at every angle: the coherence alone
assert em.index("0.94+3.4i") == 0.94 + 3.4j
for angle, radius in ((PHI, 0.08), (PHI, 0.04), (0.0, 0.08)):
    ins = em.Instrument(angle_deg=angle, source_radius=radius, bandwidth_nm=0.0, wavelengths=1, directions=24)
    model = em.scan(em.uniform(conductor, 4, 2.0), ins, "s", z_c)[:, 0, 0]
    reference = fine_disc(angle, radius, z_c)
    assert abs(envelope_fwhm(z_c, model) / envelope_fwhm(z_c, reference) - 1) < 0.03, (angle, radius)
narrow = envelope_fwhm(z_c, fine_disc(PHI, 0.08, z_c))
assert narrow < 0.5 * envelope_fwhm(z_c, fine_disc(PHI, 0.04, z_c)) * 1.1  # twice the source: half the envelope
assert envelope_fwhm(z_c, fine_disc(0.0, 0.08, z_c)) > 4 * narrow  # at normal incidence hardly narrowed

# ---- uniform samples: Ψ, Δ as Fresnel's (small source, narrow band); calibration on a normal
z = np.arange(-6000.0, 6200.0, 25.0)
fine = em.Instrument(source_radius=0.02, bandwidth_nm=5.0, wavelengths=5, directions=3)
oxide = em.Region("oxidised silicon", "silicon", [("sio2", 20.0)], 0.0)
for region in (quartz, gold, oxide):
    s = em.uniform(region, 4, 2.0)
    r = es.evaluate(z, em.scan(s, fine, "p", z), em.scan(s, fine, "s", z), PHI, LAM, es.instrument_v(fine))
    stack, sub = region.stack()
    p0, d0 = em.psi_delta(*em.fresnel(stack, sub, np.array([COS]), np.array([LAM])))
    assert abs(np.nanmedian(r.psi) - p0[0]) < 0.15 and abs(np.nanmedian(r.delta) - d0[0]) < 0.3, \
        (region.name, np.nanmedian(r.psi), p0[0], np.nanmedian(r.delta), d0[0])
# an instrument with |d_p/d_s| = 1.2 and 15°: uncalibrated wrong, calibrated on quartz right
crooked = em.Instrument(source_radius=0.02, bandwidth_nm=5.0, wavelengths=5, directions=3,
                        d_p=1.2 * np.exp(1j * math.radians(15.0)))
sg, sq = em.uniform(gold, 4, 2.0), em.uniform(quartz, 4, 2.0)
gp, gs = em.scan(sg, crooked, "p", z), em.scan(sg, crooked, "s", z)
ideal = es.evaluate(z, gp, gs, PHI, LAM, es.RHO_REFERENCE)
rq = em.fresnel([], em.index("quartz"), np.array([COS]), np.array([LAM]))
v = es.calibrate(z, em.scan(sq, crooked, "p", z), em.scan(sq, crooked, "s", z), es.carrier(PHI, LAM),
                 complex(rq[0][0] / rq[1][0]))
cal = es.evaluate(z, gp, gs, PHI, LAM, v)
assert abs(np.nanmedian(ideal.psi) - 35.1) > 3 and abs(np.nanmedian(ideal.delta) - 147.7) > 10
assert abs(np.nanmedian(cal.psi) - 35.1) < 0.2 and abs(np.nanmedian(cal.delta) - 147.7) < 0.4, \
    (np.nanmedian(cal.psi), np.nanmedian(cal.delta))
assert abs(v - es.instrument_v(crooked)) < 0.01 * abs(v)  # the calibration finds the model's V

# ---- the paper's gold grating: H has the phase error, h is the truth, the materials are found
ins = em.Instrument()
bars = em.gold_bars(96, 56.0)
z = eht_blocks.z_positions({}, ins, bars)
fp, fs = em.scan(bars, ins, "p", z), em.scan(bars, ins, "s", z)
r = es.evaluate(z, fp, fs, PHI, LAM, es.instrument_v(ins), bars.regions)
gx, _ = em.slopes(bars.heights, bars.pitch)
inner = r.valid & (np.abs(gx) == 0)  # away from the bars' edges
rs_q = em.fresnel(*quartz.stack(), np.array([COS]), np.array([LAM]))[1][0]
rs_g = em.fresnel(*gold.stack(), np.array([COS]), np.array([LAM]))[1][0]
expected = -LAM * (np.angle(-rs_g) - np.angle(-rs_q)) / (4 * math.pi * COS)  # H(gold) − h on gold
on_gold, on_quartz = inner & (bars.labels == 1), inner & (bars.labels == 0)
err_h = r.raw_height - bars.heights
assert abs(np.median(err_h[on_gold]) - np.median(err_h[on_quartz]) - expected) < 1.0, \
    (np.median(err_h[on_gold]) - np.median(err_h[on_quartz]), expected)
assert abs(expected) > 15  # a real error: tens of nm
d_h = (r.height - bars.heights)[inner]
assert np.abs(d_h - np.median(d_h)).max() < 1.0
assert np.mean(r.material[inner] == bars.labels[inner]) == 1.0 and r.valid.mean() > 0.9
assert abs(np.median(r.psi[on_gold]) - 35.1) < 1.0 and abs(np.median(r.delta[on_gold]) - 147.7) < 2.0
assert abs(np.median(r.psi[on_quartz]) - 12.6) < 1.0 and abs(np.median(r.delta[on_quartz]) - 180.0) < 1.0
# roughness tilts the local incidence: the clouds spread
rough = em.gold_bars(64, 56.0, roughness_nm=6.0, correlation_um=1.0)
rr = es.evaluate(z, em.scan(rough, ins, "p", z), em.scan(rough, ins, "s", z), PHI, LAM, es.instrument_v(ins),
                 rough.regions)
gxr, gyr = em.slopes(rough.heights, rough.pitch)
q_r = rr.valid & (rough.labels == 0) & (np.abs(gxr) < 0.05)  # quartz away from the bars' edges
assert np.nanstd(rr.psi[q_r]) > 3 * max(np.nanstd(r.psi[on_quartz]), 0.01), (np.nanstd(rr.psi[q_r]),
                                                                          np.nanstd(r.psi[on_quartz]))
# the spread follows the local slope: Ψ correlates with the tilt along the plane of incidence
assert abs(np.corrcoef(rr.psi[q_r], gxr[q_r])[0, 1]) > 0.5

# ---- regions as text, samples from files, inverse ellipsometry (the variable layer's thickness)
regions = em.parse_regions("quartz: quartz; gold: quartz + gold 180, titanium 5 @ 185; si: silicon + sio2 ?")
assert [r.name for r in regions] == ["quartz", "gold", "si"] and regions[1].height == 185.0
assert regions[2].variable == 0 and regions[1].variable is None
assert regions[2].describe() == "si: silicon + sio2 ?"
for bad, why in (("quartz", "write name"), ("x: quartz + gold", "material and thickness"),
                 ("x: unobtainium", "unknown material"), ("x: si + sio2 ?, al2o3 ?", "one variable layer")):
    try:
        em.parse_regions(bad)
        raise AssertionError(bad)
    except em.ModelError as e:
        assert why in str(e), (bad, e)
# a known oxide: 5 nm SiO2 on silicon, given as maps, found again by the fit
oxide_regions = em.parse_regions("si: silicon + sio2 ?")
known = em.from_files(oxide_regions, np.zeros((4, 4)), None, np.full((4, 4), 5.0), 0.5)
z = np.arange(-6000.0, 6200.0, 25.0)
r5 = es.evaluate(z, em.scan(known, fine, "p", z), em.scan(known, fine, "s", z), PHI, LAM, es.instrument_v(fine),
                 oxide_regions)
assert abs(np.nanmedian(r5.thickness) - 5.0) < 0.2, np.nanmedian(r5.thickness)
try:
    em.from_files(oxide_regions, np.ones((4, 4)), None, None)
    raise AssertionError("index beyond the regions")
except em.ModelError as e:
    assert "indices" in str(e)
# the paper's Silitec surface: silicon in aluminium, oxides of varying thickness (Section 7)
si = em.silitec(48, 30.0, seed=3)
ins47 = em.Instrument(angle_deg=47.0)
zs = eht_blocks.z_positions({}, ins47, si)
rs_ = es.evaluate(zs, em.scan(si, ins47, "p", zs), em.scan(si, ins47, "s", zs), 47.0, LAM, es.instrument_v(ins47),
                  si.regions)
assert np.mean(rs_.material[rs_.valid] == si.labels[rs_.valid]) > 0.99 and rs_.valid.mean() > 0.95
for idx, limit in ((1, 0.5), (0, 2.0)):  # SiO2 on Si: sharp; Al2O3 on Al: less sensitive
    m = rs_.valid & (si.labels == idx)
    err = rs_.thickness[m] - si.thickness[m]
    assert abs(np.median(err)) < limit / 2 and np.sqrt(np.mean(err ** 2)) < limit, (idx, np.sqrt(np.mean(err ** 2)))
    dh = (rs_.height - si.heights)[m]
    assert abs(np.median(dh)) < 1.0, (idx, np.median(dh))

# ---- the objectives from a Raytatouille system: p and s transmission act in both arms
ideal_objective = {
    "schema_version": "0.11.0", "name": "ideal objective", "units": {"length": "mm", "wavelength": "um"},
    "object": {"at_infinity": False, "distance": 164.5}, "wavelengths": [{"um": 0.455, "reference": True}],
    "aperture": {"type": "object_na", "value": 0.95 * 1.645 / 164.5 / math.sqrt(1 - 0.95 ** 2)},
    "fields": {"type": "object_height", "points": [{}]},
    "root": {"type": "assembly", "name": "microscope", "children": [
        {"type": "thin_element", "name": "tube", "surfaces": [{"id": "TL", "aperture": {"type": "circular", "radius": 20.0},
                                                              "interaction": {"type": "ideal_lens", "focal_length": 164.5,
                                                                              "object_distance": 164.5}}]},
        {"type": "stop", "name": "stop", "pose": {"position": [0.0, 0.0, 99.99]},
         "surfaces": [{"id": "STO", "aperture": {"type": "circular", "radius": 20.0}}]},
        {"type": "thin_element", "name": "objective", "pose": {"position": [0.0, 0.0, 100.0]},
         "surfaces": [{"id": "OB", "aperture": {"type": "circular", "radius": 20.0},
                       "interaction": {"type": "ideal_lens", "focal_length": 1.645}}]},
        {"type": "detector", "name": "sample plane", "pose": {"position": [0.0, 0.0, 101.645]},
         "surfaces": [{"id": "IMG", "aperture": {"type": "circular", "radius": 1.0}}]}]},
    "paths": [{"name": "main", "events": [{"surface": "TL", "kind": "transmit"}, {"surface": "STO"},
                                          {"surface": "OB", "kind": "transmit"}, {"surface": "IMG"}]}]}
try:
    import raytatouille  # noqa: F401
    have_rt = True
except ImportError:
    have_rt = False
if have_rt:
    with tempfile.TemporaryDirectory() as d:
        path = Path(d) / "objective.rtt.json"
        path.write_text(json.dumps(ideal_objective), encoding="utf-8")
        tp, ts = em.objective_factors(str(path), em.Instrument())
    # ideal lenses: no Fresnel losses, p and s alike – the instrument stays ideal
    assert np.allclose(np.abs(tp), np.abs(ts), rtol=1e-6) and len(tp) == len(em.Instrument().directions_of()[0])
de = Path.home() / "Documents/Beispiele/OptikDesign/Objektiv100x095/de10316415_objektiv.rtt.json"
if have_rt and de.exists():  # the user's Zeiss 100×/0.95: uncoated, p passes better than s
    zeiss = em.Instrument()
    zeiss.per_direction = em.objective_factors(str(de), zeiss)
    sq = em.uniform(quartz, 4, 2.0)
    z = np.arange(-3000.0, 3200.0, 20.0)
    qp, qs = em.scan(sq, zeiss, "p", z), em.scan(sq, zeiss, "s", z)
    raw_q = es.evaluate(z, qp, qs, PHI, LAM, es.RHO_REFERENCE)
    assert np.nanmedian(raw_q.psi) > 20  # 1.9 × in tan Ψ: an instrument error
    rq = em.fresnel([], em.index("quartz"), np.array([COS]), np.array([LAM]))
    v_z = es.calibrate(z, qp, qs, es.carrier(PHI, LAM), complex(rq[0][0] / rq[1][0]))
    assert abs(abs(v_z) / abs(es.instrument_v(zeiss)) - 1) < 0.03  # the model's V explains it
    gold_z = em.uniform(gold, 4, 2.0)
    gz = es.evaluate(z, em.scan(gold_z, zeiss, "p", z), em.scan(gold_z, zeiss, "s", z), PHI, LAM, v_z)
    assert abs(np.nanmedian(gz.psi) - 35.1) < 0.3 and abs(np.nanmedian(gz.delta) - 147.7) < 0.5

# ---- blocks through the engine's remote evaluator; the set-up action
plugin = EhtPlugin()
catalogue = plugin.blocks()
assert [c["type"] for c in catalogue] == list(eht_blocks.TYPES)
for entry in catalogue:
    assert entry["representations"] == [] and all(s.kind.value == "data" for s in NodeType.from_dict(entry).sockets)
g = Graph()
g.add(Node("s", eht_blocks.SCAN, params={"points": 48}))
g.add(Node("n", eht_blocks.SCAN, params={"sample": "uniform", "points": 8, "field": 4.0}))
g.add(Node("e", eht_blocks.EVALUATE, params={"calibration": "normal"}))
with tempfile.TemporaryDirectory() as d:
    remote = RemoteEvaluator("eht", lambda _p, req: plugin.evaluate_block(req), frozenset(), d)
    scans = remote(Context(g, shared={}), g.nodes["s"], "scans", {})
    setup = remote(Context(g, shared={}), g.nodes["s"], "setup", {})
    topo = remote(Context(g, shared={}), g.nodes["s"], "topography", {})
    normal = remote(Context(g, shared={}), g.nodes["n"], "scans", {})
    out = {sock: remote(Context(g, shared={}), g.nodes["e"], sock, {"scans": [scans], "calibration": [normal],
                                                                        "setup": [setup]})
           for sock in ("psi", "delta", "height", "raw_height", "materials", "diagram", "thickness")}
assert scans.values == [0.0, 90.0] and len(scans.results) == 2 and isinstance(topo, HeightMap)
# a sweep of the polariser's pose gives radians: the same p and s
from rtt_fusion.graph.meta import MetaResult  # noqa: E402

as_radians = MetaResult("polariser.pose_by_pol[5]", [0.0, math.pi / 2], list(scans.results), [0.0, 0.0])
psi_rad = eht_blocks.evaluate({"calibration": "model"}, as_radians, None, setup)[0]
psi_deg = eht_blocks.evaluate({"calibration": "model"}, scans, None, setup)[0]
assert np.array_equal(psi_rad.image.values, psi_deg.image.values, equal_nan=True)
# the reference mirror scanned instead of the sample (#170): its frame at +d is the sample's at −d;
# with scanned = reference the same Ψ, Δ and heights, without it Δ reads 360° − Δ
mirrored = MetaResult(scans.parameter, list(scans.values), [
    MetaResult(i.parameter, [-v for v in i.values], list(i.results), list(i.measures)) for i in scans.results],
    list(scans.measures))
by_sample = eht_blocks.evaluate({"calibration": "model"}, scans, None, setup)
by_reference = eht_blocks.evaluate({"calibration": "model", "scanned": "reference"}, mirrored, None, setup)
for k in (0, 1):
    assert np.allclose(by_reference[k].image.values, by_sample[k].image.values, equal_nan=True, atol=1e-9)
assert np.allclose(by_reference[2].heights, by_sample[2].heights, equal_nan=True, atol=1e-9)
unaware = eht_blocks.evaluate({"calibration": "model"}, mirrored, None, setup)[1].image.values
d_ok = by_sample[1].image.values
ok = np.isfinite(unaware) & np.isfinite(d_ok) & (np.abs(d_ok - 180) > 1)
assert np.allclose((unaware[ok] + d_ok[ok]) % 360.0, 0.0, atol=1e-6) or np.allclose(
    (unaware[ok] + d_ok[ok]) % 360.0, 360.0, atol=1e-6)
try:
    eht_blocks.evaluate({"calibration": "model", "scanned": "both"}, scans, None, setup)
    raise AssertionError("scanned both")
except eht_blocks.BlockError:
    pass
swapped = MetaResult("polariser", [90.0, 0.0], list(scans.results)[::-1], [0.0, 0.0])
assert np.array_equal(eht_blocks.evaluate({"calibration": "model"}, swapped, None, setup)[0].image.values,
                      psi_deg.image.values, equal_nan=True)
assert out["psi"].unit == "°" and out["delta"].unit == "°" and isinstance(out["height"], HeightMap)
assert out["diagram"].image.values.sum() > 0.9 * 48 * 48 and out["diagram"].x_label == "Ψ (°)"
# calibrated on quartz, the bars' quartz reads quartz: the normal and the sample are read at the same
# carrier frequency although their scans differ in length (every frequency is other angles)
lab48 = em.gold_bars(48).labels
gx48, _ = em.slopes(topo.heights * 1e6, 56000.0 / 48)
q48 = (lab48 == 0) & (gx48 == 0) & np.isfinite(out["psi"].image.values)
assert abs(np.median(out["psi"].image.values[q48]) - 12.6) < 0.15, np.median(out["psi"].image.values[q48])
_, _, stats = kli_blocks.compare({}, out["height"], (topo.heights, topo.extent))
assert stats["valid"] > 0.85 and stats["rms"] < 3.0, stats
assert set(setup) == {"angle", "wavelength", "v_model", "regions"}
assert isinstance(out["thickness"], HeightMap) and np.isnan(out["thickness"].heights).all()  # no variable layer
try:
    eht_blocks.evaluate({"calibration": "normal"}, scans, None, setup)
    raise AssertionError("no normal")
except eht_blocks.BlockError as e:
    assert "Calibration" in str(e)
assert eht_blocks.layers_of("gold 180, titanium 5") == [("gold", 180.0), ("titanium", 5.0)]


class Ctx:
    def __init__(self, wf, params=None):
        self.wf, self.params, self.target = wf, plugin.convert_params(dict(params or {})), {}

    def workflow(self):
        return json.loads(json.dumps(self.wf))

    def set_workflow(self, w):
        self.wf = w


ctx = Ctx({})
assert "EHT evaluation" in plugin.set_up(ctx)
model = ctx.wf["model"]
by_id = {n["id"]: n for n in model["nodes"]}
for link in model["links"]:
    (a, o), (b, i) = link["from"], link["to"]
    so = next(s for s in by_id[a]["sockets"] if s["name"] == o)
    si = next(s for s in by_id[b]["sockets"] if s["name"] == i)
    assert so["accepts"] == si["accepts"], link
registry, _ = workflow.registry()
for t in eht_blocks.node_types() + kli_blocks.node_types():
    registry.add(t)
graph_io.model_from_dict(model, registry)
try:
    plugin.set_up(Ctx(ctx.wf))
    raise AssertionError("twice")
except UserError as e:
    assert "already" in str(e)

# ---- EHT on a Linnik system for the engine (the user's files, when they are there)
linnik = Path.home() / "Downloads/wli_linnik_de10316415.rtt.json"
agf = Path.home() / "Documents/Beispiele/OptikDesign/Objektiv100x095/de10316415.agf"
assert eht_engine.rotation([90, 0, 0]) @ np.array([0, 0, 1.0]) @ np.array([0, -1.0, 0]) > 0.999  # +a: z towards −y
if have_rt and linnik.exists() and agf.exists():
    system = json.loads(linnik.read_text(encoding="utf-8"))
    scale = eht_engine.incidence_scale(system, [str(agf)])
    assert 55 < scale < 70, scale  # f_illumination / f_objective of the Köhler Linnik (100 / 1.65)
    made = eht_engine.eht_system(system, em.Instrument(), scale, 1)
    assert len(made["fields"]["points"]) == 7 and abs(math.sin(math.radians(PHI)) - scale * math.tan(
        math.radians(made["fields"]["points"][0]["x"]))) < 1e-9
    assert all("EHT_POL" in [e["surface"] for e in p_["events"]] for p_ in made["paths"])
    ctx_l = Ctx({}, {"linnik": str(linnik), "catalogs": [str(agf)]})
    assert "Run workflow" in plugin.set_up_linnik(ctx_l)
    nodes_l = {n["id"]: n for n in ctx_l.wf["model"]["nodes"]}
    assert nodes_l["eht_polariser"]["params"]["component"] == "rz" and nodes_l["eht_evaluate"]["params"]["calibration"] == "none"
    links_l = [(tuple(lk["from"]), tuple(lk["to"])) for lk in ctx_l.wf["model"]["links"]]
    assert (("eht_polariser", "results"), ("eht_evaluate", "scans")) in links_l
    assert any(f == ("eht_polariser", "drive") and t[1] == "pose" for f, t in links_l)

print("eht plugin: ok")
