"""Materials as blocks of the node workflow (Raytatouille Fusion ADR 0011, stage M2).

Blocks with data sockets only (no light), of the data type `bsdf` (rtt_fusion.material.Bsdf):

  pathtracer.bsdf_file      a .bsdf file (simulated or measured)
  pathtracer.bsdf_analytic  Lambert or the GGX conductor ("metal"), on a grid of its own
  pathtracer.bsdf_mix       (1 − weight) a + weight b, on the grids of a
  pathtracer.material       a material of the Path Tracer: a name for the BSDF at its input
  pathtracer.nk             a refractive index n + ik (constant or a table: also n,k of elliDFT)
  pathtracer.topography     a rough surface: Gaussian or exponential statistics or a height map
  pathtracer.rough_surface  the BSDF of a slightly rough interface from nk and topography
                            (Rayleigh–Rice; the fast approximation of SpeckleBem, stage M3a)
  pathtracer.specklebem     the BSDF of rigorous SpeckleBem runs on a server (stage M3b): the
                            block's action writes the job, the block reads the results back
  pathtracer.particles      how one particle scatters in the binder: Mie (spheres) or CliffordBem
                            (spheres or Gmsh bodies, averaged over orientations) – stage M4a
  pathtracer.coating        a coating: binder (nk) with particles on a substrate (albedo, n,k or BSDF) under a
                            smooth surface, by adding–doubling → BSDF
  pathtracer.pattern        a material made of two others over the faces' (u, v): checker, stripes or
                            a grey image (stage M6); no sockets – it names its materials

Expensive blocks (particles, coating, rough surface) keep their result while their parameters,
inputs and files are unchanged (`_CACHE`).

The plugin provides them to the workflow (`provider`), and when it computes it collects the
material blocks of the document's workflow itself (`workflow_materials`): reading a file or making
an analytic table is cheap, so it needs no engine run. A material block's name is what the
attribute material of CAD objects (or their layer's material) refers to, next to the names of the panel's
table.

The block previews draw a sphere in the material, lit by a sun and a sky (`preview`)."""

from __future__ import annotations

import math

import numpy as np

import pt_colour
import pt_table

PREFIX = "pathtracer."
FILE, ANALYTIC, MIX, MATERIAL = (PREFIX + t for t in ("bsdf_file", "bsdf_analytic", "bsdf_mix", "material"))
NK, TOPOGRAPHY, ROUGH = (PREFIX + t for t in ("nk", "topography", "rough_surface"))
SPECKLE = PREFIX + "specklebem"
PARTICLES, COATING = PREFIX + "particles", PREFIX + "coating"
PATTERN = PREFIX + "pattern"
BSDF_TYPES = (FILE, ANALYTIC, MIX, ROUGH, SPECKLE, COATING)
PRODUCERS = BSDF_TYPES + (NK, TOPOGRAPHY, PARTICLES)   # blocks with an output the resolver follows
TYPES_ALL = (FILE, ANALYTIC, MIX, MATERIAL, NK, TOPOGRAPHY, ROUGH, SPECKLE, PARTICLES, COATING, PATTERN)
CACHED = (ROUGH, PARTICLES, COATING)
_CACHE: dict = {}                                       # key -> value of an expensive block


class BlockError(ValueError):
    """A block that cannot give its BSDF (the message names the block)."""


def _material_module():
    from rtt_fusion import material
    return material


def available() -> bool:
    """Whether the installed RTT-Fusion knows BSDFs as data of the workflow (from 0.5.x with R36b)."""
    try:
        from rtt_fusion.graph.model import DATA_TYPES
        _material_module()
    except ImportError:
        return False
    return "bsdf" in DATA_TYPES


def rough_available() -> bool:
    """Whether it also knows refractive indices and topographies (R36c)."""
    try:
        from rtt_fusion.graph.model import DATA_TYPES
        mt = _material_module()
    except ImportError:
        return False
    return {"nk", "topography"} <= DATA_TYPES and hasattr(mt, "rayleigh_rice")


def coating_available() -> bool:
    """Whether RTT-Fusion has particles and coatings (R36e)."""
    try:
        from rtt_fusion import coating  # noqa: F401
        from rtt_fusion.graph.model import DATA_TYPES
    except ImportError:
        return False
    return "particles" in DATA_TYPES and rough_available()


def cliffordbem_available() -> bool:
    try:
        import cliffordbem  # noqa: F401
        from rtt_fusion.adapters.cliffordbem import particle_scatter  # noqa: F401
    except ImportError:
        return False
    return True


def particles_of(node: dict, inputs: dict):
    """The ParticleScatter of a pathtracer.particles block."""
    mt = _material_module()
    params = node.get("params") or {}
    nk = inputs.get("nk")
    if nk is None:
        raise ValueError("the input nk (the particles' material) is needed")
    lam = np.array(sorted(_numbers(params.get("wavelengths", "450, 550, 650"), "wavelengths"))) / 1000.0
    n_host = float(params.get("host", 1.5))
    radius_nm = float(params.get("radius", 120.0))
    method = str(params.get("method", "mie")).strip().lower()
    extraordinary = inputs.get("extraordinary")
    if method == "hpfem":
        return hpfem_particle(node, inputs)
    if method == "mie":
        if extraordinary is not None:                   # uniaxial: three Mie spheres (exact if small)
            if not hasattr(mt, "birefringent_particle"):
                raise ValueError("this rtt_fusion has no birefringent particles – update it")
            return mt.birefringent_particle([nk, nk, extraordinary], n_host, radius_nm * 1e-6, lam)
        return mt.mie_particle(nk, n_host, radius_nm * 1e-6, lam)
    if extraordinary is not None:
        raise ValueError("CliffordBem is for isotropic particles: for a birefringent one choose mie (approximation) "
                         "or hpfem (rigorous, a server job)")
    if method == "cliffordbem":
        if not cliffordbem_available():
            raise ValueError("CliffordBem (package cliffordbem) is not installed in the plugin's Python")
        from rtt_fusion.adapters import cliffordbem as cbem
        shape = str(params.get("shape", "sphere")).strip().lower()
        mesh = cbem.particle_mesh(shape, radius_nm / 1000.0, int(params.get("level", 3)),
                                  str(params.get("file", "")).strip())
        return cbem.particle_scatter(mesh, nk, n_host, lam, orientations=int(params.get("orientations", 26)))
    raise ValueError(f"method {method!r}: mie, cliffordbem or hpfem")


def hpfem_available() -> bool:
    """Whether RTT-Fusion has the hp-FEM particle adapter (R36h)."""
    try:
        from rtt_fusion.adapters import hpfem_particle  # noqa: F401
    except ImportError:
        return False
    return True


def particle_job_of(node: dict, inputs: dict):
    """The hp-FEM job of a pathtracer.particles block (RTT-Fusion's ParticleJob): ordinary index
    twice, the extraordinary one (or the ordinary again: isotropic) along the third axis."""
    from rtt_fusion.adapters import hpfem_particle as hp
    params = node.get("params") or {}
    nk = inputs.get("nk")
    if nk is None:
        raise ValueError("the input nk (the particles' material) is needed")
    ne = inputs.get("extraordinary") or nk
    lam = tuple(v / 1000.0 for v in sorted(_numbers(params.get("wavelengths", "450, 550, 650"), "wavelengths")))
    return hp.ParticleJob((nk, nk, ne), float(params.get("host", 1.5)), float(params.get("radius", 120.0)) / 1000.0,
                          lam, orientations=int(params.get("orientations", 26)), cells=int(params.get("cells", 2)),
                          order=int(params.get("order", 3)))


def hpfem_particle(node: dict, inputs: dict):
    """The particle of the finished hp-FEM runs in the block's folder – if they belong to its job."""
    if not hpfem_available():
        raise ValueError("hp-FEM particles need RTT-Fusion with adapters.hpfem_particle (R36h)")
    from pathlib import Path

    from rtt_fusion.adapters import hpfem_particle as hp
    job = particle_job_of(node, inputs)
    folder = str((node.get("params") or {}).get("folder", "")).strip()
    if not folder or not (Path(folder) / "job.json").exists():
        raise ValueError("no hp-FEM results yet: choose a job folder, write the job with the block's action "
                         "\"hp-FEM: write job\", run it on a server and copy the folder back")
    return hp.particle_from_runs(folder, fingerprint=job.fingerprint())


def coating_of(node: dict, inputs: dict):
    """The BSDF of a pathtracer.coating block."""
    from rtt_fusion import coating
    params = node.get("params") or {}
    binder, particles = inputs.get("binder"), inputs.get("particles")
    if binder is None:
        raise ValueError("the input binder (nk) is needed")
    metal, base = inputs.get("metal"), inputs.get("base")
    if metal is not None and base is not None:
        raise ValueError("connect one substrate: n,k (a smooth surface) or a BSDF, not both")
    substrate = metal if metal is not None else base
    if substrate is not None and not hasattr(coating, "fresnel_into"):
        raise ValueError("this rtt_fusion has only Lambertian substrates – update it for n,k or BSDF substrates")
    if substrate is None:
        substrate = float(params.get("substrate", 0.8))
    lam = particles.wavelength if particles is not None else np.array([0.55])
    if particles is not None:
        n_b = np.real(binder.at(lam))
        if np.max(np.abs(n_b - particles.n_host)) > 1e-3:
            raise ValueError(f"the particles were computed in a host of index {particles.n_host[0]:g}, the binder "
                             f"has {n_b[0]:g}: set the particles' host index to the binder's")
    step = float(params.get("step", 3.0))
    rough = {}
    alpha = float(params.get("roughness", 0.0) or 0.0)
    if alpha > 0:
        if not hasattr(coating, "interface_flux"):
            raise ValueError("this rtt_fusion has only smooth coating surfaces – update it for a rough one")
        rough = {"roughness": alpha}
    return coating.coating(binder, particles, float(params.get("fraction", 10.0)) / 100.0,
                           float(params.get("thickness", 30.0)) * 1e-3, substrate,
                           np.deg2rad(np.arange(0.0, 90.0, 5.0)), np.deg2rad(np.linspace(0, 90, round(90 / step) + 1)),
                           np.deg2rad(np.linspace(0, 180, round(180 / step) + 1)), **rough)


def speckle_available() -> bool:
    """Whether RTT-Fusion has the SpeckleBem adapter for rough surfaces (R36d)."""
    try:
        from rtt_fusion.adapters import specklebem_rough  # noqa: F401
    except ImportError:
        return False
    return rough_available()


def _numbers(text, what: str) -> list[float]:
    values = [float(v) for v in str(text).replace(";", ",").split(",") if v.strip()]
    if not values:
        raise ValueError(f"{what}: numbers separated by commas")
    return values


def job_of(node: dict, inputs: dict):
    """The SpeckleBem job of a pathtracer.specklebem block (RTT-Fusion's RoughJob)."""
    from rtt_fusion.adapters import specklebem_rough as sr
    params = node.get("params") or {}
    nk, topo = inputs.get("nk"), inputs.get("topography")
    if nk is None or topo is None:
        raise ValueError("the inputs nk and topography are needed")
    seeds = int(params.get("seeds", 8))
    return sr.RoughJob(nk, topo, tuple(v / 1000.0 for v in sorted(_numbers(params.get("wavelengths", "550"), "wavelengths"))),
                       tuple(sorted(_numbers(params.get("angles", "0, 15, 30, 45, 60"), "angles"))),
                       tuple(range(1, seeds + 1)), patch=float(params.get("patch", 8.0)) * 1e-3,
                       mesh=float(params.get("mesh", 0.0)) * 1e-6)


def speckle_bsdf(node: dict, inputs: dict):
    """The BSDF of the finished runs in the block's folder – if they belong to its job."""
    from rtt_fusion.adapters import specklebem_rough as sr
    job = job_of(node, inputs)
    folder = str((node.get("params") or {}).get("folder", "")).strip()
    if not folder:
        raise ValueError("no job folder: choose one and write the job with the block's action "
                         "\"SpeckleBem: write job\"")
    from pathlib import Path
    if not (Path(folder) / "job.json").exists():
        raise ValueError(f"{folder} holds no job yet: write it with the block's action \"SpeckleBem: write job\"")
    return sr.bsdf_from_runs(folder, fingerprint=job.fingerprint())


# ------------------------------------------------------------------------------- the BSDFs
def parse_values(text: str) -> tuple[list[float], list[float]] | float:
    """A number, or pairs "nm:value, nm:value" (a spectrum): (wavelengths in nm, values)."""
    text = str(text or "").strip()
    if not text:
        raise ValueError("a value is needed (a number, or nm:value pairs)")
    if ":" not in text:
        return float(text)
    pairs = sorted((float(a), float(b)) for a, b in (p.split(":") for p in text.replace(";", ",").split(",") if p.strip()))
    return [nm for nm, _ in pairs], [v for _, v in pairs]


def analytic(params: dict):
    """The BSDF of a pathtracer.bsdf_analytic block."""
    mt = _material_module()
    model = str(params.get("model", "lambert")).strip().lower()
    step = float(params.get("step", 2.0))
    if not 0.5 <= step <= 15:
        raise ValueError("step: 0.5 … 15 degrees")
    values = parse_values(params.get("value", "0.8"))
    if isinstance(values, float):
        nm, value = np.array([550.0]), values
    else:
        nm = np.asarray(values[0])
        value = mt.Spectrum(nm / 1000.0, np.asarray(values[1]))
    grid = (nm / 1000.0, np.deg2rad(np.arange(0.0, 90.0, 5.0)), np.deg2rad(np.linspace(0, 90, round(90 / step) + 1)),
            np.deg2rad(np.linspace(0, 180, round(180 / step) + 1)))
    if model == "lambert":
        return mt.lambert(value, *grid)
    if model in ("metal", "ggx", "ggx metal", "ggx_conductor"):
        return mt.ggx_conductor(value, float(params.get("roughness", 0.3)), *grid, sub=4)
    raise ValueError(f"model {model!r}: lambert or metal")


def bsdf_of(node: dict, inputs: dict):
    """The BSDF a bsdf block gives, from its parameters and its inputs (socket -> BSDF or None)."""
    mt = _material_module()
    kind, params = node.get("type"), node.get("params") or {}
    if kind == FILE:
        path = str(params.get("file", "")).strip()
        if not path:
            raise ValueError("no file chosen")
        return mt.load(path)
    if kind == ANALYTIC:
        return analytic(params)
    if kind == MIX:
        a, b = inputs.get("a"), inputs.get("b")
        if a is None or b is None:
            raise ValueError("both inputs a and b need a BSDF")
        return mt.mix(a, b, float(params.get("weight", 0.5)))
    if kind == ROUGH:
        nk, topo = inputs.get("nk"), inputs.get("topography")
        if nk is None or topo is None:
            raise ValueError("the inputs nk and topography are needed")
        text = str(params.get("wavelengths", "450, 550, 650")).replace(";", ",")
        values = [float(v) for v in text.split(",") if v.strip()]
        if not values or min(values) <= 0:
            raise ValueError("wavelengths: positive values in nm, separated by commas")
        step = float(params.get("step", 2.0))
        return mt.rayleigh_rice(nk, topo, np.array(sorted(values)) / 1000.0, np.deg2rad(np.arange(0.0, 90.0, 5.0)),
                                np.deg2rad(np.linspace(0, 90, round(90 / step) + 1)),
                                np.deg2rad(np.linspace(0, 180, round(180 / step) + 1)))
    if kind == SPECKLE:
        return speckle_bsdf(node, inputs)
    if kind == PARTICLES:
        return particles_of(node, inputs)
    if kind == COATING:
        return coating_of(node, inputs)
    if kind in (NK, TOPOGRAPHY):
        return value_of(node)
    raise ValueError(f"not a BSDF block: {kind}")


def read_table(path: str) -> np.ndarray:
    """Numbers of a text table (spaces, commas, semicolons or tabs between them; lines starting
    with # and lines that are not numbers are skipped)."""
    rows = []
    for line in open(path, encoding="utf-8", errors="replace"):
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        try:
            rows.append([float(v) for v in line.replace(";", " ").replace(",", " ").replace("\t", " ").split()])
        except ValueError:
            continue
    if not rows:
        raise ValueError(f"{path}: no numbers")
    width = min(len(r) for r in rows)
    return np.array([r[:width] for r in rows])


def value_of(node: dict):
    """The value of a pathtracer.nk or pathtracer.topography block (RTT-Fusion's units: µm, mm)."""
    mt = _material_module()
    kind, params = node.get("type"), node.get("params") or {}
    if kind == NK:
        path = str(params.get("file", "")).strip()
        if path:                                   # columns wavelength (nm; µm if all < 10), n, k
            t = read_table(path)
            if t.shape[1] < 2:
                raise ValueError(f"{path}: columns wavelength, n and k are needed")
            lam = t[:, 0] if t[:, 0].max() < 10 else t[:, 0] / 1000.0
            order = np.argsort(lam)
            k = t[:, 2] if t.shape[1] >= 3 else np.zeros(len(t))
            return mt.RefractiveIndex(lam[order], t[order, 1], k[order])
        n, k = float(params.get("n", 1.5)), float(params.get("k", 0.0))
        return mt.RefractiveIndex(np.array([0.55]), np.array([n]), np.array([k]))
    if kind == TOPOGRAPHY:
        model = str(params.get("kind", "gaussian")).strip().lower()
        if model == "map":
            path = str(params.get("file", "")).strip()
            if not path:
                raise ValueError("a height map needs its file (.npy or a text grid, heights in nm)")
            heights = np.load(path) if path.endswith(".npy") else read_table(path)
            pitch = float(params.get("pitch", 0.0)) * 1e-3
            return mt.Topography(heights=np.asarray(heights, dtype=float) * 1e-6, pitch=pitch)
        return mt.Topography(kind=model, rms=float(params.get("rms", 2.0)) * 1e-6,
                             correlation=float(params.get("correlation", 1.0)) * 1e-3)
    raise ValueError(f"not a value block: {kind}")


# ------------------------------------------------------------------- blocks for the workflow
def node_types() -> list:
    from rtt_fusion.graph.model import Category, NodeType, ParamSpec, data_in, data_out
    out = data_out("bsdf", "bsdf", "BSDF")
    return [
        NodeType(FILE, Category.DATA, (out,), (
            ParamSpec("file", "file", "", label="BSDF file", description="a .bsdf file (rtt_fusion.material)"),),
            description="A BSDF from a .bsdf file – simulated (SpeckleBem, hp-FEM) or measured"),
        NodeType(ANALYTIC, Category.DATA, (out,), (
            ParamSpec("model", "choice", "lambert", options=("lambert", "metal"), label="Model",
                      description="lambert: matt; metal: GGX microfacets (the material metal)"),
            ParamSpec("value", "text", "0.8", label="Reflectance",
                      description="a number, or nm:value pairs (450:0.2, 550:0.8, 650:0.9)"),
            ParamSpec("roughness", "number", 0.3, minimum=0.01, maximum=1.0, label="Roughness",
                      description="metal: GGX width roughness²"),
            ParamSpec("step", "number", 2.0, unit="°", minimum=0.5, maximum=15.0, label="Bin size",
                      description="of the table over the outgoing directions"),),
            description="A BSDF from a model: Lambert or the GGX conductor"),
        NodeType(MIX, Category.DATA, (data_in("a", "bsdf", "a"), data_in("b", "bsdf", "b"), out), (
            ParamSpec("weight", "number", 0.5, minimum=0.0, maximum=1.0, label="Share of b"),),
            through=(("bsdf", ("a", "b")),),
            description="(1 − share) a + share b, on the grids of a"),
        NodeType(MATERIAL, Category.DATA, (data_in("bsdf", "bsdf", "BSDF"),), (
            ParamSpec("name", "text", "", label="Material name",
                      description="the name objects and layers are given (empty: the block's name)"),),
            description="A material of the Path Tracer from the BSDF at its input"),
        NodeType(PATTERN, Category.DATA, (), (
            ParamSpec("name", "text", "", label="Material name",
                      description="the name objects and layers are given (empty: the block's name)"),
            ParamSpec("a", "text", "white", label="Material a", description="a material of the table or a block"),
            ParamSpec("b", "text", "black", label="Material b"),
            ParamSpec("type", "choice", "checker", options=("checker", "stripes", "image"), label="Pattern"),
            ParamSpec("repeat_u", "number", 8.0, minimum=0.001, label="Repeats along u",
                      description="checker: squares along u; stripes: stripes"),
            ParamSpec("repeat_v", "number", 8.0, minimum=0.001, label="Repeats along v"),
            ParamSpec("duty", "number", 0.5, minimum=0.0, maximum=1.0, label="Share of a (stripes)"),
            ParamSpec("across", "choice", "u", options=("u", "v"), label="Stripes across"),
            ParamSpec("file", "file", "", label="Image (PNG or .npy)",
                      description="grey value = share of a; u to the right, v upwards over each face"),),
            description="Two materials over the faces' (u, v): checker, stripes or an image"),
    ] + (rough_types() if rough_available() else [])


def rough_types() -> list:
    """The blocks of rough surfaces (R36c): refractive index, topography, Rayleigh–Rice."""
    from rtt_fusion.graph.model import Category, NodeType, ParamSpec, data_in, data_out
    return [
        NodeType(NK, Category.DATA, (data_out("nk", "nk", "n, k"),), (
            ParamSpec("n", "number", 1.5, minimum=0.001, label="n", description="without a file: constant"),
            ParamSpec("k", "number", 0.0, minimum=0.0, label="k", description="without a file: constant (absorption)"),
            ParamSpec("file", "file", "", label="Table",
                      description="columns wavelength (nm), n, k – e.g. the n,k of elliDFT; replaces n and k"),),
            description="A refractive index n + ik, constant or from a table"),
        NodeType(TOPOGRAPHY, Category.DATA, (data_out("topography", "topography", "Topography"),), (
            ParamSpec("kind", "choice", "gaussian", options=("gaussian", "exponential", "map"), label="Kind",
                      description="statistics (Gaussian or exponential autocorrelation) or a measured height map"),
            ParamSpec("rms", "number", 2.0, unit="nm", minimum=0.0, label="rms height"),
            ParamSpec("correlation", "number", 1.0, unit="µm", minimum=1e-4, label="Correlation length"),
            ParamSpec("file", "file", "", label="Height map",
                      description="kind map: .npy or a text grid, heights in nm"),
            ParamSpec("pitch", "number", 0.1, unit="µm", minimum=1e-5, label="Pitch", description="of the map's points"),),
            description="A rough surface: statistics or a height map"),
        NodeType(ROUGH, Category.DATA, (data_in("nk", "nk", "n, k"), data_in("topography", "topography", "Topography"),
                                        data_out("bsdf", "bsdf", "BSDF")), (
            ParamSpec("wavelengths", "text", "450, 550, 650", unit="nm", label="Wavelengths"),
            ParamSpec("step", "number", 2.0, unit="°", minimum=0.5, maximum=15.0, label="Bin size"),),
            through=(("bsdf", ("nk", "topography")),),
            description="BSDF of a slightly rough interface (Rayleigh–Rice; σ ≪ λ)"),
    ] + ([NodeType(SPECKLE, Category.DATA, (data_in("nk", "nk", "n, k"),
                                            data_in("topography", "topography", "Topography"),
                                            data_out("bsdf", "bsdf", "BSDF")), (
        ParamSpec("folder", "text", "", label="Job folder",
                  description="where the action \"SpeckleBem: write job\" writes the job and where its "
                              "results are copied back from the server"),
        ParamSpec("wavelengths", "text", "450, 550, 650", unit="nm", label="Wavelengths"),
        ParamSpec("angles", "text", "0, 15, 30, 45, 60", unit="°", label="Incidence angles"),
        ParamSpec("seeds", "integer", 8, minimum=2, label="Realisations",
                  description="surfaces of the ensemble (the coherent part needs several)"),
        ParamSpec("patch", "number", 8.0, unit="µm", minimum=0.5, label="Patch edge"),
        ParamSpec("mesh", "number", 0.0, unit="nm", minimum=0.0, label="Mesh size", description="0: λ/10"),),
        through=(("bsdf", ("nk", "topography")),),
        description="BSDF of rigorous SpeckleBem runs (server job; Gaussian surfaces)")]
        if speckle_available() else []) + (coating_types() if coating_available() else [])


def coating_types() -> list:
    """Particles and coatings (R36e)."""
    from rtt_fusion.graph.model import Category, NodeType, ParamSpec, data_in, data_out
    return [
        NodeType(PARTICLES, Category.DATA, (data_in("nk", "nk", "Material"),
                                            data_in("extraordinary", "nk", "Extraordinary n, k"),
                                            data_out("particles", "particles", "Particles")), (
            ParamSpec("method", "choice", "mie", options=("mie", "cliffordbem", "hpfem"), label="Method",
                      description="mie: spheres, exact (birefringent: three Mie spheres, an approximation exact for "
                                  "small ones); cliffordbem: spheres or Gmsh bodies, averaged over orientations "
                                  "(boundary elements); hpfem: birefringent spheres, rigorous (finite elements, a "
                                  "server job – action \"hp-FEM: write job\")"),
            ParamSpec("radius", "number", 120.0, unit="nm", minimum=1.0, label="Radius",
                      description="sphere radius; for a Gmsh body the scale of its file in µm is kept"),
            ParamSpec("host", "number", 1.5, minimum=1.0, label="Host index",
                      description="the binder's refractive index (must match the coating's binder)"),
            ParamSpec("wavelengths", "text", "450, 550, 650", unit="nm", label="Wavelengths"),
            ParamSpec("shape", "choice", "sphere", options=("sphere", "gmsh"), label="Shape (CliffordBem)"),
            ParamSpec("file", "file", "", label="Gmsh body (CliffordBem)", description="lengths in µm"),
            ParamSpec("level", "integer", 3, minimum=1, maximum=5, label="Mesh level (CliffordBem sphere)"),
            ParamSpec("orientations", "integer", 26, minimum=1, maximum=26, label="Orientations (CliffordBem, hp-FEM)",
                      description="1, 6, 14 or 26 (Lebedev)"),
            ParamSpec("cells", "integer", 2, minimum=1, maximum=8, label="Cells per radius (hp-FEM)",
                      description="at least; raised where the wavelength needs more"),
            ParamSpec("order", "integer", 3, minimum=1, maximum=5, label="Element order (hp-FEM)"),
            ParamSpec("folder", "text", "", label="Job folder (hp-FEM)",
                      description="where the action \"hp-FEM: write job\" writes the job and where the results "
                                  "copied back from the server are read"),),
            through=(("particles", ("nk", "extraordinary")),),
            description="How one particle scatters: Mie, CliffordBem or hp-FEM (orientation-averaged); "
                        "birefringent with an extraordinary index"),
        NodeType(COATING, Category.DATA, (data_in("binder", "nk", "Binder"), data_in("particles", "particles",
                                                                                     "Particles"),
                                          data_in("metal", "nk", "Substrate n, k"),
                                          data_in("base", "bsdf", "Substrate BSDF"),
                                          data_out("bsdf", "bsdf", "BSDF")), (
            ParamSpec("fraction", "number", 10.0, unit="%", minimum=0.0, maximum=60.0, label="Volume fraction"),
            ParamSpec("thickness", "number", 30.0, unit="µm", minimum=0.0, label="Thickness"),
            ParamSpec("substrate", "number", 0.8, minimum=0.0, maximum=1.0, label="Substrate albedo",
                      description="Lambertian substrate under the coating – unless a smooth surface (input "
                                  "Substrate n, k, e.g. a metal) or any opaque BSDF (input Substrate BSDF, e.g. "
                                  "another coating) is connected"),
            ParamSpec("roughness", "number", 0.0, minimum=0.0, maximum=1.0, label="Surface roughness",
                      description="GGX α of the coating's surface: 0 glossy (smooth), about 0.1 satin, 0.3 and "
                                  "above matt"),
            ParamSpec("step", "number", 3.0, unit="°", minimum=1.0, maximum=15.0, label="Bin size"),),
            through=(("bsdf", ("binder", "particles", "metal", "base")),),
            description="A coating of particles in a binder on a substrate (adding–doubling)"),
    ]


def _evaluate(ctx, node, socket, inputs):
    """Evaluator of the bsdf blocks for the engine: inputs are lists of values ([] unconnected)."""
    def first(v):
        if isinstance(v, list):
            return v[0] if v else None
        return v
    return bsdf_of({"type": node.type_id, "params": dict(node.params)},
                   {k: first(v) for k, v in inputs.items()})


_evaluate.representations = frozenset()  # no light


def _material_sink(ctx, node, socket, inputs):
    return None


_material_sink.representations = frozenset()


def provider():
    """The BlockProvider of these blocks (None without a suitable RTT-Fusion)."""
    if not available():
        return None
    from rtt_fusion.graph.remote import BlockProvider
    evaluators = {FILE: _evaluate, ANALYTIC: _evaluate, MIX: _evaluate, MATERIAL: _material_sink,
                  PATTERN: _material_sink}
    if rough_available():
        evaluators.update({NK: _evaluate, TOPOGRAPHY: _evaluate, ROUGH: _evaluate})
    if speckle_available():
        evaluators[SPECKLE] = _evaluate
    if coating_available():
        evaluators.update({PARTICLES: _evaluate, COATING: _evaluate})
    return BlockProvider(node_types(), evaluators)


# --------------------------------------------------------------- the document's materials
def _containers(model: dict):
    """(nodes, links) of the model and of the active variant of every group in it."""
    yield model.get("nodes", []), model.get("links", [])
    for n in model.get("nodes", []):
        if "variants" in n:
            inner = (n.get("variants") or {}).get(n.get("variant"), {})
            yield from _containers(inner)


def material_name(node: dict) -> str:
    return str((node.get("params") or {}).get("name") or node.get("name") or node.get("id")).strip()


def _inputs(node: dict, nodes: dict, links: list, memo: dict, stack: tuple = ()) -> dict:
    """The values at a block's inputs: socket -> the value of the block linked to it."""
    nid = str(node.get("id"))
    out = {}
    for link in links:
        to = link.get("to") or []
        if len(to) == 2 and str(to[0]) == nid:
            src = nodes.get(str((link.get("from") or [None])[0]))
            if src is not None and src.get("type") in PRODUCERS and not src.get("muted"):
                out[str(to[1])] = _resolve(src, nodes, links, memo, stack)
    return out


def write_particle_job(workflow: dict, target: dict) -> str:
    """Writes the hp-FEM job of the particles block `target` ({"block", "scope"}); returns a message."""
    from rtt_fusion.adapters import hpfem_particle as hp
    model = (workflow or {}).get("model") or {}
    for nodes_list, links in _containers(model):
        node = next((n for n in nodes_list if str(n.get("id")) == str(target.get("block"))), None)
        if node is None:
            continue
        nodes = {str(n.get("id")): n for n in nodes_list}
        try:
            job = particle_job_of(node, _inputs(node, nodes, links, {}))
        except BlockError:
            raise
        except Exception as e:  # noqa: BLE001
            raise BlockError(f"block {node.get('name') or node.get('id')}: {e}") from None
        folder = str((node.get("params") or {}).get("folder", "")).strip()
        if not folder:
            raise BlockError("choose the block's job folder first (parameter Job folder)")
        hp.write_job(job, folder)
        return (f"hp-FEM job: {len(job.wavelengths)} wavelength(s) × {job.orientations} orientations in {folder} – on "
                f"the server: python {hp.SCRIPT} in that folder (minutes to hours and several GB per wavelength), "
                "then copy the folder back")
    raise BlockError(f"the block {target.get('block')} is gone – check the workflow")


def write_speckle_job(workflow: dict, target: dict) -> str:
    """Writes the SpeckleBem job of the block `target` ({"block", "scope"}); returns a message."""
    from rtt_fusion.adapters import specklebem_rough as sr
    model = (workflow or {}).get("model") or {}
    for nodes_list, links in _containers(model):
        node = next((n for n in nodes_list if str(n.get("id")) == str(target.get("block"))), None)
        if node is None:
            continue
        nodes = {str(n.get("id")): n for n in nodes_list}
        try:
            job = job_of(node, _inputs(node, nodes, links, {}))
        except BlockError:
            raise
        except Exception as e:  # noqa: BLE001
            raise BlockError(f"block {node.get('name') or node.get('id')}: {e}") from None
        folder = str((node.get("params") or {}).get("folder", "")).strip()
        if not folder:
            raise BlockError("choose the block's job folder first (parameter Job folder)")
        sr.write_job(job, folder)
        runs = len(sr.cases(job.to_dict()))
        return (f"SpeckleBem job: {runs} runs in {folder} – on the server: python {sr.SCRIPT} in that folder "
                f"(about 30–50 min and 50 GB each for an 8 µm patch), then copy the folder back")
    raise BlockError(f"the block {target.get('block')} is gone – check the workflow")


def _resolve(node: dict, nodes: dict, links: list, memo: dict, stack: tuple = ()):
    """The BSDF at the output of a bsdf block, its inputs followed through the links."""
    nid = str(node.get("id"))
    if nid in memo:
        return memo[nid]
    if nid in stack:
        raise BlockError(f"block {nid}: its inputs go round in a circle")
    inputs = _inputs(node, nodes, links, memo, stack + (nid,))
    key = _key(node, links, memo)
    memo.setdefault("__keys__", {})[nid] = key
    if node.get("type") in CACHED and key in _CACHE:
        memo[nid] = _CACHE[key]
        return memo[nid]
    try:
        memo[nid] = bsdf_of(node, inputs)
    except BlockError:
        raise
    except Exception as e:  # noqa: BLE001 – the user's data: say which block
        raise BlockError(f"block {node.get('name') or nid} ({node.get('type')}): {e}") from None
    if node.get("type") in CACHED:
        if len(_CACHE) >= 64:
            _CACHE.pop(next(iter(_CACHE)))
        _CACHE[key] = memo[nid]
    return memo[nid]


def _key(node: dict, links: list, memo: dict) -> str:
    """What a block's value depends on: its type and parameters, the files they name (with size
    and time) and the keys of the blocks at its inputs."""
    import hashlib
    import json
    import os
    nid = str(node.get("id"))
    params = node.get("params") or {}
    files = {}
    for name in ("file", "folder"):
        path = str(params.get(name, "") or "").strip()
        if path:
            try:
                st = os.stat(path)
                files[name] = [st.st_size, st.st_mtime_ns]
            except OSError:
                files[name] = None
    keys = memo.get("__keys__", {})
    ups = sorted([str((lk.get("to") or [None, None])[1]), keys.get(str((lk.get("from") or [None])[0]), "")]
                 for lk in links if str((lk.get("to") or [None])[0]) == nid)
    text = json.dumps([node.get("type"), params, files, ups], sort_keys=True, default=str)
    return hashlib.sha256(text.encode()).hexdigest()


def has_patterns(workflow: dict | None) -> bool:
    """Whether the workflow has pattern blocks (not muted)."""
    model = (workflow or {}).get("model") or {}
    return any(n.get("type") == PATTERN and not n.get("muted") for ns, _ in _containers(model) for n in ns)


def has_materials(workflow: dict | None) -> bool:
    """Whether the workflow has material blocks (not muted) – without computing them."""
    model = (workflow or {}).get("model") or {}
    return any(n.get("type") == MATERIAL and not n.get("muted") for ns, _ in _containers(model) for n in ns)


def material_names(workflow: dict | None) -> list[tuple[str, str]]:
    """(name, kind) of the workflow's material and pattern blocks (not muted) – without computing
    them: what objects and layers can be given (published to CAD's Properties and Layers)."""
    model = (workflow or {}).get("model") or {}
    return [(material_name(n), "pattern" if n.get("type") == PATTERN else "workflow block")
            for ns, _ in _containers(model) for n in ns
            if n.get("type") in (MATERIAL, PATTERN) and not n.get("muted")]


def workflow_materials(workflow: dict | None) -> dict:
    """The materials of the workflow's pathtracer.material blocks (not muted): name -> BSDF.
    BlockError when a block cannot give its BSDF or two have the same name."""
    out: dict = {}
    model = (workflow or {}).get("model") or {}
    for nodes_list, links in _containers(model):
        nodes = {str(n.get("id")): n for n in nodes_list}
        memo: dict = {}
        for n in nodes_list:
            if n.get("type") != MATERIAL or n.get("muted"):
                continue
            name = material_name(n)
            source = next((nodes.get(str((lk.get("from") or [None])[0])) for lk in links
                           if (lk.get("to") or [None])[0] == n.get("id") and (lk.get("to") or [None, None])[1] == "bsdf"),
                          None)
            if source is None or source.get("type") not in BSDF_TYPES:
                raise BlockError(f"material block {name!r}: no BSDF block is connected to its input")
            if name in out:
                raise BlockError(f"two material blocks are called {name!r}")
            out[name] = _resolve(source, nodes, links, memo)
    return out


def workflow_patterns(workflow: dict | None) -> list[dict]:
    """The pattern materials of the workflow's pathtracer.pattern blocks (not muted), as rows of the
    material table (kind pattern). BlockError for a block that cannot give its pattern."""
    import pt_image
    out = []
    model = (workflow or {}).get("model") or {}
    for nodes_list, _ in _containers(model):
        for n in nodes_list:
            if n.get("type") != PATTERN or n.get("muted"):
                continue
            params = n.get("params") or {}
            spec = {k: params.get(k) for k in ("type", "repeat_u", "repeat_v", "duty", "across") if k in params}
            if str(params.get("type", "checker")).strip().lower() == "image":
                path = str(params.get("file", "")).strip()
                if not path:
                    raise BlockError(f"pattern block {material_name(n)!r}: choose its image")
                try:
                    spec["image"] = pt_image.grey(path)
                except (OSError, ValueError) as e:
                    raise BlockError(f"pattern block {material_name(n)!r}: {path}: {e}") from None
            out.append({"name": material_name(n), "kind": "pattern", "a": str(params.get("a", "")).strip(),
                        "b": str(params.get("b", "")).strip(), "pattern": spec, "spectrum": []})
    return out


def table_of(bsdf) -> dict:
    """The arrays of a BSDF for pt_table.Table (wavelengths in nm)."""
    return {"nm": bsdf.wavelength * 1000.0, "theta_in": bsdf.theta_in, "theta_edges": bsdf.theta_edges,
            "phi_edges": bsdf.phi_edges, "reflectance": bsdf.reflectance, "transmittance": bsdf.transmittance,
            "brdf": bsdf.brdf, "btdf": bsdf.btdf,
            "index_behind": None if bsdf.index_behind is None else bsdf.index_behind.at(bsdf.wavelength)}


# ------------------------------------------------------------------------------- previews
def sphere_colours(bsdf, cells: int = 40):
    """sRGB (0 … 1) of the visible cells of a sphere in the material, and their squares
    (x0, y0, x1, y1 in −1 … 1): lit by a white sun (from the upper left, behind the viewer) with
    irradiance 2.5 and a white sky of radiance 0.35 above the horizon and 0.03 below (seen in the
    mirror part; the diffuse part gets an even 0.07); seen from +z."""
    table = pt_table.Table.from_dict(table_of(bsdf))
    # white light over the visible range (the table linear between its wavelengths); one
    # wavelength only: grey
    nm = np.arange(400.0, 701.0, 10.0) if table.nm.size > 1 else table.nm
    table.at_channels(nm)
    edge = np.linspace(-1, 1, cells + 1)
    cx = 0.5 * (edge[:-1] + edge[1:])
    x, y = np.meshgrid(cx, cx[::-1])
    inside = x * x + y * y < 1
    x, y = x[inside], y[inside]
    n = np.stack([x, y, np.sqrt(1 - x * x - y * y)], axis=1)
    v = np.tile([0.0, 0.0, 1.0], (len(n), 1))
    sun = np.array([-0.45, 0.6, 0.66]) / np.linalg.norm([-0.45, 0.6, 0.66])
    s = np.tile(sun, (len(n), 1))
    cos_s = np.clip(n @ sun, 0.0, None)
    r = 2 * n[:, 2:3] * n - v                              # mirror direction of the view
    sky = np.where(r[:, 1] > 0, 0.35, 0.03)
    sky = sky + np.where(r @ sun > math.cos(math.radians(4)), 60.0, 0.0)   # the sun in the mirror
    channels = []
    for c in range(len(nm)):
        cc = np.full(len(n), c, dtype=np.int64)
        f = table.f(n, s, v, cc)
        rr, _, sr, _, _, _ = table.energies(n[:, 2], cc)
        channels.append(2.5 * f * cos_s + sr * 0.07 + rr * sky)
    channels = np.array(channels)
    if len(nm) == 1:
        grey = channels[0]
        rgb = np.stack([grey, grey, grey], axis=1)
    else:
        weights = pt_colour.table(nm)
        rgb = channels.T @ weights if weights is not None else np.repeat(channels.mean(axis=0)[:, None], 3, axis=1)
    rgb = np.clip(rgb / 0.9, 0.0, None)
    rgb = rgb / (1 + rgb)                                  # soft roll-off into white
    srgb = np.where(rgb <= 0.0031308, 12.92 * rgb, 1.055 * np.power(rgb, 1 / 2.4) - 0.055)
    half = 1.0 / cells
    squares = np.stack([x - half, y - half, x + half, y + half], axis=1)
    return np.clip(srgb, 0.0, 1.0), squares


def preview(request: dict) -> dict:
    """The answer to a block preview: a sphere in the BSDF of the block (for a material block:
    of the block at its input)."""
    from nfcad import drawing as dr
    node = request.get("node") or {}
    model = request.get("model") or {}
    try:
        nodes_list, links = next(((ns, ls) for ns, ls in _containers(model)
                                  if any(str(m.get("id")) == str(node.get("id")) for m in ns)),
                                 (model.get("nodes", []), model.get("links", [])))
        nodes = {str(m.get("id")): m for m in nodes_list}
        nodes[str(node.get("id"))] = node                  # the values in the dialog
        if node.get("type") == MATERIAL:
            src = next((nodes.get(str(lk["from"][0])) for lk in links if lk.get("to", [None])[0] == node.get("id")), None)
            if src is None:
                return dr.unsupported("connect a BSDF block to the material's input")
            node = src
        if node.get("type") == TOPOGRAPHY:
            return dr.unsupported("a topography alone has no sphere: connect it to a rough surface block")
        if node.get("type") == PARTICLES:
            return dr.unsupported("particles alone have no sphere: connect them to a coating block")
        value = _resolve(node, nodes, links, {})
        if node.get("type") == NK:                         # the polished surface of the material
            mt = _material_module()
            lam = value.wavelength if value.wavelength.size > 1 else np.array([0.45, 0.55, 0.65])
            value = mt.rayleigh_rice(value, mt.Topography(rms=0.0, correlation=1.0), lam,
                                     np.deg2rad(np.arange(0.0, 90.0, 5.0)), np.deg2rad(np.linspace(0, 90, 46)),
                                     np.deg2rad(np.linspace(0, 180, 37)))
        rgb, squares = sphere_colours(value)
    except Exception as e:  # noqa: BLE001
        return dr.unsupported(str(e))
    d = dr.Drawing("Material", unit="", axes=None)
    for (x0, y0, x1, y1), (red, green, blue) in zip(squares.tolist(), rgb.tolist()):
        d.polygon([(x0, y0), (x1, y0), (x1, y1), (x0, y1)],
                  fill="#%02x%02x%02x" % (round(255 * red), round(255 * green), round(255 * blue)))
    d.note("lit by a sun from the upper left and a sky")
    return dr.answer(d)
