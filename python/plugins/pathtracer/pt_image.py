"""Grey images for pattern materials: PNG (8 bit, grey / grey + alpha / RGB / RGBA, not interlaced –
read here with zlib, no imaging library needed) or a NumPy array file (.npy, values 0 … 1).
Rows from the top, columns from the left; colours become luminance (Rec. 709)."""

from __future__ import annotations

import struct
import zlib

import numpy as np

_SIGNATURE = b"\x89PNG\r\n\x1a\n"
_CHANNELS = {0: 1, 2: 3, 4: 2, 6: 4}  # colour type -> channels


def _paeth(a: int, b: int, c: int) -> int:
    p = a + b - c
    pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
    if pa <= pb and pa <= pc:
        return a
    return b if pb <= pc else c


def read_png(data: bytes) -> np.ndarray:
    """The image as floats 0 … 1, shape (rows, columns, channels)."""
    if data[:8] != _SIGNATURE:
        raise ValueError("not a PNG file")
    pos, idat, header = 8, [], None
    while pos < len(data):
        length, kind = struct.unpack(">I4s", data[pos:pos + 8])
        body = data[pos + 8:pos + 8 + length]
        pos += 12 + length
        if kind == b"IHDR":
            header = struct.unpack(">IIBBBBB", body)
        elif kind == b"IDAT":
            idat.append(body)
        elif kind == b"IEND":
            break
    if header is None:
        raise ValueError("PNG without a header")
    width, height, depth, colour, _, _, interlace = header
    if depth != 8 or colour not in _CHANNELS or interlace:
        raise ValueError("only 8-bit grey, grey + alpha, RGB or RGBA PNGs without interlacing are read")
    ch = _CHANNELS[colour]
    raw = zlib.decompress(b"".join(idat))
    stride = width * ch
    out = np.zeros((height, stride), dtype=np.uint8)
    prev = np.zeros(stride, dtype=np.int64)
    for r in range(height):
        f = raw[r * (stride + 1)]
        line = np.frombuffer(raw, dtype=np.uint8, count=stride, offset=r * (stride + 1) + 1).astype(np.int64)
        if f == 0:
            cur = line
        elif f == 1:  # sub: a running sum per channel
            cur = np.cumsum(line.reshape(width, ch), axis=0).reshape(-1) & 0xFF
        elif f == 2:
            cur = (line + prev) & 0xFF
        else:  # average and paeth depend on the left neighbour: byte by byte
            cur = np.zeros(stride, dtype=np.int64)
            for i in range(stride):
                left = cur[i - ch] if i >= ch else 0
                up = prev[i]
                if f == 3:
                    pred = (left + up) // 2
                elif f == 4:
                    pred = _paeth(int(left), int(up), int(prev[i - ch]) if i >= ch else 0)
                else:
                    raise ValueError(f"PNG filter {f}")
                cur[i] = (line[i] + pred) & 0xFF
        out[r] = cur
        prev = cur
    return out.reshape(height, width, ch).astype(float) / 255.0


def grey(path: str) -> np.ndarray:
    """A grey image (rows, columns), 0 … 1, from a PNG or a .npy file."""
    if str(path).lower().endswith(".npy"):
        image = np.load(path, allow_pickle=False).astype(float)
        if image.ndim != 2:
            raise ValueError("a .npy pattern image needs two dimensions")
        return np.clip(image, 0.0, 1.0)
    with open(path, "rb") as f:
        rgb = read_png(f.read())
    if rgb.shape[2] in (1, 2):
        return rgb[:, :, 0]
    return rgb[:, :, :3] @ np.array([0.2126, 0.7152, 0.0722])
