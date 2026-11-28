"""Raytracer plugin: Raytatouille systems in Raytatouille Fusion (docs/plugins.md, P6).

* **Load system** – reads a ``.rtt.json``, compiles it with the glass catalogues and draws every
  surface as an exact-placed NURBS face (bridge ``rtt_nurbs``), lenses with their rims, in a
  model tree that follows the rtt node tree (assemblies, elements).
* **Trace rays** – rays along a path as a line set (coloured by wavelength or field) and the
  irradiance on the image surface as a field on its face.
* **Optimise** – Raytatouille's optimiser; the changed surfaces are redrawn after every accepted
  iteration and the merit function grows in the plot dock.
* **Save system** – writes the current (e.g. optimised) system.

The optical system is the source of truth. The CAD geometry is derived from it; every state of
the system the plugin creates gets a revision number, stored as the attribute ``rtt.revision``
of the system's anchor entity – undo / redo in CAD restore that attribute, and the plugin then
continues with the system of that revision.
"""

from __future__ import annotations

import glob
import importlib
import json
import math
import os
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


def rings_for(rays: int) -> int:
    """Hexapolar rings r whose 1 + 3 r (r + 1) rays come closest to `rays` (at least 1 ring)."""
    r = (-3 + np.sqrt(max(9 + 12 * (rays - 1), 0))) / 6
    lo, hi = max(1, int(np.floor(r))), max(1, int(np.ceil(r)))
    count = lambda k: 1 + 3 * k * (k + 1)
    return lo if abs(count(lo) - rays) <= abs(count(hi) - rays) else hi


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
        stored = self._stored_catalogues(ctx, lib)
        if loaded or stored:
            ctx.log("glass catalogues: " + ", ".join([Path(f).name for f in loaded] + stored))
        self.catalogue_paths = loaded  # written into the workflow for the engine (ADR 0010)
        return lib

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

    def _entities(self, ctx) -> list[dict]:
        keys = ("rtt.surface", "rtt.rim", "rtt.block")
        return [e for e in ctx.entities() if any(k in e["attributes"] for k in keys)]

    def _anchor(self, ctx) -> dict | None:
        for e in self._entities(ctx):
            if e["attributes"].get("rtt.anchor"):
                return e
        return None

    def _current(self, ctx):
        """The system to compute with. With a node workflow that holds the system (ADR Nachtrag 1)
        the system the workflow makes – the drawing follows it (redrawn when the workflow changed);
        else the revision CAD shows (follows undo / redo), loaded if needed."""
        made = self._workflow_system(ctx)
        if made is not None:
            system, stamp = made
            anchor = self._anchor(ctx)
            if anchor is None or anchor["attributes"].get("rtt.workflow") != stamp:
                ctx.progress(0.02, "drawing the system of the workflow …")
                self.detector_half = None
                self._draw(ctx, system, self._compile(system), {"rtt.workflow": stamp},
                           (system.name or "workflow") + " (workflow)")
            return system, 0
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

    def _workflow_system(self, ctx):
        """(system, stamp) made from the document's workflow, or None (no workflow with a
        Raytatouille system, or no RTT-Fusion). Kept while the workflow's data stay the same."""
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
                                  for k in ("rtt", "runs", "rtt_system", "rtt_tree", "rtt_paths", "rtt_new")},
                    n.get("variant"), {v: data(b) for v, b in (n.get("variants") or {}).items()},
                    [n.get("params"), n.get("muted")] if n.get("type") == "fusion.actuator" else None,
                    {k: v for k, v in n.get("params", {}).items()  # where a block of another kind lies
                     if k in ("point", "normal", "pose") or k.startswith("pose_")}]
                   for n in body.get("nodes", [])]
            return out + [body.get("branches"), (body.get("meta") or {}).get("branches")]

        stamp = str(abs(hash(json.dumps(data(model), sort_keys=True))))
        cached = getattr(self, "_made", None)
        if cached is not None and cached[1] == stamp:
            return cached
        registry, _ = self._registry(fg)
        made = io.model_from_dict(model, registry)
        self._actuate(ctx, made)
        self._planes = self._block_planes(fg, made, registry)
        d = importer.system_from_model(made)
        if self.library is None:
            self.library = self._library(ctx, ctx.params.get("system") or "")
        try:
            system = rt.System.from_json(json.dumps(d))
        except rt.RaytatouilleError as e:
            raise UserError(f"The system of the node workflow is not valid:\n{e}") from e
        self._made = (system, stamp)
        return self._made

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

    def _draw(self, ctx, system, compiled, anchor_attributes: dict, title: str) -> int:
        """Draws a system (replaces the drawing before): NURBS derived from the exact surfaces
        (exact -> NURBS, never back), in groups after the model tree. Returns the surface count."""
        # remove the previous drawing (entities, then its groups, innermost first)
        for e in self._entities(ctx):
            ctx.remove(e["id"])
        groups = ctx.groups()
        tops = [g["id"] for g in groups if g["parent"] == 0 and g["name"].startswith(TOP_GROUP_PREFIX)]
        doomed, frontier = [], tops
        while frontier:
            doomed += frontier
            frontier = [g["id"] for g in groups if g["parent"] in frontier]
        for gid in reversed(doomed):
            ctx.remove_group(gid)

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
                          "rtt.shape": L.shape, "rtt.nurbs_error_mm": float(f"{face.max_error:.3g}")}
            if k == 0:
                attributes.update({"rtt.anchor": True, **anchor_attributes})
            ctx.add(face.geometry, L.id, attributes, group=group_for(element_location))
            if face.max_error > tol:
                coarse.append(f"{L.id} ({face.max_error:.1e} mm)")
        for element in rt.layout.elements(compiled):
            location = locations[element.first_surface].rsplit("/surfaces/", 1)[0]
            for n, rim in enumerate(rtt_nurbs.rim_faces(compiled, element)):
                ctx.add(rim, f"{element.name} edge" + (f" {n + 1}" if n else ""),
                        {"rtt.rim": element.name}, group=group_for(location))
        if "rtt.workflow" in anchor_attributes:
            self._draw_block_planes(ctx, layouts, top)
        if coarse:
            ctx.log("drawn with more than the tolerance (non-smooth shapes such as the axicon tip): "
                    + ", ".join(coarse))
        return len(layouts)

    def _draw_block_planes(self, ctx, layouts, top: int) -> None:
        """The planes of the workflow's blocks without a Raytatouille surface (`_block_planes`) as
        discs, as large as the aperture of the nearest drawn surface (the stack on a grating's
        substrate: the grating's), in a group of their own."""
        planes = getattr(self, "_planes", [])
        if not planes:
            return
        group = ctx.add_group("Blocks of the workflow", top)
        for name, point, normal in planes:
            near = min(layouts, key=lambda L: float(np.linalg.norm(np.asarray(L.translation) - point)), default=None)
            radius = 5.0
            if near is not None and near.aperture is not None:
                a = near.aperture[1]
                radius = float(a.get("radius") or max(a.get("half_width_x", 0), a.get("half_width_y", 0),
                                                       a.get("semi_axis_x", 0), a.get("semi_axis_y", 0)) or 5.0)
            ctx.add(rtt_nurbs.plane_disc(point, normal, radius, name), name,
                    {"rtt.block": name, "rtt.kind": "block plane"}, group=group)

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
        system, rev = self._current(ctx)
        compiled = self._compile(system)
        p = ctx.params
        names = list(compiled.path_names)
        wanted = [n.strip() for n in p["path"].split(",") if n.strip()]
        if len(wanted) > 1:
            raise UserError("Rays for the Path Tracer: choose one path (parameter Paths) – the light that leaves it")
        path = wanted[0] if wanted else (names[0] if names else 0)
        if wanted and path not in names:
            raise UserError(f"Unknown path {path}. Paths of this system: {', '.join(names)}")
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
        system, rev = self._current(ctx)
        compiled = self._compile(system)
        p = ctx.params
        names = list(compiled.path_names)
        wanted = [n.strip() for n in p["path"].split(",") if n.strip()]
        wanted = [f"{n} (aim)" if n not in names and f"{n} (aim)" in names else n for n in wanted]  # a branch
        unknown = [n for n in wanted if n not in names]
        if unknown:
            raise UserError(f"Unknown path {', '.join(unknown)}. Paths of this system: {', '.join(names)}")
        paths = wanted or names or [0]  # empty: every path
        fields = None if p["fields"] == 0 else [p["fields"] - 1]
        wls = range(len(compiled.wavelengths_um)) if p["wavelengths"] == "all" else [None]
        self._warn_inactive(ctx)
        if any(str(n).endswith(" (aim)") for n in paths):  # a branch through a grating (another kind of block)
            return self._trace_workflow(ctx, compiled, [str(n).removesuffix(" (aim)") for n in paths])

        run = ctx.result_set(f"Trace {Path(self.loaded_from or 'system').name.split('.')[0]}")
        summary, failed = [], []
        irradiance: dict[int, dict] = {}  # last surface -> accumulated grid of every path ending there
        for k, path in enumerate(paths):
            ctx.check_cancel()
            label = path if isinstance(path, str) else "path"
            try:
                n_ok, n_total, last = self._draw_rays(ctx, system, compiled, run, path, label, k, fields, wls)
                summary.append(f"{label}: {n_ok}/{n_total}")
                if p["irradiance"]:
                    self._irradiance(ctx, system, compiled, path, fields, wls, last, irradiance,
                                     rings=rings_for(p["irradiance_rays"]), pixels=p["grid"])
            except UserError as e:
                if len(paths) == 1:
                    raise
                failed.append(label)
                ctx.log(f"path {label}: {e}")
        fields_on = []
        for acc in irradiance.values():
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

    def _trace_workflow(self, ctx, compiled, branches: list[str]) -> str:
        """Trace rays where a branch of the node workflow passes blocks of other kinds (a FourierGrating
        grating or stack, an hp-FEM grating): the Raytatouille system ends in front of them (an "(aim)"
        path), so the workflow is computed with rays only (RTT-Fusion graph.ray_paths) – the
        Raytatouille blocks here, the others by their plugins where this process cannot – and the rays
        are drawn through it, every order of a grating that is not too weak (Weakest order drawn)."""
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
        wl = None
        if p["wavelengths"] != "all":
            wl = float(compiled.wavelengths_um[compiled.reference_wavelength])
        sets = workflow_lines(found, p["colour_by"], None if p["fields"] == 0 else p["fields"] - 1, wl, branches)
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

    def _draw_rays(self, ctx, system, compiled, run, path, label, index, fields, wls):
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
            ranges = (1.0, float(max(len(compiled.path_names), 2))) if p["colour_by"] == "path" else None
            ctx.lines(run, f"Rays {label}", np.concatenate(points), np.asarray(starts), np.concatenate(values),
                      unit=unit, colormap=colormap, value_range=ranges)
        return n_ok, n_total, last_surface

    def _irradiance(self, ctx, system, compiled, path, fields, wls, last_surface, acc: dict, *, rings: int,
                    pixels: int, progress_span: tuple[float, float] = (0.0, 1.0)) -> None:
        """Irradiance of one path on its last surface (Raytatouille #379, rt.analysis.irradiance_map)
        over the parameter domain of the drawn face, added to `acc` (paths ending on the same
        surface add up – incoherently)."""
        if not hasattr(rt.analysis, "irradiance_map"):
            raise UserError("The irradiance needs a newer Raytatouille (rt.analysis.irradiance_map, #379).")
        p = ctx.params
        det = self._detector_index(compiled) if last_surface is None else last_surface
        L = rt.layout.surfaces(compiled)[det]
        entity = next((e for e in self._entities(ctx) if e["attributes"].get("rtt.surface") == L.id), None)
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
        entry = acc.setdefault(det, {"surface": L.id, "entity": entity["id"], "nx": nx, "ny": ny, "extent": extent,
                                     "grid": np.zeros((ny, nx)), "paths": [], "rays": 0})
        entry["paths"].append(str(path))
        lost = {"outside the grid": 0, "vignetted": 0, "not reached": 0}
        token = rt.CancelToken()

        wls = list(wls)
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
        system, _ = self._current(ctx)
        compiled = self._compile(system)
        p = ctx.params
        names = list(compiled.path_names)
        wanted = [n.strip() for n in p["path"].split(",") if n.strip()]
        unknown = [n for n in wanted if n not in names]
        if unknown:
            raise UserError(f"Unknown path {', '.join(unknown)}. Paths of this system: {', '.join(names)}")
        paths = wanted or names or [0]
        fields = None if p["fields"] == 0 else [p["fields"] - 1]
        wls = range(len(compiled.wavelengths_um)) if p["wavelengths"] == "all" else [None]
        n_fields = compiled.field_count if fields is None else 1
        rings = rings_for(p["camera_rays"])
        self._warn_inactive(ctx)
        run = ctx.result_set(f"Camera image {Path(self.loaded_from or 'system').name.split('.')[0]}")
        acc: dict[int, dict] = {}
        failed = []
        for k, path in enumerate(paths):
            ctx.check_cancel()
            try:
                last = self._last_surface(system, compiled, path)
                self._irradiance(ctx, system, compiled, path, fields, wls, last, acc, rings=rings,
                                 pixels=p["camera_pixels"], progress_span=(k / len(paths), (k + 1) / len(paths)))
            except UserError as e:
                if len(paths) == 1:
                    raise
                failed.append(str(path))
                ctx.log(f"path {path}: {e}")
        if not acc:
            raise UserError("No camera image: none of the paths ends on a drawn plane surface.")
        made = []
        for entry in acc.values():
            grid = entry["grid"]
            values = grid.reshape(-1)
            peak = float(grid.max()) if grid.size else 0.0
            x0, x1, y0, y1 = entry["extent"]
            description = (f"{entry['surface']}: {entry['rays']:,} rays ({', '.join(entry['paths'])}; "
                           f"{n_fields} field(s), {len(list(wls))} wavelength(s)), {entry['nx']}×{entry['ny']} px, "
                           f"pixel {(x1 - x0) / entry['nx'] * 1000:.3g} µm")
            ctx.image(run, f"Camera image {entry['surface']}", values, entry["nx"], entry["ny"],
                      extent=entry["extent"], unit="W/mm² (rel.)", description=description)
            if p["camera_on_surface"]:
                ctx.field(run, f"Irradiance {entry['surface']}", entry["entity"], values, entry["nx"], entry["ny"],
                          unit="W/mm² (rel.)")
            made.append(f"{entry['surface']} (peak {peak:.3g})")
        message = f"camera image on {', '.join(made)} from {sum(e['rays'] for e in acc.values()):,} rays"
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
        kept = self._keep_model_edits(fg, io, model, ctx.workflow(), registry)
        wf = self._model_workflow(fg, execute, io, validate, model, registry, ctx)
        ctx.set_workflow(wf)
        return (f"workflow: {len(model.nodes)} blocks, {len(model.connections)} connections, "
                f"{len(model.branches)} branches" + (f"; kept {kept}" if kept else ""))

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
            if node.type_id == "rtt.source" and "rtt_system" in node.params:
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
        entity_of = {e["attributes"]["rtt.surface"]: e["id"] for e in self._entities(ctx)
                     if "rtt.surface" in e["attributes"]}
        rims = {e["name"]: e["id"] for e in self._entities(ctx) if "rtt.rim" in e["attributes"]}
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
        takes the values at its location, the source the system's settings."""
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
        return f"drawn from the workflow: {system.name or 'system'}"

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
