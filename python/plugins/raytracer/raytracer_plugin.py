"""Raytracer plugin: Raytatouille systems in Raytatouille Fusion (docs/plugins.md, P6).

* **Load system** – reads a ``.rtt.json``, compiles it with the glass catalogues and draws every
  surface as an exact-placed NURBS face (bridge ``rtt_nurbs``), lenses with their rims, in a
  model tree that follows the rtt node tree (assemblies, elements).
* **Trace rays** – rays along a path as a line set (coloured by wavelength or field) and the
  irradiance on the image surface as a field on its face.
* **Optimise** – Raytatouille's optimiser; the changed surfaces are redrawn after every accepted
  iteration and the merit function grows in the plot dock.
* **Save system** – writes the current (e.g. optimised) system.
* **Add light source / Remove light source** – a further Raytatouille system with its own source
  (e.g. a heating laser) in the node workflow (RTT-Fusion ``add_raytatouille``, #176); every light
  source's system is drawn in a group of its own, and Trace rays / Camera image take the paths of
  all of them. Optimise and Save system work on the first one.

The optical system is the source of truth. The CAD geometry is derived from it; every state of
the system the plugin creates gets a revision number, stored as the attribute ``rtt.revision``
of the system's anchor entity – undo / redo in CAD restore that attribute, and the plugin then
continues with the system of that revision.
"""

from __future__ import annotations

import glob
import hashlib
import importlib
import json
import math
import os
import re
import warnings
from pathlib import Path

import numpy as np

from nfcad import Param, Plugin, UserError, action, workflow_blocks

import rtt_nurbs

try:
    import raytatouille as rt
except ImportError:  # reported when an action runs
    rt = None

TOP_GROUP_PREFIX = "Raytatouille: "
#: `_entities` / `_erase`: the drawing of every light source (`source` None: the first one)
_ALL = object()


def source_prefix(name: str, system_file: str = "") -> str:
    """The prefix of a further light source's block ids (RTT-Fusion `add_raytatouille`): `name`,
    else the system file's name without ".rtt.json"; characters other than letters, digits and _
    become _, and it ends with _ ("heating laser" -> "heating_laser_"). "" if nothing is left."""
    text = str(name or "").strip()
    if not text and system_file:
        text = Path(system_file).name.removesuffix(".json").removesuffix(".rtt")
    text = re.sub(r"[^A-Za-z0-9_]+", "_", text).strip("_")
    return text + "_" if text else ""


def rings_for(rays: int) -> int:
    """Hexapolar rings r whose 1 + 3 r (r + 1) rays come closest to `rays` (at least 1 ring)."""
    r = (-3 + np.sqrt(max(9 + 12 * (rays - 1), 0))) / 6
    lo, hi = max(1, int(np.floor(r))), max(1, int(np.ceil(r)))
    count = lambda k: 1 + 3 * k * (k + 1)
    return lo if abs(count(lo) - rays) <= abs(count(hi) - rays) else hi


def fusion_at_least(version: tuple[int, ...]) -> bool:
    """Whether the installed RTT-Fusion is at least `version` (False without it or with an unreadable
    version)."""
    try:
        import rtt_fusion

        have = tuple(int(x) for x in re.findall(r"\d+", str(rtt_fusion.__version__))[: len(version)])
    except Exception:  # noqa: BLE001 - no RTT-Fusion or no version: the older behaviour
        return False
    return have >= version


def beam_settings(params, prefix: str) -> dict:
    """The beam of a light source as parameters of its `rtt.source` block (RTT-Fusion 0.13: Gaussian
    illumination `gaussian_waist`, a fibre end `fibre_core_radius`, `fibre_na`, `fibre_rays`), from the
    panel's fields `<prefix>_gaussian_waist` ... Only what is switched on: a waist of 0 (the run's uniform
    setting) and a core radius of 0 (point sources) leave their parameters out, so that a workflow
    without them still runs with an older RTT-Fusion."""
    waist = float(params.get(f"{prefix}_gaussian_waist") or 0.0)
    core = float(params.get(f"{prefix}_fibre_core_radius") or 0.0)
    na = float(params.get(f"{prefix}_fibre_na") if params.get(f"{prefix}_fibre_na") is not None else 0.22)
    rays = int(params.get(f"{prefix}_fibre_rays") or 100_000)
    if waist < 0.0:
        raise UserError("The Gaussian waist is relative to the pupil radius and cannot be negative (0: uniform).")
    out: dict = {}
    if waist > 0.0:
        out["gaussian_waist"] = waist
    if core < 0.0:
        raise UserError("The fibre core radius cannot be negative (0: no fibre).")
    if core > 0.0:
        if not 0.0 < na <= 1.0:
            raise UserError("The numerical aperture of the fibre must lie between 0 and 1.")
        if rays < 100:
            raise UserError("A fibre source needs at least 100 rays per field point.")
        out.update({"fibre_core_radius": core, "fibre_na": na, "fibre_rays": rays})
    return out


BEAM_KEYS = ("gaussian_waist", "fibre_core_radius", "fibre_na", "fibre_rays")


def require_beam_version(settings: dict, what: str) -> None:
    """Refuses a Gaussian beam or a fibre with an RTT-Fusion before 0.13 (RTT-Fusion #204, #206)."""
    if settings and not fusion_at_least((0, 13, 0)):
        raise UserError(f"{what}: a Gaussian waist or a fibre needs RTT-Fusion 0.13 or newer "
                        "(Upgrade packages… in the plugin settings).")


def workflow_lines(paths, colour_by: str, field: int | None = None, wavelength_um: float | None = None,
                   branches: list[str] | None = None) -> dict[str, tuple]:
    """The ray paths of a workflow (RTT-Fusion graph.ray_paths: per piece the polylines of its rays,
    NaN where a ray is lost or has no point in front) as line sets per branch: {branch: (points (n, 3),
    starts, values)} – the finite points of each ray, a ray with fewer than two left out. `field`,
    `wavelength_um`, `branches`: only those (None: all). Colour by wavelength (nm), field (1, 2, …) or
    path (the branch's place in `branches`, else in the order met, from 1)."""
    order = list(branches or [])
    out: dict[str, list] = {}
    for rp in paths:
        branch = str(rp.path[0]) if rp.path else ""
        if branches is not None and branch not in branches:
            continue
        if field is not None and rp.field != field:
            continue
        if wavelength_um is not None and abs(rp.wavelength_um - wavelength_um) > 1e-9:
            continue
        if branch not in order:
            order.append(branch)
        value = {"wavelength": rp.wavelength_um * 1000.0, "field": rp.field + 1.0}.get(
            colour_by, float(order.index(branch) + 1))
        acc = out.setdefault(branch, [[], [0], []])
        for ray in np.asarray(rp.points, dtype=float):
            ray = ray[np.all(np.isfinite(ray), axis=1)]
            if len(ray) < 2:
                continue
            acc[0].append(ray)
            acc[1].append(acc[1][-1] + len(ray))
            acc[2].append(np.full(len(ray), value))
    return {b: (np.concatenate(a[0]), np.asarray(a[1]), np.concatenate(a[2])) for b, a in out.items() if a[0]}


def _require_rt():
    if rt is None:
        raise UserError("The Python package 'raytatouille' is not installed in the plugin's Python "
                        "environment. Plugins → Settings… → Check environment shows how to install it.")


class RaytracerPlugin(Plugin):
    params = {
        "system": Param.file("", filter="Raytatouille system (*.rtt.json *.json)", label="System file",
                             group="System"),
        "catalogs": Param.files([], filter="Glass catalogues (*.agf *.AGF);;All files (*)", label="Glass catalogues",
                                group="System",
                                description="AGF catalogues (Add…). Always used as well: *.agf next to the system "
                                            "file and in its sub-folder 'catalogs'."),
        "tolerance": Param.number(1e-4, min=1e-7, max=1.0, decimals=7, unit="mm", label="Drawing tolerance",
                                  group="System", description="Largest deviation of the drawn NURBS from the "
                                                              "optical surface (only the drawing; rays are traced "
                                                              "on the exact surfaces)"),
        "path": Param.text("", label="Paths", group="Trace",
                           description="Names of the paths, separated by commas; empty: every path"),
        "fields": Param.integer(0, min=0, label="Field", group="Trace", description="0: all fields"),
        "wavelengths": Param.choice(["all", "reference"], "all", label="Wavelengths", group="Trace"),
        "rays": Param.integer(127, min=1, max=20_000, label="Rays (drawn)", group="Trace",
                              description="Rays drawn per field and wavelength (hexapolar pupil; the next possible "
                                          "number 1, 7, 19, 37, … 127, … is used)"),
        "colour_by": Param.choice(["wavelength", "field", "path"], "wavelength", label="Colour by", group="Trace"),
        "orders_min": Param.number(0.01, min=0.0, max=1.0, decimals=4, label="Weakest order drawn", group="Trace",
                                   description="Rays through the gratings of a node workflow: a diffraction order "
                                               "weaker than this share of the strongest through the same block is "
                                               "not drawn (0: every order)"),
        "irradiance": Param.boolean(False, label="Quick irradiance", group="Trace",
                                    description="A coarse irradiance with the trace; for a real camera image use "
                                                "Camera image"),
        "irradiance_rays": Param.integer(5_000, min=7, max=500_000, label="Rays (quick irradiance)", group="Trace"),
        "grid": Param.integer(128, min=8, max=1024, label="Quick irradiance grid", group="Trace"),
        "camera_rays": Param.integer(200_000, min=1_000, max=50_000_000, label="Rays per field and wavelength",
                                     group="Camera image",
                                     description="Many rays for a smooth image; time grows linearly"),
        "camera_pixels": Param.integer(512, min=16, max=4096, label="Pixels (long side)", group="Camera image"),
        "camera_on_surface": Param.boolean(True, label="Also on the surface in 3D", group="Camera image"),
        "save_as": Param.file("", filter="Raytatouille system (*.rtt.json)", save=True, label="Save as",
                              group="Optimise", description="Empty: <system>.optimised.rtt.json"),
        "export_rays": Param.integer(20_000, min=7, max=5_000_000, label="Rays per field and wavelength",
                                     group="Path Tracer",
                                     description="Rays traced through the path for the Path Tracer's ray file "
                                                 "(hexapolar pupil, the next possible number)"),
        "export_file": Param.file("", filter="Ray file (*.rays.npz)", save=True, label="Ray file",
                                  group="Path Tracer", description="Empty: <system>.rays.npz"),
        "light_gaussian_waist": Param.number(0.0, min=0.0, max=10.0, label="Gaussian waist w / pupil radius",
                                             group="Light source",
                                             description="Gaussian illumination exp(−ρ²/w²) of the first light "
                                                         "source (a laser); 0: the run's common setting "
                                                         "(uniform). Set light source writes it into its "
                                                         "rtt.source block (RTT-Fusion 0.13)"),
        "light_fibre_core_radius": Param.number(0.0, min=0.0, unit="mm", decimals=4, label="Fibre core radius",
                                                group="Light source",
                                                description="The end of a multimode fibre as the source: the "
                                                            "image is then the irradiance from ray hits; 0: no "
                                                            "fibre. Only whole paths, no fields (H) and no "
                                                            "spectra (S)"),
        "light_fibre_na": Param.number(0.22, min=0.0, max=1.0, label="Fibre NA", group="Light source"),
        "light_fibre_rays": Param.integer(100_000, min=100, max=50_000_000, label="Fibre rays",
                                          group="Light source",
                                          description="Rays per field point and wavelength of the fibre"),
        "source_gaussian_waist": Param.number(0.0, min=0.0, max=10.0, label="Gaussian waist w / pupil radius",
                                              group="Further light source",
                                              description="Gaussian illumination of the further light source "
                                                          "(e.g. a heating laser); 0: uniform. Add light source "
                                                          "writes it into its rtt.source block (RTT-Fusion 0.13)"),
        "source_fibre_core_radius": Param.number(0.0, min=0.0, unit="mm", decimals=4, label="Fibre core radius",
                                                 group="Further light source",
                                                 description="The end of a multimode fibre as the further "
                                                             "source; 0: no fibre"),
        "source_fibre_na": Param.number(0.22, min=0.0, max=1.0, label="Fibre NA", group="Further light source"),
        "source_fibre_rays": Param.integer(100_000, min=100, max=50_000_000, label="Fibre rays",
                                           group="Further light source"),
        "source_file": Param.file("", filter="Raytatouille system (*.rtt.json *.json)",
                                  label="System of the light source", group="Further light source",
                                  description="A further Raytatouille system with its own source, wavelengths, "
                                              "fields and paths (e.g. a heating laser): Add light source puts it "
                                              "into the node workflow. Its glass catalogues: the list above and "
                                              "*.agf next to this file"),
        "source_name": Param.text("", label="Name", group="Further light source",
                                  description="Prefix of its block ids (letters, digits, _), e.g. heat_; empty: "
                                              "from the file name. Remove light source removes the source of "
                                              "this name"),
    }

    def __init__(self):
        self.revisions: dict[int, object] = {}  # revision -> rt.System
        self.next_revision = 1
        self.path: str | None = None
        self.library = None
        self.loaded_from: str | None = None
        self.detector_half: tuple[float, float] | None = None
        self._planes: list[tuple[str, list, list]] = []  # blocks of other kinds to draw (_block_planes)

    # ------------------------------------------------------------------ helpers
    @staticmethod
    def _catalogue_files(ctx, system_path: str) -> list[str]:
        """The glass catalogues of the system: the panel's list and *.agf next to the system file
        (also in a folder "catalogs"), unique, in order, as absolute paths."""
        files = list(ctx.params.get("catalogs") or [])
        if system_path:
            folder = Path(system_path).parent
            files += sorted(glob.glob(str(folder / "*.agf"))) + sorted(glob.glob(str(folder / "catalogs" / "*.agf")))
        return [str(Path(f).resolve()) for f in dict.fromkeys(files)]

    def _library(self, ctx, system_path: str):
        lib = rt.MaterialLibrary()
        loaded = []
        for f in self._catalogue_files(ctx, system_path):
            try:
                lib.add_catalog(f)
                loaded.append(f)
            except Exception as e:  # noqa: BLE001 - a broken catalogue should not stop the others
                ctx.log(f"catalogue {f}: {e}")
        further = []  # the catalogues of further light sources (Add light source)
        for f in self._source_catalogue_files(ctx):
            if f in loaded or f in further:
                continue
            try:
                lib.add_catalog(f)
                further.append(f)
            except Exception as e:  # noqa: BLE001 - the workflow's check reports it, too
                ctx.log(f"catalogue {f}: {e}")
        stored = self._stored_catalogues(ctx, lib)
        if loaded or stored or further:
            ctx.log("glass catalogues: " + ", ".join([Path(f).name for f in loaded + further] + stored))
        self.catalogue_paths = loaded  # written into the workflow for the engine (ADR 0010)
        self._library_further = self._source_catalogue_files(ctx)
        return lib

    @staticmethod
    def _source_catalogue_files(ctx) -> list[str]:
        """The glass catalogue files (`rtt_catalogs`) the further light sources of the workflow name
        (their blocks carry `rtt_source`); the first source's are the panel's."""
        try:
            nodes = (ctx.workflow().get("model") or {}).get("nodes", [])
        except Exception:  # noqa: BLE001 - no workflow
            return []
        out: list[str] = []
        for node in nodes:
            params = node.get("params", {})
            if node.get("type") == "rtt.source" and params.get("rtt_source") is not None:
                out += [str(f) for f in params.get("rtt_catalogs") or [] if f]
        return list(dict.fromkeys(out))

    @staticmethod
    def _stored_catalogues(ctx, lib) -> list[str]:
        """The glass catalogues the workflow holds (stored by the workflow engine from this panel's
        list) that no file gave: the document computes without the .agf files. Their names."""
        try:
            embedded = importlib.import_module("rtt_fusion.graph.embedded")
            nodes = (ctx.workflow().get("model") or {}).get("nodes", [])
        except Exception:  # noqa: BLE001 - an older RTT-Fusion or CAD: the files only
            return []
        have = set(lib.catalogs())
        out = []
        for node in nodes:
            if node.get("type") != "rtt.source":
                continue
            missing = [c for c in node.get("params", {}).get("rtt_catalog_data") or [] if c.get("name") not in have]
            for line in embedded.load_catalogs(lib, {"rtt_catalog_data": missing}):
                ctx.log(line)
            out += [f"{c.get('file')} (stored)" for c in missing if c.get("name") in set(lib.catalogs())]
        return out

    def _entities(self, ctx, source=_ALL) -> list[dict]:
        """The plugin's entities: of every light source, or of one (`source` None: the first one –
        also the system of a file –, else a further source's id, attribute ``rtt.source``)."""
        keys = ("rtt.surface", "rtt.rim", "rtt.block")
        out = [e for e in ctx.entities() if any(k in e["attributes"] for k in keys)]
        if source is _ALL:
            return out
        return [e for e in out if e["attributes"].get("rtt.source") == source]

    def _anchor(self, ctx, source=None) -> dict | None:
        for e in self._entities(ctx, source):
            if e["attributes"].get("rtt.anchor"):
                return e
        return None

    def _current(self, ctx):
        """The system to compute with. With a node workflow that holds the system (ADR Nachtrag 1)
        the system the workflow makes – the drawing follows it (redrawn when the workflow changed),
        every further light source in a group of its own; else the revision CAD shows (follows
        undo / redo), loaded if needed."""
        made = self._workflow_systems(ctx)
        if made is not None:
            self._draw_workflow(ctx, made)
            return made[0][1], 0
        anchor = self._anchor(ctx)
        if anchor is not None:
            rev = int(anchor["attributes"].get("rtt.revision", 0))
            if rev in self.revisions:
                return self.revisions[rev], rev
        # plugin restarted, or the model came from a saved document: load the file again
        self.load(ctx, quiet=True)
        anchor = self._anchor(ctx)
        rev = int(anchor["attributes"].get("rtt.revision", 0))
        return self.revisions[rev], rev

    def _draw_workflow(self, ctx, made) -> None:
        """Draws the system of every light source of the workflow whose stamp changed, each in a
        group of its own ("<system> (workflow)", "<system> – <source> (workflow)"), and removes the
        drawings of sources that are gone."""
        for source, system, stamp in made:
            anchor = self._anchor(ctx, source)
            if anchor is not None and anchor["attributes"].get("rtt.workflow") == stamp:
                continue
            ctx.progress(0.02, "drawing the system of the workflow …" if source is None
                         else f"drawing the system of the light source {source} …")
            kept = self.detector_half  # the first system's (Optimise redraws with it)
            self.detector_half = None
            title = (system.name or "workflow") + ("" if source is None else f" – {source}") + " (workflow)"
            self._draw(ctx, system, self._compile(system), {"rtt.workflow": stamp}, title, source=source)
            if source is not None:
                self.detector_half = kept
        present = {source for source, _, _ in made}
        for gone in {e["attributes"].get("rtt.source") for e in self._entities(ctx)} - present:
            self._erase(ctx, gone)

    def _workflow_system(self, ctx):
        """(system, stamp) of the first light source made from the document's workflow, or None
        (no workflow with a Raytatouille system, or no RTT-Fusion) – `_workflow_systems`."""
        made = self._workflow_systems(ctx)
        return None if made is None else self._made

    def _workflow_systems(self, ctx):
        """[(source, system, stamp)] of every light source of the document's workflow: the first
        system (source None), then each further one (RTT-Fusion `add_raytatouille`, its blocks carry
        `rtt_source`; with an RTT-Fusion that has `system_from_model(model, source)`), or None (no
        workflow with a Raytatouille system, or no RTT-Fusion). A stamp changes with the system the
        workflow makes of that source (and the planes of its blocks of other kinds), so each source
        is redrawn on its own. Kept while the workflow's data stay the same."""
        wf = ctx.workflow()
        model = wf.get("model") if isinstance(wf, dict) else None
        if not model or not any("rtt_system" in n.get("params", {}) for n in model.get("nodes", [])):
            return None

        def complete(body: dict) -> bool:  # every Raytatouille block holds its element's data
            for n in body.get("nodes", []):
                t, params = str(n.get("type", "")), n.get("params", {})
                if t.startswith("rtt.") and t != "rtt.source" and not t.startswith("rtt.part.") \
                        and "rtt" not in params:
                    return False
                if not all(complete(b) for b in (n.get("variants") or {}).values()):
                    return False
            return True

        if not complete(model):  # a workflow from before the data were kept (or they were lost):
            return None  # the system file – Workflow from system brings the data into the workflow
        try:
            io = importlib.import_module("rtt_fusion.graph.io")
            importer = importlib.import_module("rtt_fusion.graph.importer")
            fg = importlib.import_module("rtt_fusion.graph")
        except ImportError:
            return None
        def data(body: dict) -> list:  # what the system depends on, also inside groups (and actuators)
            out = [[n.get("id"), {k: n.get("params", {}).get(k)
                                  for k in ("rtt", "runs", "rtt_system", "rtt_tree", "rtt_paths", "rtt_new",
                                            "rtt_source", "rtt_catalogs")},
                    n.get("variant"), {v: data(b) for v, b in (n.get("variants") or {}).items()},
                    [n.get("params"), n.get("muted")] if n.get("type") == "fusion.actuator" else None,
                    {k: v for k, v in n.get("params", {}).items()  # where a block of another kind lies
                     if k in ("point", "normal", "pose") or k.startswith("pose_")}]
                   for n in body.get("nodes", [])]
            return out + [body.get("branches"), (body.get("meta") or {}).get("branches")]

        stamp = self._stamp(data(model))
        cached = getattr(self, "_made_all", None)
        if cached is not None and cached[0] == stamp:
            return cached[1]
        registry, _ = self._registry(fg)
        made = io.model_from_dict(model, registry)
        self._actuate(ctx, made)
        self._planes = self._block_planes(fg, made, registry)
        self._plane_sources = plane_sources = {name: self._source_of_block(made, name)
                                               for name, _, _ in self._planes}
        if self.library is None or getattr(self, "_library_further", None) != self._source_catalogue_files(ctx):
            self.library = self._library(ctx, ctx.params.get("system") or "")
        out = []
        for source in [None, *self._further_sources(importer, made)]:
            try:
                d = importer.system_from_model(made) if source is None else importer.system_from_model(made, source)
                system = rt.System.from_json(json.dumps(d))
            except (ValueError, rt.RaytatouilleError) as e:
                if source is None:
                    if isinstance(e, rt.RaytatouilleError):
                        raise UserError(f"The system of the node workflow is not valid:\n{e}") from e
                    raise
                ctx.log(f"light source {source}: its system is not drawn – {e}")
                continue
            planes = [p for p in self._planes if plane_sources.get(p[0]) == source]
            out.append((source, system, self._stamp([d, planes])))
        self._made = (out[0][1], out[0][2])
        self._made_all = (stamp, out)
        return out

    @staticmethod
    def _stamp(value) -> str:
        return hashlib.sha1(json.dumps(value, sort_keys=True, default=str).encode()).hexdigest()[:16]

    @staticmethod
    def _further_sources(importer, model) -> list[str]:
        """The ids of the further light sources of a model (RTT-Fusion #176: the source block of a
        system imported with `add_raytatouille` carries its own id as `rtt_source`), in the order of
        the blocks; [] with an RTT-Fusion before it."""
        key = getattr(importer, "SOURCE_PARAM", None)
        if key is None:
            return []
        out = []
        for n in model.nodes.values():
            mark = n.params.get(key)
            if n.type_id == "rtt.source" and mark is not None and str(mark) not in out:
                out.append(str(mark))
        return out

    @staticmethod
    def _source_of_block(model, unrolled: str):
        """The light source a block of the unrolled graph belongs to (its model block's
        `rtt_source`; None: the first)."""
        node = model.nodes.get(unrolled.split("@")[0].split("/")[0])
        mark = None if node is None else node.params.get("rtt_source")
        return None if mark is None else str(mark)

    @staticmethod
    def _block_planes(fg, model, registry) -> list[tuple[str, list, list]]:
        """(name, point, normal) of the light blocks that lie on a plane but have no Raytatouille
        surface to draw – a FourierGrating stack (the faces of a grating's substrate), a grating
        added in the workflow: where the rays bend there. Posed: their offsets and the actuators'
        moves applied, also inside groups."""
        try:
            graph = fg.unroll(model, registry)
            executor = importlib.import_module("rtt_fusion.graph.execute").Executor(graph, registry, {})
        except Exception:  # noqa: BLE001 - only the drawing of these planes
            return []
        out = []
        for node in graph.nodes.values():
            params = node.params
            if (node.type_id.split(".")[0] in ("rtt", "fusion", "display", "optics") or params.get("rtt")
                    or "point" not in params or "normal" not in params):
                continue
            try:
                placed = executor._posed(node).params
                point, normal = [float(x) for x in placed["point"]], [float(x) for x in placed["normal"]]
            except Exception:  # noqa: BLE001 - a block whose pose cannot be read is not drawn
                continue
            out.append((str(node.id), point, normal))
        return out

    @staticmethod
    def _actuate(ctx, model) -> None:
        """The actuators of the workflow into its system parameters (RTT-Fusion fusion.actuator):
        the drawing shows the stages where they stand. One that cannot be applied is reported and
        the system drawn as the model gives it."""
        if not any(n.type_id == "fusion.actuator" for n in model.nodes.values()):
            return
        try:
            apply = importlib.import_module("rtt_fusion.graph.actuator").apply_actuators
        except (ImportError, AttributeError):
            return
        try:
            apply(model)
        except Exception as e:  # noqa: BLE001 - the drawing goes on without them
            ctx.log(f"actuators not applied to the drawing: {e}")

    def _new_revision(self, system) -> int:
        rev = self.next_revision
        self.next_revision += 1
        self.revisions[rev] = system
        return rev

    def _compile(self, system):
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            return rt.compile(system, self.library)

    @staticmethod
    def _detector_index(compiled) -> int:
        layouts = rt.layout.surfaces(compiled)
        for i in range(len(layouts) - 1, -1, -1):
            if layouts[i].kind == "detector":
                return i
        return len(layouts) - 1

    def _detector_half(self, system, compiled) -> tuple[float, float]:
        """Size of an image surface without aperture: the spread of a quick trace, plus margin."""
        idx = self._detector_index(compiled)
        L = rt.layout.surfaces(compiled)[idx]
        try:
            rays = self._make_rays(system, compiled, 4, 0, None, None)
            rt.trace.trace(compiled, rays)
            ok = (np.asarray(rays.status) == 0) & (np.asarray(rays.last_surface) == idx)
            p = np.stack([np.asarray(rays.pos_x), np.asarray(rays.pos_y), np.asarray(rays.pos_z)], -1)[ok]
            local = (p - np.asarray(L.translation)) @ np.asarray(L.rotation)
            h = float(np.abs(local[:, :2]).max()) if len(local) else 0.0
        except Exception:  # noqa: BLE001 - no paraxial data etc.: fall back to the apertures
            h = 0.0
        radii = [a.aperture[1].get("radius", 0) for a in rt.layout.surfaces(compiled) if a.aperture]
        scale = max(radii + [5.0])
        if h <= 0:
            h = scale / 4
        # a sharp focus would give a detector too small to see next to the system
        h = max(h * 1.25, 0.05 * scale)
        return h, h

    def _faces(self, system, compiled, tol: float):
        """(surface index, Face) for every surface, the detector with its derived size."""
        layouts = rt.layout.surfaces(compiled)
        radii = [a.aperture[1].get("radius", 0) for a in layouts if a.aperture]
        fallback = max(radii + [10.0])
        det = self._detector_index(compiled)
        faces = []
        for i, L in enumerate(layouts):
            override = None
            if i == det and L.aperture is None:
                override = self.detector_half or self._detector_half(system, compiled)
                self.detector_half = override
            faces.append((i, rtt_nurbs.surface_face(compiled, i, tol=tol, fallback_half=fallback,
                                                    half_override=override)))
        return faces

    # ------------------------------------------------------------------ rays
    def _make_rays(self, system, compiled, rings: int, path, fields, wavelength, **run):
        """rt.trace.make_rays, or – for folded / tilted paths, which its paraxial aiming does not
        accept – start rays built here: possible exactly when the stop is the first surface the
        path meets (nothing to aim through), see _start_rays."""
        try:
            return rt.trace.make_rays(compiled, rt.trace.HexapolarPupil(rings=rings), path=path, fields=fields,
                                      wavelength=wavelength, **run)
        except rt.ParaxialError as e:
            return self._start_rays(system, compiled, rings, path, fields, wavelength, e)

    @staticmethod
    def _start_rays(system, compiled, rings: int, path, fields, wavelength, why):
        """Start rays (global RayBatch) on a hexapolar grid over the stop opening: parallel along
        each field angle (object at infinity; direction ∝ (tan αx, tan αy, 1) as in Raytatouille)
        or from each object point (finite object). Exact without aiming because the stop is the
        first event of the path."""
        import json as _json
        d = _json.loads(system.to_json())
        layouts = rt.layout.surfaces(compiled)
        stop_id = (d.get("aperture", {}).get("stop") or {}).get("surface")
        stop = next((L for L in layouts if (L.id == stop_id if stop_id else L.kind == "stop")), None)
        paths = d.get("paths", [])
        chosen = (paths[path] if isinstance(path, int) else next((q for q in paths if q.get("name") == path), None)) \
            if paths else None
        events = chosen.get("events") if chosen else None
        first = events[0].get("surface") if isinstance(events, list) and events else layouts[0].id
        if stop is None or stop.aperture is None or first != stop.id:
            raise UserError(f"Raytatouille cannot aim rays into this path ({why}). The plugin can start them "
                            "itself only when the aperture stop is the first surface of the path.")
        kind, params = stop.aperture
        rx, ry = (params["radius"], params["radius"]) if kind == "circular" else \
                 (params.get("semi_axis_x", params.get("half_width_x")), params.get("semi_axis_y", params.get("half_width_y")))
        # hexapolar grid in the stop (local x, y) exactly as rt.trace.HexapolarPupil: rings start
        # on +y and run clockwise
        px, py = [0.0], [0.0]
        for k in range(1, rings + 1):
            for j in range(6 * k):
                a = 2 * np.pi * j / (6 * k)
                px.append(k / rings * np.sin(a)); py.append(k / rings * np.cos(a))
        px, py = np.array(px), np.array(py)
        on_stop = np.stack([px * rx, py * ry, np.zeros_like(px)], -1) @ np.asarray(stop.rotation).T + stop.translation
        field_points = d.get("fields", {}).get("points", [{}])
        field_type = d.get("fields", {}).get("type", "angle_deg")
        at_infinity = d.get("object", {}).get("at_infinity", True)
        indices = range(len(field_points)) if fields is None else fields
        pos, dirs, fid = [], [], []
        for fi in indices:
            f = field_points[fi]
            fx, fy = float(f.get("x", 0.0)), float(f.get("y", 0.0))
            if at_infinity and field_type == "angle_deg":
                direction = np.array([np.tan(np.radians(fx)), np.tan(np.radians(fy)), 1.0])
                direction = np.tile(direction / np.linalg.norm(direction), (len(px), 1))
                start = on_stop - direction * (1.0 + max(rx, ry))
            elif not at_infinity and field_type == "object_height":
                obj = np.array([fx, fy, compiled.object_z])
                direction = on_stop - obj
                direction /= np.linalg.norm(direction, axis=1, keepdims=True)
                start = np.tile(obj, (len(px), 1))
            else:
                raise UserError(f"Raytatouille cannot aim rays into this path ({why}); the plugin builds start "
                                f"rays only for field angles at infinity or object heights, not '{field_type}'.")
            pos.append(start); dirs.append(direction); fid += [fi] * len(px)
        pos, dirs = np.concatenate(pos), np.concatenate(dirs)
        rays = rt.trace.RayBatch(len(pos))
        for name, values in (("pos_x", pos[:, 0]), ("pos_y", pos[:, 1]), ("pos_z", pos[:, 2]),
                             ("dir_x", dirs[:, 0]), ("dir_y", dirs[:, 1]), ("dir_z", dirs[:, 2]),
                             ("pupil_x", np.tile(px, len(indices))), ("pupil_y", np.tile(py, len(indices)))):
            np.asarray(getattr(rays, name))[:] = values
        np.asarray(rays.field)[:] = fid
        np.asarray(rays.wl)[:] = compiled.reference_wavelength if wavelength is None else wavelength
        return rays

    # ------------------------------------------------------------------ actions
    @action("Load system", description="Read the .rtt.json and draw it (replaces a drawing loaded before)")
    def load(self, ctx, quiet: bool = False):
        _require_rt()
        path = ctx.params["system"]
        if not path:
            raise UserError("Choose the optical system first: Plugin panel → System file → … "
                            "(a .rtt.json file, e.g. examples/singlet_optim.rtt.json of this plugin).")
        if not os.path.isfile(path):
            raise UserError(f"The system file does not exist:\n{path}")
        ctx.progress(0.05, "loading the system …")
        self.library = self._library(ctx, path)
        try:
            system = rt.load(path)
            compiled = self._compile(system)
        except rt.RaytatouilleError as e:
            hint = ("\n\nGlass catalogues: put the *.agf files next to the system file or list them under "
                    "Glass catalogues." if "catalog" in str(e) else "")
            raise UserError(f"{Path(path).name} cannot be used:\n{e}{hint}") from e
        self.loaded_from = path
        self.detector_half = None
        rev = self._new_revision(system)
        count = self._draw(ctx, system, compiled, {"rtt.revision": rev, "rtt.file": path},
                           system.name or Path(path).stem)
        if not quiet:
            return f"{system.name or Path(path).name}: {count} surfaces"
        return None

    def _draw(self, ctx, system, compiled, anchor_attributes: dict, title: str, source=_ALL) -> int:
        """Draws a system (replaces the drawing before: of every light source, or with `source` that
        source's only – None the first, else a further source's id, written as ``rtt.source`` on
        every entity): NURBS derived from the exact surfaces (exact -> NURBS, never back), in groups
        after the model tree. Returns the surface count."""
        self._erase(ctx, source)
        mark = {} if source is _ALL or source is None else {"rtt.source": source}

        # model tree: assemblies and elements of the rtt node tree
        top = ctx.add_group(TOP_GROUP_PREFIX + title)
        group_of: dict[str, int] = {"/root": top}

        def group_for(location: str) -> int:
            if location in group_of:
                return group_of[location]
            parent = group_for(location.rsplit("/children/", 1)[0])
            node = system.json_at(location)
            name = node.get("name") or node.get("type", "node")
            group_of[location] = ctx.add_group(name, parent)
            return group_of[location]

        tol = ctx.params["tolerance"]
        locations = compiled.surface_locations
        layouts = rt.layout.surfaces(compiled)
        faces = self._faces(system, compiled, tol)
        coarse = []
        for k, (i, face) in enumerate(faces):
            ctx.check_cancel()
            ctx.progress(0.1 + 0.8 * k / max(len(faces), 1), f"drawing {layouts[i].id} …")
            L = layouts[i]
            element_location = locations[i].rsplit("/surfaces/", 1)[0]
            attributes = {"rtt.surface": L.id, "rtt.location": locations[i], "rtt.kind": L.kind,
                          "rtt.shape": L.shape, "rtt.nurbs_error_mm": float(f"{face.max_error:.3g}"), **mark}
            if k == 0:
                attributes.update({"rtt.anchor": True, **anchor_attributes})
            ctx.add(face.geometry, L.id, attributes, group=group_for(element_location))
            if face.max_error > tol:
                coarse.append(f"{L.id} ({face.max_error:.1e} mm)")
        for element in rt.layout.elements(compiled):
            location = locations[element.first_surface].rsplit("/surfaces/", 1)[0]
            for n, rim in enumerate(rtt_nurbs.rim_faces(compiled, element)):
                ctx.add(rim, f"{element.name} edge" + (f" {n + 1}" if n else ""),
                        {"rtt.rim": element.name, **mark}, group=group_for(location))
        if "rtt.workflow" in anchor_attributes:
            self._draw_block_planes(ctx, layouts, top, None if source is _ALL else source)
        if coarse:
            ctx.log("drawn with more than the tolerance (non-smooth shapes such as the axicon tip): "
                    + ", ".join(coarse))
        return len(layouts)

    def _erase(self, ctx, source=_ALL) -> None:
        """Removes the drawing of every light source, or of one (`_entities`): its entities, then
        the top groups ("Raytatouille: …") that held them and every such group left empty,
        innermost first."""
        doomed_entities = self._entities(ctx, source)
        groups = ctx.groups()
        parent = {g["id"]: g["parent"] for g in groups}
        ours = {g["id"] for g in groups if g["parent"] == 0 and g["name"].startswith(TOP_GROUP_PREFIX)}

        def top_of(gid: int) -> int:
            seen = set()
            while gid and parent.get(gid, 0) != 0 and gid not in seen:
                seen.add(gid)
                gid = parent[gid]
            return gid

        tops = {top_of(int(e.get("group") or 0)) for e in doomed_entities} & ours
        for e in doomed_entities:
            ctx.remove(e["id"])
        gone = {e["id"] for e in doomed_entities}
        used = {top_of(int(e.get("group") or 0)) for e in ctx.entities() if e["id"] not in gone}
        tops |= ours if source is _ALL else ours - used  # also groups a broken drawing left empty
        doomed, frontier = [], list(tops)
        while frontier:
            doomed += frontier
            frontier = [g["id"] for g in groups if g["parent"] in frontier]
        for gid in reversed(doomed):
            ctx.remove_group(gid)

    def _draw_block_planes(self, ctx, layouts, top: int, source=None) -> None:
        """The planes of the workflow's blocks without a Raytatouille surface (`_block_planes`) of
        one light source as discs, as large as the aperture of the nearest drawn surface (the stack
        on a grating's substrate: the grating's), in a group of their own."""
        model_source = getattr(self, "_plane_sources", {})
        planes = [p for p in getattr(self, "_planes", []) if model_source.get(p[0]) == source]
        if not planes:
            return
        mark = {} if source is None else {"rtt.source": source}
        group = ctx.add_group("Blocks of the workflow", top)
        for name, point, normal in planes:
            near = min(layouts, key=lambda L: float(np.linalg.norm(np.asarray(L.translation) - point)), default=None)
            radius = 5.0
            if near is not None and near.aperture is not None:
                a = near.aperture[1]
                radius = float(a.get("radius") or max(a.get("half_width_x", 0), a.get("half_width_y", 0),
                                                       a.get("semi_axis_x", 0), a.get("semi_axis_y", 0)) or 5.0)
            ctx.add(rtt_nurbs.plane_disc(point, normal, radius, name), name,
                    {"rtt.block": name, "rtt.kind": "block plane", **mark}, group=group)

    # ------------------------------------------------------------------ paths of the light sources
    def _systems(self, ctx) -> tuple[list, int]:
        """([(source, system, compiled)] of every light source – the first (also a system file),
        then the further ones of the workflow –, the revision of the first)."""
        system, rev = self._current(ctx)
        made = self._workflow_systems(ctx) if rev == 0 else None
        pairs = [(source, s) for source, s, _ in made] if made else [(None, system)]
        return [(source, s, self._compile(s)) for source, s in pairs], rev

    @staticmethod
    def _chosen_paths(systems, wanted: list[str], aim: bool = False) -> list:
        """[(source, system, compiled, paths)] of the paths named (each in the system of the light
        source that has it; with `aim` a branch through a block of another kind as its "(aim)"
        path), or every path of every source (a system without paths: its first, 0)."""
        if not wanted:
            return [(src, s, c, list(c.path_names) or [0]) for src, s, c in systems]
        chosen: dict = {src: [] for src, _, _ in systems}
        unknown = []
        for name in wanted:
            for src, _, c in systems:
                names = list(c.path_names)
                if name in names:
                    chosen[src].append(name)
                    break
                if aim and f"{name} (aim)" in names:
                    chosen[src].append(f"{name} (aim)")
                    break
            else:
                unknown.append(name)
        if unknown:
            known = ", ".join(str(n) for _, _, c in systems for n in c.path_names)
            raise UserError(f"Unknown path {', '.join(unknown)}. Paths of "
                            f"{'this system' if len(systems) == 1 else 'the light sources'}: {known}")
        return [(src, s, c, chosen[src]) for src, s, c in systems if chosen[src]]

    # ------------------------------------------------------------------ rays for the Path Tracer
    @action("Rays for the Path Tracer", description="Traces the path and writes the rays that leave it – "
                                                     "position, direction, wavelength, power – as a ray file for "
                                                     "a source of the Path Tracer (column Ray file)")
    def rays_for_path_tracer(self, ctx):
        """The rays after the path's last event (CAD world = the system's global frame, mm) with
        their power: field weight × wavelength weight × the ray's weight (Fresnel, absorption,
        diffraction efficiency) over the number of rays launched for that field and wavelength,
        normalised so that the powers add up to the share of the launched light that leaves the
        path (its efficiency)."""
        _require_rt()
        systems, rev = self._systems(ctx)
        p = ctx.params
        wanted = [n.strip() for n in p["path"].split(",") if n.strip()]
        if len(wanted) > 1:
            raise UserError("Rays for the Path Tracer: choose one path (parameter Paths) – the light that leaves it")
        _, system, compiled, chosen = self._chosen_paths(systems if wanted else systems[:1], wanted)[0]
        path = chosen[0]
        import json as _json
        fields_json = _json.loads(system.to_json()).get("fields", {}).get("points", [{}]) or [{}]
        field_weights = [float(f.get("weight", 1.0)) for f in fields_json]
        fields = list(range(len(field_weights))) if p["fields"] == 0 else [p["fields"] - 1]
        wl_weights = list(compiled.wavelength_weights) or [1.0] * len(compiled.wavelengths_um)
        wavelengths = list(range(len(compiled.wavelengths_um))) if p["wavelengths"] == "all" else \
            [compiled.reference_wavelength]
        total_weight = sum(field_weights[f] for f in fields) * sum(wl_weights[w] for w in wavelengths)
        rings = rings_for(p["export_rays"])
        pos, dirs, nm, power = [], [], [], []
        launched = 0
        steps, done = len(fields) * len(wavelengths), 0
        for f in fields:
            for w in wavelengths:
                if ctx.cancelled():
                    raise UserError("Rays for the Path Tracer: cancelled")
                rays = self._make_rays(system, compiled, rings, path, [f], w)
                rt.trace.trace(compiled, rays, path=path)
                n = rays.size
                launched += n
                alive = np.asarray(rays.status) == int(rt.trace.RayStatus.ALIVE)
                share = field_weights[f] * wl_weights[w] / total_weight / n
                pos.append(np.column_stack([np.asarray(getattr(rays, k))[alive] for k in ("pos_x", "pos_y", "pos_z")]))
                dirs.append(np.column_stack([np.asarray(getattr(rays, k))[alive] for k in ("dir_x", "dir_y", "dir_z")]))
                nm.append(np.full(int(alive.sum()), compiled.wavelengths_um[w] * 1000.0))
                power.append(np.asarray(rays.weight, dtype=float)[alive] * share)
                done += 1
                ctx.progress(done / steps, f"traced {done} of {steps} field(s) × wavelength(s)")
        power_all = np.concatenate(power)
        if not power_all.size:
            raise UserError("Rays for the Path Tracer: no ray leaves the path")
        system_file = str(p["system"] or "")
        out = str(p["export_file"] or "").strip() or \
            (system_file.removesuffix(".json").removesuffix(".rtt") + ".rays.npz" if system_file else "")
        if not out:
            raise UserError("Rays for the Path Tracer: choose a ray file (parameter Ray file)")
        info = {"format": "nfcad-rays", "version": 1, "system": system_file, "path": str(path),
                "revision": rev, "launched": launched}
        try:
            np.savez_compressed(out, p=np.concatenate(pos), d=np.concatenate(dirs), nm=np.concatenate(nm),
                                power=power_all, info=np.array(_json.dumps(info)))
        except OSError as e:
            raise UserError(f"Cannot write {out}: {e}") from None
        efficiency = float(power_all.sum())
        ctx.log(f"ray file {out}: {len(power_all)} rays of {launched}, {100 * efficiency:.1f} % of the light leaves "
                f"the path")
        return f"{len(power_all)} rays for the Path Tracer ({100 * efficiency:.1f} % of the light) in {out}"

    @action("Trace rays", description="Rays along the path as lines; irradiance on the image surface")
    def trace(self, ctx):
        _require_rt()
        systems, rev = self._systems(ctx)
        p = ctx.params
        wanted = [n.strip() for n in p["path"].split(",") if n.strip()]
        chosen = self._chosen_paths(systems, wanted, aim=True)  # empty: every path of every source
        fields = None if p["fields"] == 0 else [p["fields"] - 1]
        self._warn_inactive(ctx)
        if any(str(n).endswith(" (aim)") for *_, paths in chosen for n in paths):
            # a branch through a grating (another kind of block)
            return self._trace_workflow(ctx, [(c, [str(n).removesuffix(" (aim)") for n in paths])
                                              for _, _, c, paths in chosen])

        run = ctx.result_set(f"Trace {Path(self.loaded_from or 'system').name.split('.')[0]}")
        summary, failed = [], []
        # per light source: last surface -> accumulated grid of every path ending there
        irradiance: dict = {}
        count = sum(len(paths) for *_, paths in chosen)
        k = -1
        for source, system, compiled, paths in chosen:
            wls = range(len(compiled.wavelengths_um)) if p["wavelengths"] == "all" else [None]
            for path in paths:
                k += 1
                ctx.check_cancel()
                label = path if isinstance(path, str) else "path"
                try:
                    n_ok, n_total, last = self._draw_rays(ctx, system, compiled, run, path, label, k, fields, wls,
                                                          count=count)
                    summary.append(f"{label}: {n_ok}/{n_total}")
                    if p["irradiance"]:
                        self._irradiance(ctx, system, compiled, path, fields, wls, last,
                                         irradiance.setdefault(source, {}), rings=rings_for(p["irradiance_rays"]),
                                         pixels=p["grid"], source=source)
                except UserError as e:
                    if count == 1:
                        raise
                    failed.append(label)
                    ctx.log(f"path {label}: {e}")
        fields_on = []
        for acc in (a for per_source in irradiance.values() for a in per_source.values()):
            values = acc["grid"].reshape(-1)  # values[j * width + i]: i along u (x), j along v (y)
            ctx.field(run, f"Irradiance {acc['surface']}", acc["entity"], values, acc["nx"], acc["ny"],
                      unit="W/mm² (rel.)")
            fields_on.append(f"{acc['surface']} (peak {float(values.max()) if values.size else 0.0:.3g}"
                             f"{', ' + ' + '.join(acc['paths']) if len(acc['paths']) > 1 else ''})")
        message = "rays reaching the end of the path – " + ", ".join(summary)
        if fields_on:
            message += "; irradiance on " + ", ".join(fields_on)
        if failed:
            message += f"; not traced: {', '.join(failed)} (see the plugin log)"
        return message

    def _trace_workflow(self, ctx, chosen: list) -> str:
        """Trace rays where a branch of the node workflow passes blocks of other kinds (a FourierGrating
        grating or stack, an hp-FEM grating): the Raytatouille system ends in front of them (an "(aim)"
        path), so the workflow is computed with rays only (RTT-Fusion graph.ray_paths) – the
        Raytatouille blocks here, the others by their plugins where this process cannot – and the rays
        are drawn through it, every order of a grating that is not too weak (Weakest order drawn).
        `chosen`: [(compiled system, branches)] per light source (its reference wavelength)."""
        try:
            graph_ray_paths = importlib.import_module("rtt_fusion.graph.ray_paths")
            workflow = importlib.import_module("rtt_fusion.graph.workflow")
            backend = importlib.import_module("rtt_fusion.graph.backend_rtt")
            io = importlib.import_module("rtt_fusion.graph.io")
            fg = importlib.import_module("rtt_fusion.graph")
        except ImportError as e:
            raise UserError("Rays through the gratings of the node workflow need a newer RTT-Fusion "
                            "(graph.ray_paths, RTT-Fusion #145); Trace rays draws them up to the first grating "
                            "otherwise.") from e
        p = ctx.params
        registry, evaluators = workflow.registry()
        evaluators = {**evaluators, **backend.EVALUATORS}
        import tempfile

        with tempfile.TemporaryDirectory() as portdata:
            evaluators.update(self._other_plugins_blocks(ctx, registry, evaluators, portdata))
            graph = fg.unroll(io.model_from_dict(ctx.workflow()["model"], registry), registry)
            shared = {"rings": rings_for(p["rays"]), "pixels": [32, 32], "materials": self.library}
            ctx.progress(0.05, "rays through the workflow …")
            with warnings.catch_warnings():
                warnings.simplefilter("ignore")
                found, log = graph_ray_paths.ray_paths(graph, registry, evaluators, shared,
                                                       min_power=float(p.get("orders_min", 0.01)))
        for line in log:
            if "error" in line.lower() or ": exec." in line:
                ctx.log(line)
        branches = [b for _, names in chosen for b in names]
        sets = {}
        for compiled, names in chosen:  # each light source with its own reference wavelength
            wl = None
            if p["wavelengths"] != "all":
                wl = float(compiled.wavelengths_um[compiled.reference_wavelength])
            mine = workflow_lines(found, p["colour_by"], None if p["fields"] == 0 else p["fields"] - 1, wl, branches)
            sets.update({b: v for b, v in mine.items() if b in names})
        if not sets:
            raise UserError("No rays reach a detector of the node workflow – the plugin log has the details.")
        run = ctx.result_set(f"Trace {Path(self.loaded_from or 'workflow').name.split('.')[0]}")
        unit = {"wavelength": "nm", "path": "path"}.get(p["colour_by"], "field")
        colormap = {"wavelength": "viridis", "path": "coolwarm"}.get(p["colour_by"], "plasma")
        ranges = (1.0, float(max(len(branches), 2))) if p["colour_by"] == "path" else None
        summary = []
        for branch, (points, starts, values) in sets.items():
            ctx.lines(run, f"Rays {branch}", points, starts, values, unit=unit, colormap=colormap,
                      value_range=ranges)
            summary.append(f"{branch}: {len(starts) - 1} ray pieces")
        if p["irradiance"]:
            ctx.log("quick irradiance: not through the gratings of a workflow – Run workflow computes the cameras")
        return "rays through the node workflow (gratings included) – " + ", ".join(summary)

    @staticmethod
    def _other_plugins_blocks(ctx, registry, evaluators: dict, portdata: str) -> dict:
        """Evaluators for the block types this process cannot compute itself (e.g. hp-FEM without its
        package here): their plugins compute them (ADR 0010, as for the workflow engine)."""
        try:
            remote = importlib.import_module("rtt_fusion.graph.remote")
            catalogues = [c for c in (ctx.block_catalogues() if hasattr(ctx, "block_catalogues") else [])
                          if str((c.get("type") or {}).get("type", "")) not in evaluators]
        except Exception as e:  # noqa: BLE001 - only the blocks of other plugins are missing then
            ctx.log(f"blocks of other plugins: {e}")
            return {}
        return remote.register_remote(registry, catalogues, ctx.evaluate_block, portdata) if catalogues else {}

    def _draw_rays(self, ctx, system, compiled, run, path, label, index, fields, wls, count: int | None = None):
        """The recorded rays of one path as a line set; returns (reaching the end, total, last surface)."""
        p = ctx.params
        points, starts, values = [], [0], []
        n_ok = n_total = 0
        last_surface = None
        for w in wls:
            rays = self._make_rays(system, compiled, rings_for(p["rays"]), path, fields, w)
            stats, rec = rt.trace.trace(compiled, rays, path=path, record_path=True,
                                        max_recorded_rays=max(rays.size, 1))
            events = np.asarray(rec.event_surfaces)
            if events.size:
                last_surface = int(events[-1])
            pos = np.asarray(rec.position, dtype=float)  # (N, slots, 3); NaN after a loss
            idx = np.asarray(rec.ray_indices)
            wl_um = compiled.wavelengths_um[compiled.reference_wavelength if w is None else w]
            if p["colour_by"] == "wavelength":
                value = np.full(len(idx), wl_um * 1000.0)
            elif p["colour_by"] == "path":
                value = np.full(len(idx), float(index + 1))
            else:
                value = np.asarray(rays.field)[idx].astype(float) + 1
            for k in range(len(idx)):
                points.append(pos[k])
                starts.append(starts[-1] + pos.shape[1])
                values.append(np.full(pos.shape[1], value[k]))
            counts = stats.to_dict()["rays"]
            n_ok += counts[0]
            n_total += sum(counts)
        if points:
            unit = {"wavelength": "nm", "path": "path"}.get(p["colour_by"], "field")
            colormap = {"wavelength": "viridis", "path": "coolwarm"}.get(p["colour_by"], "plasma")
            paths = len(compiled.path_names) if count is None else count
            ranges = (1.0, float(max(paths, 2))) if p["colour_by"] == "path" else None
            ctx.lines(run, f"Rays {label}", np.concatenate(points), np.asarray(starts), np.concatenate(values),
                      unit=unit, colormap=colormap, value_range=ranges)
        return n_ok, n_total, last_surface

    def _irradiance(self, ctx, system, compiled, path, fields, wls, last_surface, acc: dict, *, rings: int,
                    pixels: int, progress_span: tuple[float, float] = (0.0, 1.0), source=None) -> None:
        """Irradiance of one path on its last surface (Raytatouille #379, rt.analysis.irradiance_map)
        over the parameter domain of the drawn face, added to `acc` (paths ending on the same
        surface add up – incoherently)."""
        if not hasattr(rt.analysis, "irradiance_map"):
            raise UserError("The irradiance needs a newer Raytatouille (rt.analysis.irradiance_map, #379).")
        p = ctx.params
        det = self._detector_index(compiled) if last_surface is None else last_surface
        L = rt.layout.surfaces(compiled)[det]
        # the surface drawn for this light source (ids repeat between the sources' systems)
        entity = next((e for e in self._entities(ctx, source) if e["attributes"].get("rtt.surface") == L.id), None)
        if entity is None:
            ctx.log(f"irradiance: {L.id} is not drawn")
            return
        knots_u = entity["geometry"]["surface"]["knots_u"]
        knots_v = entity["geometry"]["surface"]["knots_v"]
        if entity["geometry"]["surface"].get("num_v") == 9 and entity["geometry"]["surface"].get("degree_v") == 2:
            ctx.log(f"irradiance on {L.id}: curved surface of revolution – not mapped yet")
            return
        extent = (knots_u[0], knots_u[-1], knots_v[0], knots_v[-1])  # local x, y = face (u, v)
        # pixels along the long side, square pixels
        wx, wy = extent[1] - extent[0], extent[3] - extent[2]
        nx = pixels if wx >= wy else max(1, round(pixels * wx / wy))
        ny = pixels if wy > wx else max(1, round(pixels * wy / wx))
        wls = list(wls)
        entry = acc.setdefault(det, {"surface": L.id, "entity": entity["id"], "nx": nx, "ny": ny, "extent": extent,
                                     "grid": np.zeros((ny, nx)), "paths": [], "rays": 0, "wavelengths": len(wls),
                                     "fields": compiled.field_count if fields is None else len(fields)})
        entry["paths"].append(str(path))
        lost = {"outside the grid": 0, "vignetted": 0, "not reached": 0}
        token = rt.CancelToken()

        a, b = progress_span
        state = {"step": 0}

        def progress(done, total, stage):
            if ctx.cancelled():
                token.cancel()
            part = (state["step"] + min(done / max(total, 1), 1.0)) / len(wls)
            ctx.progress(a + (b - a) * part, f"{path}: {stage} {done:,}/{total:,} rays")

        weights = compiled.wavelength_weights
        for w in wls:
            ctx.check_cancel()
            rays = self._make_rays(system, compiled, rings, path, fields, w, cancel=token, progress=progress)
            rt.trace.trace(compiled, rays, path=path, cancel=token, progress=progress)
            entry["rays"] += rays.size
            try:
                # batch form: any number of rays, if the last event cannot change the weight
                im = rt.analysis.irradiance_map(compiled, rays, path=path, nx=nx, ny=ny, extent=extent)
            except ValueError:
                # e.g. a reflecting or absorbing last surface: the form with recorded paths, whose
                # memory grows with the rays – at most 20 000 here
                few = min(rings, 80)
                if few < rings:
                    ctx.log(f"{L.id} ({path}): the last event changes the weight – computed with recorded "
                            f"paths and fewer rays ({few} pupil rings)")
                rays = self._make_rays(system, compiled, few, path, fields, w)
                _, rec = rt.trace.trace(compiled, rays, path=path, record_path=True,
                                        max_recorded_rays=max(rays.size, 1))
                im = rt.analysis.irradiance_map(compiled, rec, surface=L.id, path=path, nx=nx, ny=ny,
                                                extent=extent, wavelength=w)
            state["step"] += 1
            wl_weight = weights[compiled.reference_wavelength if w is None else w]
            entry["grid"] += np.asarray(im.values, dtype=float) * wl_weight  # (ny, nx): row j along v
            for key, attr in (("outside the grid", "outside_grid"), ("vignetted", "vignetted"),
                              ("not reached", "not_reached")):
                lost[key] += int(getattr(im, attr).count)
        missing = ", ".join(f"{k}: {v}" for k, v in lost.items() if v)
        if missing:
            ctx.log(f"irradiance on {L.id} ({path}): rays not counted – {missing}")

    def _warn_inactive(self, ctx):
        off = [e["name"] for e in self._entities(ctx) if e["attributes"].get("sim.inactive")]
        if off:
            ctx.log("marked inactive in CAD but still traced (Raytatouille #380 is not released yet): "
                    + ", ".join(off))

    @action("Camera image", description="Irradiance on the last surface of each path with many rays, as an image")
    def camera_image(self, ctx):
        _require_rt()
        systems, _ = self._systems(ctx)
        p = ctx.params
        wanted = [n.strip() for n in p["path"].split(",") if n.strip()]
        chosen = self._chosen_paths(systems, wanted)  # empty: every path of every light source
        fields = None if p["fields"] == 0 else [p["fields"] - 1]
        rings = rings_for(p["camera_rays"])
        self._warn_inactive(ctx)
        run = ctx.result_set(f"Camera image {Path(self.loaded_from or 'system').name.split('.')[0]}")
        acc: dict = {}  # per light source: last surface -> image
        failed = []
        count = sum(len(paths) for *_, paths in chosen)
        k = -1
        for source, system, compiled, paths in chosen:
            wls = range(len(compiled.wavelengths_um)) if p["wavelengths"] == "all" else [None]
            for path in paths:
                k += 1
                ctx.check_cancel()
                try:
                    last = self._last_surface(system, compiled, path)
                    self._irradiance(ctx, system, compiled, path, fields, wls, last, acc.setdefault(source, {}),
                                     rings=rings, pixels=p["camera_pixels"],
                                     progress_span=(k / count, (k + 1) / count), source=source)
                except UserError as e:
                    if count == 1:
                        raise
                    failed.append(str(path))
                    ctx.log(f"path {path}: {e}")
        if not any(acc.values()):
            raise UserError("No camera image: none of the paths ends on a drawn plane surface.")
        made = []
        names = {}  # a surface id two light sources have: the image's title names the source
        for source, per_source in acc.items():
            for entry in per_source.values():
                names.setdefault(entry["surface"], []).append(source)
        for source, entry in ((s, e) for s, per_source in acc.items() for e in per_source.values()):
            surface = entry["surface"] if len(names[entry["surface"]]) == 1 or source is None \
                else f"{entry['surface']} ({source})"
            grid = entry["grid"]
            values = grid.reshape(-1)
            peak = float(grid.max()) if grid.size else 0.0
            x0, x1, y0, y1 = entry["extent"]
            description = (f"{entry['surface']}: {entry['rays']:,} rays ({', '.join(entry['paths'])}; "
                           f"{entry['fields']} field(s), {entry['wavelengths']} wavelength(s)), "
                           f"{entry['nx']}×{entry['ny']} px, pixel {(x1 - x0) / entry['nx'] * 1000:.3g} µm")
            ctx.image(run, f"Camera image {surface}", values, entry["nx"], entry["ny"],
                      extent=entry["extent"], unit="W/mm² (rel.)", description=description)
            if p["camera_on_surface"]:
                ctx.field(run, f"Irradiance {surface}", entry["entity"], values, entry["nx"], entry["ny"],
                          unit="W/mm² (rel.)")
            made.append(f"{surface} (peak {peak:.3g})")
        rays = sum(e["rays"] for per_source in acc.values() for e in per_source.values())
        message = f"camera image on {', '.join(made)} from {rays:,} rays"
        if failed:
            message += f"; not traced: {', '.join(failed)} (see the plugin log)"
        return message

    def _last_surface(self, system, compiled, path) -> int | None:
        """Index of the last surface of a path (one recorded ray)."""
        rays = self._make_rays(system, compiled, 1, path, [0], None)
        _, rec = rt.trace.trace(compiled, rays, path=path, record_path=True, record_rays=[0])
        events = np.asarray(rec.event_surfaces)
        return int(events[-1]) if events.size else None

    # ------------------------------------------------------------------ blocks for the engine (ADR 0010, W3)
    def _block_provider(self):
        """RTT-Fusion's provider of this plugin's blocks: the rtt.* types with the Raytatouille
        backend's evaluators; a run is prepared with the glass catalogues of its source. None
        without raytatouille or an RTT-Fusion with remote blocks."""
        if getattr(self, "_provider", None) is None:
            if rt is None:
                return None
            try:
                remote = importlib.import_module("rtt_fusion.graph.remote")
                workflow = importlib.import_module("rtt_fusion.graph.workflow")
                backend_rtt = importlib.import_module("rtt_fusion.graph.backend_rtt")
            except ImportError:
                return None
            registry, _ = workflow.registry()
            types = [t for t in registry.types() if t.type_id in backend_rtt.EVALUATORS]

            try:  # the catalogues stored in the workflow and the files (RTT-Fusion graph.embedded)
                load = importlib.import_module("rtt_fusion.graph.embedded").load_catalogs
            except (ImportError, AttributeError):
                load = None

            def prepare(graph, plain):
                lib = rt.MaterialLibrary()
                for node in graph.nodes.values():
                    if node.type_id != "rtt.source":
                        continue
                    if load is not None:  # a missing catalogue: the engine's run reports it
                        load(lib, node.params)
                        continue
                    for path in node.params.get("rtt_catalogs", []):
                        try:
                            lib.add_catalog(str(path))
                        except Exception:  # noqa: BLE001 - reported by the engine's run
                            continue
                return {"materials": lib}

            self._provider = remote.BlockProvider(types, dict(backend_rtt.EVALUATORS), prepare)
        return self._provider

    def blocks(self) -> list:
        provider = self._block_provider()
        return provider.catalogue() if provider is not None else []

    def evaluate_block(self, request: dict) -> dict:
        provider = self._block_provider()
        if provider is None:
            return {"ok": False, "error": "the Raytracer needs raytatouille and RTT-Fusion with remote blocks"}
        return provider.handle(request) if hasattr(provider, "handle") else provider.evaluate(request)

    def preview_block(self, request: dict) -> dict:
        """The y–z section of an rtt.* block's elements, with rays (rtt_preview)."""
        import rtt_preview

        return rtt_preview.preview(request)

    # ------------------------------------------------------------------ node workflow (RTT-Fusion)
    @staticmethod
    def _fusion():
        try:
            import importlib

            fg = importlib.import_module("rtt_fusion.graph")
            backend_rtt = importlib.import_module("rtt_fusion.graph.backend_rtt")
            execute = importlib.import_module("rtt_fusion.graph.execute")
            io = importlib.import_module("rtt_fusion.graph.io")
            validate = importlib.import_module("rtt_fusion.graph.validate")  # the module, not the function
            if not hasattr(fg, "plan"):
                raise ImportError("rtt_fusion without planner (R17)")
        except ImportError as e:
            raise UserError("The node workflow needs the Python package rtt_fusion (RTT-Fusion) in the plugin "
                            "environment: pip install -e <RTT-Fusion>") from e
        return fg, backend_rtt, execute, io, validate

    @staticmethod
    def _catalogue(registry) -> list[dict]:
        try:
            topology = importlib.import_module("rtt_fusion.graph.topology")
            node_cls = importlib.import_module("rtt_fusion.graph.model").Node
        except ImportError:
            topology = None
        out = []
        for t in registry.types():
            entry = {"type": t.type_id, "category": t.category.value, "description": t.description,
                     "sockets": [s.to_dict() for s in t.sockets],
                     "params": [p.to_dict() for p in t.params],
                     "through": {o: list(ins) for o, ins in t.through}}
            if topology is not None:  # light ports (RTT-Fusion R24): one dot per port in the editor
                entry["ports"] = [p.to_dict() for p in topology.node_ports(node_cls("x", t.type_id), registry)]
            out.append(entry)
        return out

    @staticmethod
    def _registry(fg):
        """Block types of the workflow: the built-in ones and, with RTT-Fusion R19, the grating
        (a sample from a FourierGrating Jones table). Returns (registry, extra evaluators)."""
        registry = fg.builtin_registry()
        extra = {}
        import importlib

        for module in ("rtt_fusion.graph.grating", "rtt_fusion.graph.particle", "rtt_fusion.graph.meta",
                       "rtt_fusion.graph.display"):  # R19, R20, R21
            try:
                extra.update(importlib.import_module(module).register(registry))
            except ImportError:
                pass
        return registry, extra

    @action("New Raytatouille system", description="Start a system in the node workflow without a file: "
                                                    "source, stop and detector (insert parts in between)")
    def new_rtt_system(self, ctx):
        _require_rt()
        fg, _, execute, io, validate = self._fusion()
        if not hasattr(fg, "new_system"):
            raise UserError("A new system needs a newer RTT-Fusion (new_system, W64).")
        registry, _ = self._registry(fg)
        model = fg.new_system()
        ctx.set_workflow(self._model_workflow(fg, execute, io, validate, model, registry, ctx))
        system, _ = self._current(ctx)  # drawn from the workflow
        return (f"new system \"{system.name}\": source, stop, detector and the branch main – insert "
                "parts from the library in between; the settings are in the source's Parameters… "
                "(Edit → Undo brings the previous workflow back)")

    @action("Workflow from system", description="Node workflow of the loaded system from its paths (RTT-Fusion)")
    def workflow_from_system(self, ctx):
        _require_rt()
        fg, _, execute, io, validate = self._fusion()
        if not self._has_model(fg):  # the workflow is a model (version 2) – never a socket graph
            raise UserError("Workflow from system needs RTT-Fusion 0.5.1 or newer (models with ports and "
                            "branches) in the plugin environment: pip install -U rtt-fusion")
        system, _ = self._current(ctx)
        # RTT-Fusion R24: ports, connections, the system's paths as branches
        registry, _ = self._registry(fg)
        model = fg.model_from_raytatouille(system)
        further = self._keep_further_sources(ctx, io, model, ctx.workflow(), registry)
        kept = self._keep_model_edits(fg, io, model, ctx.workflow(), registry)
        wf = self._model_workflow(fg, execute, io, validate, model, registry, ctx)
        ctx.set_workflow(wf)
        return (f"workflow: {len(model.nodes)} blocks, {len(model.connections)} connections, "
                f"{len(model.branches)} branches" + (f"; kept {kept}" if kept else "")
                + (f"; light sources kept: {', '.join(further)}" if further else ""))

    def _keep_further_sources(self, ctx, io, model, old_wf, registry) -> list[str]:
        """The further light sources of the previous workflow into a new import of the first
        system: each imported again from the system its blocks make (`add_raytatouille` with its
        prefix), so its connections and branches come back; `_keep_model_edits` then keeps its
        blocks' edits as for the first system. Their ids."""
        importer = importlib.import_module("rtt_fusion.graph.importer")
        if not hasattr(importer, "add_raytatouille") or not (old_wf or {}).get("model"):
            return []
        try:
            previous = io.model_from_dict(old_wf["model"], registry)
        except Exception:  # noqa: BLE001 - an unreadable old workflow is simply replaced
            return []
        out = []
        for source in self._further_sources(importer, previous):
            prefix = source.removesuffix("source")
            try:
                if prefix == source or not prefix:
                    raise ValueError("its id does not end with 'source' (not from add_raytatouille)")
                system = importer.system_from_model(previous, source)
                # the paths of a system made from a further source carry its prefix already (#231):
                # add_raytatouille prefixes them again
                for path in system.get("paths") or []:
                    name = str(path.get("name", ""))
                    if name.startswith(prefix):
                        path["name"] = name[len(prefix):]
                importer.add_raytatouille(model, system, prefix)
            except ValueError as e:
                ctx.log(f"light source {source}: not imported again ({e}); its blocks stay without connections")
                continue
            out.append(source)
        return out

    # ------------------------------------------------------------------ further light sources (RTT-Fusion #176)
    def _source_model(self, ctx, verb: str):
        """(fg, execute, io, validate, importer, registry, workflow, model) for adding or removing
        a light source; refuses without a workflow with a system or an RTT-Fusion without
        several sources."""
        _require_rt()
        fg, _, execute, io, validate = self._fusion()
        importer = importlib.import_module("rtt_fusion.graph.importer")
        if not hasattr(importer, "add_raytatouille") or not hasattr(importer, "SOURCE_PARAM"):
            raise UserError(f"{verb} light source needs RTT-Fusion 0.10 or newer (add_raytatouille, rtt_source; "
                            "RTT-Fusion #176) in the plugin environment: pip install -U rtt-fusion")
        wf = ctx.workflow()
        if not (wf or {}).get("model") or self._workflow_system(ctx) is None:
            raise UserError(f"{verb} light source needs a node workflow with a Raytatouille system – make one "
                            "first (Workflow from system or New Raytatouille system).")
        registry, _ = self._registry(fg)
        return fg, execute, io, validate, importer, registry, wf, io.model_from_dict(wf["model"], registry)

    @action("Add light source", description="A further Raytatouille system with its own source (e.g. a heating "
                                             "laser: wavelengths, fields, paths) into the node workflow – the "
                                             "file under Further light source; drawn in a group of its own")
    def add_light_source(self, ctx):
        """RTT-Fusion `add_raytatouille`: the system's blocks with the prefix (parameter Name, else
        the file name) and `rtt_source`; elements both light paths use stand in both systems as
        blocks of their own, every detector images the light of its own source. The source block
        keeps the glass catalogues of the system (`rtt_catalogs`: the panel's list and *.agf next
        to the file, the first system's way)."""
        fg, execute, io, validate, importer, registry, wf, model = self._source_model(ctx, "Add")
        path = str(ctx.params.get("source_file") or "")
        if not path:
            raise UserError("Choose the system of the light source first: Further light source → System of the "
                            "light source → … (a .rtt.json file with its own source).")
        if not os.path.isfile(path):
            raise UserError(f"The system file does not exist:\n{path}")
        beam = beam_settings(ctx.params, "source")
        require_beam_version(beam, "Add light source")
        prefix = source_prefix(str(ctx.params.get("source_name") or ""), path)
        if not prefix:
            raise UserError("Give the light source a name (letters, digits, _), e.g. heat_.")
        source = prefix + "source"
        present = self._further_sources(importer, model)
        if source in present or source in model.nodes or any(n.startswith(prefix) for n in model.nodes):
            raise UserError(f"The name {prefix} is in use (light sources: {', '.join(present) or 'none further'}) – "
                            "choose another Name.")
        files = self._catalogue_files(ctx, path)
        lib = rt.MaterialLibrary()
        for f in files:
            try:
                lib.add_catalog(f)
            except Exception as e:  # noqa: BLE001 - the check below names the missing glasses
                ctx.log(f"catalogue {f}: {e}")
        self._stored_catalogues(ctx, lib)
        try:
            system = rt.load(path)
            self._compile_with(system, lib)
        except rt.RaytatouilleError as e:
            raise UserError(f"{Path(path).name} cannot be used:\n{e}") from e
        try:
            importer.add_raytatouille(model, system, prefix)
        except ValueError as e:
            raise UserError(f"{Path(path).name} cannot be added as {prefix}: {e}") from e
        if files:
            model.nodes[source].params["rtt_catalogs"] = files
        model.nodes[source].params.update(beam)
        ctx.set_workflow({**wf, **self._model_workflow(fg, execute, io, validate, model, registry, ctx)})
        self.library = None  # with the catalogues of the new source
        self._current(ctx)  # drawn in its group
        added = [n for n in model.nodes if model.nodes[n].params.get(importer.SOURCE_PARAM) == source]
        return (f"light source {source}: {system.name or Path(path).name} with {len(added)} blocks "
                f"({len(model.branches)} branches in all) – drawn as \"{system.name or 'workflow'} – {source} "
                "(workflow)\"; Remove light source takes it out again (Edit → Undo too)")

    def _compile_with(self, system, lib):
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            return rt.compile(system, lib)

    @action("Set light source", description="Writes the Gaussian waist and the fibre of the group Light source "
                                             "into the source block of the first light source in the node "
                                             "workflow (RTT-Fusion 0.13); 0 switches each off")
    def set_light_source(self, ctx):
        """The beam of the first system's `rtt.source` block: parameters that are off (waist 0, core
        radius 0) are removed, so the block falls back to the run's uniform point sources."""
        beam = beam_settings(ctx.params, "light")
        require_beam_version(beam, "Set light source")
        fg, execute, io, validate, importer, registry, wf, model = self._source_model(ctx, "Set")
        first = next((n for n in model.nodes.values()
                      if n.type_id == "rtt.source" and n.params.get("rtt_source") is None), None)
        if first is None:
            raise UserError("The node workflow has no first light source (rtt.source of the system).")
        for key in BEAM_KEYS:
            first.params.pop(key, None)
        first.params.update(beam)
        ctx.set_workflow({**wf, **self._model_workflow(fg, execute, io, validate, model, registry, ctx)})
        what = ", ".join(f"{k} {v:g}" for k, v in beam.items()) or "uniform point sources"
        return f"light source {first.id}: {what}"

    @action("Remove light source", description="Removes a further light source (its Name under Further light "
                                                "source; empty: the only one) with all its blocks from the "
                                                "node workflow")
    def remove_light_source(self, ctx):
        """The blocks of the source's system (`rtt_source`, else of the branches through them –
        RTT-Fusion `node_sources`), their connections, links and branches, displays fed by them
        only, and their entries in the model's import records."""
        fg, execute, io, validate, importer, registry, wf, model = self._source_model(ctx, "Remove")
        present = self._further_sources(importer, model)
        if not present:
            raise UserError("The node workflow has no further light source (the first one is its system: "
                            "Workflow from system or a new workflow replaces it).")
        name = str(ctx.params.get("source_name") or "").strip()
        if not name and len(present) > 1:
            raise UserError(f"Which light source? Give its Name: {', '.join(present)}")
        candidates = [name, name + "source", source_prefix(name) + "source"] if name else present
        source = next((c for c in candidates if c in present), None)
        if source is None:
            raise UserError(f"No further light source {name}. Further light sources: {', '.join(present)}")
        steps = [(b.name, [(s.node, s.port_in, s.port_out, s.channel) for s in b.steps]) for b in model.branches]
        by_node = importer.node_sources(list(model.nodes.values()), steps)
        doomed = {n for n, s in by_node.items() if s == source}
        fed = {}  # data blocks and where their links come from
        for lk in model.links:
            fed.setdefault(lk.target[0], set()).add(lk.source[0])
        doomed |= {n for n, sources in fed.items()
                   if n in model.nodes and model.nodes[n].type_id.startswith("display.") and sources <= doomed}
        branches = {b.name for b in model.branches if any(s.node in doomed for s in b.steps)}
        cut = sorted({lk.target[0] for lk in model.links if lk.source[0] in doomed and lk.target[0] not in doomed})
        for n in doomed:
            model.nodes.pop(n, None)
            model.groups.pop(n, None)
        model.connections = [c for c in model.connections if c.a[0] not in doomed and c.b[0] not in doomed]
        model.links = [lk for lk in model.links if lk.source[0] not in doomed and lk.target[0] not in doomed]
        model.branches = [b for b in model.branches if b.name not in branches]
        model.observe_branch = {k: v for k, v in model.observe_branch.items()
                                if k[0] not in doomed and v not in branches}
        prefix = source.removesuffix("source")
        meta = model.meta
        if isinstance(meta.get("raytatouille_paths"), list):
            meta["raytatouille_paths"] = [p for p in meta["raytatouille_paths"]
                                          if not (prefix and str(p).startswith(prefix))]
        if isinstance(meta.get("raytatouille_runs"), list):
            meta["raytatouille_runs"] = [r for r in meta["raytatouille_runs"]
                                         if str(r[0]) not in doomed and str(r[1]) not in doomed]
        ctx.set_workflow({**wf, **self._model_workflow(fg, execute, io, validate, model, registry, ctx)})
        self.library = None
        self._current(ctx)  # its drawing goes
        message = f"light source {source} removed: {len(doomed)} blocks, {len(branches)} branches"
        if cut:
            message += f"; inputs no longer fed: {', '.join(cut)}"
        return message

    # ------------------------------------------------------------------ the model (RTT-Fusion R24)
    @staticmethod
    def _has_model(fg) -> bool:
        return hasattr(fg, "model_from_raytatouille") and hasattr(fg, "unroll")

    @staticmethod
    def _model_id(unrolled: str) -> str:
        """The block of the model behind a block of the unrolled graph: a copy "x@2" is "x", a block
        "g/x" inside a group is the group "g"."""
        return unrolled.split("@")[0].split("/")[0]

    def _model_workflow(self, fg, execute, io, validate, model, registry, ctx=None) -> dict:
        """The workflow document of a model (RTT-Fusion graph.workflow, CAD ADR 0010): model,
        library, diagnostics, plan; this plugin describes the editable data of its blocks
        (`_rtt_fields`) and writes the system's glass catalogues into the source (`rtt_catalogs`),
        from which the workflow engine builds the material library."""
        if ctx is not None and getattr(self, "catalogue_paths", None) is None:
            self.catalogue_paths = self._catalogue_files(ctx, self.loaded_from or ctx.params.get("system") or "")
        paths = list(getattr(self, "catalogue_paths", None) or [])
        for node in model.nodes.values():
            # the first system's source; a further one (rtt_source) keeps its own (Add light source)
            if node.type_id == "rtt.source" and "rtt_system" in node.params and node.params.get("rtt_source") is None:
                if paths:
                    node.params["rtt_catalogs"] = paths
                else:
                    node.params.pop("rtt_catalogs", None)
        workflow = importlib.import_module("rtt_fusion.graph.workflow")
        document = workflow.model_document(model, registry, self._rtt_fields)
        if hasattr(workflow, "available"):  # the transports the node editor offers (R30e)
            document["available"] = sorted(workflow.available())
        return document

    # keys that carry the structure (ids are referenced by the paths; a type changes the shape of
    # the entry): shown nowhere, changed by the import or the library only
    _STRUCTURE_KEYS = frozenset({"id", "type", "children", "schema_version", "units"})
    _LENGTH_KEYS = frozenset({"radius", "inner_radius", "position", "pivot", "half_width_x",
                              "half_width_y", "semi_axis_x", "semi_axis_y", "thickness", "distance",
                              "normalization_radius", "value_mm"})
    _VECTOR_KEYS = frozenset({"position", "pivot", "rotation_deg", "transmission_axis", "normal",
                              "axis", "fast_axis", "optic_axis"})

    @classmethod
    def _rtt_fields(cls, node: dict) -> list:
        """The editable fields of a node's Raytatouille data (ADR Nachtrag 1: the plugin says what
        a node of it holds): one field per value, named by its JSON pointer into the node's
        params, grouped by element; units from Raytatouille's conventions (lengths mm, angles in
        degree where the key ends in _deg, wavelengths µm)."""
        params = node.get("params", {})
        out: list = []

        def pointer(parts) -> str:
            return "/" + "/".join(str(p).replace("~", "~0").replace("/", "~1") for p in parts)

        def unit(key: str) -> str:
            if key.endswith("_deg"):
                return "deg"
            if key in cls._LENGTH_KEYS:
                return "mm"
            return "µm" if key == "um" else ""

        def add(path, kind, label, group, key):
            out.append({"name": pointer(path), "type": kind, "label": label, "group": group,
                        "unit": unit(key)})

        def walk(value, path, label, group, key=""):
            if isinstance(value, bool):
                add(path, "boolean", label, group, key)
            elif isinstance(value, int | float):
                add(path, "number", label, group, key)
            elif isinstance(value, str):
                add(path, "text", label, group, key)
            elif isinstance(value, dict):
                if "value" in value and isinstance(value["value"], int | float) and not isinstance(value["value"], bool):
                    add([*path, "value"], "number", label, group, key)  # a Raytatouille parameter
                    if "variable" in value:
                        add([*path, "variable"], "boolean", f"{label} variable", group, "")
                    return
                if set(value) == {"param"}:
                    add([*path, "param"], "text", f"{label} (row of the parameter table)", group, "")
                    return
                for k, v in value.items():
                    if k in cls._STRUCTURE_KEYS:
                        continue
                    walk(v, [*path, k], f"{label} · {k}" if label else k, group, k)
            elif isinstance(value, list):
                plain = all(isinstance(x, int | float) and not isinstance(x, bool) for x in value)
                if plain and value:
                    kind = "point" if len(value) == 3 and key in cls._VECTOR_KEYS else "numbers"
                    add(path, kind, label, group, key)
                    return
                for i, item in enumerate(value):
                    tag = item.get("id") or item.get("name") if isinstance(item, dict) else None
                    walk(item, [*path, i], f"{label}[{i}]" + (f" ({tag})" if tag else ""), group, key)

        for location, entry in params.get("rtt", {}).items():
            group = str(entry.get("name") or entry.get("type") or location)
            walk(entry, ["rtt", location], "", group)
        new = params.get("rtt_new")  # a new part of the library (S4): its element
        if isinstance(new, dict):
            walk(new, ["rtt_new"], "", str(new.get("name") or new.get("type") or "Element"))
        for location, entry in params.get("rtt_tree", {}).items():
            if location == "/root" and not {k for k in entry if k not in cls._STRUCTURE_KEYS}:
                continue
            group = str(entry.get("name") or entry.get("type") or location)
            walk(entry, ["rtt_tree", location], "", group)
        if "rtt_system" in params:
            walk(params["rtt_system"], ["rtt_system"], "", "System")
        return out

    @staticmethod
    def _keep_model_edits(fg, io, model, old_wf, registry) -> str:
        """The user's edits of the previous workflow (a model, or an old socket graph converted)
        on a new import: positions, muted blocks, parameters, replaced blocks (with their ports),
        added blocks and their links, transports of connections, and branches the import does
        not make."""
        try:
            if old_wf.get("model"):
                previous = io.model_from_dict(old_wf["model"], registry)
            elif old_wf.get("graph"):
                previous = fg.model_from_graph(io.from_dict(old_wf["graph"]), registry)
            else:
                return ""
        except Exception:  # noqa: BLE001 - an unreadable old workflow is simply replaced
            return ""
        counts = {"blocks": 0, "transports": 0, "added": 0, "branches": 0}
        replaced: dict = {}
        for nid, node in previous.nodes.items():
            if nid in model.nodes:
                new = model.nodes[nid]
                new.position, new.muted = node.position, node.muted
                # the old values win (the user's edits); what the old block lacks – the system's data
                # (rtt, runs) of a workflow from before they were kept – comes from the new import
                merged = {**new.params, **node.params}
                if node.type_id != new.type_id or merged != new.params:
                    if node.type_id != new.type_id:  # replaced in the editor (e.g. a grating)
                        replaced[nid] = node
                    new.params = merged
                    counts["blocks"] += 1
            else:
                model.add(node)
                counts["added"] += 1
                if nid in previous.groups:
                    model.groups[nid] = previous.groups[nid]
        for nid, old_node in replaced.items():  # its ports: matched over the neighbours
            new = model.nodes[nid]
            mapping = {}
            for c in model.connections:
                for end, other in ((c.a, c.b), (c.b, c.a)):
                    if end[0] != nid:
                        continue
                    before = next((o for o in previous.connections for e, f in ((o.a, o.b), (o.b, o.a))
                                   if e[0] == nid and f[0] == other[0]), None)
                    if before is not None:
                        mine = before.a if before.a[0] == nid else before.b
                        mapping[end[1]] = mine[1]
            new.type_id, new.sockets, new.through, new.ports = (old_node.type_id, old_node.sockets,
                                                                old_node.through, old_node.ports)
            model.connections = [
                type(c)((c.a[0], mapping.get(c.a[1], c.a[1])) if c.a[0] == nid else c.a,
                        (c.b[0], mapping.get(c.b[1], c.b[1])) if c.b[0] == nid else c.b,
                        c.transport, c.transport_back)
                for c in model.connections]
            model.branches = [
                type(b)(b.name, tuple(
                    type(s)(s.node, mapping.get(s.port_in, s.port_in), mapping.get(s.port_out, s.port_out),
                            "") if s.node == nid else s for s in b.steps))
                for b in model.branches]
        for old in previous.connections:
            for i, c in enumerate(model.connections):
                if {c.a, c.b} == {old.a, old.b} and (c.transport, c.transport_back) != (old.transport,
                                                                                       old.transport_back):
                    forward = old.transport if c.a == old.a else (old.transport_back or old.transport)
                    back = (old.transport_back or old.transport) if c.a == old.a else old.transport
                    model.connections[i] = type(c)(c.a, c.b, forward, None if back == forward else back)
                    counts["transports"] += 1
        known = {(lk.source, lk.target) for lk in model.links}
        for lk in previous.links:
            if (lk.source, lk.target) not in known and lk.source[0] in model.nodes \
                    and lk.target[0] in model.nodes:
                model.links.append(lk)
        names = {b.name for b in model.branches}
        for b in previous.branches:
            if b.name not in names and all(s.node in model.nodes for s in b.steps):
                model.branches.append(b)
                counts["branches"] += 1
        for target, branch in previous.observe_branch.items():
            model.observe_branch.setdefault(target, branch)
        return ", ".join(f"{v} {k}" for k, v in counts.items() if v)

    @action("Optimise", description="Raytatouille's optimiser; the surfaces update after every iteration")
    def optimise(self, ctx):
        _require_rt()
        system, _ = self._current(ctx)
        tol = ctx.params["tolerance"]
        # the first light source's drawing (Optimise works on its system; ids repeat in the others)
        entity_of = {e["attributes"]["rtt.surface"]: e["id"] for e in self._entities(ctx, None)
                     if "rtt.surface" in e["attributes"]}
        rims = {e["name"]: e["id"] for e in self._entities(ctx, None) if "rtt.rim" in e["attributes"]}
        run = ctx.result_set("Optimisation")
        curve = ctx.curve(run, "Merit function", x_label="iteration", y_label="log10 φ")
        token = rt.CancelToken()

        def redraw(sys_k):
            compiled = self._compile(sys_k)
            for i, face in self._faces(sys_k, compiled, tol):
                sid = compiled.surface_ids[i]
                if sid in entity_of:
                    ctx.replace(entity_of[sid], face.geometry)
            for element in rt.layout.elements(compiled):
                for n, rim in enumerate(rtt_nurbs.rim_faces(compiled, element)):
                    name = f"{element.name} edge" + (f" {n + 1}" if n else "")
                    if name in rims:
                        ctx.replace(rims[name], rim)

        def on_iteration(state):
            if ctx.cancelled():
                raise KeyboardInterrupt  # ends the run like a cancellation (Raytatouille #378)
            ctx.append(curve, state.k, math.log10(max(state.phi, 1e-300)))
            ctx.progress(0.0, f"iteration {state.k}: φ = {state.phi:.4g}")
            redraw(rt.edit.apply_patch(system, state.patch))

        def progress(done, total, stage):
            if ctx.cancelled():
                token.cancel()

        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            result = rt.optim.optimize(system, materials=self.library, cancel=token, progress=progress,
                                       on_iteration=on_iteration)
        redraw(result.system)
        anchor = self._anchor(ctx)
        if self._workflow_system(ctx) is not None:
            # the workflow is the truth (ADR Nachtrag 1): the result goes into its blocks, undone
            # with the run together with the drawing
            self._write_back(ctx, result.system)
            made = self._workflow_system(ctx)
            if made is not None:
                ctx.set_attribute(anchor["id"], "rtt.workflow", made[1])
        else:
            rev = self._new_revision(result.system)
            ctx.set_attribute(anchor["id"], "rtt.revision", rev)  # undone with the run (follows CAD undo)
        phis = np.asarray(result.history.phi)
        phi = float(phis[-1]) if phis.size else float("nan")
        status = str(result.status).split(".")[-1]
        return f"{status} after {result.iterations} iterations, φ = {phi:.4g}"

    @staticmethod
    def _write_back(ctx, system) -> None:
        """A system (e.g. optimised) into the workflow's blocks: each tree node the workflow holds
        takes the values at its location, the source the system's settings – the first light
        source's blocks only (a further source's, `rtt_source`, hold their own system, whose
        locations repeat)."""
        new = json.loads(system.to_json())
        wf = ctx.workflow()

        def entry(location: str):
            node = new
            for part in location.split("/")[1:]:
                node = node[int(part)] if part.isdigit() else node[part]
            out = {k: v for k, v in node.items() if k != "children"}
            if "children" in node:
                out["children"] = []
            return out

        for nd in wf["model"]["nodes"]:
            params = nd.get("params", {})
            if params.get("rtt_source") is not None:
                continue
            for key in ("rtt", "rtt_tree"):
                for location in list(params.get(key, {})):
                    params[key][location] = entry(location)
            if "rtt_system" in params:
                params["rtt_system"] = {k: v for k, v in new.items() if k not in ("root", "paths")}
        ctx.set_workflow(wf)

    @action("Section → group", description="The elements of this section as blocks of a group, each with its "
                                             "data and its part of every traversal (the light stays the same)",
            block_types=("rtt.section",))
    def section_to_group(self, ctx):
        fg, _, execute, io, validate = self._fusion()
        wf = ctx.workflow()
        if not wf.get("model"):
            raise UserError("Section → group needs a node workflow made from a system (Workflow from system).")
        if not hasattr(fg, "section_to_group"):
            raise UserError("Section → group needs a newer RTT-Fusion (section_to_group, W61).")
        block = str(ctx.target.get("block", ""))
        registry, _ = self._registry(fg)
        model = io.model_from_dict(wf["model"], registry)
        where = model
        for gid in ctx.target.get("scope", []):  # the section may lie inside groups
            group = where.groups.get(str(gid))
            if group is None:
                raise UserError(f"The group {gid} is gone – check the workflow and try again.")
            where = group.variants[group.active].model
        if block not in where.nodes:
            raise UserError(f"The block {block} is gone – check the workflow and try again.")
        if where.nodes[block].params.get("rtt_source") is not None and not fusion_at_least((0, 12, 0)):
            # before RTT-Fusion 0.12 (#197) section_to_group put the assembly's tree nodes into the first
            # source and left the inner blocks unmarked: the further system would lose them (#176)
            raise UserError(f"{block} belongs to the further light source {where.nodes[block].params['rtt_source']}: "
                            "Section → group on a further light source needs RTT-Fusion 0.12 or newer "
                            "(Upgrade packages… in the plugin settings).")
        try:
            fg.section_to_group(where, block)
        except ValueError as e:
            raise UserError(f"{block} cannot become a group: {e}") from e
        ctx.set_workflow({**wf, **self._model_workflow(fg, execute, io, validate, model, registry, ctx)})
        inner = where.groups[block].variants[where.groups[block].active].model
        return f"{block}: a group of {len(inner.nodes)} blocks ({', '.join(inner.nodes)}) – double-click opens it"

    @action("Follow the workflow", description="Draw what an edit of the node workflow changed (run by CAD "
                                                 "after every edit)", on_workflow_edit=True)
    def follow_workflow(self, ctx):
        """Quiet: describes the editable data of this plugin's blocks where they are missing or out
        of date (the workflow engine keeps them, ADR 0010) and redraws only when the system the
        workflow makes changed; never fails (an unfinished edit simply waits for the next one)."""
        try:
            self._describe_workflow(ctx)
        except Exception as e:  # noqa: BLE001 - only the dialog's fields
            ctx.log(f"fields not updated: {e}")
        if rt is None or self._workflow_system(ctx) is None:
            return ""
        try:
            self._current(ctx)
        except Exception as e:  # noqa: BLE001 - a half-done edit must not interrupt the user
            ctx.log(f"drawing not updated: {e}")
        return ""

    def _describe_workflow(self, ctx) -> bool:
        """The editable fields of the Raytatouille blocks in the workflow (also inside groups), set
        where they differ – only the fields (ctx.set_block_fields: the other plugins that describe
        their blocks after the same edit are not overwritten); True if a block changed."""
        blocks = []
        for scope, nd in workflow_blocks(ctx.workflow()):
            if str(nd.get("type", "")).startswith("rtt."):
                fields = self._rtt_fields(nd)
                if fields and nd.get("fields") != fields:
                    blocks.append({"block": nd.get("id"), "scope": scope, "fields": fields})
        changed = bool(blocks) and ctx.set_block_fields(blocks) > 0
        return changed

    @action("Update drawing", description="Draw the system of the node workflow now (it is also drawn "
                                            "before every computation when the workflow changed)")
    def update_drawing(self, ctx):
        _require_rt()
        if self._workflow_system(ctx) is None:
            raise UserError("No node workflow with a system – Workflow from system makes one.")
        system, _ = self._current(ctx)
        further = [f"{s.name or 'system'} ({source})" for source, s, _ in (self._workflow_systems(ctx) or [])[1:]]
        return f"drawn from the workflow: {system.name or 'system'}" + (
            f"; further light sources: {', '.join(further)}" if further else "")

    @action("Save system", description="Write the system as .rtt.json: the one of the node workflow (an export), "
                                       "else the loaded one with its optimisation")
    def save(self, ctx):
        _require_rt()
        system, _ = self._current(ctx)
        target = ctx.params["save_as"]
        if not target:
            source = self.loaded_from or ctx.params["system"]
            base = source[:-len(".rtt.json")] if source.endswith(".rtt.json") else os.path.splitext(source)[0]
            target = base + ".optimised.rtt.json"
        rt.save(system, target)
        return f"saved {target}"
