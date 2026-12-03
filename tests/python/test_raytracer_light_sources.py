"""A further light source in the node workflow (RTT-Fusion #176, design a): the Raytracer's *Add light
source* imports a second Raytatouille system (its own source, wavelengths and paths – a heating
laser) with `add_raytatouille`, keeps its glass catalogues in its source block, draws every source's
system in a group of its own (redrawn per source), traces and images the paths of both, and *Remove
light source* takes it out again. The workflow engine computes a detector of each source. Surface ids
repeat between the two systems (STO, IMG): each source's entities carry ``rtt.source``.

Exit code 77 (ctest: skipped) without numpy, raytatouille or an RTT-Fusion with add_raytatouille."""
import json
import math
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "python"), str(ROOT / "python" / "plugins" / "raytracer"),
                str(ROOT / "python" / "plugins" / "workflow")]
try:
    import numpy as np  # noqa: F401
    import raytatouille  # noqa: F401
    from rtt_fusion.graph import importer
except ImportError as e:
    print(f"skipped: {e}")
    sys.exit(77)
if not hasattr(importer, "add_raytatouille") or not hasattr(importer, "SOURCE_PARAM"):
    print("skipped: rtt_fusion without add_raytatouille (0.10)")
    sys.exit(77)

import raytracer_plugin  # noqa: E402 - after the skip check
import workflow_plugin  # noqa: E402
from nfcad import UserError  # noqa: E402

FIRST = ROOT / "python" / "plugins" / "raytracer" / "examples" / "singlet_optim.rtt.json"

# a glass only in a catalogue next to the second system's file
AGF = "CC test\nNM TESTGLAS 2 0 1.4194 60 0 0 0\nCD 1.0 0.005 0 0 0 0 0 0 0 0\nLD 0.3 2.5\n"


def heating_system() -> dict:
    """A collimated 808 nm beam through a window of TESTGLAS onto a detector; the surface ids STO and
    IMG repeat those of the first system."""
    return {
        "schema_version": "0.9.0", "name": "Heating laser",
        "units": {"length": "mm", "wavelength": "um"},
        "wavelengths": [{"um": 0.808, "reference": True}],
        "aperture": {"type": "epd", "value": 1.0},
        "fields": {"type": "angle_deg", "points": [{}]},
        "root": {"type": "assembly", "name": "heating", "children": [
            {"type": "stop", "name": "stop", "surfaces": [{"id": "STO", "aperture": {"type": "circular",
                                                                                         "radius": 0.5}}]},
            {"type": "lens", "name": "window", "material": "TEST:TESTGLAS", "pose": {"position": [0, 0, 2]},
             "surfaces": [{"id": "W1", "aperture": {"type": "circular", "radius": 2}},
                          {"id": "W2", "pose": {"position": [0, 0, 1]},
                           "aperture": {"type": "circular", "radius": 2}}]},
            {"type": "detector", "name": "spot", "pose": {"position": [0, 0, 10]},
             "surfaces": [{"id": "IMG", "aperture": {"type": "rectangular", "half_width_x": 1,
                                                     "half_width_y": 1}}]},
        ]},
        "paths": [{"name": "beam", "events": "auto"}],
    }


class Ctx:
    """CAD as the plugins see it: model tree (entities with groups), workflow, results."""

    def __init__(self, params: dict):
        cls = raytracer_plugin.RaytracerPlugin
        self.params = {k: p.default for k, p in cls.params.items()} | params
        self.wf: dict = {}
        self.ents: dict[int, dict] = {}
        self.grps: dict[int, dict] = {}
        self.next = 1
        self.logs: list[str] = []
        self.drawn: list[str] = []
        self.images: list[str] = []
        self.fields: list[tuple[str, int]] = []

    def _id(self) -> int:
        self.next += 1
        return self.next

    # model
    def entities(self, ids=None, selection=False):
        return [{**e, "attributes": dict(e["attributes"])} for e in self.ents.values()]

    def add(self, geometry, name="", attributes=None, group=0):
        i = self._id()
        self.ents[i] = {"id": i, "name": name, "group": group, "attributes": dict(attributes or {}),
                        "geometry": geometry}
        return i

    def remove(self, entity):
        del self.ents[entity]

    def replace(self, entity, geometry):
        self.ents[entity]["geometry"] = geometry

    def set_attribute(self, entity, key, value):
        self.ents[entity]["attributes"][key] = value

    def groups(self):
        return [dict(g) for g in self.grps.values()]

    def add_group(self, name, parent=0):
        i = self._id()
        self.grps[i] = {"id": i, "name": name, "parent": parent}
        return i

    def remove_group(self, group):
        assert not any(e["group"] == group for e in self.ents.values()), "group with entities removed"
        assert not any(g["parent"] == group for g in self.grps.values()), "group with sub-groups removed"
        del self.grps[group]

    # workflow
    def workflow(self):
        return self.wf

    def set_workflow(self, wf):
        self.wf = json.loads(json.dumps(wf))

    def set_block_fields(self, blocks):
        return 0

    def workflow_state(self, _):
        pass

    def workflow_running(self, _):
        pass

    def evaluate_block(self, *_):
        raise AssertionError("no block of another plugin expected")

    # run
    def log(self, text):
        self.logs.append(str(text))

    def progress(self, *_):
        pass

    def check_cancel(self):
        pass

    def cancelled(self):
        return False

    def result_set(self, name):
        return name

    def lines(self, run, name, *args, **kwargs):
        self.drawn.append(name)

    def image(self, run, title, *args, **kwargs):
        self.images.append(title)

    def field(self, run, title, entity, *args, **kwargs):
        self.fields.append((title, entity))

    def curve(self, *args, **kwargs):
        pass

    # helpers of the test
    def tops(self) -> list[str]:
        return sorted(g["name"] for g in self.grps.values() if g["parent"] == 0)

    def surfaces(self, source) -> set[str]:
        return {e["attributes"]["rtt.surface"] for e in self.ents.values()
                if "rtt.surface" in e["attributes"] and e["attributes"].get("rtt.source") == source}

    def ids(self, source) -> set[int]:
        return {e["id"] for e in self.ents.values() if e["attributes"].get("rtt.source") == source}

    def node(self, nid: str) -> dict:
        return next(n for n in self.wf["model"]["nodes"] if n["id"] == nid)


def refused(fn, ctx, needle: str) -> None:
    try:
        fn(ctx)
    except UserError as e:
        assert needle in str(e), f"{needle!r} not in: {e}"
    else:
        raise AssertionError(f"not refused (expected {needle!r})")


with tempfile.TemporaryDirectory() as tmp:
    second = Path(tmp) / "heating.rtt.json"
    second.write_text(json.dumps(heating_system()), encoding="utf-8")
    (Path(tmp) / "test.agf").write_text(AGF, encoding="utf-8")
    agf = str((Path(tmp) / "test.agf").resolve())

    plugin = raytracer_plugin.RaytracerPlugin()
    ctx = Ctx({"system": str(FIRST), "source_file": str(second), "rays": 7, "camera_rays": 1000,
               "camera_pixels": 16, "fields": 0})

    # without a workflow: refused
    refused(plugin.add_light_source, ctx, "needs a node workflow")
    refused(plugin.remove_light_source, ctx, "needs a node workflow")
    assert raytracer_plugin.source_prefix("", "/x/heating laser.rtt.json") == "heating_laser_"
    assert raytracer_plugin.source_prefix("heat") == "heat_" and raytracer_plugin.source_prefix("heat_") == "heat_"

    plugin.load(ctx)
    plugin.workflow_from_system(ctx)
    plugin.update_drawing(ctx)
    first_name = json.loads(FIRST.read_text(encoding="utf-8"))["name"]
    assert ctx.tops() == [f"Raytatouille: {first_name} (workflow)"], ctx.tops()
    first_surfaces = ctx.surfaces(None)
    assert {"STO", "IMG"} <= first_surfaces, first_surfaces

    # refusals: no file, a missing file
    ctx.params["source_file"] = ""
    refused(plugin.add_light_source, ctx, "Choose the system of the light source")
    ctx.params["source_file"] = str(Path(tmp) / "missing.rtt.json")
    refused(plugin.add_light_source, ctx, "does not exist")
    ctx.params["source_file"] = str(second)
    refused(plugin.remove_light_source, ctx, "no further light source")

    # add: blocks with the prefix from the file name, rtt_source, the catalogue next to the file
    message = plugin.add_light_source(ctx)
    assert "heating_source" in message, message
    nodes = ctx.wf["model"]["nodes"]
    added = [n for n in nodes if n["id"].startswith("heating_")]
    assert added and all(n["params"].get("rtt_source") == "heating_source" for n in added), added
    assert not any("rtt_source" in n["params"] for n in nodes if not n["id"].startswith("heating_"))
    assert ctx.node("heating_source")["params"].get("rtt_catalogs") == [agf], ctx.node("heating_source")["params"]
    assert agf not in (ctx.node("source")["params"].get("rtt_catalogs") or [])
    branches = [b["name"] for b in ctx.wf["model"]["branches"]]
    assert "heating_beam" in branches, branches

    # the view: one group per source, the right surfaces in each (STO and IMG in both)
    assert ctx.tops() == sorted([f"Raytatouille: {first_name} (workflow)",
                                 "Raytatouille: Heating laser – heating_source (workflow)"]), ctx.tops()
    assert ctx.surfaces(None) == first_surfaces, ctx.surfaces(None)
    assert ctx.surfaces("heating_source") == {"STO", "W1", "W2", "IMG"}, ctx.surfaces("heating_source")
    first_ids, second_ids = ctx.ids(None), ctx.ids("heating_source")

    # the same name again: refused
    refused(plugin.add_light_source, ctx, "in use")

    # an edit of the second system redraws only its group
    src = ctx.node("heating_source")
    src["params"]["rtt_system"]["wavelengths"] = [{"um": 0.81, "reference": True}]
    plugin.follow_workflow(ctx)
    assert ctx.ids(None) == first_ids, "the first system was redrawn"
    assert ctx.ids("heating_source") and not ctx.ids("heating_source") & second_ids, "the second not redrawn"
    assert len(ctx.tops()) == 2, ctx.tops()

    # Section → group on a section of the further source: refused before RTT-Fusion 0.12 (it put the
    # tree into the first system, #197); from 0.12 on RTT-Fusion decides (heating_stop holds one element)
    import rtt_fusion

    ctx.target = {"block": "heating_stop", "scope": []}
    installed = rtt_fusion.__version__
    try:
        rtt_fusion.__version__ = "0.11.0"
        refused(plugin.section_to_group, ctx, "needs RTT-Fusion 0.12")
    finally:
        rtt_fusion.__version__ = installed
    if raytracer_plugin.fusion_at_least((0, 12, 0)):
        refused(plugin.section_to_group, ctx, "one element")
    assert raytracer_plugin.fusion_at_least((0, 5)) and not raytracer_plugin.fusion_at_least((99,))

    # Trace rays: the paths of both sources; a path of the second by its name
    message = plugin.trace(ctx)
    assert "Rays heating_beam" in ctx.drawn and len(ctx.drawn) >= 2, (ctx.drawn, message)
    ctx.drawn.clear()
    ctx.params["path"] = "heating_beam"
    plugin.trace(ctx)
    assert ctx.drawn == ["Rays heating_beam"], ctx.drawn
    ctx.params["path"] = "nowhere"
    refused(plugin.trace, ctx, "heating_beam")  # the unknown path lists the paths of both sources

    # rays through the whole workflow (the way past gratings, RTT-Fusion graph.ray_paths): the branches of
    # both sources, each with its own reference wavelength (587.6 nm, 810 nm)
    systems, _ = plugin._systems(ctx)
    chosen = [(c, list(c.path_names)) for _, _, c in systems]
    assert [len(names) for _, names in chosen] == [1, 1] and chosen[1][1] == ["heating_beam"], chosen
    ctx.drawn.clear()
    ctx.params["wavelengths"] = "reference"
    message = plugin._trace_workflow(ctx, chosen)
    assert sorted(ctx.drawn) == sorted(f"Rays {names[0]}" for _, names in chosen), (ctx.drawn, message)
    ctx.params["wavelengths"] = "all"

    # Camera image of the second source's path: on its own IMG (not the first system's)
    ctx.params["path"] = "heating_beam"
    plugin.camera_image(ctx)
    assert ctx.images == ["Camera image IMG"], ctx.images
    assert ctx.fields and ctx.fields[-1][1] in ctx.ids("heating_source"), ctx.fields
    ctx.params["path"] = ""

    # Optimise's write-back touches the first system's blocks only (locations repeat)
    before = json.dumps(ctx.node("heating_stop")["params"], sort_keys=True)
    plugin._write_back(ctx, plugin._workflow_system(ctx)[0])
    assert json.dumps(ctx.node("heating_stop")["params"], sort_keys=True) == before

    # the workflow engine: a detector of each source computes (a display on each)
    model = ctx.wf["model"]
    detectors = [n["id"] for n in model["nodes"] if n["type"] == "rtt.detector"]
    assert len(detectors) == 2 and "heating_spot" in detectors, detectors
    for d in detectors:
        model["nodes"].append({"id": f"show_{d}", "type": "display.image", "name": f"Image {d}",
                               "params": {}})
        model["links"].append({"from": [d, "image"], "to": [f"show_{d}", "in"]})
    engine = workflow_plugin.WorkflowEngine()
    ctx.params.update({"pixels": 16, "window": 0.0, "gaussian_waist": 0.0})
    message = engine.run_workflow(ctx)
    assert sorted(ctx.images[1:]) == sorted(f"Image {d}" for d in detectors), (ctx.images, message)
    # the run stored the second source's catalogue in its block; the results depend on it
    held = workflow_plugin.WorkflowEngine._catalogues(ctx.wf)
    assert any(c.startswith("TEST:") for c in held), held

    # Workflow from system again: the further source comes back with its blocks, branches, catalogues
    message = plugin.workflow_from_system(ctx)
    assert "light sources kept: heating_source" in message, message
    stored = ctx.node("heating_source")["params"].get("rtt_catalog_data") or []  # the run stored it
    assert [c["name"] for c in stored] == ["TEST"], stored
    names = [b["name"] for b in ctx.wf["model"]["branches"]]
    assert "heating_beam" in names, names
    # #231: the path of the further source is not prefixed a second time, no branch twice
    assert sorted(names) == ["heating_beam", "main"], names
    steps = [json.dumps(b["steps"]) for b in ctx.wf["model"]["branches"]]
    assert len(set(steps)) == len(steps), "two branches with the same steps"
    assert ctx.wf["model"]["meta"]["raytatouille_paths"] == ["main", "heating_beam"]
    ctx.images.clear()
    engine.run_workflow(ctx)  # still computes (it said graph.branch_duplicate)
    assert sorted(ctx.images) == sorted(f"Image {d}" for d in detectors), ctx.images
    assert json.dumps(ctx.wf["model"]["connections"]).count("heating_spot") >= 1, ctx.wf["model"]["connections"]
    assert ctx.tops() == sorted([f"Raytatouille: {first_name} (workflow)",
                                 "Raytatouille: Heating laser – heating_source (workflow)"]), ctx.tops()

    # Remove light source: its blocks, branches, the display it fed and its drawing go
    ctx.params["source_name"] = "heating"
    message = plugin.remove_light_source(ctx)
    assert "heating_source removed" in message, message
    assert not any(n["id"].startswith("heating_") for n in ctx.wf["model"]["nodes"])
    assert "show_heating_spot" not in [n["id"] for n in ctx.wf["model"]["nodes"]]
    assert "heating_beam" not in [b["name"] for b in ctx.wf["model"]["branches"]]
    assert ctx.tops() == [f"Raytatouille: {first_name} (workflow)"], ctx.tops()
    assert not ctx.ids("heating_source") and ctx.surfaces(None) == first_surfaces
    refused(plugin.remove_light_source, ctx, "no further light source")

    # a name given: the prefix as typed
    ctx.params["source_name"] = "heat"
    plugin.add_light_source(ctx)
    assert "heat_source" in [n["id"] for n in ctx.wf["model"]["nodes"]]

    # the beam of a source (RTT-Fusion 0.13: Gaussian waist, fibre): the first source's block by Set light
    # source, a further one's by Add light source; what is off (0) stays out of the block
    if raytracer_plugin.fusion_at_least((0, 13, 0)):
        keys = raytracer_plugin.BEAM_KEYS
        ctx.params["light_gaussian_waist"] = 0.5
        assert "gaussian_waist 0.5" in plugin.set_light_source(ctx), "X"
        assert ctx.node("source")["params"]["gaussian_waist"] == 0.5
        ctx.params.update({"light_gaussian_waist": 0.0, "light_fibre_core_radius": 0.0525,
                           "light_fibre_rays": 500})
        plugin.set_light_source(ctx)
        first_params = ctx.node("source")["params"]
        assert "gaussian_waist" not in first_params, first_params  # switched off: removed again
        assert (first_params["fibre_core_radius"], first_params["fibre_na"], first_params["fibre_rays"]) \
            == (0.0525, 0.22, 500), first_params
        ctx.params["light_fibre_core_radius"] = 0.0
        plugin.set_light_source(ctx)
        assert not any(k in ctx.node("source")["params"] for k in keys), ctx.node("source")["params"]
        assert not any(k in ctx.node("heat_source")["params"] for k in keys)  # added without a beam

        ctx.params.update({"source_name": "fibre", "source_gaussian_waist": 0.4,
                           "source_fibre_core_radius": 0.0525, "source_fibre_na": 0.22, "source_fibre_rays": 400})
        plugin.add_light_source(ctx)
        fibre = ctx.node("fibre_source")["params"]
        assert (fibre["gaussian_waist"], fibre["fibre_core_radius"], fibre["fibre_na"], fibre["fibre_rays"]) \
            == (0.4, 0.0525, 0.22, 400), fibre
        assert not any(k in ctx.node("heat_source")["params"] for k in keys)  # no other source got it
        assert not any(k in ctx.node("source")["params"] for k in keys)

        # the second import order: Workflow from system again keeps the further sources and their beams
        plugin.workflow_from_system(ctx)
        assert ctx.node("fibre_source")["params"]["fibre_rays"] == 400, ctx.node("fibre_source")["params"]
        assert not any(k in ctx.node("heat_source")["params"] for k in keys)

        # a fibre source computes irradiance along whole paths: the GUI says what does not fit before the run
        # (a finite object, no link set to H or S into its detector), not as RTT-Fusion's exec.param
        # two imports of one file give branches with the same steps; and Workflow from system leaves a
        # further source's branch twice (heating_heating_beam, as before 0.13): add the source anew
        for gone in ("heat", "fibre"):
            ctx.params["source_name"] = gone
            plugin.remove_light_source(ctx)
        ctx.params["source_name"] = "fibre"
        plugin.add_light_source(ctx)
        engine = workflow_plugin.WorkflowEngine()
        ctx.params.update({"pixels": 16, "window": 0.0, "gaussian_waist": 0.0})
        wmodel = ctx.wf["model"]
        wmodel["nodes"].append({"id": "show_fibre", "type": "display.image", "name": "Image fibre", "params": {}})
        wmodel["links"].append({"from": ["fibre_spot", "image"], "to": ["show_fibre", "in"]})
        refused(engine.run_workflow, ctx, "needs a finite object")
        refused(engine.run_workflow, ctx, "fibre_source")
        ctx.node("fibre_source")["params"]["rtt_system"]["object"] = {"at_infinity": False, "distance": 50.0}
        def transport(value):  # run_workflow replaces the document: look at the current one each time
            for c in ctx.wf["model"]["connections"]:
                if "fibre_spot" in json.dumps(c["ports"]):
                    c["transport"] = value

        transport("H")
        refused(engine.run_workflow, ctx, "is set to H")
        refused(engine.run_workflow, ctx, "Transport")
        transport("S")
        refused(engine.run_workflow, ctx, "is set to S")
        transport("auto")
        ctx.node("fibre_source")["params"]["rtt_system"]["object"] = {"at_infinity": True}
        # without a fibre the same links are none of the GUI's business
        ctx.node("fibre_source")["params"]["fibre_core_radius"] = 0.0
        transport("H")
        fusion_graph = workflow_plugin._fusion()
        _reg = fusion_graph[0].registry()[0]
        _model = fusion_graph[3].model_from_dict(ctx.wf["model"], _reg)
        assert workflow_plugin.WorkflowEngine._fibre_problems(_model, fusion_graph[1].unroll(_model, _reg)) == []
        transport("auto")
        ctx.node("fibre_source")["params"]["fibre_core_radius"] = 0.0525

        # a fibre source in a system with a finite object computes (first light source: the singlet images an
        # object 200 mm away); few rays per lit pixel come back as RTT-Fusion's note in the status line and log
        for gone in ("fibre",):
            ctx.params["source_name"] = gone
            plugin.remove_light_source(ctx)
        first = ctx.node("source")["params"]
        first["rtt_system"]["object"] = {"at_infinity": False, "distance": 200.0}
        first.update({"fibre_core_radius": 0.05, "fibre_na": 0.05, "fibre_rays": 1000})
        ctx.logs.clear()  # the display of the first detector is there from the run above
        message = engine.run_workflow(ctx)
        assert "rays per lit pixel" in message and "warning" in message, message
        assert any("rays per lit pixel" in line for line in ctx.logs), ctx.logs
        assert "Image image" in ctx.images, ctx.images
        for key in raytracer_plugin.BEAM_KEYS:
            ctx.node("source")["params"].pop(key, None)
        ctx.node("source")["params"]["rtt_system"]["object"] = {"at_infinity": True}

        # refusals: negative values, a numerical aperture above 1, too few rays
        for bad, needle in (({"source_gaussian_waist": -1.0}, "cannot be negative"),
                            ({"source_fibre_na": 1.5}, "between 0 and 1"),
                            ({"source_fibre_rays": 10}, "at least 100 rays")):
            ctx.params.update({"source_name": "bad", "source_gaussian_waist": 0.0, "source_fibre_core_radius": 0.05,
                               "source_fibre_na": 0.22, "source_fibre_rays": 400} | bad)
            refused(plugin.add_light_source, ctx, needle)
        assert "bad_source" not in [n["id"] for n in ctx.wf["model"]["nodes"]]

        # an RTT-Fusion before 0.13 refuses the beam, with the way to upgrade; without a beam all runs
        import rtt_fusion

        installed = rtt_fusion.__version__
        try:
            rtt_fusion.__version__ = "0.12.0"
            ctx.params.update({"source_name": "old", "source_gaussian_waist": 0.4, "source_fibre_core_radius": 0.0})
            refused(plugin.add_light_source, ctx, "needs RTT-Fusion 0.13")
            refused(plugin.add_light_source, ctx, "Upgrade packages")
            ctx.params["light_fibre_core_radius"] = 0.05
            refused(plugin.set_light_source, ctx, "needs RTT-Fusion 0.13")
            ctx.params.update({"light_fibre_core_radius": 0.0, "source_gaussian_waist": 0.0})
            plugin.set_light_source(ctx)  # nothing switched on: nothing written
            plugin.add_light_source(ctx)
            assert "old_source" in [n["id"] for n in ctx.wf["model"]["nodes"]]
        finally:
            rtt_fusion.__version__ = installed
        assert "needs RTT-Fusion 0.13" not in "".join(ctx.logs)
        ctx.params["source_name"] = "old"
        plugin.remove_light_source(ctx)
        ctx.params["source_gaussian_waist"] = 0.0
    ctx.params["source_name"] = "heat"

    # an RTT-Fusion without several sources: refused, and only the first system is drawn
    assert raytracer_plugin.RaytracerPlugin._further_sources(SimpleNamespace(), SimpleNamespace(nodes={})) == []
    real = raytracer_plugin.importlib.import_module

    def old_fusion(name, *args):
        if name == "rtt_fusion.graph.importer":
            return SimpleNamespace(system_from_model=importer.system_from_model)
        return real(name, *args)

    raytracer_plugin.importlib.import_module = old_fusion
    try:
        ctx.params["source_name"] = "laser"
        refused(plugin.add_light_source, ctx, "RTT-Fusion 0.10")
        fresh = raytracer_plugin.RaytracerPlugin()
        made = fresh._workflow_systems(ctx)
        assert [m[0] for m in made] == [None], made
    finally:
        raytracer_plugin.importlib.import_module = real

# the example of the manual: a dilatometer – the camera's uniform LED light and a heating laser from a fibre
# (105 µm core, NA 0.22; further light source), both imaged on the sample; the heating image carries the power
# π w of a point source (w = 1: one field, one wavelength), the camera image the uniform patch
if raytracer_plugin.fusion_at_least((0, 13, 0)):
    EXAMPLES = ROOT / "python" / "plugins" / "raytracer" / "examples"

    class ImageCtx(Ctx):
        def image(self, run, title, values, nx, ny, *args, **kwargs):
            super().image(run, title, values, nx, ny, *args, **kwargs)
            self.data[title] = (np.asarray(values, dtype=float).reshape(ny, nx), kwargs["extent"])

    plugin = raytracer_plugin.RaytracerPlugin()
    ctx = ImageCtx({"system": str(EXAMPLES / "dilatometer_camera.rtt.json"),
                    "source_file": str(EXAMPLES / "dilatometer_heating.rtt.json"), "source_name": "heating",
                    "source_fibre_core_radius": 0.0525, "source_fibre_na": 0.22, "source_fibre_rays": 20_000,
                    "rays": 3000, "pixels": 32, "window": 0.0, "gaussian_waist": 0.0})
    ctx.data = {}
    plugin.load(ctx)
    plugin.workflow_from_system(ctx)
    plugin.add_light_source(ctx)
    fibre = ctx.node("heating_source")["params"]
    assert (fibre["fibre_core_radius"], fibre["fibre_na"], fibre["fibre_rays"]) == (0.0525, 0.22, 20_000), fibre
    assert not any(k in ctx.node("source")["params"] for k in raytracer_plugin.BEAM_KEYS)  # the camera: uniform
    detectors = ["sample", "heating_sample"]
    assert all(d in [n["id"] for n in ctx.wf["model"]["nodes"]] for d in detectors)
    for d in detectors:
        ctx.wf["model"]["nodes"].append({"id": f"show_{d}", "type": "display.image", "name": f"Image {d}",
                                         "params": {}})
        ctx.wf["model"]["links"].append({"from": [d, "image"], "to": [f"show_{d}", "in"]})
    message = workflow_plugin.WorkflowEngine().run_workflow(ctx)
    assert sorted(ctx.data) == ["Image heating_sample", "Image sample"], (sorted(ctx.data), message)
    heat, extent = ctx.data["Image heating_sample"]
    cam, cam_extent = ctx.data["Image sample"]

    def power(values, ext):  # irradiance (per mm²) × pixel area
        return float(values.sum() * (ext[1] - ext[0]) / values.shape[1] * (ext[3] - ext[2]) / values.shape[0])

    # the heating image has the power π w of a point source (all of the fibre's light reaches the sample)
    assert abs(power(heat, extent) / math.pi - 1.0) < 0.01, power(heat, extent)
    # the fibre end, imaged 1:1 (÷ 0.909): a disc of radius 0.0525 × 0.909 mm = 0.048 mm on the 0.4 mm detector
    pixel = (extent[1] - extent[0]) / heat.shape[1]
    lit = float(np.count_nonzero(heat > 0.5 * heat.max())) * pixel * pixel
    assert 0.5 < lit / (math.pi * 0.0525**2 * 0.909**2) < 1.5, lit
    # the camera: the uniform irradiance of the beam, π w over its area π r² = 1 / r² (a few pixels of the
    # hexapolar ray pattern stay dark)
    assert abs(float(np.median(cam)) * 0.3**2 - 1.0) < 0.02, np.median(cam)
    assert np.count_nonzero(cam > 0.9 * np.median(cam)) > 0.97 * cam.size, "the camera light is not uniform"
    assert power(cam, cam_extent) < power(heat, extent)

print("ok")
