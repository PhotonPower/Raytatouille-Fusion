"""Blocks of the EHT plugin for the node workflow:

- `eht.scan`: the two z-scans (p, s) of a sample under oblique illumination, by the local model
  (`eht_model`) → `scans` (a `meta.MetaResult` over the polariser, 0° p and 90° s, of the two scans
  – the shape a sweep of the polariser around a z-scan gives), `topography` (`height_map`) and
  `setup` (instrument and region models, for the evaluation),
- `eht.evaluate`: the scans → Ψ and Δ maps (images in degrees), the height H as measured and the
  corrected height h (`height_map`), the material map and the Ψ–Δ diagram (a density image); the
  instrument constant V from a calibration scan of a normal, from the model, or none.
"""

from __future__ import annotations

import hashlib
import json

import numpy as np

import eht_model as em
import eht_signal as es

SCAN = "eht.scan"
EVALUATE = "eht.evaluate"
TYPES = (SCAN, EVALUATE)
SAMPLES = ("gold_bars", "uniform")


class BlockError(ValueError):
    """A block that cannot be evaluated, with a message for the user."""


def available() -> bool:
    try:
        from rtt_fusion.graph.heightmap import HeightMap  # noqa: F401
    except ImportError:
        return False
    return True


def _first(value):
    if isinstance(value, list):
        return value[0] if value else None
    return value


def layers_of(text: str) -> list[tuple[str, float]]:
    """"gold 180, titanium 5" → [("gold", 180.0), ("titanium", 5.0)] (top first, nm)."""
    out = []
    for part in str(text or "").split(","):
        bits = part.split()
        if not bits:
            continue
        if len(bits) != 2:
            raise BlockError(f"layer {part.strip()!r}: give the material and its thickness in nm")
        try:
            out.append((bits[0], float(bits[1])))
        except ValueError:
            raise BlockError(f"layer {part.strip()!r}: the thickness is no number") from None
    return out


def instrument_of(params: dict) -> em.Instrument:
    amp = float(params.get("dp_amplitude", 1.0))
    phase = np.radians(float(params.get("dp_phase", 0.0)))
    return em.Instrument(angle_deg=float(params.get("angle", 47.5)), wavelength_nm=float(params.get("wavelength", 455.0)),
                         bandwidth_nm=float(params.get("bandwidth", 20.0)),
                         source_radius=float(params.get("source_radius", 0.08)), na=float(params.get("na", 0.95)),
                         wavelengths=int(params.get("wavelengths", 9)), directions=int(params.get("rings", 6)),
                         d_p=amp * np.exp(1j * phase), d_s=1.0)


def sample_of(params: dict) -> em.Sample:
    kind = str(params.get("sample", "gold_bars"))
    try:
        if kind == "gold_bars":
            return em.gold_bars(int(params.get("points", 128)), float(params.get("field", 56.0)),
                                float(params.get("period", 32.0)), float(params.get("width", 16.0)),
                                float(params.get("gold", 180.0)), float(params.get("titanium", 5.0)),
                                float(params.get("roughness", 0.0)), float(params.get("correlation", 1.0)),
                                int(params.get("seed", 1)))
        if kind == "uniform":
            region = em.Region(str(params.get("substrate", "quartz")), str(params.get("substrate", "quartz")),
                               layers_of(params.get("layers", "")), 0.0)
            region.stack()  # the materials exist
            return em.uniform(region, int(params.get("points", 32)), float(params.get("field", 10.0)))
    except em.ModelError as e:
        raise BlockError(str(e)) from None
    raise BlockError(f"sample {kind!r}: one of {', '.join(SAMPLES)}")


def z_positions(params: dict, instrument: em.Instrument, sample: em.Sample) -> np.ndarray:
    """The scan (nm): step (0: λ/(8 cos φ0)), range heights ± margin (0: four envelope widths,
    estimated from the spectrum and the source's spread)."""
    lam = instrument.wavelength_nm
    c = np.cos(np.radians(instrument.angle_deg))
    step = float(params.get("step", 0.0)) or lam / (8 * c)
    margin = float(params.get("margin", 0.0))
    if margin <= 0:
        temporal = lam ** 2 / max(instrument.bandwidth_nm, 1e-6) / (2 * c)  # coherence length in z
        spread = instrument.source_radius * np.tan(np.radians(instrument.angle_deg))
        spatial = lam / (2 * max(spread, 1e-9) * c) if spread > 0 else np.inf
        margin = 1.5 * min(temporal, spatial, 20 * lam)
    lo, hi = float(np.min(sample.heights)) - margin, float(np.max(sample.heights)) + margin
    n = int(np.ceil((hi - lo) / step)) + 1
    return lo + np.arange(n) * step


_MEMO: dict[str, object] = {}


def _key(*parts) -> str:
    return hashlib.sha1(json.dumps(parts, sort_keys=True, default=str).encode()).hexdigest()


def scan(params: dict):
    """(scans MetaResult, topography HeightMap, setup dict)."""
    from rtt_fusion.graph.heightmap import HeightMap
    from rtt_fusion.graph.imaging import Image
    from rtt_fusion.graph.meta import MetaResult

    instrument = instrument_of(params)
    sample = sample_of(params)
    z = z_positions(params, instrument, sample)
    if len(z) > 4000:
        raise BlockError(f"{len(z)} scan positions: raise the step or lower the margin")
    ext = sample.extent_mm
    try:
        stacks = {pol: em.scan(sample, instrument, pol, z) for pol in ("p", "s")}
    except em.ModelError as e:
        raise BlockError(str(e)) from None

    def as_scan(frames):
        return MetaResult("sample.dz", [float(v) * 1e-6 for v in z], [Image(f, ext) for f in frames],
                          [float(f[f.shape[0] // 2, f.shape[1] // 2]) for f in frames], "centre")
    scans = MetaResult("polariser", [0.0, 90.0], [as_scan(stacks["p"]), as_scan(stacks["s"])], [0.0, 0.0], "centre")
    topo = HeightMap(sample.heights * 1e-6, ext)
    setup = {"angle": instrument.angle_deg, "wavelength": instrument.wavelength_nm,
             "v_model": [es.instrument_v(instrument).real, es.instrument_v(instrument).imag],
             "regions": [{"name": r.name, "substrate": r.substrate, "layers": [[m, t] for m, t in r.layers],
                          "height": r.height} for r in sample.regions]}
    return scans, topo, setup


def _evaluate_scan(ctx, node, socket, inputs):
    params = dict(node.params)
    key = _key("scan", params)
    if key not in _MEMO:
        if len(_MEMO) > 6:
            _MEMO.pop(next(iter(_MEMO)))
        _MEMO[key] = scan(params)
    scans, topo, setup = _MEMO[key]
    return {"scans": scans, "topography": topo, "setup": setup}[socket]


def _stacks(result, what: str):
    """(z nm, frames p, frames s, extent) of a scans result (polariser 0° and 90° around z-scans)."""
    inner = list(getattr(result, "results", None) or [])
    values = [float(v) for v in getattr(result, "values", [])]
    if len(inner) != 2 or not all(hasattr(r, "results") for r in inner):
        raise BlockError(f"{what}: connect the scans of an eht.scan (or a sweep of the polariser, 0° and 90°, "
                         "around a z-scan)")
    p, s = (inner[0], inner[1]) if values[0] % 180 < 45 else (inner[1], inner[0])
    z = np.asarray(p.values, dtype=float) * 1e6
    if not np.allclose(z, np.asarray(s.values, dtype=float) * 1e6):
        raise BlockError(f"{what}: the p and s scans have different positions")
    fp = np.stack([np.asarray(i.values, dtype=float) for i in p.results])
    fs = np.stack([np.asarray(i.values, dtype=float) for i in s.results])
    order = np.argsort(z)
    return z[order], fp[order], fs[order], tuple(p.results[0].extent)


def evaluate(params: dict, scans, calibration=None, setup: dict | None = None):
    """(Ψ view, Δ view, height HeightMap, raw HeightMap, materials view, diagram view, notes)."""
    from rtt_fusion.graph.display import View
    from rtt_fusion.graph.heightmap import HeightMap
    from rtt_fusion.graph.imaging import Image

    setup = setup or {}
    angle = float(setup.get("angle", params.get("angle", 47.5)))
    lam = float(setup.get("wavelength", params.get("wavelength", 455.0)))
    regions = [em.Region(r["name"], r["substrate"], [(m, float(t)) for m, t in r["layers"]], float(r["height"]))
               for r in setup.get("regions", [])]
    z, fp, fs, ext = _stacks(scans, "Scans")
    mode = str(params.get("calibration", "normal"))
    notes = []
    try:
        if mode == "normal":
            if calibration is None:
                raise BlockError("calibration normal: connect the scans of the normal (an eht.scan of a uniform "
                                 "sample) to Calibration – or choose model or none")
            zc, cp, cs_, _ = _stacks(calibration, "Calibration")
            normal = em.Region("normal", str(params.get("normal", "quartz")), layers_of(params.get("normal_layers", "")))
            stack, sub = normal.stack()
            rp, rs = em.fresnel(stack, sub, np.array([np.cos(np.radians(angle))]), np.array([lam]))
            v = es.calibrate(zc, cp, cs_, es.carrier(angle, lam), complex(rp[0] / rs[0]))
            notes.append(f"V from the normal {params.get('normal', 'quartz')}: |V| {abs(v):.4f}, arg V "
                         f"{np.degrees(np.angle(v)):.2f}°")
        elif mode == "model":
            if "v_model" not in setup:
                raise BlockError("calibration model: connect the setup of the eht.scan")
            v = complex(*setup["v_model"])
        elif mode == "none":
            v = complex(es.RHO_REFERENCE)
        else:
            raise BlockError(f"calibration {mode!r}: normal, model or none")
        res = es.evaluate(z, fp, fs, angle, lam, v, regions or None)
    except (em.ModelError, es.EvaluationError) as e:
        raise BlockError(str(e)) from None
    notes += res.notes
    psi_view = View("image", "ellipsometric angle Ψ", image=Image(res.psi, ext), x_label="x (mm)", y_label="y (mm)",
                    unit="°")
    delta_view = View("image", "ellipsometric angle Δ", image=Image(res.delta, ext), x_label="x (mm)",
                      y_label="y (mm)", unit="°")
    height = HeightMap(res.height * 1e-6, ext, note="corrected for the materials (Eq. 20)" if regions else "")
    raw = HeightMap(res.raw_height * 1e-6, ext)
    mat = np.where(res.material >= 0, res.material.astype(float), np.nan)
    materials = View("image", "materials: " + ", ".join(f"{i} {r.name}" for i, r in enumerate(regions)),
                     image=Image(mat, ext), x_label="x (mm)", y_label="y (mm)", unit="index")
    ok = np.isfinite(res.psi) & np.isfinite(res.delta)
    hist, xe, ye = np.histogram2d(res.delta[ok], res.psi[ok], bins=(180, 90), range=((0, 360), (0, 45)))
    diagram = View("image", "Ψ–Δ diagram (pixels per bin)", image=Image(hist, (0.0, 45.0, 0.0, 360.0)),
                   x_label="Ψ (°)", y_label="Δ (°)", unit="pixels")
    return psi_view, delta_view, height, raw, materials, diagram, notes


_EV: dict[str, object] = {}


def _evaluate_evaluate(ctx, node, socket, inputs):
    params = dict(node.params)
    scans = _first(inputs.get("scans"))
    if scans is None:
        raise BlockError("connect the scans of an eht.scan")
    calibration = _first(inputs.get("calibration"))
    setup = _first(inputs.get("setup")) or {}
    key = _key("ev", params, setup, [float(v) for v in getattr(scans, "values", [])],
               hashlib.sha1(np.ascontiguousarray(scans.results[0].results[0].values).tobytes()).hexdigest(),
               len(scans.results[0].results),
               hashlib.sha1(np.ascontiguousarray(calibration.results[0].results[0].values).tobytes()).hexdigest()
               if calibration is not None else "")
    if key not in _EV:
        if len(_EV) > 6:
            _EV.pop(next(iter(_EV)))
        _EV[key] = evaluate(params, scans, calibration, setup)
        if isinstance(getattr(ctx, "log", None), list):
            ctx.log.extend(f"{node.name or node.id}: {n}" for n in _EV[key][6])
    psi, delta, height, raw, materials, diagram, _ = _EV[key]
    return {"psi": psi, "delta": delta, "height": height, "raw_height": raw, "materials": materials,
            "diagram": diagram}[socket]


def _wrap(f):
    def run(ctx, node, socket, inputs):
        try:
            return f(ctx, node, socket, inputs)
        except (BlockError, em.ModelError, es.EvaluationError) as e:
            raise ValueError(str(e)) from None
    run.representations = frozenset()
    return run


def node_types() -> list:
    from rtt_fusion.graph.model import Category, NodeType, ParamSpec, data_in, data_out

    return [
        NodeType(SCAN, Category.DATA, (data_out("scans", "result", "scans (p, s)"),
                                       data_out("topography", "height_map", "topography"),
                                       data_out("setup", "result", "setup")), (
            ParamSpec("sample", "choice", "gold_bars", options=SAMPLES, label="Sample",
                      description="gold_bars: the paper's gold grating on quartz glass; uniform: one material "
                                  "(e.g. a calibration normal)"),
            ParamSpec("period", "number", 32.0, unit="µm", minimum=0.1, label="Period (bars)"),
            ParamSpec("width", "number", 16.0, unit="µm", minimum=0.01, label="Bar width"),
            ParamSpec("gold", "number", 180.0, unit="nm", minimum=0.0, label="Gold"),
            ParamSpec("titanium", "number", 5.0, unit="nm", minimum=0.0, label="Titanium below the gold"),
            ParamSpec("substrate", "text", "quartz", label="Substrate (uniform)",
                      description="a material: " + ", ".join(sorted(em.MATERIALS))),
            ParamSpec("layers", "text", "", label="Layers (uniform)",
                      description="top first, e.g. 'sio2 3' or 'gold 180, titanium 5' (nm)"),
            ParamSpec("roughness", "number", 0.0, unit="nm", minimum=0.0, label="Roughness (rms)",
                      description="random heights: local slopes tilt the incidence – the clouds in the Ψ–Δ diagram"),
            ParamSpec("correlation", "number", 1.0, unit="µm", minimum=0.01, label="Correlation length"),
            ParamSpec("seed", "integer", 1, label="Seed"),
            ParamSpec("points", "integer", 128, minimum=4, maximum=1024, label="Pixels per edge"),
            ParamSpec("field", "number", 56.0, unit="µm", minimum=0.1, label="Field"),
            ParamSpec("angle", "number", 47.5, unit="°", minimum=0.0, maximum=80.0, label="Angle of incidence φ0"),
            ParamSpec("wavelength", "number", 455.0, unit="nm", minimum=100.0, label="Wavelength (centre)"),
            ParamSpec("bandwidth", "number", 20.0, unit="nm", minimum=0.0, label="Bandwidth (FWHM)",
                      description="temporal coherence; 0: monochromatic"),
            ParamSpec("source_radius", "number", 0.08, minimum=0.0, maximum=0.5, label="Source radius",
                      description="D_c/(2f): radius of the source in the back focal plane, in direction sines – "
                                  "with the oblique incidence it sets the spatial coherence (the envelope narrows)"),
            ParamSpec("na", "number", 0.95, minimum=0.01, maximum=0.99, label="NA"),
            ParamSpec("wavelengths", "integer", 9, minimum=1, maximum=101, label="Spectrum samples"),
            ParamSpec("rings", "integer", 6, minimum=0, maximum=40, label="Source rings"),
            ParamSpec("dp_amplitude", "number", 1.0, minimum=0.0, label="Instrument |d_p/d_s|",
                      description="beam splitter, objectives (the paper's D): p over s"),
            ParamSpec("dp_phase", "number", 0.0, unit="°", label="Instrument arg(d_p/d_s)"),
            ParamSpec("step", "number", 0.0, unit="nm", minimum=0.0, label="z step", description="0: λ/(8 cos φ0)"),
            ParamSpec("margin", "number", 0.0, unit="nm", minimum=0.0, label="z margin",
                      description="0: 1.5 envelope widths (from spectrum and source spread)"),),
            description="EHT: the p and s z-scans of a sample under oblique illumination (local model)"),
        NodeType(EVALUATE, Category.DATA, (data_in("scans", "result", "scans"),
                                           data_in("calibration", "result", "calibration"),
                                           data_in("setup", "result", "setup"),
                                           data_out("psi", "result", "Ψ"), data_out("delta", "result", "Δ"),
                                           data_out("height", "height_map", "height h"),
                                           data_out("raw_height", "height_map", "height H"),
                                           data_out("materials", "result", "materials"),
                                           data_out("diagram", "result", "Ψ–Δ diagram")), (
            ParamSpec("calibration", "choice", "normal", options=("normal", "model", "none"), label="Calibration of V",
                      description="normal: from the scans of a normal at Calibration (Eq. 19); model: the instrument "
                                  "of the setup; none: an ideal instrument"),
            ParamSpec("normal", "text", "quartz", label="Normal (substrate)"),
            ParamSpec("normal_layers", "text", "", label="Normal (layers)"),
            ParamSpec("angle", "number", 47.5, unit="°", label="φ0 (without setup)"),
            ParamSpec("wavelength", "number", 455.0, unit="nm", label="λ (without setup)"),),
            description="EHT: Ψ, Δ, the height as measured and corrected for the materials, the material map"),
    ]


def provider():
    if not available():
        return None
    from rtt_fusion.graph.remote import BlockProvider

    return BlockProvider(node_types(), {SCAN: _wrap(_evaluate_scan), EVALUATE: _wrap(_evaluate_evaluate)})
