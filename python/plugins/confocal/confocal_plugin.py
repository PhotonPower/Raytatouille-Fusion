"""Confocal microscopy: a point-scanning confocal microscope with a z-scan, built on the objective's
Raytatouille system (e.g. Zeiss 100×/0.95 after DE 103 16 415 A1). See cf_optics for the models."""

from __future__ import annotations

import sys
from pathlib import Path

from nfcad import Param, Plugin, UserError, action

sys.path.insert(0, str(Path(__file__).resolve().parent))

import cf_blocks  # noqa: E402
import cf_setup  # noqa: E402


class ConfocalPlugin(Plugin):
    params = {
        "objective": Param.file("", filter="Raytatouille systems (*.rtt.json *.json)", label="Objective",
                                description="a system that images its object point (the pinhole) into the sample "
                                            "plane, e.g. de10316415_objektiv.rtt.json; glass catalogues (.agf) "
                                            "next to it are loaded"),
        "wavelength": Param.number(0.0, min=0.0, decimals=1, unit="nm", label="Wavelength",
                                   description="0: the system's reference wavelength"),
        "grid": Param.integer(121, min=11, max=401, label="Pupil grid", description="rays per pupil diameter"),
        "line_points": Param.integer(61, min=2, max=2001, label="Points of the ray line",
                                     description="scan points of the line with rays (each about 0.07 s per z position)"),
    }

    def __init__(self) -> None:
        self._provider = None

    def _block_provider(self):
        if self._provider is None:
            self._provider = cf_blocks.provider()
        return self._provider

    def blocks(self) -> list:
        provider = self._block_provider()
        return provider.catalogue() if provider is not None else []

    def evaluate_block(self, request: dict) -> dict:
        provider = self._block_provider()
        if provider is None:
            return {"ok": False, "error": "the confocal blocks need raytatouille and RTT-Fusion with height maps"}
        return provider.handle(request)

    @action("Set up confocal scan", description="Adds the objective of the panel, an area scan (pupil model) and "
                                                "a line scan (rays) of the sample's topography with height maps, "
                                                "comparison and displays to the workflow")
    def set_up(self, ctx):
        if not cf_blocks.available():
            raise UserError("The confocal blocks need raytatouille and RTT-Fusion with height maps "
                            "(graph.heightmap, after 0.6.1).")
        path = str(ctx.params.get("objective") or "").strip()
        if not path:
            raise UserError("Choose the objective in the panel (a Raytatouille system, e.g. "
                            "de10316415_objektiv.rtt.json).")
        try:
            cf_blocks.objective({"file": path, "wavelength": ctx.params["wavelength"], "grid": ctx.params["grid"]})
            wf, notes = cf_setup.set_up(ctx.workflow(), path, float(ctx.params["wavelength"]), int(ctx.params["grid"]),
                                        int(ctx.params["line_points"]))
        except (cf_blocks.BlockError, cf_setup.SetupError) as e:
            raise UserError(str(e)) from None
        ctx.set_workflow(wf)
        return (f"confocal set-up added ({', '.join(notes)}); Run workflow computes the area at once and the "
                f"line with rays in a few minutes")
