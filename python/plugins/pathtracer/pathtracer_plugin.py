"""Path Tracer plugin: CAD objects as light sources, materials on the others, irradiance as
textures on the faces and a camera image – by light tracing, path tracing or bidirectional path
tracing (README.md). The computation is in the pt_* modules (NumPy only, no CAD)."""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path

import numpy as np

from nfcad import Param, Plugin, UserError, action

sys.path.insert(0, str(Path(__file__).resolve().parent))

import pt_blocks  # noqa: E402
import pt_bsdf  # noqa: E402
import pt_colour  # noqa: E402
import pt_integrator  # noqa: E402
import pt_native  # noqa: E402
import pt_parallel  # noqa: E402
import pt_photometry  # noqa: E402
import pt_scene  # noqa: E402
import pt_setup  # noqa: E402

_SURFACES = ["surface", "trimmed_surface", "shell"]
#: result key of the camera drawing: drawn again, it replaces the one before
CAMERA_KEY = "pathtracer:camera"
PATHS_KEY = "pathtracer:light_paths"

_MATERIAL = {
    "name": Param.text("", label="Name"),
    "kind": Param.choice(pt_bsdf.KINDS, "diffuse", label="Kind"),
    "reflectance": Param.number(0.8, min=0.0, max=1.0, decimals=3, label="Reflectance"),
    "transmittance": Param.number(0.0, min=0.0, max=1.0, decimals=3, label="Transmittance"),
    "roughness": Param.number(0.2, min=0.001, max=1.0, decimals=3, label="Roughness"),
    "ior": Param.number(1.5, min=1.0, max=10.0, decimals=4, label="Index"),
    "absorption": Param.number(0.0, min=0.0, decimals=5, unit="1/mm", label="Absorption"),
    "abbe": Param.number(0.0, min=0.0, decimals=2, label="Abbe number"),
    "spectrum": Param.text("", label="By wavelength"),
    "bsdf": Param.text("", label="BSDF file"),
}
_SOURCE = {
    "name": Param.text("", label="Name"),
    "flux": Param.number(1.0, min=0.0, decimals=6, label="Flux"),
    "unit": Param.choice(["W", "lm"], "W", label="in"),
    "half_angle": Param.number(90.0, min=0.01, max=90.0, decimals=2, unit="°", label="Half-angle"),
    "side": Param.choice(["front", "back", "both"], "front", label="Side"),
    "spectrum": Param.text("550", label="Wavelengths / nm"),
    "distribution": Param.text("", label="Luminaire file (.ies, .ldt)"),
    "axis": Param.text("0, 0, -1", label="Axis (points)"),
    "rays": Param.text("", label="Ray file"),
}


class PathTracerPlugin(Plugin):
    params = {
        "materials": Param.table(_MATERIAL, pt_setup.DEFAULT_MATERIALS, label="Materials", group="Materials",
                                 description="absorber; diffuse (reflectance, transmittance); mirror (reflectance); "
                                             "glossy (reflectance, roughness); glass (index, absorption; with an "
                                             "Abbe number the index is n_d and depends on the wavelength); "
                                             "detector (the light passes, only to measure). By wavelength: the "
                                             "reflectance (glass: the absorption) at wavelengths in nm, e.g. "
                                             "450:0.2, 550:0.8, 650:0.9 – replaces the constant value. "
                                             "tabulated: the BSDF of a .bsdf file (simulated or measured: "
                                             "mirror, refraction and a diffuse part over the incidence angle "
                                             "and the wavelength), its path in the column BSDF file"),
        "default_material": Param.text("white", label="Material of the other objects", group="Materials",
                                       description="For objects without a material of their own"),
        "assign_material": Param.text("white", label="Material for the selection", group="Materials",
                                      description="Used by \"Selection: set material\""),
        "sources": Param.table(_SOURCE, pt_setup.DEFAULT_SOURCES, label="Sources", group="Sources",
                               description="Surfaces emit with constant radiance into a cone around the normal "
                                           "(half-angle 90°: Lambertian) and share the flux by area; points emit "
                                           "evenly into all directions, curves like a thin glowing wire and "
                                           "share the flux by length. Wavelengths: lines in nm, each with an "
                                           "optional share of the flux – 550 or 450:1, 550:2, 650:1. Flux in W "
                                           "or in lm (through the eye's sensitivity at the wavelengths). "
                                           "Luminaire file: the path of an IES or EULUMDAT file – surfaces and "
                                           "points then emit with its distribution (theta from the normal; "
                                           "points: from Axis) instead of the cone; its shape only, the flux "
                                           "stays the table's. Ray file: a .rays.npz of the Raytracer plugin's "
                                           "\"Rays for the Path Tracer\" – the source is then the rays that "
                                           "leave the luminaire (Flux: the light of its lamp, times the share "
                                           "the file says leaves; wavelengths from the file). On no object: "
                                           "the rays themselves (light tracing or bidirectional only). On the "
                                           "luminaire's exit surface: that surface glows with the rays' "
                                           "distribution (every method). The other drawn surfaces of the "
                                           "luminaire take no part"),
        "assign_source": Param.text("lamp", label="Source for the selection", group="Sources",
                                    description="Used by \"Selection: make it a source\""),
        "method": Param.choice(list(pt_setup.METHODS), "light tracing", label="Method", group="Computation",
                               description="light tracing: from the sources; path tracing: from the sensor, with "
                                           "connections to the sources; bidirectional: both, combined; photon "
                                           "mapping: camera images with light through glass and off mirrors "
                                           "(for the irradiance it is light tracing)"),
        "kernel": Param.choice(["automatic", "C++", "NumPy"], "automatic", label="Kernel", group="Computation",
                               description="The program that computes. C++: the package pathtracer (fast, all "
                                           "processor cores) – it has to be installed in the plugin's Python. "
                                           "NumPy: the kernel that comes with the plugin. automatic: C++ if it "
                                           "is installed. Both compute the same quantities with the same methods"),
        "samples": Param.integer(500_000, min=1_000, max=2_000_000_000, label="Samples", group="Computation",
                                 description="Paths (pairs of a light and an eye path); the noise falls with "
                                             "the square root"),
        "depth": Param.integer(8, min=1, max=100, label="Longest path", unit="segments", group="Computation",
                               description="Segments from the source to the sensor: 1 is direct light only"),
        "tolerance": Param.number(0.01, min=1e-6, max=100.0, decimals=6, unit="mm", label="Mesh tolerance",
                                  group="Computation",
                                  description="Largest distance of the triangles from the surfaces"),
        "exact_normals": Param.boolean(True, label="Exact normals on curved faces", group="Computation",
                                       description="Where a ray hits a curved face, the normal of the surface "
                                                   "itself at the point the ray meets it (instead of one "
                                                   "interpolated over the triangle): exact directions for "
                                                   "mirrors and lenses"),
        "seed": Param.integer(1, min=0, label="Random seed", group="Computation"),
        "adaptive": Param.boolean(True, label="Adaptive sampling", group="Computation",
                                  description="Path tracing, bidirectional and photon mapping move their samples "
                                              "to the texels / pixels whose values are still uncertain (the result "
                                              "stays right: every batch is drawn with shares fixed before it)"),
        "processes": Param.integer(0, min=0, max=256, label="Processes", group="Computation",
                                   description="Processor cores used by larger computations. NumPy kernel – "
                                               "0: half of the cores, at most 4 (every process needs memory "
                                               "for the scene and its paths, some hundred MB). C++ kernel: "
                                               "threads – 0: all cores"),
        "export": Param.file("", filter="NumPy archive (*.npz)", save=True, label="Also write to file",
                             group="Computation",
                             description="Irradiance and Camera image also write their numbers (values, standard "
                                         "errors, per wavelength) as <file>-irradiance.npz / <file>-camera.npz"),
        "units": Param.choice(list(pt_setup.UNITS), "radiometric (W)", label="Results in", group="Computation",
                              description="photometric: weighted with the eye's sensitivity V(lambda) – "
                                          "illuminance in lx, luminance in cd/m², flux in lm"),
        "per_wavelength": Param.boolean(False, label="Also per wavelength", group="Computation",
                                        description="Besides the sum over all wavelengths, a texture / an image for "
                                                    "each wavelength of the sources"),
        "photon_radius": Param.number(0.0, min=0.0, decimals=4, unit="mm", label="Photon radius",
                                      group="Computation",
                                      description="Photon mapping: the first search radius; it shrinks from pass to "
                                                  "pass. 0: chosen from the number of photons"),
        "irradiance_on": Param.entity(kinds=_SURFACES, multiple=True, label="Irradiance on", group="Irradiance",
                                      description="Empty: every surface of the model"),
        "texels": Param.integer(64, min=1, max=1024, label="Texels (longer side)", group="Irradiance"),
        "common_scale": Param.boolean(True, label="One colour scale for all faces", group="Irradiance"),
        "camera_position": Param.point((300.0, -300.0, 200.0), label="Position", group="Camera"),
        "camera_target": Param.point((0.0, 0.0, 0.0), label="Looks at", group="Camera"),
        "camera_up": Param.choice(list(pt_setup.UP), "+Z", label="Up", group="Camera"),
        "camera_roll": Param.number(0.0, min=-180.0, max=180.0, decimals=3, unit="°", label="Roll", group="Camera",
                                    description="Turn of the image about the view direction (right-handed), from "
                                                "\"Up\". Set when the camera drawing is rotated in the views"),
        "camera_fov": Param.number(40.0, min=0.1, max=170.0, decimals=2, unit="°", label="Field of view (horizontal)",
                                   group="Camera"),
        "camera_width": Param.integer(320, min=8, max=4096, unit="px", label="Width", group="Camera"),
        "camera_height": Param.integer(240, min=8, max=4096, unit="px", label="Height", group="Camera"),
        "camera_lens": Param.number(0.0, min=0.0, decimals=3, unit="mm", label="Lens radius", group="Camera",
                                    description="0: a pinhole, everything sharp. Above: a lens of this radius – "
                                                "sharp only at the focus distance (depth of field)"),
        "camera_focus": Param.number(0.0, min=0.0, decimals=3, unit="mm", label="Focus distance", group="Camera",
                                     description="Distance along the view at which a lens camera is sharp. "
                                                 "0: the distance of \"Looks at\""),
        "camera_white": Param.number(99.5, min=50.0, max=100.0, decimals=1, unit="%", label="White at percentile",
                                     group="Camera",
                                     description="The brightest value of the grey scale and of the colour "
                                                 "image: this share of the lit pixels is not brighter (100: the "
                                                 "brightest pixel)"),
        "camera_colour": Param.boolean(True, label="Colour image", group="Camera",
                                       description="With several wavelengths: also an image with every wavelength "
                                                   "in its colour (CIE 1931 observer, sRGB) – equal power on all "
                                                   "wavelengths is white. A picture for the eye; the numbers are "
                                                   "in the grey images"),
        "preview_paths": Param.integer(200, min=1, max=20_000, label="Light paths drawn", group="Preview"),
    }

    def __init__(self):
        self.cache = pt_setup.MeshCache()
        self.native_cache = pt_native.MeshCache()
        self.files = pt_setup.Distributions()
        self._provider = None

    # ------------------------------------------------------------------ blocks of the workflow
    def _block_provider(self):
        if self._provider is None:
            self._provider = pt_blocks.provider()
        return self._provider

    def blocks(self) -> list:
        """Material blocks for the node workflow (ADR 0011, M2): BSDF file, analytic BSDF, mix, material."""
        provider = self._block_provider()
        return provider.catalogue() if provider is not None else []

    def evaluate_block(self, request: dict) -> dict:
        provider = self._block_provider()
        if provider is None:
            return {"ok": False, "error": "the material blocks need RTT-Fusion with the data type bsdf (R36b)"}
        return provider.handle(request)

    def preview_block(self, request: dict) -> dict:
        """A sphere in the block's BSDF."""
        return pt_blocks.preview(request)

    @action("SpeckleBem: write job", description="Writes the rigorous runs of this block's BSDF (job.json and the "
                                                 "script run_rough_bsdf.py) into its job folder, to run on a "
                                                 "server; copy the folder back when they are done",
            block_types=(pt_blocks.SPECKLE,))
    def specklebem_job(self, ctx):
        if not pt_blocks.speckle_available():
            raise UserError("SpeckleBem jobs need RTT-Fusion with adapters.specklebem_rough (R36d).")
        try:
            return pt_blocks.write_speckle_job(ctx.workflow(), ctx.target)
        except pt_blocks.BlockError as e:
            raise UserError(str(e)) from None

    @action("hp-FEM: write job", description="Writes the rigorous hp-FEM runs of this particle (job.json and the "
                                              "script run_hpfem_particle.py) into its job folder, to run on a "
                                              "server; copy the folder back when they are done",
            block_types=(pt_blocks.PARTICLES,))
    def hpfem_job(self, ctx):
        if not pt_blocks.hpfem_available():
            raise UserError("hp-FEM jobs need RTT-Fusion with adapters.hpfem_particle (R36h).")
        try:
            return pt_blocks.write_particle_job(ctx.workflow(), ctx.target)
        except pt_blocks.BlockError as e:
            raise UserError(str(e)) from None

    @staticmethod
    def _block_materials(ctx) -> dict:
        """The materials of the workflow's material blocks: name -> table arrays (ADR 0011, M2)."""
        read = getattr(ctx, "workflow", None)
        if read is None or not pt_blocks.available():
            return {}
        try:
            found = pt_blocks.workflow_materials(read())
        except pt_blocks.BlockError as e:
            raise UserError(f"Workflow: {e}") from None
        return {name: pt_blocks.table_of(b) for name, b in found.items()}

    def _params(self, ctx) -> dict:
        """The panel's parameters plus the workflow's materials (keys workflow_materials,
        workflow_patterns)."""
        patterns = []
        read = getattr(ctx, "workflow", None)
        if read is not None and pt_blocks.available():
            try:
                patterns = pt_blocks.workflow_patterns(read())
            except pt_blocks.BlockError as e:
                raise UserError(f"Workflow: {e}") from None
        return {**ctx.params, "workflow_materials": self._block_materials(ctx), "workflow_patterns": patterns}

    @staticmethod
    def _native(ctx, params: dict | None = None) -> bool:
        """Whether the C++ kernel computes (see the parameter Kernel)."""
        params = params or ctx.params
        choice = params["kernel"]
        if choice == "C++" and not pt_native.available():
            raise UserError("The C++ kernel is not installed in the plugin's Python (package \"pathtracer\"): "
                            "install it, or choose the kernel NumPy or automatic.")
        blocks = params.get("workflow_materials")
        if blocks is None:                                  # (not computed here: only whether there are any)
            read = getattr(ctx, "workflow", None)
            blocks = read is not None and pt_blocks.has_materials(read())
        tabulated = any(str(m.get("kind", "")).strip().lower() == "tabulated" for m in params["materials"]) or \
            bool(blocks)
        patterned = bool(params.get("workflow_patterns"))
        if params.get("workflow_patterns") is None:         # (not read here: only whether there are any)
            read = getattr(ctx, "workflow", None)
            patterned = read is not None and pt_blocks.has_patterns(read())
        if choice == "C++" and patterned and not pt_native.supports("patterns"):
            raise UserError(f"The C++ kernel {pt_native.version()} has no pattern materials yet: choose the kernel "
                            "NumPy or automatic.")
        if patterned and not pt_native.supports("patterns"):
            return False
        ray_sets = any(str(r.get("rays", "") or "").strip() for r in params["sources"])
        if choice == "C++" and ray_sets and not pt_native.supports("rays"):
            raise UserError(f"The C++ kernel {pt_native.version()} has no ray-file sources yet: choose the kernel "
                            "NumPy or automatic.")
        if ray_sets and not pt_native.supports("rays"):
            return False
        if choice == "C++" and tabulated and not pt_native.supports("tabulated"):
            raise UserError(f"The C++ kernel {pt_native.version()} has no tabulated materials yet: choose the "
                            "kernel NumPy or automatic.")
        return choice != "NumPy" and pt_native.available() and (not tabulated or pt_native.supports("tabulated"))

    # ------------------------------------------------------------------ assignments
    @staticmethod
    def _selected(ctx, kinds) -> list[dict]:
        found = [e for e in ctx.entities(selection=True) if (e.get("geometry") or {}).get("type") in kinds]
        if not found:
            raise UserError("Select " + (" or ".join(k.replace("_", " ") + "s" for k in kinds)) + " first.")
        return found

    @action("Selection: set material", description="Gives the selected surfaces and bodies the material named "
                                                    "in \"Material for the selection\"")
    def set_material(self, ctx):
        name = ctx.params["assign_material"].strip()
        if name not in [str(m.get("name", "")).strip() for m in ctx.params["materials"]] + \
                list(self._block_materials(ctx)) + [r["name"] for r in self._params(ctx)["workflow_patterns"]]:
            raise UserError(f"The material {name!r} is neither in the table of materials nor a material block "
                            f"of the workflow.")
        found = self._selected(ctx, _SURFACES)
        for e in found:
            ctx.set_attribute(e["id"], pt_setup.MATERIAL, name)
            if pt_setup.OLD_MATERIAL in (e.get("attributes") or {}):
                ctx.set_attribute(e["id"], pt_setup.OLD_MATERIAL, None)
        return f"{len(found)} object(s): material {name}"

    @action("Publish materials", description="Offers the names of the table of materials and of the material "
                                              "blocks to Properties and Layers (run by CAD after every edit of the "
                                              "table or the workflow)", on_workflow_edit=True, on_params_edit=True)
    def publish_materials(self, ctx):
        """Quiet: the choices of an object's material (Properties) and a layer's (Layers); never fails."""
        return self._publish(ctx)

    @staticmethod
    def _publish(ctx) -> str:
        offered: dict[str, str] = {}
        for row in ctx.params.get("materials") or []:
            name = str(row.get("name", "")).strip()
            if name:
                offered.setdefault(name, str(row.get("kind", "")).strip())
        read = getattr(ctx, "workflow", None)
        if read is not None and pt_blocks.available():
            try:
                for name, kind in pt_blocks.material_names(read()):
                    offered.setdefault(name, kind)
            except Exception:  # noqa: BLE001 – a broken workflow: the table's names still count
                pass
        publish = getattr(ctx, "set_materials", None)
        if publish is None:
            return ""
        try:
            done = publish([{"name": n, "kind": k} for n, k in offered.items()])
        except Exception as e:  # noqa: BLE001 – quiet
            return f"materials not published: {e}"
        return f"{len(offered)} material(s) offered" if done else ""

    @action("Selection: make it a source", description="Makes the selected surfaces, bodies, curves and points "
                                                        "emit as the source named in \"Source for the selection\"")
    def set_source(self, ctx):
        name = ctx.params["assign_source"].strip()
        if name not in [str(s.get("name", "")).strip() for s in ctx.params["sources"]]:
            raise UserError(f"The source {name!r} is not in the table of sources.")
        found = self._selected(ctx, _SURFACES + ["curve", "point"])
        for e in found:
            ctx.set_attribute(e["id"], pt_setup.SOURCE, name)
        return f"{len(found)} object(s): source {name}"

    @action("Selection: no material, no source", description="Removes material and source from the selected objects")
    def clear(self, ctx):
        found = self._selected(ctx, _SURFACES + ["curve", "point"])
        for e in found:
            for key in (pt_setup.MATERIAL, pt_setup.OLD_MATERIAL, pt_setup.SOURCE):
                if key in (e.get("attributes") or {}):
                    ctx.set_attribute(e["id"], key, None)
        return f"{len(found)} object(s) cleared"

    @action("Show materials and sources", description="A table of the objects with their material and source")
    def show(self, ctx):
        rows = pt_setup.assignments(ctx.entities(), ctx.params)
        if not rows:
            raise UserError("The model has no surfaces or bodies.")
        run = ctx.result_set("Path tracer: objects")
        ctx.table(run, "Materials and sources", ["Object", "Kind", "Material", "Source"], rows)
        return f"{len(rows)} objects, {sum(1 for r in rows if r[3])} of them sources"

    # ------------------------------------------------------------------ computation
    def _scene(self, ctx):
        """The scene of the model for the kernel in use (pt_scene.Scene or the C++ kernel's)."""
        ctx.progress(0.0, "preparing the model")
        params = self._params(ctx)
        native = self._native(ctx, params)
        try:
            if native:
                scene = pt_native.build_scene(ctx.entities(), params, self.native_cache, self.files)
            else:
                scene = pt_setup.build_scene(ctx.entities(), params, self.cache, self.files)
        except ValueError as e:
            raise UserError(str(e)) from None
        mesh = scene.mesh
        lumens = scene.flux * pt_photometry.lumens_per_watt(scene.wavelengths, scene.channel_prob)
        ctx.log(f"kernel: {'C++ ' + pt_native.version() if native else 'NumPy'}")
        ctx.log(f"{mesh.triangles} triangles on {len(mesh.face_area)} faces; {len(scene.src_flux)} source(s), "
                f"{scene.flux:.6g} W ({lumens:.6g} lm) at {', '.join(f'{nm:g}' for nm in scene.wavelengths)} nm"
                + (f"; {len(scene.flipped)} face(s) turned outwards" if scene.flipped else ""))
        return scene

    def _render(self, ctx, scene, sensor, what: str) -> tuple[dict, str]:
        p = ctx.params
        method = p["method"]
        start = time.time()

        def progress(f: float) -> None:
            ctx.progress(0.02 + 0.96 * f, f"{what}, {method}: {int(round(f * p['samples'])):,} of {p['samples']:,}")

        try:
            render = pt_native.render if self._native(ctx) else pt_parallel.render
            out = render(scene, sensor, pt_setup.METHODS[method], p["samples"], p["depth"],
                         seed=p["seed"], processes=p["processes"], radius=p["photon_radius"],
                         adaptive=p["adaptive"], progress=progress, cancelled=ctx.cancelled)
        except ValueError as e:
            raise UserError(str(e)) from None
        except OSError as e:                                 # no worker processes here: do without
            ctx.log(f"worker processes could not be started ({e}); computing in one process")
            out = pt_integrator.render(scene, sensor, pt_setup.METHODS[method], p["samples"], p["depth"],
                                       seed=p["seed"], radius=p["photon_radius"], adaptive=p["adaptive"],
                                       progress=progress, cancelled=ctx.cancelled)
            out["processes"] = 1
        if "radius" in out:
            ctx.log(f"photon mapping: {out['passes']} passes, last radius {out['radius']:.4g} mm")
        seconds = max(time.time() - start, 1e-9)
        ctx.log(f"{what}, {method}: {out['samples']:,} samples, {out['rays']:,} rays in {seconds:.1f} s "
                f"({out['rays'] / seconds:,.0f} rays/s, {out['processes']} "
                f"{'thread(s)' if self._native(ctx) else 'process(es)'})")
        note = "" if out["samples"] >= p["samples"] else f" (stopped at {out['samples']:,} samples)"
        spectral = out["channels"]                           # in watts, whatever the units of the result
        if p["units"].startswith("photometric"):
            out = pt_setup.photometric(out, scene.wavelengths)
        return {**out, "spectral": spectral}, note

    @staticmethod
    def _noise(ctx, out: dict, what: str) -> None:
        noise = pt_setup.typical_noise(out["values"], out["error"])
        if np.isfinite(noise):
            ctx.log(f"noise of a typical {what}: {100 * noise:.2g} % (standard error; four times the samples "
                    f"halve it)")

    @staticmethod
    def _info(ctx, scene, out: dict) -> dict:
        p = ctx.params
        return {"method": p["method"], "samples": out["samples"], "longest_path": p["depth"], "seed": p["seed"],
                "flux_W": scene.flux, "wavelengths": [float(nm) for nm in scene.wavelengths],
                "units": pt_setup.UNITS[p["units"]]}

    @staticmethod
    def _export(ctx, write) -> None:
        path = ctx.params["export"].strip()
        if path:
            try:
                ctx.log(f"written: {write(path)}")
            except OSError as e:
                raise UserError(f"Cannot write {path}: {e}") from None

    @action("Irradiance", description="Irradiance as a texture on the faces (W/m²), with the chosen method")
    def irradiance(self, ctx):
        p = ctx.params
        unit = pt_setup.UNITS[p["units"]]
        scene = self._scene(ctx)
        try:
            faces = pt_setup.sensor_faces(scene, p["irradiance_on"])
            sensor = (pt_native.texel_sensor if self._native(ctx) else pt_scene.TexelSensor)(scene, faces, p["texels"])
        except ValueError as e:
            raise UserError(str(e)) from None
        out, note = self._render(ctx, scene, sensor, "Irradiance")
        faces = pt_setup.irradiance(sensor, out["values"], out["error"])
        names = {e["id"]: pt_setup.label(e) for e in ctx.entities()}
        top = max((float(np.nanmax(f["values"])) for f in faces if np.isfinite(f["values"]).any()), default=0.0)
        run = ctx.result_set(f"Irradiance – {p['method']}{note}")
        rows = []
        for f in faces:
            several = sum(1 for g in faces if g["entity"] == f["entity"]) > 1
            name = names.get(f["entity"], str(f["entity"])) + (f" · face {f['face'] + 1}" if several else "")
            finite = f["values"][np.isfinite(f["values"])]
            ctx.field(run, f"{unit['E']} {name}", f["entity"], f["values"], f["w"], f["h"], face=f["face"],
                      unit=unit["irradiance"],
                      colormap="inferno", value_range=(0.0, top) if p["common_scale"] and top > 0 else None)
            rows.append([name, f["area"], f["flux"], f["flux"] / f["area"] * 1e6 if f["area"] > 0 else 0.0,
                         float(finite.max()) if finite.size else 0.0,
                         f"{100 * f['noise']:.2g}" if np.isfinite(f["noise"]) else ""])
        ctx.table(run, "Irradiance per face",
                  ["Face", "Area / mm²", f"Flux / {unit['flux']}", f"Mean {unit['E']} / {unit['irradiance']}",
                   f"Max {unit['E']} / {unit['irradiance']}", "Noise of the flux / %"], rows)
        self._noise(ctx, out, "texel")
        self._export(ctx, lambda path: pt_setup.export_irradiance(path, sensor, out, names, self._info(ctx, scene, out)))
        if p["per_wavelength"] and len(scene.wavelengths) > 1:
            for nm, flux in zip(scene.wavelengths, out["channels"]):
                for f, row in zip(pt_setup.irradiance(sensor, flux), rows):
                    ctx.field(run, f"{unit['E']} {row[0]} · {nm:g} nm", f["entity"], f["values"], f["w"], f["h"],
                              face=f["face"], unit=unit["irradiance"], colormap="inferno")
        return f"Irradiance on {len(faces)} face(s), {out['samples']:,} samples{note}"

    @staticmethod
    def _up(p) -> tuple:
        return pt_setup.camera_up(p["camera_position"], p["camera_target"], p["camera_up"], p.get("camera_roll", 0.0))

    def _camera(self, ctx) -> pt_scene.Camera:
        p = ctx.params
        try:
            return pt_scene.Camera(p["camera_position"], p["camera_target"], self._up(p),
                                   p["camera_fov"], p["camera_width"], p["camera_height"],
                                   p["camera_lens"], p["camera_focus"])
        except ValueError as e:
            raise UserError(str(e)) from None

    @action("Camera image", description="The radiance seen by the camera (W/(m² sr)), with the chosen method")
    def camera_image(self, ctx):
        p = ctx.params
        unit = pt_setup.UNITS[p["units"]]
        camera = self._camera(ctx)
        scene = self._scene(ctx)
        if self._native(ctx):
            camera = pt_native.camera(p["camera_position"], p["camera_target"], self._up(p),
                                      p["camera_fov"], p["camera_width"], p["camera_height"], p["camera_lens"],
                                      p["camera_focus"])
        out, note = self._render(ctx, scene, camera, "Camera image")
        values = out["values"] * 1e6
        positive = values[values > 0]
        white = float(np.percentile(positive, p["camera_white"])) if positive.size else 1.0
        run = ctx.result_set(f"Camera image – {p['method']}{note}")
        ctx.image(run, f"{unit['L']} – {p['method']}", values, camera.w, camera.h, extent=(0, camera.w, 0, camera.h),
                  x_label="x / pixel", y_label="y / pixel", colormap="grey", unit=unit["radiance"],
                  value_range=(0.0, white), description=f"{out['samples']:,} samples, paths up to {p['depth']} "
                                                        f"segments{note}")
        if p["per_wavelength"] and len(scene.wavelengths) > 1:
            for nm, channel in zip(scene.wavelengths, out["channels"]):
                ctx.image(run, f"{unit['L']} {nm:g} nm – {p['method']}", channel * 1e6, camera.w, camera.h,
                          extent=(0, camera.w, 0, camera.h), x_label="x / pixel", y_label="y / pixel",
                          colormap="grey", unit=unit["radiance"], description=f"{nm:g} nm{note}")
        if p["camera_colour"] and len(scene.wavelengths) > 1:    # last: the image the window shows
            rgb = pt_colour.develop(out["spectral"], scene.wavelengths, p["camera_white"])
            if rgb is None:
                ctx.log("no colour image: none of the wavelengths is visible")
            else:
                ctx.image(run, f"Colour – {p['method']}", values, camera.w, camera.h, rgb=rgb,
                          extent=(0, camera.w, 0, camera.h), x_label="x / pixel", y_label="y / pixel",
                          colormap="grey", unit=unit["radiance"], value_range=(0.0, white),
                          description=f"{len(scene.wavelengths)} wavelengths in their colours, equal power on all "
                                      f"of them is white; {out['samples']:,} samples{note}")
        self._noise(ctx, out, "pixel")
        self._export(ctx, lambda path: pt_setup.export_image(path, camera, out, self._info(ctx, scene, out)))
        return f"Camera image {camera.w} × {camera.h}, {out['samples']:,} samples{note}"

    # ------------------------------------------------------------------ previews
    @action("Show camera", description="Draws the viewing pyramid of the camera")
    def show_camera(self, ctx):
        return self._draw_camera(ctx)

    @action("Follow the camera", description="Redraws the shown camera after an edit of its parameters (run by "
                                             "CAD after every edit of the parameters)", on_params_edit=True)
    def follow_camera(self, ctx):
        """Quiet: redraws the viewing pyramid if it is shown and the camera changed; never fails."""
        try:
            if CAMERA_KEY not in ctx.drawn():
                self._camera_drawn = None
                return ""
            if self._camera_state(ctx) == getattr(self, "_camera_drawn", None):
                return ""
            return self._draw_camera(ctx)
        except Exception:  # noqa: BLE001 – a camera the panel cannot make yet (e.g. while typing)
            return ""

    @staticmethod
    def _camera_state(ctx) -> str:
        keys = [k for k in ctx.params if k.startswith("camera_")]
        return json.dumps({k: ctx.params[k] for k in sorted(keys)}, sort_keys=True, default=str)

    def _draw_camera(self, ctx):
        camera = self._camera(ctx)
        distance = float(np.linalg.norm(np.asarray(ctx.params["camera_target"]) - camera.position))
        c = camera.frustum(distance)
        apex = camera.position
        points = [apex, c[0], apex, c[1], apex, c[2], apex, c[3], c[0], c[1], c[2], c[3], c[0]]
        starts = [0, 2, 4, 6, 8, 13]
        run = ctx.result_set("Camera")
        # selected in the views, the drawing can be moved and rotated: CAD then writes position, target,
        # up and roll of the moved camera into the parameters
        up = ctx.params["camera_up"]
        binding = {"points": {"camera_position": [float(v) for v in camera.position],
                              "camera_target": [float(v) for v in ctx.params["camera_target"]]},
                   "view": {"forward": [float(v) for v in camera.forward], "up": [float(v) for v in camera.up],
                            "up_param": "camera_up", "roll_param": "camera_roll",
                            "choices": {k: [float(c) for c in v] for k, v in pt_setup.UP.items()},
                            "order": [up] + [k for k in pt_setup.UP if k != up]}}
        ctx.lines(run, "Viewing pyramid", np.asarray(points), starts, np.zeros(len(points)), colormap="grey",
                  key=CAMERA_KEY, binding=binding)  # replaces the camera drawn before
        self._camera_drawn = self._camera_state(ctx)
        return "Camera drawn"

    @action("Show light paths", description="Draws some paths of the light from the sources – to check where "
                                            "and into which directions they emit")
    def show_paths(self, ctx):
        p = ctx.params
        scene = self._scene(ctx)
        paths = pt_native.light_paths if self._native(ctx) else pt_integrator.light_paths
        points, starts = paths(scene, p["preview_paths"], p["depth"], p["seed"])
        if len(starts) < 2:
            raise UserError("No light path could be drawn.")
        order = np.zeros(len(points))
        for a, b in zip(starts[:-1], starts[1:]):
            order[a:b] = np.arange(b - a)
        run = ctx.result_set("Light paths")
        ctx.lines(run, "Light paths", points, starts, order, colormap="plasma", unit="bounce",
                  key=PATHS_KEY)  # replaces the light paths drawn before
        return f"{len(starts) - 1} light paths"
