"""A Raytatouille luminaire lights the CAD model in the Path Tracer (Raytatouille Fusion ADR 0011,
stage M5): the Raytracer plugin's "Rays for the Path Tracer" writes the rays leaving the path, the
Path Tracer's source with that ray file puts the lamp's flux times the luminaire's efficiency on a
screen behind it. Exit code 77 (skipped) without numpy or raytatouille."""
import json
import sys
import tempfile
import warnings
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "python"), str(ROOT / "python" / "plugins" / "raytracer"),
                str(ROOT / "python" / "plugins" / "pathtracer")]
try:
    import numpy as np
    import raytatouille as rt
except ImportError as e:
    print(f"skipped: {e}")
    sys.exit(77)

import pt_integrator  # noqa: E402
import pt_scene  # noqa: E402
import pt_setup  # noqa: E402
from raytracer_plugin import RaytracerPlugin  # noqa: E402

warnings.simplefilter("ignore")
d = json.loads((ROOT / "python/plugins/raytracer/examples/singlet_optim.rtt.json").read_text())


class Ctx:
    def __init__(self, params):
        self.params, self.logs = params, []

    def progress(self, value, text=""):
        assert 0 <= value <= 1

    def cancelled(self):
        return False

    def log(self, text):
        self.logs.append(text)


with tempfile.TemporaryDirectory() as tmp:
    system_file = Path(tmp) / "singlet.rtt.json"
    system_file.write_text(json.dumps(d))
    system = rt.load(str(system_file))
    compiled = rt.compile(system)
    plugin = RaytracerPlugin()
    plugin._current = lambda ctx: (system, 1)
    params = plugin.convert_params({"system": str(system_file), "export_rays": 500})
    ctx = Ctx(params)
    message = plugin.rays_for_path_tracer(ctx)
    out = Path(tmp) / "singlet.rays.npz"
    assert out.exists() and "rays for the Path Tracer" in message, message
    with np.load(out) as data:
        p, dirs, nm, power = (np.asarray(data[k]) for k in ("p", "d", "nm", "power"))
        info = json.loads(str(data["info"]))
    assert info["format"] == "nfcad-rays" and info["launched"] >= len(power) > 0
    assert np.allclose(np.linalg.norm(dirs, axis=1), 1.0) and np.isfinite(p).all()
    assert set(np.round(nm, 6)) <= {round(w * 1000.0, 6) for w in compiled.wavelengths_um}
    efficiency = float(power.sum())
    assert 0.5 < efficiency <= 1.0, efficiency            # a singlet: most of the light leaves, Fresnel losses
    # the rays leave the image side: a screen 20 mm behind their mean position catches all of them
    centre = p.mean(axis=0)
    axis = dirs.mean(axis=0) / np.linalg.norm(dirs.mean(axis=0))
    assert np.all((p - centre) @ axis < 1.0)

    # the Path Tracer: lamp 1 W, a black screen across the beam behind the luminaire
    a = np.cross(axis, [1.0, 0, 0] if abs(axis[0]) < 0.9 else [0, 1.0, 0])
    a /= np.linalg.norm(a)
    b = np.cross(axis, a)
    corner = centre + axis * 20.0 - (a + b) * 500.0
    screen = {"type": "surface", "degree_u": 1, "degree_v": 1, "knots_u": [0, 0, 1, 1], "knots_v": [0, 0, 1, 1],
              "num_u": 2, "num_v": 2,
              "points": [float(c) for q in (corner, corner + b * 1000, corner + a * 1000, corner + (a + b) * 1000)
                         for c in q]}
    if np.dot(np.cross(a * 1000, b * 1000), axis) > 0:     # the screen faces the luminaire
        screen["points"] = [float(c) for q in (corner, corner + a * 1000, corner + b * 1000, corner + (a + b) * 1000)
                            for c in q]
    model = [{"id": 1, "name": "screen", "attributes": {}, "geometry": screen}]
    pt_params = {"materials": [{"name": "black", "kind": "absorber"}], "default_material": "black",
                 "sources": [{"name": "luminaire", "flux": 1.0, "unit": "W", "spectrum": "550", "rays": str(out)}]}
    scene = pt_setup.build_scene(model, pt_params)
    flux = pt_integrator.render(scene, pt_scene.TexelSensor(scene, [0], 4), "light", 50_000, 1, seed=3)["values"].sum()
    assert abs(flux - efficiency) < 1e-6 * efficiency + 1e-12, (flux, efficiency)
print("luminaire rays ok")
