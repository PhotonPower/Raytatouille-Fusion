"""What an action can do in CAD: progress, log, model access, results."""

from __future__ import annotations

import json
import threading
from typing import Any, Sequence

from . import arrays


class Cancelled(Exception):
    """Raised by :meth:`Context.check_cancel` when the user pressed Cancel."""


class UserError(Exception):
    """A problem the user can fix (missing input, wrong file …). CAD shows the message as it is –
    no traceback, the plugin log stays closed. Other exceptions are reported as plugin errors."""


class Context:
    def __init__(self, host, job: int, params: dict, selection: list[int], target: dict | None = None):
        self._host = host
        self.job = job
        self.params = params
        self.selection = selection
        #: the block an action with ``block_types`` was chosen on: {"block": id, "scope": [...]}
        self.target = target or {}
        self._cancel = threading.Event()

    # ---- run control
    def progress(self, value: float, text: str = "") -> None:
        """Progress in [0, 1] with an optional text (status bar)."""
        self._host.send({"type": "progress", "job": self.job, "value": float(value), "text": text})

    def log(self, text: str) -> None:
        self._host.send({"type": "log", "job": self.job, "text": str(text)})

    def cancelled(self) -> bool:
        return self._cancel.is_set()

    def check_cancel(self) -> None:
        if self._cancel.is_set():
            raise Cancelled()

    # ---- model (geometry as in the .nfcad format, docs/file-format.md)
    def entities(self, ids: Sequence[int] | None = None, selection: bool = False) -> list[dict]:
        """Entities with id, name, group, layer, attributes and geometry (dict); "layer_material"
        is the material of the entity's layer (empty: none; missing before CAD 1.4)."""
        args: dict[str, Any] = {"selection": selection}
        if ids is not None:
            args["ids"] = [int(i) for i in ids]
        return self._host.request("model.entities", args)

    def add(self, geometry: dict, name: str = "", attributes: dict | None = None, group: int = 0) -> int:
        """New entity (in the model tree group ``group``, 0 = top level); returns its id."""
        return self._host.request(
            "model.add",
            {"geometry": geometry, "name": name, "attributes": attributes or {}, "group": int(group)},
        )

    def export_step(self, ids: Sequence[int], path: str) -> int:
        """Writes entities (shells, surfaces) as STEP, one named body each (the entity's name), in
        the given order; returns the number written. Units as File → Export."""
        return self._host.request("model.export_step", {"ids": [int(i) for i in ids], "path": str(path)})

    def remove(self, entity: int) -> None:
        """Removes an entity (undone with the run)."""
        self._host.request("model.remove", {"id": int(entity)})

    def groups(self) -> list[dict]:
        """Model tree groups: id, name, parent (0 = top level)."""
        return self._host.request("model.groups", {})

    def add_group(self, name: str, parent: int = 0) -> int:
        return self._host.request("model.add_group", {"name": name, "parent": int(parent)})

    def remove_group(self, group: int) -> None:
        """Removes an empty group (no entities, no sub-groups)."""
        self._host.request("model.remove_group", {"id": int(group)})

    def replace(self, entity: int, geometry: dict) -> None:
        """Replaces the geometry of an entity (live; the whole run is one undo step)."""
        self._host.request("model.replace", {"id": int(entity), "geometry": geometry})

    def set_attribute(self, entity: int, key: str, value: Any) -> None:
        self._host.request("model.set_attribute", {"id": int(entity), "key": key, "value": value})

    # ---- node workflow (RTT-Fusion R16): the graph shown in the node editor
    def workflow(self) -> dict:
        """{"graph": rtt-fusion-graph, "types": [...], "diagnostics": [...]} of the document (may
        be empty); the node editor writes the user's edits into "graph"."""
        return self._host.request("workflow.get", {}) or {}

    def workflow_running(self, node: str) -> None:
        """Marks the block of the node workflow that is computed now ("" : none) in the editor."""
        self._host.send({"type": "notify", "method": "workflow.status", "args": {"node": str(node)}})

    def workflow_state(self, states: dict) -> None:
        """Up to date (True) or out of date (False) per block id – a green tick or a red cross in the
        node editor (results kept across runs)."""
        self._host.send({"type": "notify", "method": "workflow.state",
                         "args": {"states": {str(k): bool(v) for k, v in states.items()}}})

    def set_params(self, values: dict) -> None:
        """Sets parameters of this plugin (e.g. from a configuration file the user loads); the panel
        shows them and the next action gets them. Unknown names are an error."""
        self._host.request("params.set", {"values": dict(values)})
        self.params.update(values)

    def plugin_params(self, plugin: str) -> dict:
        """The parameters another plugin's panel holds in this document (read only): the values set
        there, without that plugin's defaults; {} if none are set. E.g. the workflow engine uses
        the glass catalogues of the Raytracer panel."""
        return dict(self._host.request("params.of", {"plugin": plugin}) or {})

    def block_catalogues(self) -> list:
        """The block types the other plugins provide (ADR 0010): {"provider", "version", "type"}
        per type; for the workflow engine."""
        return list(self._host.request("workflow.blocks", {}) or [])

    def evaluate_block(self, provider: str, request: dict) -> dict:
        """Has the plugin `provider` evaluate one of its blocks (ADR 0010, D3) and returns its
        answer; CAD starts the plugin if needed. For the workflow engine."""
        return dict(self._host.request("workflow.evaluate", {"provider": provider, "request": request}) or {})

    def set_materials(self, materials: Sequence[str | dict]) -> bool:
        """Publishes the materials this plugin resolves – names, or {"name", "kind"} – for the
        choices of *Properties* (an object's material) and *Layers* (a layer's material); replaces
        what it published before. The objects carry the name in the attribute ``material``, else
        their layer's (``"layer_material"`` of :meth:`entities`). False with a CAD before 1.4,
        which has no such choices."""
        items = [m if isinstance(m, dict) else {"name": str(m)} for m in materials]
        try:
            self._host.request("materials.set", {"materials": items})
        except RuntimeError as e:
            if "unknown method" not in str(e):
                raise
            return False
        return True

    def set_workflow(self, workflow: dict) -> None:
        """Replaces the document's node workflow (shown in the node editor)."""
        self._host.request("workflow.set", {"workflow": workflow})

    def set_block_fields(self, blocks: list[dict]) -> int:
        """Sets the fields of blocks' dialogs (JSON pointers into their params, grouped into tabs) in
        the workflow as it is now, nothing else: {"block": id, "scope": [...], "fields": [...]} per
        block, `scope` the groups it lies in as `workflow_blocks` gives them (a group id means its
        active variant; an empty list of fields removes them). Plugins that describe their blocks
        after every edit use this rather than `set_workflow`, which would overwrite what others
        changed meanwhile. Returns how many blocks changed."""
        blocks = list(blocks)
        if not blocks:
            return 0
        try:
            return int(self._host.request("workflow.fields", {"blocks": blocks}) or 0)
        except RuntimeError as e:  # an older CAD: the whole workflow, as before
            if "unknown method" not in str(e):
                raise
        wf = self.workflow()  # the scopes as workflow_blocks gives them

        def where(block, scope) -> str:
            return json.dumps([str(block), scope], sort_keys=True, default=str)

        at = {where(n.get("id"), scope): n for scope, n in workflow_blocks(wf)}
        changed = 0
        for b in blocks:
            node = at.get(where(b.get("block"), list(b.get("scope") or [])))
            if node is not None and node.get("fields") != b.get("fields"):
                node["fields"] = b.get("fields")
                changed += 1
        if changed:
            self.set_workflow(wf)
        return changed

    # ---- results (docs/plugins.md, section 3a)
    def result_set(self, name: str) -> int:
        return self._host.request("results.create_set", {"name": name})

    def lines(self, result_set: int, name: str, points, starts=None, values=None, *,
              colormap: str = "viridis", unit: str = "", on_top: bool = True,
              value_range: tuple[float, float] | None = None, key: str = "", binding: dict | None = None) -> int:
        """Polylines: points (n, 3) or flat; starts = first point of each polyline (+ total).
        With `key` the drawing replaces the earlier ones with this key (their line items are
        removed, a result set left empty with them) – e.g. a camera drawn again after its
        parameters changed.

        The user can select the drawing of a run in the views and move, rotate or delete it.
        `binding` ties it to parameters of this plugin, which moving it then writes:
        ``{"points": {param: [x, y, z]}}`` – point parameters as drawn, moved with it – and
        ``{"view": {"forward": [..], "up": [..], "up_param": name, "roll_param": name,
        "choices": {label: [x, y, z]}, "order": [label, ...]}}`` – a camera's orientation as
        drawn (unit vectors): the moved camera's up becomes the choice of `up_param` that needs
        the least turn about the view direction plus that turn in degrees in `roll_param`
        (right-handed about the view direction). docs/plugin-api.md, "Drawings bound to
        parameters"."""
        args: dict[str, Any] = {"set": result_set, "name": name, "points": arrays.write(points, "f4"),
                                "colormap": colormap, "unit": unit, "on_top": on_top}
        if key:
            args["key"] = key
        if binding:
            args["binding"] = binding
        if starts is not None:
            args["starts"] = arrays.write(starts, "u4")
        if values is not None:
            args["values"] = arrays.write(values, "f4")
        if value_range is not None:
            args["range"] = [float(value_range[0]), float(value_range[1])]
        return self._host.request("results.lines", args)

    def field(self, result_set: int, name: str, entity: int, values, width: int, height: int, *,
              face: int = 0, colormap: str = "inferno", unit: str = "",
              value_range: tuple[float, float] | None = None) -> int:
        """Scalar grid over the face's normalised (u, v): values[j * width + i] at (u_i, v_j)."""
        args: dict[str, Any] = {"set": result_set, "name": name, "entity": int(entity), "face": face,
                                "width": int(width), "height": int(height),
                                "values": arrays.write(values, "f4"), "colormap": colormap, "unit": unit}
        if value_range is not None:
            args["range"] = [float(value_range[0]), float(value_range[1])]
        return self._host.request("results.field", args)

    def image(self, result_set: int, name: str, values, width: int, height: int, *,
              extent: tuple[float, float, float, float] | None = None, x_label: str = "x / mm",
              y_label: str = "y / mm", colormap: str = "inferno", unit: str = "",
              value_range: tuple[float, float] | None = None, description: str = "", key: str = "",
              rgb=None, stamp: str = "") -> int:
        """A 2D image in the *Image* dock (e.g. a camera image): values[j * width + i], row 0 at
        y0; extent = (x0, x1, y0, y1) of the grid (cell edges), e.g. in mm. With `rgb` – red,
        green, blue in 0 … 1 for every pixel (height, width, 3), the colours as the screen shows
        them (sRGB) – it is a colour image: shown as it is, without colour map and scale;
        `values` is then the number read out under the cursor."""
        args: dict[str, Any] = {"set": result_set, "name": name, "width": int(width), "height": int(height),
                                "values": arrays.write(values, "f4"), "x_label": x_label, "y_label": y_label,
                                "colormap": colormap, "unit": unit, "description": description}
        if extent is not None:
            args["extent"] = [float(v) for v in extent]
        if value_range is not None:
            args["range"] = [float(value_range[0]), float(value_range[1])]
        if key:
            args["key"] = key
        if stamp:
            args["stamp"] = stamp
        if rgb is not None:
            args["rgb"] = arrays.write(rgb, "f4")
            if args["rgb"]["count"] != 3 * int(width) * int(height):
                raise ValueError("image: rgb needs three values per pixel")
        return self._host.request("results.image", args)

    def curve(self, result_set: int, name: str, x=(), y=(), *, x_label: str = "", y_label: str = "",
              key: str = "", stamp: str = "") -> int:
        """A curve in the *Plot* dock; `key` ties it to a display window (e.g. "workflow:<block>")."""
        args = {"set": result_set, "name": name, "x": [float(v) for v in x], "y": [float(v) for v in y],
                "x_label": x_label, "y_label": y_label}
        if key:
            args["key"] = key
        if stamp:
            args["stamp"] = stamp
        return self._host.request("results.curve", args)

    def table(self, result_set: int, name: str, columns, rows, *, key: str = "", stamp: str = "") -> int:
        """A table in the *Table* dock (e.g. the diffraction orders): column heads and rows; cells
        as text – numbers are written with up to 10 significant digits (format them yourself
        for other precision)."""
        def text(v: Any) -> str:
            return f"{v:.10g}" if isinstance(v, float) else str(v)

        args: dict[str, Any] = {"set": result_set, "name": name, "columns": [str(c) for c in columns],
                                "rows": [[text(v) for v in row] for row in rows]}
        if key:
            args["key"] = key
        if stamp:
            args["stamp"] = stamp
        return self._host.request("results.table", args)

    def bars(self, result_set: int, name: str, labels, values, *, y_label: str = "", key: str = "",
             stamp: str = "") -> int:
        """A bar chart in the *Plot* dock (e.g. the efficiency per order): one bar per label."""
        args: dict[str, Any] = {"set": result_set, "name": name, "labels": [str(v) for v in labels],
                                "values": [float(v) for v in values], "y_label": y_label}
        if key:
            args["key"] = key
        if stamp:
            args["stamp"] = stamp
        return self._host.request("results.bars", args)

    def drawn(self) -> set[str]:
        """The keys of the line drawings shown in the views now (visible run and item), e.g. to
        redraw a preview only when the user still shows it. Empty with a CAD before 1.4."""
        try:
            return {str(k) for k in self._host.request("results.drawn", {}) or []}
        except RuntimeError as e:
            if "unknown method" not in str(e):
                raise
            return set()

    def result_stamps(self) -> dict:
        """Fingerprint (`stamp`) of the newest keyed result per key – also of results the document
        kept from an earlier session: {key: stamp}. A producer compares it with the fingerprint
        of what it would compute now and need not compute an unchanged result again."""
        return dict(self._host.request("results.stamps", {}) or {})

    def append(self, curve: int, x: float, y: float) -> None:
        self._host.send({"type": "notify", "method": "results.append",
                         "args": {"item": int(curve), "x": float(x), "y": float(y)}})


def workflow_blocks(workflow: dict):
    """Every block of a node workflow's model, also inside groups (every variant): (scope, node)
    with `scope` the groups around it as [{"group": id, "variant": name}, ...] – the address
    `Context.set_block_fields` takes."""

    def walk(nodes, scope):
        for node in nodes or []:
            yield scope, node
            variants = node.get("variants") or {}
            for name, body in variants.items() if isinstance(variants, dict) else enumerate(variants):
                yield from walk((body or {}).get("nodes"), [*scope, {"group": node.get("id"), "variant": name}])

    yield from walk(((workflow or {}).get("model") or {}).get("nodes"), [])
