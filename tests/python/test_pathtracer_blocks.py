"""Path Tracer plugin: materials as blocks of the node workflow (Raytatouille Fusion ADR 0011,
stage M2). The blocks' catalogue reaches the engine, a block evaluated through the engine's remote
evaluator equals the block evaluated in the plugin, the plugin collects the workflow's materials
(also in groups) and renders with them as with the same material in its table, and the block
preview draws a sphere. Needs numpy and an RTT-Fusion with the data type bsdf (skips with 77)."""

import math
import sys
import tempfile
from pathlib import Path

try:
    import numpy as np
    from rtt_fusion import material
    from rtt_fusion.graph.model import DATA_TYPES
except ImportError:
    sys.exit(77)
if "bsdf" not in DATA_TYPES:
    sys.exit(77)

root = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(root / "python"))
sys.path.insert(0, str(root / "python" / "plugins" / "pathtracer"))

from nfcad import UserError, drawing  # noqa: E402
from rtt_fusion.graph import Graph, Node  # noqa: E402
from rtt_fusion.graph.execute import Context  # noqa: E402
from rtt_fusion.graph.model import NodeType  # noqa: E402
from rtt_fusion.graph.remote import RemoteEvaluator  # noqa: E402

import pt_blocks  # noqa: E402
import pt_integrator  # noqa: E402
import pt_scene  # noqa: E402
import pt_setup  # noqa: E402
from pathtracer_plugin import PathTracerPlugin  # noqa: E402

SEED = 3
folder = Path(tempfile.mkdtemp())
plugin = PathTracerPlugin()

# ---- the catalogue: four data-only blocks, readable by the engine
catalogue = plugin.blocks()
ROUGH = pt_blocks.rough_available()
expected = list(pt_blocks.TYPES_ALL[:4]) + [pt_blocks.PATTERN] \
    + ([pt_blocks.NK, pt_blocks.TOPOGRAPHY, pt_blocks.ROUGH] if ROUGH else []) \
    + ([pt_blocks.SPECKLE] if pt_blocks.speckle_available() else []) \
    + ([pt_blocks.PARTICLES, pt_blocks.COATING] if pt_blocks.coating_available() else [])
assert [e["type"] for e in catalogue] == expected
for entry in catalogue:
    t = NodeType.from_dict(entry)
    assert all(s.kind.value == "data" and s.accepts <= {"bsdf", "nk", "topography", "particles"} for s in t.sockets), \
        entry["type"]
    assert entry["representations"] == []

# ---- a block through the engine's remote evaluator equals the block in the plugin
mix_params = {"weight": 0.25}
lam_a = pt_blocks.analytic({"model": "lambert", "value": "0.2"})
lam_b = pt_blocks.analytic({"model": "lambert", "value": "0.8", "step": 5.0})
g = Graph()
g.add(Node("mix", pt_blocks.MIX, params=mix_params))
with tempfile.TemporaryDirectory() as d:
    remote = RemoteEvaluator("pathtracer", lambda _p, r: plugin.evaluate_block(r), frozenset(), d)
    far = remote(Context(g, shared={}), g.nodes["mix"], "bsdf", {"a": [lam_a], "b": [lam_b]})
near = material.mix(lam_a, lam_b, 0.25)
assert isinstance(far, material.Bsdf) and np.array_equal(far.brdf, near.brdf)
assert np.allclose(far.scattered_reflectance(), 0.35, rtol=1e-12)

# ---- the document's materials: blocks linked into material blocks, also inside a group's variant
metal = material.ggx_conductor(0.9, 0.5, [0.55], np.deg2rad(np.arange(0, 90, 5.0)),
                               np.deg2rad(np.linspace(0, 90, 46)), np.deg2rad(np.linspace(0, 180, 37)))
material.save(metal, str(folder / "metal.bsdf"))


def wf(nodes, links):
    return {"model": {"format": "rtt-fusion-graph", "version": 2, "nodes": nodes, "links": links, "connections": []}}


def link(a, b, socket="bsdf"):
    return {"from": [a, "bsdf"], "to": [b, socket]}


nodes = [
    {"id": "w", "type": pt_blocks.ANALYTIC, "params": {"model": "lambert", "value": "0.6"}},
    {"id": "white", "type": pt_blocks.MATERIAL, "name": "white block", "params": {}},
    {"id": "f", "type": pt_blocks.FILE, "params": {"file": str(folder / "metal.bsdf")}},
    {"id": "m", "type": pt_blocks.MIX, "params": {"weight": 0.5}},
    {"id": "paint", "type": pt_blocks.MATERIAL, "params": {"name": "half metal"}},
    {"id": "grp", "type": "group", "variant": "a", "variants": {"a": {
        "nodes": [{"id": "x", "type": pt_blocks.ANALYTIC, "params": {"model": "metal", "value": "450:0.3, 650:0.9",
                                                                      "roughness": 0.4}},
                  {"id": "y", "type": pt_blocks.MATERIAL, "params": {"name": "copper"}}],
        "links": [link("x", "y")]}}},
    {"id": "off", "type": pt_blocks.MATERIAL, "muted": True, "params": {"name": "muted"}},
]
links = [link("w", "white"), link("f", "m", "a"), link("w", "m", "b"), link("m", "paint")]
found = pt_blocks.workflow_materials(wf(nodes, links))
assert sorted(found) == ["copper", "half metal", "white block"]
assert np.allclose(found["white block"].scattered_reflectance(), 0.6, rtol=1e-12)
half = 0.5 * metal.scattered_reflectance() + 0.5 * 0.6
assert np.allclose(found["half metal"].scattered_reflectance(), half, rtol=1e-12)
assert found["copper"].wavelength.tolist() == [0.45, 0.65]
assert pt_blocks.has_materials(wf(nodes, links)) and not pt_blocks.has_materials(wf(nodes[:1], []))
for bad_nodes, bad_links, message in (
        (nodes[:2], [], "no BSDF block is connected"),
        (nodes[:2] + [{"id": "w2", "type": pt_blocks.MATERIAL, "params": {"name": "white block"}}],
         [link("w", "white"), link("w", "w2")], "two material blocks"),
        ([{"id": "bad", "type": pt_blocks.ANALYTIC, "params": {"model": "wood"}}, nodes[1]],
         [link("bad", "white")], "model 'wood'"),
        ([{"id": "nf", "type": pt_blocks.FILE, "params": {"file": str(folder / "none.bsdf")}}, nodes[1]],
         [link("nf", "white")], "none.bsdf")):
    try:
        pt_blocks.workflow_materials(wf(bad_nodes, bad_links))
        raise AssertionError("not refused")
    except pt_blocks.BlockError as e:
        assert message in str(e), e


# ---- rendering: a block material gives what the same material in the table gives
def rect(p0, du, dv):
    p0, du, dv = (np.asarray(v, dtype=float) for v in (p0, du, dv))
    pts = [p0, p0 + dv, p0 + du, p0 + du + dv]
    return {"type": "surface", "degree_u": 1, "degree_v": 1, "knots_u": [0, 0, 1, 1], "knots_v": [0, 0, 1, 1],
            "num_u": 2, "num_v": 2, "points": [float(c) for p in pts for c in p]}


model = [
    {"id": 11, "name": "floor", "attributes": {"pt.material": "white block"},
     "geometry": rect((-100, -100, 0), (200, 0, 0), (0, 200, 0))},
    {"id": 12, "name": "lamp", "attributes": {"pt.source": "lamp", "pt.material": "black"},
     "geometry": rect((-10, -10, 80), (0, 20, 0), (20, 0, 0))},
    {"id": 13, "name": "ceiling", "attributes": {"pt.material": "black"},
     "geometry": rect((-100, -100, 100), (0, 200, 0), (200, 0, 0))},
]
params = {"materials": pt_setup.DEFAULT_MATERIALS, "default_material": "white", "sources": pt_setup.DEFAULT_SOURCES,
          "workflow_materials": {name: pt_blocks.table_of(b) for name, b in found.items()}}


def up_light(the_model, the_params):
    scene = pt_setup.build_scene(the_model, the_params)
    sensor = pt_scene.TexelSensor(scene, pt_setup.sensor_faces(scene, [13]), 2)
    return float(pt_integrator.render(scene, sensor, "light", 200_000, 4, seed=SEED)["values"].sum())


block = up_light(model, params)
table_model = [{**model[0], "attributes": {"pt.material": "plain"}}] + model[1:]
table_params = {**params, "materials": pt_setup.DEFAULT_MATERIALS + [
    {"name": "plain", "kind": "diffuse", "reflectance": 0.6}]}
plain = up_light(table_model, table_params)
assert abs(block / plain - 1) < 0.03, (block, plain)
try:                                                       # a block's name taken by the table as well
    pt_setup.describe(model, {**params, "materials": pt_setup.DEFAULT_MATERIALS + [
        {"name": "white block", "kind": "diffuse", "reflectance": 0.5}]})
    raise AssertionError("not refused")
except ValueError as e:
    assert "defined twice" in str(e), e


# ---- the plugin's actions read the workflow of the document
class FakeCad:
    def __init__(self, entities, params, workflow, selection=()):
        self.model, self.params, self.wf, self.selection = entities, params, workflow, list(selection)
        self.fields, self.logs = [], []

    def workflow(self):
        return self.wf

    def entities(self, ids=None, selection=False):
        return [e for e in self.model if not selection or e["id"] in self.selection]

    def set_attribute(self, entity, key, value):
        next(e for e in self.model if e["id"] == entity)["attributes"][key] = value

    def progress(self, value, text=""):
        pass

    def log(self, text):
        self.logs.append(text)

    def cancelled(self):
        return False

    def result_set(self, name):
        return 1

    def field(self, run, name, entity, data, width, height, **kw):
        self.fields.append((name, entity, np.asarray(data)))

    def table(self, run, name, columns, rows, **kw):
        pass


p = plugin.convert_params({"seed": SEED, "samples": 20_000, "processes": 1, "texels": 4, "irradiance_on": [11],
                           "assign_material": "copper", "kernel": "NumPy"})
cad = FakeCad([{**e, "attributes": dict(e["attributes"])} for e in model], p, wf(nodes, links), selection=[13])
assert plugin.set_material(cad) == "1 object(s): material copper"
plugin.irradiance(cad)
assert cad.fields and cad.fields[0][1] == 11 and cad.fields[0][2].sum() > 0
p["assign_material"] = "nowhere"
try:
    plugin.set_material(cad)
    raise AssertionError("not refused")
except UserError as e:
    assert "material block" in str(e), e
cad.wf = wf(nodes[:2], [])                                  # a material block without a BSDF: a clear message
try:
    plugin.irradiance(cad)
    raise AssertionError("not refused")
except UserError as e:
    assert str(e).startswith("Workflow:") and "no BSDF block" in str(e), e

# ---- pattern blocks (M6): two materials over (u, v) – here the white block material and the table's
# black, as stripes and as a PNG; the plugin takes them as materials of the table
import struct  # noqa: E402
import zlib  # noqa: E402

grey_png = np.array([[255, 0], [0, 255]], dtype=np.uint8)
raw = b"".join(b"\x00" + bytes(row) for row in grey_png)
(folder / "board.png").write_bytes(
    b"\x89PNG\r\n\x1a\n"
    + b"".join(struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body) & 0xFFFFFFFF)
               for kind, body in ((b"IHDR", struct.pack(">IIBBBBB", 2, 2, 8, 0, 0, 0, 0)),
                                  (b"IDAT", zlib.compress(raw)), (b"IEND", b""))))
patterns = [{"id": "p1", "type": pt_blocks.PATTERN, "params": {"name": "zebra", "a": "white block", "b": "black",
                                                              "type": "stripes", "repeat_u": 10, "duty": 0.5}},
            {"id": "p2", "type": pt_blocks.PATTERN, "params": {"name": "tiles", "a": "white block", "b": "black",
                                                              "type": "image", "file": str(folder / "board.png")}}]
rows_p = pt_blocks.workflow_patterns(wf(nodes + patterns, links))
assert [r["name"] for r in rows_p] == ["zebra", "tiles"] and rows_p[1]["pattern"]["image"].shape == (2, 2)
assert pt_blocks.has_patterns(wf(patterns, [])) and not pt_blocks.has_patterns(wf(nodes, links))
# the names offered to CAD's Properties and Layers, without computing the blocks
offered = pt_blocks.material_names(wf(nodes + patterns + [{**patterns[0], "id": "p3", "muted": True}], links))
assert offered == [("white block", "workflow block"), ("half metal", "workflow block"), ("zebra", "pattern"),
                   ("tiles", "pattern"), ("copper", "workflow block")], offered     # p3 is muted
zebra_model = [{**model[0], "attributes": {"pt.material": "zebra"}}] + model[1:]
zebra_params = {**params, "workflow_patterns": rows_p}
assert abs(up_light(zebra_model, zebra_params) / plain - 0.5) < 0.03      # half white block, half black
cad.wf = wf(nodes + patterns, links)
p["assign_material"] = "tiles"
cad.selection = [13]
assert plugin.set_material(cad) == "1 object(s): material tiles"
broken = [dict(patterns[1], params={**patterns[1]["params"], "file": str(folder / "none.png")})]
try:
    pt_blocks.workflow_patterns(wf(broken, []))
    raise AssertionError("not refused")
except pt_blocks.BlockError as e:
    assert "none.png" in str(e), e

# ---- previews: a sphere in the BSDF, brighter where the sun shines; a material block shows its input
answer = plugin.preview_block({"node": nodes[1], "type": pt_blocks.MATERIAL, "model": wf(nodes, links)["model"]})
assert answer["ok"] and not drawing.check(answer["drawing"]), answer
cells = [it for it in answer["drawing"]["items"] if it["type"] == "polygon"]
assert 1000 < len(cells) < 20_000


def brightness(item):
    return sum(int(item["fill"][k:k + 2], 16) for k in (1, 3, 5))


def centre(item):
    xs, ys = zip(*item["points"])
    return sum(xs) / len(xs), sum(ys) / len(ys)


lit = [brightness(c) for c in cells if centre(c)[0] < -0.3 and centre(c)[1] > 0.3]
dark = [brightness(c) for c in cells if centre(c)[0] > 0.3 and centre(c)[1] < -0.3]
assert np.mean(lit) > np.mean(dark) + 60, (np.mean(lit), np.mean(dark))
copper = plugin.preview_block({"node": {"id": "y", "type": pt_blocks.MATERIAL, "params": {"name": "copper"}},
                               "type": pt_blocks.MATERIAL, "model": wf(nodes, links)["model"]})
reds = [int(c["fill"][1:3], 16) - int(c["fill"][5:7], 16) for c in copper["drawing"]["items"] if c["type"] == "polygon"]
assert np.mean(reds) > 20, np.mean(reds)                  # reflects red more than blue
assert not plugin.preview_block({"node": {"id": "z", "type": pt_blocks.MATERIAL}, "type": pt_blocks.MATERIAL,
                                 "model": {"nodes": [], "links": []}})["ok"]

# ---- rough surfaces (R36c): n,k and topography into the Rayleigh–Rice block, as rtt_fusion computes it
if ROUGH:
    (folder / "silver.txt").write_text("# wavelength/nm n k (as elliDFT writes them)\n"
                                       "450, 0.14, 2.5\n550; 0.12; 3.3\n650 0.14 4.1\n")
    heights = np.random.default_rng(5).standard_normal((64, 64)) * 2.0                 # nm
    np.save(folder / "map.npy", heights)
    chain = [
        {"id": "ag", "type": pt_blocks.NK, "params": {"file": str(folder / "silver.txt")}},
        {"id": "t", "type": pt_blocks.TOPOGRAPHY, "params": {"kind": "gaussian", "rms": 3.0, "correlation": 2.0}},
        {"id": "r", "type": pt_blocks.ROUGH, "params": {"wavelengths": "450, 550, 650", "step": 3.0}},
        {"id": "satin", "type": pt_blocks.MATERIAL, "params": {"name": "satin silver"}},
        {"id": "m", "type": pt_blocks.TOPOGRAPHY, "params": {"kind": "map", "file": str(folder / "map.npy"),
                                                            "pitch": 0.2}},
        {"id": "glass", "type": pt_blocks.NK, "params": {"n": 1.5}},
        {"id": "r2", "type": pt_blocks.ROUGH, "params": {"wavelengths": "550"}},
        {"id": "frost", "type": pt_blocks.MATERIAL, "params": {"name": "lightly etched"}},
    ]
    chain_links = [{"from": ["ag", "nk"], "to": ["r", "nk"]}, {"from": ["t", "topography"], "to": ["r", "topography"]},
                   link("r", "satin"), {"from": ["glass", "nk"], "to": ["r2", "nk"]},
                   {"from": ["m", "topography"], "to": ["r2", "topography"]}, link("r2", "frost")]
    got = pt_blocks.workflow_materials(wf(chain, chain_links))
    silver = material.RefractiveIndex(np.array([0.45, 0.55, 0.65]), np.array([0.14, 0.12, 0.14]),
                                      np.array([2.5, 3.3, 4.1]))
    direct = material.rayleigh_rice(silver, material.Topography(kind="gaussian", rms=3e-6, correlation=2e-3),
                                    np.array([0.45, 0.55, 0.65]), np.deg2rad(np.arange(0.0, 90.0, 5.0)),
                                    np.deg2rad(np.linspace(0, 90, 31)), np.deg2rad(np.linspace(0, 180, 61)))
    assert np.array_equal(got["satin silver"].brdf, direct.brdf)
    assert np.array_equal(got["satin silver"].reflectance, direct.reflectance)
    etched = got["lightly etched"]
    assert etched.index_behind is not None and abs(etched.transmittance[0, 0] - 0.96) < 1e-12
    assert 0 < etched.scattered_reflectance()[0, 0] < 0.04                 # some of the 4 % is scattered
    try:                                                                   # a rough surface without its topography
        pt_blocks.workflow_materials(wf(chain[:4], chain_links[:1] + chain_links[2:3]))
        raise AssertionError("not refused")
    except pt_blocks.BlockError as e:
        assert "nk and topography" in str(e), e
    # previews: the rough block shows its sphere, n,k its polished sphere, a topography none
    for nid, ok in (("r", True), ("ag", True), ("t", False)):
        node = next(n for n in chain if n["id"] == nid)
        answer = plugin.preview_block({"node": node, "type": node["type"], "model": wf(chain, chain_links)["model"]})
        assert answer["ok"] is ok and (not ok or not drawing.check(answer["drawing"])), (nid, answer)
    # rendering with it works (the satin silver on the floor)
    satin_params = {**params, "workflow_materials": {k: pt_blocks.table_of(v) for k, v in got.items()}}
    satin_model = [{**model[0], "attributes": {"pt.material": "satin silver"}}] + model[1:]
    assert up_light(satin_model, satin_params) > 0
else:
    print("rtt_fusion without nk/topography (R36c): rough surfaces skipped")

# ---- SpeckleBem on a server (R36d): the block's action writes the job, the block reads the runs back
if pt_blocks.speckle_available():
    import json

    from rtt_fusion.adapters import specklebem_rough as sr
    job_folder = folder / "speckle job"
    speckle = [
        {"id": "ag", "type": pt_blocks.NK, "params": {"n": 0.13, "k": 3.0}},
        {"id": "t", "type": pt_blocks.TOPOGRAPHY, "params": {"kind": "gaussian", "rms": 20.0, "correlation": 1.0}},
        {"id": "sb", "type": pt_blocks.SPECKLE, "params": {"folder": str(job_folder), "wavelengths": "500",
                                                           "angles": "0, 30", "seeds": 12, "patch": 8.0}},
        {"id": "brushed", "type": pt_blocks.MATERIAL, "params": {"name": "rigorous silver"}},
    ]
    speckle_links = [{"from": ["ag", "nk"], "to": ["sb", "nk"]},
                     {"from": ["t", "topography"], "to": ["sb", "topography"]}, link("sb", "brushed")]
    the_wf = wf(speckle, speckle_links)
    try:                                                   # nothing written yet
        pt_blocks.workflow_materials(the_wf)
        raise AssertionError("not refused")
    except pt_blocks.BlockError as e:
        assert "holds no job" in str(e), e
    cad.wf, cad.target = the_wf, {"block": "sb", "scope": []}
    message = plugin.specklebem_job(cad)
    assert "48 runs" in message and sr.SCRIPT in message, message
    job = json.loads((job_folder / "job.json").read_text())
    assert job["materials"][0]["eps_im"] < 0 and math.isclose(job["sigma_m"], 20e-9) and math.isclose(job["L_m"], 8e-6)
    try:
        pt_blocks.workflow_materials(the_wf)
        raise AssertionError("not refused")
    except pt_blocks.BlockError as e:
        assert "48 runs are missing" in str(e), e
    # what the server sends back: a mirror part of 0.5 and a Lambertian part of 0.4 (random phases)
    x, wx = np.polynomial.legendre.leggauss(45)
    th = (x + 1) * math.pi / 4
    ph = 2 * math.pi * np.arange(90) / 90
    tt, pp = np.meshgrid(th, ph, indexing="ij")
    dirs = np.stack([np.sin(tt) * np.cos(pp), np.sin(tt) * np.sin(pp), -np.cos(tt)], -1).reshape(-1, 3)
    weights = np.repeat(wx * math.pi / 4 * np.sin(th), 90) * 2 * math.pi / 90
    rng = np.random.default_rng(2)
    for case in sr.cases(job):
        ti = math.radians(case["theta_deg"])
        lobe = np.exp(-((np.arccos(np.clip(dirs @ [math.sin(ti), 0, -math.cos(ti)], -1, 1)) / 0.07) ** 2))
        lobe *= math.sqrt(0.5 / float(weights @ lobe ** 2))
        amp = np.sqrt(0.4 * -dirs[:, 2] / math.pi)
        far = lobe[:, None] * [1.0, 0, 0] + amp[:, None] * np.exp(2j * math.pi * rng.random((len(dirs), 3))) / math.sqrt(3)
        out = job_folder / "cases" / case["folder"]
        out.mkdir(parents=True)
        np.save(out / "far_dirs.npy", dirs)
        np.save(out / "far_weights.npy", weights)
        np.save(out / "far_F.npy", far * math.sqrt(2 * 376.73 * 1e-12))
        (out / "meta.json").write_text(json.dumps({"eta0": 376.73, "P_inc": 1e-12}))
    rigorous = pt_blocks.workflow_materials(the_wf)["rigorous silver"]
    assert abs(rigorous.reflectance[0, 0] - 0.5) < 0.03 and abs(rigorous.scattered_reflectance()[0, 0] - 0.4) < 0.03
    assert rigorous.provenance["producer"] == "specklebem"
    answer = plugin.preview_block({"node": speckle[2], "type": pt_blocks.SPECKLE, "model": the_wf["model"]})
    assert answer["ok"], answer
    rougher = [dict(n, params={**n["params"], "rms": 30.0}) if n["id"] == "t" else n for n in speckle]
    try:                                                   # the runs belong to the old surface
        pt_blocks.workflow_materials(wf(rougher, speckle_links))
        raise AssertionError("not refused")
    except pt_blocks.BlockError as e:
        assert "another job" in str(e), e
else:
    print("rtt_fusion without adapters.specklebem_rough (R36d): SpeckleBem skipped")

# ---- coatings (R36e): pigment particles (Mie) in a binder on a substrate, by adding–doubling
if pt_blocks.coating_available():
    import time

    from rtt_fusion import coating as ct
    paint = [
        {"id": "tio2", "type": pt_blocks.NK, "params": {"n": 2.6, "k": 0.0}},
        {"id": "binder", "type": pt_blocks.NK, "params": {"n": 1.5, "k": 0.0}},
        {"id": "pig", "type": pt_blocks.PARTICLES, "params": {"method": "mie", "radius": 120.0, "host": 1.5,
                                                              "wavelengths": "450, 550, 650"}},
        {"id": "c", "type": pt_blocks.COATING, "params": {"fraction": 10.0, "thickness": 30.0, "substrate": 0.1}},
        {"id": "white", "type": pt_blocks.MATERIAL, "params": {"name": "white paint"}},
    ]
    paint_links = [{"from": ["tio2", "nk"], "to": ["pig", "nk"]}, {"from": ["pig", "particles"], "to": ["c", "particles"]},
                   {"from": ["binder", "nk"], "to": ["c", "binder"]}, link("c", "white")]
    pt_blocks._CACHE.clear()
    started = time.perf_counter()
    paint_bsdf = pt_blocks.workflow_materials(wf(paint, paint_links))["white paint"]
    first = time.perf_counter() - started
    # the same as rtt_fusion computes it directly
    tio2 = material.RefractiveIndex(np.array([0.55]), np.array([2.6]), np.array([0.0]))
    binder = material.RefractiveIndex(np.array([0.55]), np.array([1.5]), np.array([0.0]))
    pig = material.mie_particle(tio2, 1.5, 1.2e-4, np.array([0.45, 0.55, 0.65]))
    direct = ct.coating(binder, pig, 0.1, 0.03, 0.1, np.deg2rad(np.arange(0.0, 90.0, 5.0)),
                        np.deg2rad(np.linspace(0, 90, 31)), np.deg2rad(np.linspace(0, 180, 61)))
    assert np.allclose(paint_bsdf.brdf, direct.brdf, rtol=1e-10, atol=0)
    # a white paint: most of the light comes back, diffusely, on a dark substrate already
    assert 0.6 < paint_bsdf.scattered_reflectance()[0].mean() < 0.95, paint_bsdf.scattered_reflectance()[0]
    assert abs(paint_bsdf.reflectance[0, 1] - 0.04) < 1e-3                      # the gloss of the binder
    started = time.perf_counter()
    again = pt_blocks.workflow_materials(wf(paint, paint_links))["white paint"]
    assert again is paint_bsdf and time.perf_counter() - started < first / 3   # from the cache
    thinner = [dict(n, params={**n["params"], "thickness": 5.0}) if n["id"] == "c" else n for n in paint]
    thin = pt_blocks.workflow_materials(wf(thinner, paint_links))["white paint"]
    assert thin.scattered_reflectance()[0].mean() < paint_bsdf.scattered_reflectance()[0].mean()
    wrong_host = [dict(n, params={**n["params"], "host": 1.33}) if n["id"] == "pig" else n for n in paint]
    try:
        pt_blocks.workflow_materials(wf(wrong_host, paint_links))
        raise AssertionError("not refused")
    except pt_blocks.BlockError as e:
        assert "host of index 1.33" in str(e), e
    answer = plugin.preview_block({"node": paint[3], "type": pt_blocks.COATING, "model": wf(paint, paint_links)["model"]})
    assert answer["ok"], answer
    assert not plugin.preview_block({"node": paint[2], "type": pt_blocks.PARTICLES,
                                     "model": wf(paint, paint_links)["model"]})["ok"]
    if pt_blocks.cliffordbem_available():                  # the same pigment by boundary elements
        bem = [dict(n, params={**n["params"], "method": "cliffordbem", "orientations": 1, "level": 2,
                               "wavelengths": "550"}) if n["id"] == "pig" else n for n in paint]
        bem_bsdf = pt_blocks.workflow_materials(wf(bem, paint_links))["white paint"]
        assert abs(bem_bsdf.scattered_reflectance()[0, 0] - paint_bsdf.scattered_reflectance()[0, 1]) < 0.01
    # substrates (M4b): clear coat over polished silver, and a clear coat over the white paint
    from rtt_fusion import coating as _ct
    if hasattr(_ct, "fresnel_into"):
        silver = {"id": "ag", "type": pt_blocks.NK, "params": {"n": 0.12, "k": 3.3}}
        clear = {"id": "cc", "type": pt_blocks.COATING, "params": {"fraction": 0.0, "thickness": 40.0}}
        lacquer = [paint[1], silver, clear, {"id": "m", "type": pt_blocks.MATERIAL, "params": {"name": "lacquered silver"}}]
        lacquer_links = [{"from": ["binder", "nk"], "to": ["cc", "binder"]}, {"from": ["ag", "nk"], "to": ["cc", "metal"]},
                         link("cc", "m")]
        lacquered = pt_blocks.workflow_materials(wf(lacquer, lacquer_links))["lacquered silver"]
        ag = material.RefractiveIndex(np.array([0.55]), np.array([0.12]), np.array([3.3]))
        direct_ag = ct.coating(binder, None, 0.0, 0.04, ag, np.deg2rad(np.arange(0.0, 90.0, 5.0)),
                               np.deg2rad(np.linspace(0, 90, 31)), np.deg2rad(np.linspace(0, 180, 61)))
        assert np.allclose(lacquered.reflectance, direct_ag.reflectance, rtol=1e-12)
        assert lacquered.reflectance[0, 0] > 0.9 and lacquered.scattered_reflectance().max() < 1e-6  # a mirror
        over_paint = paint + [dict(clear, id="top"), {"id": "gloss", "type": pt_blocks.MATERIAL,
                                                       "params": {"name": "glossy white"}}]
        over_links = paint_links + [{"from": ["binder", "nk"], "to": ["top", "binder"]},
                                    {"from": ["c", "bsdf"], "to": ["top", "base"]}, link("top", "gloss")]
        glossy = pt_blocks.workflow_materials(wf(over_paint, over_links))["glossy white"]
        assert list(glossy.wavelength) == list(paint_bsdf.wavelength)          # the paint's colours stay
        # still white, diffusely – a little less (the top surface reflects some back into the paint
        # and the clear coat's gloss is added)
        assert 0.5 < glossy.scattered_reflectance()[0].mean() < paint_bsdf.scattered_reflectance()[0].mean() + 1e-9
        if hasattr(_ct, "interface_flux"):          # a satin clear coat: no gloss left, as white as before
            satin = [dict(n, params={**n["params"], "roughness": 0.3}) if n["id"] == "top" else n for n in over_paint]
            matt = pt_blocks.workflow_materials(wf(satin, over_links))["glossy white"]
            assert np.all(matt.reflectance == 0) and np.all(glossy.reflectance[:, 0] > 0.03)
            assert abs(matt.scattered_reflectance()[0].mean() - (glossy.scattered_reflectance()[0].mean()
                                                                 + glossy.reflectance[0].mean())) < 0.05
        both = over_links + [{"from": ["ag", "nk"], "to": ["top", "metal"]}]
        try:
            pt_blocks.workflow_materials(wf(over_paint + [silver], both))
            raise AssertionError("not refused")
        except pt_blocks.BlockError as e:
            assert "not both" in str(e), e
    # birefringent pigments (M4b): an extraordinary index makes the particle uniaxial – Mie gives the
    # three-sphere approximation, hp-FEM the rigorous result as a server job
    if pt_blocks.hpfem_available():
        import json as _json

        from rtt_fusion.adapters import hpfem_particle as hp
        calcite = paint + [{"id": "ne", "type": pt_blocks.NK, "params": {"n": 2.9, "k": 0.0}}]
        calcite_links = paint_links + [{"from": ["ne", "nk"], "to": ["pig", "extraordinary"]}]
        biref = pt_blocks.workflow_materials(wf(calcite, calcite_links))["white paint"]
        ne_index = material.RefractiveIndex(np.array([0.55]), np.array([2.9]), np.array([0.0]))
        direct_b = ct.coating(binder, material.birefringent_particle([tio2, tio2, ne_index], 1.5, 1.2e-4,
                                                                     np.array([0.45, 0.55, 0.65])),
                              0.1, 0.03, 0.1, np.deg2rad(np.arange(0.0, 90.0, 5.0)),
                              np.deg2rad(np.linspace(0, 90, 31)), np.deg2rad(np.linspace(0, 180, 61)))
        assert np.allclose(biref.brdf, direct_b.brdf, rtol=1e-10, atol=0)
        assert not np.allclose(biref.brdf, paint_bsdf.brdf, rtol=1e-3)            # the birefringence counts
        clifford = [dict(n, params={**n["params"], "method": "cliffordbem"}) if n["id"] == "pig" else n for n in calcite]
        try:
            pt_blocks.workflow_materials(wf(clifford, calcite_links))
            raise AssertionError("not refused")
        except pt_blocks.BlockError as e:
            assert "isotropic" in str(e), e
        hp_folder = folder / "hpfem job"
        rigorous = [dict(n, params={**n["params"], "method": "hpfem", "orientations": 6, "folder": str(hp_folder)})
                    if n["id"] == "pig" else n for n in calcite]
        try:
            pt_blocks.workflow_materials(wf(rigorous, calcite_links))
            raise AssertionError("no results yet")
        except pt_blocks.BlockError as e:
            assert "hp-FEM: write job" in str(e), e
        message = plugin.hpfem_job(type("Ctx", (), {"workflow": lambda self: wf(rigorous, calcite_links),
                                                     "target": {"block": "pig"}})())
        assert "3 wavelength(s) × 6 orientations" in message and (hp_folder / hp.SCRIPT).exists(), message
        job_d = _json.loads((hp_folder / "job.json").read_text())
        x, wx = np.polynomial.legendre.leggauss(31)
        for case in job_d["cases"]:                      # results as the server writes them (made up here)
            intensity = 1e-14 * (1 + x) ** 2
            out = hp_folder / "cases" / case["folder"]
            out.mkdir(parents=True)
            out.joinpath("result.json").write_text(_json.dumps({
                "mu": x.tolist(), "intensity_m2_sr": intensity.tolist(), "sigma_ext_m2": 0.0,
                "sigma_sca_m2": 2 * np.pi * float(wx @ intensity), "dofs": 1, "fingerprint": job_d["fingerprint"]}))
        from_server = pt_blocks.workflow_materials(wf(rigorous, calcite_links))["white paint"]
        assert from_server.brdf is not None and from_server.scattered_reflectance()[0].mean() > 0.3
        changed = [dict(n, params={**n["params"], "order": 2}) if n["id"] == "pig" else n for n in rigorous]
        try:
            pt_blocks.workflow_materials(wf(changed, calcite_links))
            raise AssertionError("not refused")
        except pt_blocks.BlockError as e:
            assert "another job" in str(e), e
else:
    print("rtt_fusion without coatings (R36e): coatings skipped")
print("ok")
