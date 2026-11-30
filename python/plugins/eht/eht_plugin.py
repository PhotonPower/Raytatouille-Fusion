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
import eht_engine  # noqa: E402
import eht_model as em  # noqa: E402
import eht_setup  # noqa: E402
import eht_signal as es  # noqa: E402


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
        "example": Param.choice(["gold_bars", "silitec"], "gold_bars", label="Sample of Set up EHT",
                                description="the paper's gold grating on quartz (Section 6) or its Silitec surface: "
                                            "silicon in aluminium with oxides of varying thickness (Section 7)"),
        "linnik": Param.file("", filter="Raytatouille systems (*.rtt.json *.json)", label="Linnik system",
                             group="Engine", description="for Set up EHT on a Linnik: a Köhler Linnik (illumination "
                                                         "from a field stop, sample mirror, tube lens, camera)"),
        "catalogs": Param.files([], filter="Glass catalogues (*.agf)", label="Glass catalogues", group="Engine",
                                description="empty: the .agf next to the system"),
        "objective": Param.file("", filter="Raytatouille systems (*.rtt.json *.json)", label="Objective (for V)",
                                group="Engine", description="optional: V of the objectives from their Jones pupil "
                                                            "(else calibration none)"),
        "spectrum_samples": Param.integer(5, min=1, max=21, label="Wavelengths", group="Engine"),
        "source_rings": Param.integer(1, min=0, max=4, label="Source rings", group="Engine",
                                      description="rings of field points around the oblique centre (6 per ring)"),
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
            wf, added = eht_setup.set_up(ctx.workflow(), instrument, str(p["normal"]), str(p["example"]))
        except eht_setup.SetupError as e:
            raise UserError(str(e)) from None
        ctx.set_workflow(wf)
        return f"added {', '.join(added)}; Run workflow computes the two scans in seconds"

    @action("Set up EHT on a Linnik", description="Replaces the workflow by the panel's Linnik system made an EHT: "
                                                  "oblique Köhler illumination at φ0, a polariser in front of the "
                                                  "tube lens turned by a sweep (p, s) around the z-scan of the "
                                                  "sample, and the evaluation – rigorous ray optics with "
                                                  "polarisation through the real objectives (minutes)")
    def set_up_linnik(self, ctx):
        import json
        from pathlib import Path

        import numpy as np

        p = ctx.params
        path = str(p.get("linnik") or "").strip()
        if not path:
            raise UserError("Choose the Linnik system in the panel (group Engine).")
        try:
            system = json.loads(Path(path).read_text(encoding="utf-8"))
        except (OSError, ValueError) as e:
            raise UserError(f"The Linnik system cannot be read: {e}") from None
        catalogs = [str(c) for c in p.get("catalogs") or []] or eht_engine.catalogs_next_to(path)
        ins = em.Instrument(angle_deg=float(p["angle"]), wavelength_nm=float(p["wavelength"]),
                            bandwidth_nm=float(p["bandwidth"]), source_radius=float(p["source_radius"]), na=float(p["na"]),
                            wavelengths=int(p["spectrum_samples"]), directions=int(p["source_rings"]))
        try:
            scale = eht_engine.incidence_scale(system, catalogs, ins.wavelength_nm / 1000)
            eht = eht_engine.eht_system(system, ins, scale, int(p["source_rings"]))
            flat = em.uniform(em.Region("plane", "quartz"), 4, 1.0)
            z = eht_blocks.z_positions({}, ins, flat)
            params = {"calibration": "none", "angle": ins.angle_deg, "wavelength": ins.wavelength_nm}
            objective = str(p.get("objective") or "").strip()
            if objective:
                ins.per_direction = em.objective_factors(objective, ins)
                v = es.instrument_v(ins)
                params.update(calibration="given", v_abs=abs(v), v_arg=float(np.degrees(np.angle(v))))
            doc = eht_engine.eht_workflow(eht, catalogs, z, params)
        except (eht_engine.EngineError, em.ModelError) as e:
            raise UserError(str(e)) from None
        ctx.set_workflow(doc)
        fields = len(eht["fields"]["points"])
        return (f"EHT on {Path(path).name}: φ0 {ins.angle_deg:g}° (source at {eht['fields']['points'][0]['x']:.3f}°, "
                f"scale {scale:.1f}), {fields} source points × {len(eht['wavelengths'])} wavelengths, {len(z)} z "
                f"positions × p, s; calibration {params['calibration']} – Run workflow (Edit → Undo restores the "
                "previous workflow)")

