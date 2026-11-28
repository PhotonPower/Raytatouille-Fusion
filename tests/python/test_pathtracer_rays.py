"""Path Tracer plugin: ray-set sources (Raytatouille Fusion ADR 0011, stage M5a) – the rays that
leave a luminaire, each with position, direction, wavelength and power.

A collimated beam puts its flux on the floor; a ray set drawn from an isotropic point gives what
the point source gives; the shares of the wavelengths are kept; the bidirectional method gives what
light tracing gives (no connection may end on a ray: its direction is certain); path tracing
cannot see the rays. Needs numpy only (skips with 77 without it)."""

import math
import sys
from pathlib import Path

try:
    import numpy as np
except ImportError:
    sys.exit(77)

root = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(root / "python"))
sys.path.insert(0, str(root / "python" / "plugins" / "pathtracer"))

import pt_bsdf  # noqa: E402
import pt_integrator  # noqa: E402
import pt_mesh  # noqa: E402
import pt_scene  # noqa: E402

SEED = 5


def rect(p0, du, dv):
    p0, du, dv = (np.asarray(v, dtype=float) for v in (p0, du, dv))
    pts = [p0, p0 + dv, p0 + du, p0 + du + dv]
    return {"type": "surface", "degree_u": 1, "degree_v": 1, "knots_u": [0, 0, 1, 1], "knots_v": [0, 0, 1, 1],
            "num_u": 2, "num_v": 2, "points": [float(c) for p in pts for c in p]}


MATS = pt_bsdf.Materials.from_rows([{"name": "black", "kind": "absorber"},
                                    {"name": "white", "kind": "diffuse", "reflectance": 0.7}])
floor = rect((-100, -100, 0), (200, 0, 0), (0, 200, 0))          # facing up
ceiling = rect((-100, -100, 100), (0, 200, 0), (200, 0, 0))      # facing down
mesh = pt_mesh.build([{"id": k + 1, "geometry": g} for k, g in enumerate([floor, ceiling])], 1e-3)


def scene_with(source, floor_material=0):
    return pt_scene.Scene(mesh, MATS, np.array([floor_material, 0]), [source], ())


def flux_on(scene, face, method, samples, depth=1):
    sensor = pt_scene.TexelSensor(scene, [face], 4)
    out = pt_integrator.render(scene, sensor, method, samples, depth, seed=SEED)
    return out["values"].sum(), out


rng = np.random.default_rng(1)
# ---- a collimated beam (400 rays, 20 × 20 mm, straight down from z = 50) puts its 2 W on the floor
xy = rng.uniform(-10, 10, (400, 2))
beam = {"p": np.column_stack([xy, np.full(400, 50.0)]), "d": np.tile([0.0, 0.0, -1.0], (400, 1)),
        "nm": np.full(400, 550.0), "power": rng.uniform(0.5, 1.5, 400)}
s = scene_with(pt_scene.SourceSpec("beam", 2.0, rays=beam))
assert s.src_is_rays.tolist() == [True] and s.wavelengths.tolist() == [550.0]
total, out = flux_on(s, 0, "light", 20_000)
assert abs(total - 2.0) < 1e-9, total                         # every ray arrives; light tracing counts flux
lit = out["values"].reshape(-1)
assert np.count_nonzero(lit) <= 4                             # only the texels under the beam
assert flux_on(s, 0, "path", 5_000)[0] == 0.0                 # a ray cannot be hit from the sensor side

# ---- rays drawn from an isotropic point 50 mm above the floor = the point source itself
n = 200_000
z = 1 - 2 * rng.random(n)
phi = 2 * math.pi * rng.random(n)
r = np.sqrt(1 - z * z)
iso = {"p": np.tile([0.0, 0.0, 50.0], (n, 1)), "d": np.column_stack([r * np.cos(phi), r * np.sin(phi), z]),
       "nm": np.full(n, 550.0), "power": np.ones(n)}
by_rays = flux_on(scene_with(pt_scene.SourceSpec("rays", 1.0, rays=iso)), 0, "light", 200_000)[0]
by_point = flux_on(scene_with(pt_scene.SourceSpec("point", 1.0, points=((0.0, 0.0, 50.0),))), 0, "light", 200_000)[0]
assert abs(by_rays / by_point - 1) < 0.02, (by_rays, by_point)

# ---- two wavelengths: each keeps its share of the flux
two = dict(beam, nm=np.where(np.arange(400) < 100, 450.0, 650.0), power=np.ones(400))
s2 = scene_with(pt_scene.SourceSpec("two", 1.0, rays=two))
assert s2.wavelengths.tolist() == [450.0, 650.0] and np.allclose(s2.src_spectrum, [[0.25, 0.75]])
_, out2 = flux_on(s2, 0, "light", 40_000)
per_line = out2["channels"].sum(axis=1)
assert np.allclose(per_line, [0.25, 0.75], atol=0.01), per_line

# ---- a white floor lit by the beam, the light it sends up to the ceiling: bidirectional = light tracing.
# The rays start just under the ceiling: were the connection to a ray's start (s = 1) counted as a
# way of making these paths, it would take a large share of the weights and bias the result low
high = dict(beam, p=np.column_stack([xy, np.full(400, 97.0)]))
lit_room = scene_with(pt_scene.SourceSpec("beam", 2.0, rays=high), floor_material=1)
reference = flux_on(lit_room, 1, "light", 200_000, depth=3)[0]
bidir = flux_on(lit_room, 1, "bidir", 60_000, depth=3)[0]
assert abs(bidir / reference - 1) < 0.02, (bidir, reference)
# view factor from a small patch to the parallel square above it (half side a, height h; four corner
# rectangles of the classic formula, (1/2π) [X/√(1+X²) atan(Y/√(1+X²)) + Y/√(1+Y²) atan(X/√(1+Y²))])
x = 100 / 100
view = 4 * (2 * x / math.sqrt(1 + x * x) * math.atan(x / math.sqrt(1 + x * x))) / (2 * math.pi)
assert abs(reference / (2.0 * 0.7 * view) - 1) < 0.03, (reference, 2.0 * 0.7 * view)

# ---- refusals
for bad, message in (({**beam, "power": -beam["power"]}, "must not be negative"),
                     ({**beam, "nm": beam["nm"][:10]}, "for each ray")):
    try:
        scene_with(pt_scene.SourceSpec("bad", 1.0, rays=bad))
        raise AssertionError("not refused")
    except ValueError as e:
        assert message in str(e), e
# ---- the plugin's table of sources: a ray file (as the Raytracer plugin writes it), 80 % of the lamp's
# light leaves the luminaire; the luminaire's drawn surfaces take no part
import tempfile  # noqa: E402

import pt_setup  # noqa: E402

with tempfile.TemporaryDirectory() as tmp:
    file = f"{tmp}/lamp.rays.npz"
    np.savez_compressed(file, p=beam["p"], d=beam["d"], nm=beam["nm"], power=beam["power"] / beam["power"].sum() * 0.8,
                        info=np.array("{}"))
    model = [{"id": 1, "name": "floor", "attributes": {}, "geometry": floor},
             {"id": 2, "name": "lens", "attributes": {"rtt.surface": "1"},          # drawn by the Raytracer plugin
              "geometry": rect((-15, -15, 60), (30, 0, 0), (0, 30, 0))}]
    params = {"materials": [{"name": "black", "kind": "absorber"}], "default_material": "black",
              "sources": [{"name": "lamp", "flux": 2.0, "unit": "W", "spectrum": "550", "rays": file}]}
    d = pt_setup.describe(model, params)
    assert [e["id"] for e in d["surfaces"]] == [1]                    # the lens takes no part
    (line, share), = d["sources"][0]["spectrum"]
    assert abs(d["sources"][0]["flux"] - 1.6) < 1e-12 and line == 550.0 and abs(share - 0.8) < 1e-12
    scene = pt_setup.build_scene(model, params)
    on_floor = pt_integrator.render(scene, pt_scene.TexelSensor(scene, [0], 2), "light", 20_000, 1, seed=SEED)
    assert abs(on_floor["values"].sum() - 1.6) < 1e-9
    lumens = {**params, "sources": [{**params["sources"][0], "flux": 683.0, "unit": "lm"}]}
    assert abs(pt_setup.describe(model, lumens)["sources"][0]["flux"] / 0.8 - 683.0 / 680.0) < 0.01   # V(555) ≈ 1
    on_floor_too = [{**model[0], "attributes": {"pt.source": "lamp"}}, model[1]]
    missing = {**params, "sources": [{**params["sources"][0], "rays": f"{tmp}/none.npz"}]}
    for bad_model, bad_params, message in ((on_floor_too, params, "not on objects"),
                                           (model, missing, "does not exist")):
        try:
            pt_setup.describe(bad_model, bad_params)
            raise AssertionError("not refused")
        except ValueError as e:
            assert message in str(e), e
print("ok")
