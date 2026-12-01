"""White-light interferometry: short-coherence (Linnik, Michelson, Mirau) topography measurement in
the node workflow – evaluation blocks and actions for spectrum, topography, scan and evaluation
(concept KL-Interferometrie, RTT-Fusion docs/konzept-plugin-kl-interferometrie.md; stages
KLI-1 to KLI-3 without "Aufbau anlegen").

The optics stays with RTT-Fusion and the Raytracer plugin, the scan with the workflow engine
(`meta.sweep`); this plugin evaluates the sweep's image stack and edits the workflow.
"""

from __future__ import annotations

import sys
from pathlib import Path

import numpy as np

from nfcad import Param, Plugin, UserError, action

sys.path.insert(0, str(Path(__file__).resolve().parent))

import kli_blocks  # noqa: E402
import kli_setup  # noqa: E402
import kli_signal as ks  # noqa: E402

_SPECTRUM = "Spectrum"
_TOPO = "Topography"
_SCAN = "Scan"
_TOL = "Tolerances"
_TOLERANCE = {
    "block": Param.text("", label="block", description="the block's id in the workflow"),
    "component": Param.choice(list(kli_setup.COMPONENTS), "rx", label="component",
                              description="dx, dy, dz: µm; rx, ry, rz: µrad (in the block's own frame)"),
    "step": Param.number(1.0, min=0.0, decimals=3, label="step (µm, µrad)",
                         description="the sweep goes to ± this value (small, but well above numerical noise)"),
    "uncertainty": Param.number(1.0, min=0.0, decimals=3, label="uncertainty (µm, µrad)",
                                description="standard uncertainty of the parameter"),
}


class WhiteLightPlugin(Plugin):
    params = {
        "spectrum": Param.choice(list(ks.SHAPES), "gaussian", label="Spectrum", group=_SPECTRUM,
                                 description="gaussian (e.g. an LED), blackbody (a halogen lamp) or a file"),
        "centre": Param.number(560.0, min=200.0, max=2000.0, decimals=1, unit="nm", label="Centre",
                               group=_SPECTRUM),
        "fwhm": Param.number(120.0, min=1.0, max=1000.0, decimals=1, unit="nm", label="Width (FWHM)",
                             group=_SPECTRUM),
        "temperature": Param.number(3200.0, min=500.0, max=20000.0, decimals=0, unit="K",
                                    label="Temperature (blackbody)", group=_SPECTRUM),
        "spectrum_file": Param.file("", filter="Spectra (*.txt *.csv *.dat)", label="Spectrum file",
                                    group=_SPECTRUM,
                                    description="two columns: wavelength (nm) and relative power"),
        "band_from": Param.number(0.0, min=0.0, decimals=1, unit="nm", label="Band from", group=_SPECTRUM,
                                  description="0: where the spectrum is above 1 % of its peak"),
        "band_to": Param.number(0.0, min=0.0, decimals=1, unit="nm", label="Band to", group=_SPECTRUM),
        "count": Param.integer(15, min=1, max=200, label="Wavelengths", group=_SPECTRUM,
                               description="equidistant in wavenumber; more push the repetition of the "
                                           "correlogram further out (and cost time)"),
        "topography": Param.choice(["plane", "tilt", "bump_and_groove", "step", "file"], "bump_and_groove",
                                   label="Topography", group=_TOPO),
        "height": Param.number(200.0, decimals=1, unit="nm", label="Height", group=_TOPO,
                               description="bump or step"),
        "width": Param.number(8.0, min=0.01, decimals=2, unit="µm", label="Width", group=_TOPO,
                              description="1/e² radius of the bump; the groove is half as wide"),
        "depth": Param.number(100.0, decimals=1, unit="nm", label="Groove depth", group=_TOPO),
        "slope": Param.number(1.0, decimals=3, unit="nm/µm", label="Slope (tilt)", group=_TOPO),
        "size": Param.number(0.0, min=0.0, decimals=2, unit="µm", label="Field", group=_TOPO,
                             description="edge of the grid; 0: the sample's aperture"),
        "points": Param.integer(121, min=3, max=2001, label="Points per edge", group=_TOPO),
        "topography_file": Param.file("", filter="Height maps (*.npy *.txt *.csv)", label="Topography file",
                                      group=_TOPO, description="heights in nm, rows are y"),
        "pitch": Param.number(0.5, min=1e-4, decimals=4, unit="µm", label="Pitch of the file", group=_TOPO),
        "na": Param.number(0.5, min=0.0, max=0.99, decimals=3, label="Illumination NA", group=_SCAN,
                           description="numerical aperture of the illumination at the sample (for the "
                                       "envelope and its repetition)"),
        "samples": Param.number(8.0, min=4.1, max=64.0, decimals=1, label="Samples per fringe", group=_SCAN,
                                description="step = λ_min / this (λ_min/4 is the Nyquist limit)"),
        "sample": Param.text("", label="Sample block", group=_SCAN,
                             description="the block id of the sample; empty: found (the scanned block, or the "
                                         "grating / the mirror with a topography when the reference is scanned)"),
        "reference": Param.text("", label="Reference block", group=_SCAN,
                                description="the block id of the reference mirror; empty: the plain mirror besides "
                                            "the sample"),
        "tolerances": Param.table(_TOLERANCE, [
            {"block": "Referenzspiegel", "component": "rx", "step": 20.0, "uncertainty": 10.0},
            {"block": "Objektiv_B", "component": "dz", "step": 1.0, "uncertainty": 0.5},
        ], label="Tolerances", group=_TOL,
            description="optical tolerances for Compute sensitivities: a block of the workflow, the "
                        "component of its pose, the step of the sweep and the standard uncertainty"),
    }

    def __init__(self) -> None:
        self._provider = None

    # ------------------------------------------------------------------ blocks
    def _block_provider(self):
        if self._provider is None:
            self._provider = kli_blocks.provider()
        return self._provider

    def blocks(self) -> list:
        provider = self._block_provider()
        return provider.catalogue() if provider is not None else []

    def evaluate_block(self, request: dict) -> dict:
        provider = self._block_provider()
        if provider is None:
            return {"ok": False, "error": "the white-light blocks need RTT-Fusion with height maps "
                                          "(graph.heightmap, after 0.6.1)"}
        return provider.handle(request)

    # ------------------------------------------------------------------ helpers
    @staticmethod
    def _workflow(ctx):
        wf = ctx.workflow()
        try:
            return wf, kli_setup.model_of(wf)
        except kli_setup.SetupError as e:
            raise UserError(str(e)) from None

    @staticmethod
    def _spectrum(params: dict):
        shape = str(params["spectrum"])
        table = None
        if shape == "file":
            path = str(params.get("spectrum_file") or "").strip()
            if not path:
                raise UserError("Choose the spectrum file (two columns: wavelength in nm, relative power).")
            try:
                table = np.loadtxt(path, delimiter="," if path.lower().endswith(".csv") else None, ndmin=2)
            except (OSError, ValueError) as e:
                raise UserError(f"The spectrum file cannot be read: {e}") from None
        kw = {"centre": float(params["centre"]), "fwhm": float(params["fwhm"]),
              "temperature": float(params["temperature"]), "file_table": table}
        lo, hi = float(params["band_from"]), float(params["band_to"])
        try:
            if not (lo > 0 and hi > lo):
                lo, hi = ks.band_of(shape, **kw)
            return ks.sample_spectrum(shape, int(params["count"]), (lo, hi), **kw)
        except ks.SignalError as e:
            raise UserError(str(e)) from None

    # ------------------------------------------------------------------ actions
    @action("Set spectrum", description="Writes the panel's spectrum into the interferometer's source: "
                                        "wavelengths equidistant in wavenumber with the spectrum as weights")
    def set_spectrum(self, ctx):
        wf, model = self._workflow(ctx)
        lam, weights = self._spectrum(ctx.params)
        try:
            source = kli_setup.source_of(model)
            kli_setup.set_spectrum(source, lam, weights)
        except kli_setup.SetupError as e:
            raise UserError(str(e)) from None
        ctx.set_workflow(wf)
        sigma = 1 / lam
        repeat = 1 / (2 * (sigma.max() - sigma.min()) / max(len(lam) - 1, 1)) / 1000 if len(lam) > 1 else np.inf
        return (f"{len(lam)} wavelengths {lam.min():.0f} … {lam.max():.0f} nm, weights {weights.min():.2f} … "
                f"{weights.max():.2f}; the correlogram repeats after {repeat:.2f} µm of scan")

    @action("Set topography", description="Puts the panel's topography onto the sample (the block the scan "
                                          "moves) as a grid sag and into the comparison blocks")
    def set_topography(self, ctx):
        wf, model = self._workflow(ctx)
        p = ctx.params
        try:
            sweep = kli_setup.sweep_of(model, ctx.target)
            sample = kli_setup.sample_of(model, sweep, str(p.get("sample") or ""))
            if sample.get("type") != "rtt.mirror":
                raise UserError(f"The sample {sample.get('name') or sample.get('id')} is no Raytatouille mirror: its "
                                "topography is the block's own (a grating's profile).")
            shape = str(p["topography"])
            size = float(p["size"])
            if shape == "file":
                path = str(p.get("topography_file") or "").strip()
                if not path:
                    raise UserError("Choose the topography file (heights in nm).")
                try:
                    heights = np.load(path) if path.lower().endswith(".npy") else np.loadtxt(
                        path, delimiter="," if path.lower().endswith(".csv") else None, ndmin=2)
                except (OSError, ValueError) as e:
                    raise UserError(f"The topography file cannot be read: {e}") from None
                sag, spacing = kli_setup.topography("file", 0, float(p["pitch"]), file_heights=heights)
            else:
                if size <= 0:
                    r = kli_setup.aperture_radius(sample)
                    if r is None:
                        raise UserError("Give the field (the sample has no circular aperture to take it from).")
                    size = 2 * r * 1000 * 0.96  # a little inside the aperture (µm)
                sag, spacing = kli_setup.topography(shape, int(p["points"]), size, height_nm=float(p["height"]),
                                                    width_um=float(p["width"]), depth_nm=float(p["depth"]),
                                                    slope=float(p["slope"]))
            term = kli_setup.set_grid(sample, -sag, spacing)  # heights towards the light: sag = −height
            compared = kli_setup.set_compare_references(model, term)
        except kli_setup.SetupError as e:
            raise UserError(str(e)) from None
        ctx.set_workflow(wf)
        ny, nx = sag.shape
        edge = (nx - 1) * spacing * 1000
        r = kli_setup.aperture_radius(sample)
        warn = (f"; the grid ({edge:.1f} µm) is wider than the sample's aperture ({2 * r * 1000:.1f} µm)"
                if r is not None and edge / 2 > r * 1000 * np.sqrt(2) else "")
        return (f"{sample.get('name') or sample.get('id')}: {nx}×{ny} heights {sag.min() * 1e6:.1f} … "
                f"{sag.max() * 1e6:.1f} nm over {edge:.1f} µm" + (f", {compared} comparison block(s)" if compared
                                                                   else "") + warn)

    @action("Plan scan", description="Sets the scan's positions from the source's spectrum, the illumination "
                                     "NA and the sample's heights; warns where the step or the length is "
                                     "too large")
    def plan_scan(self, ctx):
        wf, model = self._workflow(ctx)
        try:
            sweep = kli_setup.sweep_of(model, ctx.target)
            mode = kli_setup.scan_mode(model, sweep)
            sample = kli_setup.sample_of(model, sweep, str(ctx.params.get("sample") or ""))
            lam, weights = kli_setup.wavelengths_of(kli_setup.source_of(model))
            if kli_setup.grid_term(sample) is None and sample.get("type") != "rtt.mirror":
                h = abs(float(ctx.params["height"]))  # a grating: its depth is the block's – the panel's height
                sag = (-h, h)
            else:
                sag = kli_setup.sag_nm(sample)
            plan = ks.plan_scan(lam, weights, float(ctx.params["na"]), sag,
                                samples_per_fringe=float(ctx.params["samples"]), reference=mode == "reference")
            kli_setup.set_scan(sweep, plan)
        except (kli_setup.SetupError, ks.SignalError) as e:
            raise UserError(str(e)) from None
        ctx.set_workflow(wf)
        for w in plan.warnings:
            ctx.log(f"warning: {w}")
        text = (f"{sweep.get('name') or sweep.get('id')}: {plan.count} positions {plan.start:.3f} … {plan.stop:.3f} µm, "
                f"step {plan.step * 1000:.0f} nm (envelope ±{plan.envelope:.2f} µm, sag {sag[0]:.0f} … "
                f"{sag[1]:.0f} nm)")
        return text + ("; " + "; ".join(plan.warnings) if plan.warnings else "")

    def _add_evaluation(self, ctx, target):
        if not kli_blocks.available():
            raise UserError("The evaluation blocks need RTT-Fusion with height maps (graph.heightmap, after "
                            "0.6.1): Plugins → Settings → Upgrade packages, or update the checkout.")
        wf, model = self._workflow(ctx)
        try:
            sweep = kli_setup.sweep_of(model, target)
            try:
                sample = kli_setup.sample_of(model, sweep, str(ctx.params.get("sample") or ""))
            except kli_setup.SetupError:
                sample = None
            added = kli_setup.add_evaluation(model, sweep, sample, kli_setup.scan_mode(model, sweep))
        except kli_setup.SetupError as e:
            raise UserError(str(e)) from None
        ctx.set_workflow(wf)
        hint = "" if any(a == "Comparison" for a in added) else \
            " (no comparison: the sample has no grid – Set topography adds one)"
        return f"added {', '.join(added)}{hint}; set Magnification in Height map, then Run workflow"

    @action("Add evaluation", description="Adds height map, contrast, correlogram and comparison with their "
                                          "displays behind the interferometer's scan")
    def add_evaluation(self, ctx):
        return self._add_evaluation(ctx, None)

    @action("White-light interferometry: add evaluation", description="Adds the evaluation blocks behind "
                                                                      "this scan", block_types=(kli_setup.SWEEP,))
    def add_evaluation_here(self, ctx):
        return self._add_evaluation(ctx, ctx.target)

    @action("Check scan", description="Checks the scan's step and length against the source's spectrum "
                                      "(Nyquist, repetition of the correlogram)")
    def check_scan(self, ctx):
        _, model = self._workflow(ctx)
        try:
            sweep = kli_setup.sweep_of(model, ctx.target)
            lam, weights = kli_setup.wavelengths_of(kli_setup.source_of(model))
            z = [v * 1000 for v in kli_setup.sweep_values(sweep)]
            warnings = ks.check_scan(z, lam, weights, float(ctx.params["na"]))
        except (kli_setup.SetupError, ks.SignalError) as e:
            raise UserError(str(e)) from None
        for w in warnings:
            ctx.log(f"warning: {w}")
        return "; ".join(warnings) if warnings else f"{len(z)} positions: step and length fit the spectrum"

    @action("Add uncertainty", description="Adds the standard uncertainty of the heights over the field (Monte "
                                           "Carlo of camera, scan and source on the scan's image stack) with a "
                                           "map and a budget behind the scan")
    def add_uncertainty(self, ctx):
        if not kli_blocks.available():
            raise UserError("The uncertainty needs RTT-Fusion with height maps (graph.heightmap, after 0.6.1).")
        wf, model = self._workflow(ctx)
        try:
            sweep = kli_setup.sweep_of(model, ctx.target)
            _, added = kli_setup.add_uncertainty(model, sweep)
        except kli_setup.SetupError as e:
            raise UserError(str(e)) from None
        ctx.set_workflow(wf)
        what = ", ".join(added) if added else "the uncertainty block was there; its evaluation follows the height map"
        return f"{what}; camera, scan and source in the block's parameters, then Run workflow"

    @action("Compute sensitivities", description="Sets up the optical tolerances of the panel: for each a sweep "
                                                 "of the tolerance around the scan, its sensitivity and its "
                                                 "contribution to the uncertainty; Run workflow computes them")
    def compute_sensitivities(self, ctx):
        if not kli_blocks.available():
            raise UserError("The sensitivities need RTT-Fusion with height maps (graph.heightmap, after 0.6.1).")
        wf, model = self._workflow(ctx)
        try:
            rows = kli_setup.tolerance_rows(ctx.params.get("tolerances"))
            if not rows:
                raise UserError("Enter tolerances in the panel (group Tolerances): block, component, step, "
                                "uncertainty.")
            sweep = kli_setup.sweep_of(model, ctx.target)
            added, scans = kli_setup.add_sensitivities(model, sweep, rows)
        except kli_setup.SetupError as e:
            raise UserError(str(e)) from None
        ctx.set_workflow(wf)
        count = len(kli_setup.sweep_values(sweep))
        return (f"{len(rows)} tolerance(s): {', '.join(added)}. Run workflow computes {scans} more scans of "
                f"{count} positions each, then the budget")

    def _switch(self, ctx, to: str) -> str:
        wf, model = self._workflow(ctx)
        try:
            sweep = kli_setup.sweep_of(model, ctx.target)
            sample, target = kli_setup.switch_scan(model, sweep, to, str(ctx.params.get("sample") or ""),
                                                   str(ctx.params.get("reference") or ""))
        except kli_setup.SetupError as e:
            raise UserError(str(e)) from None
        ctx.set_workflow(wf)
        name = target.get("name") or target.get("id")
        return (f"{sweep.get('name') or sweep.get('id')} now moves {name} (sample: {sample.get('name') or sample.get('id')}); "
                "the evaluation blocks know it – Plan scan, then Run workflow")

    @action("Scan the reference mirror", description="The scan moves the reference mirror instead of the sample, as "
                                                     "in the real instrument: the sample stays in focus")
    def scan_reference(self, ctx):
        return self._switch(ctx, "reference")

    @action("Scan the sample", description="The scan moves the sample – also a rigorous one (a grating block: its "
                                           "solution is reused, only the light's path changes); the sample "
                                           "leaves the focus as it does in the instrument")
    def scan_sample(self, ctx):
        return self._switch(ctx, "sample")

