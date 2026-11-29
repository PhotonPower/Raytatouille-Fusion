"""Path Tracer plugin: pattern materials (Raytatouille Fusion ADR 0011, stage M6) – two materials
over the faces' normalised (u, v): checker, stripes or a grey image.

The weight w(u, v) at known points; the PNG reader against images written here (every filter
type); a white/black checker floor sends up half of what a white floor sends (the choice at each
hit is unbiased), for light tracing, path tracing and the bidirectional method; a camera above the
floor sees the squares where they are; materials that cannot be in a pattern are refused. Needs
numpy only (skips with 77 without it)."""

import math
import struct
import sys
import tempfile
import zlib
from pathlib import Path

try:
    import numpy as np
except ImportError:
    sys.exit(77)

root = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(root / "python"))
sys.path.insert(0, str(root / "python" / "plugins" / "pathtracer"))

import pt_bsdf  # noqa: E402
import pt_image  # noqa: E402
import pt_integrator  # noqa: E402
import pt_mesh  # noqa: E402
import pt_scene  # noqa: E402

SEED = 9

# ---- the weight of a
checker = pt_bsdf._pattern_spec("c", {"type": "checker", "repeat_u": 4, "repeat_v": 2})
u = np.array([0.1, 0.3, 0.1, 0.6, 0.99])
v = np.array([0.1, 0.1, 0.7, 0.7, 0.99])
assert pt_bsdf.pattern_weight(checker, u, v).tolist() == [1.0, 0.0, 0.0, 0.0, 1.0]
stripes = pt_bsdf._pattern_spec("s", {"type": "stripes", "repeat_u": 5, "duty": 0.3, "across": "v"})
assert pt_bsdf.pattern_weight(stripes, np.zeros(4), np.array([0.01, 0.07, 0.21, 0.27])).tolist() == [1, 0, 1, 0]
image = np.array([[0.0, 1.0], [0.5, 0.5]])                    # top row: v = 1
img_spec = pt_bsdf._pattern_spec("i", {"type": "image", "image": image})
got = pt_bsdf.pattern_weight(img_spec, np.array([0.0, 1.0, 0.5, 0.0]), np.array([1.0, 1.0, 1.0, 0.0]))
assert np.allclose(got, [0.0, 1.0, 0.5, 0.5])


# ---- PNG: written here with each filter type, read back exactly
def png(pixels: np.ndarray, colour: int, filter_type: int) -> bytes:
    h, w = pixels.shape[:2]
    ch = 1 if pixels.ndim == 2 else pixels.shape[2]
    rows = pixels.reshape(h, w * ch).astype(np.int64)
    raw = b""
    prev = np.zeros(w * ch, dtype=np.int64)
    for r in range(h):
        line = rows[r]
        if filter_type == 0:
            enc = line
        elif filter_type == 1:
            enc = line - np.concatenate([np.zeros(ch, dtype=np.int64), line[:-ch]])
        elif filter_type == 2:
            enc = line - prev
        elif filter_type == 3:
            left = np.concatenate([np.zeros(ch, dtype=np.int64), line[:-ch]])
            enc = line - (left + prev) // 2
        else:
            left = np.concatenate([np.zeros(ch, dtype=np.int64), line[:-ch]])
            upleft = np.concatenate([np.zeros(ch, dtype=np.int64), prev[:-ch]])
            pred = np.array([pt_image._paeth(int(a), int(b), int(c)) for a, b, c in zip(left, prev, upleft)])
            enc = line - pred
        raw += bytes([filter_type]) + bytes((enc & 0xFF).astype(np.uint8))
        prev = line

    def chunk(kind, body):
        return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body) & 0xFFFFFFFF)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, colour, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))


rng = np.random.default_rng(1)
grey_px = rng.integers(0, 256, (7, 9))
rgb_px = rng.integers(0, 256, (5, 6, 3))
for f in range(5):
    assert np.array_equal(pt_image.read_png(png(grey_px, 0, f))[:, :, 0], grey_px / 255.0), f
    assert np.array_equal(pt_image.read_png(png(rgb_px, 2, f)), rgb_px / 255.0), f
with tempfile.TemporaryDirectory() as tmp:
    (Path(tmp) / "g.png").write_bytes(png(grey_px, 0, 4))
    assert np.allclose(pt_image.grey(f"{tmp}/g.png"), grey_px / 255.0)
    (Path(tmp) / "c.png").write_bytes(png(rgb_px, 2, 1))
    assert np.allclose(pt_image.grey(f"{tmp}/c.png"), rgb_px / 255.0 @ [0.2126, 0.7152, 0.0722])


# ---- rendering: a lamp ceiling over a checker floor
def rect(p0, du, dv):
    p0, du, dv = (np.asarray(v, dtype=float) for v in (p0, du, dv))
    pts = [p0, p0 + dv, p0 + du, p0 + du + dv]
    return {"type": "surface", "degree_u": 1, "degree_v": 1, "knots_u": [0, 0, 1, 1], "knots_v": [0, 0, 1, 1],
            "num_u": 2, "num_v": 2, "points": [float(c) for p in pts for c in p]}


ROWS = [{"name": "black", "kind": "absorber"}, {"name": "white", "kind": "diffuse", "reflectance": 0.8},
        {"name": "board", "kind": "pattern", "a": "white", "b": "black",
         "pattern": {"type": "checker", "repeat_u": 4, "repeat_v": 4}},
        {"name": "grey", "kind": "pattern", "a": "white", "b": "black",
         "pattern": {"type": "image", "image": np.full((3, 3), 0.25)}}]
MATS = pt_bsdf.Materials.from_rows(ROWS)
BLACK, WHITE, BOARD, GREY = range(4)
floor = rect((-100, -100, 0), (200, 0, 0), (0, 200, 0))          # facing up; u along x, v along y
lamp = rect((-100, -100, 100), (0, 200, 0), (200, 0, 0))         # facing down
mesh = pt_mesh.build([{"id": k + 1, "geometry": g} for k, g in enumerate([floor, lamp])], 1e-3)


def up_light(floor_material, method, samples):
    scene = pt_scene.Scene(mesh, MATS, np.array([floor_material, BLACK]),
                           [pt_scene.SourceSpec("lamp", 1.0, 90, "front", entities=(1,))], ())
    sensor = pt_scene.TexelSensor(scene, [1], 2)
    return float(pt_integrator.render(scene, sensor, method, samples, 3, seed=SEED)["values"].sum())


white = up_light(WHITE, "light", 200_000)
for method in ("light", "path", "bidir"):
    board = up_light(BOARD, method, 200_000 if method == "light" else 60_000)
    assert abs(board / white - 0.5) < 0.02, (method, board / white)
assert abs(up_light(GREY, "light", 200_000) / white - 0.25) < 0.015

# a camera straight above the floor sees white squares where w = 1 and black ones where w = 0
scene = pt_scene.Scene(mesh, MATS, np.array([BOARD, BLACK]),
                       [pt_scene.SourceSpec("lamp", 1.0, 90, "front", entities=(1,))], ())
camera = pt_scene.Camera((0, 0, 90), (0, 0, 0), (0, 1, 0), 2 * math.degrees(math.atan(100 / 90)) * 0.98, 16, 16)
image_ = pt_integrator.render(scene, camera, "path", 200_000, 2, seed=SEED)["values"].reshape(16, 16)
# pixel (i, j) – i to the right, j upwards (pt_scene.Camera) – looks at u ≈ (i + 0.5)/16, v ≈ (j + 0.5)/16
cols = (np.arange(16) + 0.5) / 16
expect = pt_bsdf.pattern_weight(MATS.patterns[BOARD][2], cols[None, :].repeat(16, 0), cols[:, None].repeat(16, 1))
# (pixels at the edges of squares see a little of the next one: compare the classes, not the values)
assert np.array_equal(image_ > 0.25 * image_.max(), expect == 1)
assert image_[expect == 0].mean() < 0.15 * image_[expect == 1].mean()

# ---- refusals
for rows_, message in (([*ROWS, {"name": "bad", "kind": "pattern", "a": "white", "b": "nothing"}], "not defined"),
                       ([*ROWS, {"name": "pane", "kind": "glass", "ior": 1.5},
                         {"name": "bad", "kind": "pattern", "a": "white", "b": "pane"}], "cannot contain glass"),
                       ([*ROWS, {"name": "bad", "kind": "pattern", "a": "white", "b": "black",
                                 "pattern": {"type": "dots"}}], "checker, stripes or image")):
    try:
        pt_bsdf.Materials.from_rows(rows_)
        raise AssertionError("not refused")
    except ValueError as e:
        assert message in str(e), e
print("ok")
