"""Inflate the 15 cursor outlines into smooth 3D meshes.

Each outline is drawn in a 100 x 100 box, then blown up like a balloon: the
height comes from solving Poisson's equation inside the outline, so every
surface is curved and there are no flat faces or seams.

    python models.py <mesh-dir>        # needs numpy, scipy, scikit-image, pillow
"""

from __future__ import annotations

import json
import math
import sys
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw
from scipy import ndimage, sparse
from scipy.sparse.linalg import spsolve
from skimage.measure import marching_cubes

GRID = 300          # samples across the padded box
SPAN = 116.0        # box plus padding, in outline units
STEP = SPAN / GRID
SUPER = 6           # supersampling when drawing outlines
PUFF = 1.55         # 2.0 would turn a circle into a full sphere


def rounded(points, radius):
    """Round the corners of a polygon given as (x, y[, radius])."""
    out, n = [], len(points)
    for i, p in enumerate(points):
        at = np.array(p[:2], float)
        before, after = (np.array(points[j % n][:2], float) - at for j in (i - 1, i + 1))
        r = p[2] if len(p) > 2 else radius
        a, b = (at + d / np.linalg.norm(d) * min(r, np.linalg.norm(d) * 0.48) for d in (before, after))
        for t in np.linspace(0, 1, 24):
            out.append(tuple((1 - t) ** 2 * a + 2 * t * (1 - t) * at + t * t * b))
    return out


def poly(points, radius=5):
    return ("poly", rounded(points, radius))


def line(points, width):
    return ("line", points, width)


def arc(x, y, r, width, start=0, end=360):
    n = 160
    return line([(x + r * math.cos(math.radians(start + (end - start) * i / n)),
                  y + r * math.sin(math.radians(start + (end - start) * i / n))) for i in range(n + 1)], width)


def curve(points, width):
    """Catmull-Rom through the points."""
    p = [points[0], *points, points[-1]]
    out = []
    for i in range(1, len(p) - 2):
        a, b, c, d = (np.array(q, float) for q in p[i - 1:i + 3])
        for t in np.linspace(0, 1, 20):
            out.append(tuple(0.5 * (2 * b + (c - a) * t + (2 * a - 5 * b + 4 * c - d) * t * t + (3 * b - a - 3 * c + d) * t ** 3)))
    return line(out, width)


def turn(points, degrees):
    c, s = math.cos(math.radians(degrees)), math.sin(math.radians(degrees))
    return [(50 + (p[0] - 50) * c - (p[1] - 50) * s, 50 + (p[0] - 50) * s + (p[1] - 50) * c, *p[2:]) for p in points]


KITE = [(3, 3, 13), (35, 97, 14), (50, 56, 9), (97, 35, 14)]


def kite(s):
    return [(3 + (x - 3) * s, 3 + (y - 3) * s, r * s) for x, y, r in KITE]


DOUBLE = [(50, 2, 9), (79, 33, 9), (60, 33, 4), (60, 67, 4), (79, 67, 9), (50, 98, 9), (21, 67, 9), (40, 67, 4), (40, 33, 4), (21, 33, 9)]
QUARTER = [(50, 1, 7), (70, 24, 7), (58, 24, 3), (58, 42, 4), (76, 42, 3), (76, 30, 7)]
MOVE = [p for d in (0, 90, 180, 270) for p in turn(QUARTER, d)]
HAND = [(30, 2, 10), (50, 2, 10), (50, 35, 4), (64, 33, 9), (68, 40, 4), (80, 38, 9), (84, 45, 4), (97, 45, 10), (97, 78, 20),
        (84, 98, 12), (42, 98, 14), (6, 62, 10), (16, 47, 10), (30, 57, 5)]

# role: hot spot, then {part: outlines}. Each part becomes one mesh.
MODELS = {
    "default": ((6, 6), {"main": [poly(KITE)]}),
    "help": ((6, 6), {"main": [poly(kite(0.64))],
                      "accent": [curve([(58, 60), (62, 50), (75, 46), (87, 53), (86, 65), (75, 72), (74, 80)], 13), line([(74, 95), (74, 95.1)], 14)]}),
    "progress": ((6, 6), {"main": [poly(kite(0.64))], "accent": [arc(75, 75, 17, 12, -60, 210)]}),
    "wait": ((50, 50), {"main": [poly([(22, 12), (78, 12), (78, 30, 14), (56, 50, 8), (78, 70, 14), (78, 88), (22, 88), (22, 70, 14), (44, 50, 8), (22, 30, 14)], 5)],
                        "accent": [line([(22, 10), (78, 10)], 16), line([(22, 90), (78, 90)], 16)]}),
    "crosshair": ((50, 50), {"main": [line(p, 14) for p in ([(50, 9), (50, 28)], [(50, 72), (50, 91)], [(9, 50), (28, 50)], [(72, 50), (91, 50)])],
                             "accent": [line([(50, 50), (50, 50.1)], 18)]}),
    "text": ((50, 50), {"main": [curve([(28, 9), (40, 10), (50, 21)], 13), curve([(72, 9), (60, 10), (50, 21)], 13), line([(50, 20), (50, 80)], 13),
                                 curve([(28, 91), (40, 90), (50, 79)], 13), curve([(72, 91), (60, 90), (50, 79)], 13)]}),
    "pencil": ((6, 6), {"accent": [poly([(3, 3, 7), (42, 17, 6), (17, 42, 6)]), line([(76, 84), (84, 76)], 26)],
                        "main": [poly([(38, 13, 8), (84, 59, 6), (59, 84, 6), (13, 38, 8)])]}),
    "not-allowed": ((50, 50), {"main": [arc(50, 50, 38, 18), line([(25, 25), (75, 75)], 16)]}),
    "size_ver": ((50, 50), {"main": [poly(DOUBLE)]}),
    "size_hor": ((50, 50), {"main": [poly(turn(DOUBLE, 90))]}),
    "size_fdiag": ((50, 50), {"main": [poly(turn(DOUBLE, -45))]}),
    "size_bdiag": ((50, 50), {"main": [poly(turn(DOUBLE, 45))]}),
    "fleur": ((50, 50), {"main": [poly(MOVE)], "accent": [line([(50, 50), (50, 50.1)], 25)]}),
    "up-arrow": ((50, 6), {"main": [poly([(50, 1, 12), (92, 48, 13), (66, 48, 5), (66, 97, 13), (34, 97, 13), (34, 48, 5), (8, 48, 13)])]}),
    "pointer": ((40, 5), {"main": [poly(HAND)]}),
}


def mask(outlines):
    size = GRID * SUPER
    image = Image.new("L", (size, size))
    draw = ImageDraw.Draw(image)
    scale, pad = size / SPAN, (SPAN - 100) / 2
    for kind, points, *rest in outlines:
        xy = [((x + pad) * scale, (y + pad) * scale) for x, y in (p[:2] for p in points)]
        if kind == "poly":
            draw.polygon(xy, fill=255)
        else:
            r = rest[0] * scale / 2
            draw.line(xy, fill=255, width=round(2 * r))
            for x, y in xy:
                draw.ellipse((x - r, y - r, x + r, y + r), fill=255)
    return np.asarray(image) > 127


def field(outlines):
    """Height squared inside the outline, minus the distance outside it."""
    fine = mask(outlines)
    signed = ndimage.distance_transform_edt(fine) - ndimage.distance_transform_edt(~fine)
    signed = ndimage.zoom(signed.reshape(GRID, SUPER, GRID, SUPER).mean((1, 3)) / SUPER * STEP, 1)
    inside = signed > 0
    index = -np.ones(inside.shape, int)
    index[inside] = np.arange(inside.sum())
    rows, cols, values = [], [], []
    ys, xs = np.nonzero(inside)
    diagonal = np.zeros(len(ys))
    for dy, dx in ((1, 0), (-1, 0), (0, 1), (0, -1)):
        neighbour = index[ys + dy, xs + dx]
        ok = neighbour >= 0
        rows.append(np.nonzero(ok)[0])
        cols.append(neighbour[ok])
        values.append(-np.ones(ok.sum()))
        # Boundary between the samples: use its true sub-sample position.
        gap = np.clip(signed[ys, xs] / (signed[ys, xs] - signed[ys + dy, xs + dx] + 1e-9), 0.08, 1)
        diagonal += np.where(ok, 1, 1 / gap)
    n = len(ys)
    matrix = sparse.csr_matrix((np.concatenate([*values, diagonal]), (np.concatenate([*rows, np.arange(n)]), np.concatenate([*cols, np.arange(n)]))), (n, n))
    out = signed * 4.0
    out[inside] = spsolve(matrix, np.full(n, STEP * STEP))
    return ndimage.gaussian_filter(out, 1.1) * PUFF ** 2


def mesh(outlines):
    height2 = field(outlines)
    top = math.sqrt(height2.max()) + 3 * STEP
    z = np.arange(-top, top + STEP, STEP)
    volume = height2[None] - (z ** 2)[:, None, None]
    verts, faces, _, _ = marching_cubes(volume.astype(np.float32), 0)
    gy, gx = np.gradient(height2, STEP)
    at = verts[:, 1:].T
    depth = verts[:, 0] * STEP + z[0]
    normals = np.stack([-ndimage.map_coordinates(gx, at, order=1), ndimage.map_coordinates(gy, at, order=1), 2 * depth], 1)
    normals /= np.linalg.norm(normals, axis=1, keepdims=True) + 1e-9
    position = np.stack([(verts[:, 2] + 0.5) * STEP - SPAN / 2, SPAN / 2 - (verts[:, 1] + 0.5) * STEP, depth], 1)
    return position.astype("<f4"), normals.astype("<f4"), faces[:, ::-1].astype("<u4")


if __name__ == "__main__":
    out = Path(sys.argv[1])
    out.mkdir(parents=True, exist_ok=True)
    index = {}
    for role, (hot, parts) in MODELS.items():
        index[role] = {"hot": hot, "parts": {}}
        for part, outlines in parts.items():
            position, normal, faces = mesh(outlines)
            name = f"{role}-{part}.bin"
            (out / name).write_bytes(position.tobytes() + normal.tobytes() + faces.tobytes())
            index[role]["parts"][part] = {"file": name, "vertices": len(position), "faces": len(faces)}
        print(role, index[role]["parts"])
    (out / "index.json").write_text(json.dumps(index))
