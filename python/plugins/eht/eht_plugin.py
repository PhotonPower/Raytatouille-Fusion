"""Ellipso-height topometry (EHT, K. Leonhardt, Optik 121 (2010) 623–632): Ψ, Δ and the height
corrected for the materials, from p and s z-scans under oblique illumination."""

from __future__ import annotations

import sys
from pathlib import Path

from nfcad import Param, Plugin, UserError, action

_HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(_HERE))
sys.path.insert(0, str(_HERE.parent / "kli"))  # the white-light evaluation of the height

import eht_blocks  # noqa: E402
import eht_model as em  # noqa: E402
import eht_setup  # noqa: E402


class EhtPlugin(Plugin):
    params = {
        "angle": Param.number(47.5, min=0.0, max=80.0, decimals=2, unit="°", label="Angle of incidence φ0"),
        "wavelength": Param.number(455.0, min=100.0, decimals=1, unit="nm", label="Wavelength"),
        "bandwidth": Param.number(20.0, min=0.0, decimals=1, unit="nm", label="Bandwidth (FWHM)"),
        "source_radius": Param.number(0.08, min=0.0, max=0.5, decimals=3, label="Source radius (D_c/2f)",
                                      description="with the oblique incidence it narrows the envelope (spatial "
                                                  "coherence)"),
        "na": Param.number(0.95, min=0.01, max=0.99, decimals=3, label="NA"),
        "normal": Param.choice(sorted(em.MATERIALS), "quartz", label="Calibration normal"),
    }

    def __init__(self) -> None:
        self._provider = None

    def _block_provider(self):
        if self._provider is None:
            self._provider = eht_blocks.provider()
        return self._provider

    def blocks(self) -> list:
        provider = self._block_provider()
        return provider.catalogue() if provider is not None else []

    def evaluate_block(self, request: dict) -> dict:
        provider = self._block_provider()
        if provider is None:
            return {"ok": False, "error": "the EHT blocks need RTT-Fusion with height maps (after 0.6.1)"}
        return provider.handle(request)

    @action("Set up EHT", description="Adds the paper's gold grating on quartz glass under oblique illumination, "
                                      "a calibration normal, the evaluation (Ψ, Δ, heights, materials) and the "
                                      "displays to the workflow")
    def set_up(self, ctx):
        if not eht_blocks.available():
            raise UserError("The EHT blocks need RTT-Fusion with height maps (graph.heightmap, after 0.6.1).")
        p = ctx.params
        instrument = {"angle": float(p["angle"]), "wavelength": float(p["wavelength"]),
                      "bandwidth": float(p["bandwidth"]), "source_radius": float(p["source_radius"]),
                      "na": float(p["na"])}
        try:
            wf, added = eht_setup.set_up(ctx.workflow(), instrument, str(p["normal"]))
        except eht_setup.SetupError as e:
            raise UserError(str(e)) from None
        ctx.set_workflow(wf)
        return f"added {', '.join(added)}; Run workflow computes the two scans in seconds"
