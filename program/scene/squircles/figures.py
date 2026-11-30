"""Static figures drawn over the Squircles scene.

A figure is a plain dict, so a scene file stores it as-is:

    {"kind": "stroke" | "shape" | "rect" | "ellipse",
     "points": [[x, y], ...],   # frame-relative, 0..1, y down (Qt order)
     "width": 0.03,             # stroke thickness, in frame heights
     "erase": False,            # True cuts it out of what was drawn before
     "angle": 0.0}              # rect / ellipse rotation, radians, clockwise

- stroke  : a brush line through every point
- shape   : the freehand outline, filled
- rect    : the box between points[0] and points[-1] (before rotation)
- ellipse : the ellipse inscribed in that box (before rotation)

The distance field is not computed here: pack_figures() lays the figures out
as a small float texture, and figures_sdf.glsl evaluates every figure's exact
distance on the GPU, in drawing order, whenever they change.
"""

import math

import numpy as np

KINDS = ("stroke", "shape", "rect", "ellipse")
KIND_CODES = {kind: code for code, kind in enumerate(KINDS)}

# Figures are stored in frame-relative units, which are not square; distances
# and rotations are worked out in pixel-proportional space (x * aspect, y),
# where one unit is the frame height.
FRAME_ASPECT = 16.0 / 9.0

# Texels per row of the packed figure texture (see pack_figures).
DATA_WIDTH = 1024
# Texels of header per figure, ahead of all the points.
HEADER_TEXELS = 3


def make_figure(kind, points, width=0.03, erase=False, angle=0.0):
    if kind not in KINDS:
        raise ValueError("unknown figure kind %r" % (kind,))
    angle = float(angle)
    if not math.isfinite(angle):
        raise ValueError("angle must be finite")
    return {
        "kind": kind,
        "points": [[float(x), float(y)] for x, y in points],
        "width": float(width),
        "erase": bool(erase),
        "angle": angle if kind in ("rect", "ellipse") else 0.0,
    }


def sanitize(figures):
    """Figures from a scene file, dropping anything malformed instead of
    failing the whole load. Scenes saved before angles existed load upright."""
    clean = []
    for figure in figures or []:
        try:
            clean.append(
                make_figure(
                    figure["kind"],
                    figure["points"],
                    figure.get("width", 0.03),
                    figure.get("erase", False),
                    figure.get("angle", 0.0),
                )
            )
        except (KeyError, TypeError, ValueError):
            continue
    return clean


# Geometry -----------------------------------------------------------------


def box_of(figure):
    """A rect or ellipse's centre and half size, in frame units (unrotated)."""
    (x0, y0), (x1, y1) = figure["points"][0], figure["points"][-1]
    return [(x0 + x1) / 2, (y0 + y1) / 2], [abs(x1 - x0) / 2, abs(y1 - y0) / 2]


def _box_points(center, half):
    return [
        [center[0] - half[0], center[1] - half[1]],
        [center[0] + half[0], center[1] + half[1]],
    ]


def _rotate_point(point, center, cos_a, sin_a, aspect):
    dx, dy = (point[0] - center[0]) * aspect, point[1] - center[1]
    return [
        center[0] + (dx * cos_a - dy * sin_a) / aspect,
        center[1] + dx * sin_a + dy * cos_a,
    ]


def rotate_figure(figure, center, angle, aspect=FRAME_ASPECT):
    """The figure rotated by angle (radians, clockwise on screen since y
    points down) around center, in frame units. Rects and ellipses keep their
    kind: their centre moves and their angle grows."""
    cos_a, sin_a = math.cos(angle), math.sin(angle)
    if figure["kind"] in ("rect", "ellipse"):
        box_center, half = box_of(figure)
        box_center = _rotate_point(box_center, center, cos_a, sin_a, aspect)
        return make_figure(
            figure["kind"],
            _box_points(box_center, half),
            figure["width"],
            figure["erase"],
            math.remainder(figure["angle"] + angle, 2 * math.pi),
        )
    points = [_rotate_point(p, center, cos_a, sin_a, aspect) for p in figure["points"]]
    return make_figure(figure["kind"], points, figure["width"], figure["erase"])


def scale_figure(figure, anchor, sx, sy):
    """The figure scaled by (sx, sy) along the screen axes around anchor, in
    frame units. Stroke thickness follows the average scale, so a brush line
    keeps its look. A rotated rect or ellipse is stretched along its own axes,
    each taking the screen scale of the axis it is closer to: it stays a true
    rect or ellipse instead of skewing."""
    ax, ay = anchor
    kind = figure["kind"]
    width = figure["width"]
    if kind == "stroke":
        width *= (abs(sx) * abs(sy)) ** 0.5

    if kind in ("rect", "ellipse") and figure["angle"]:
        center, half = box_of(figure)
        center = [ax + (center[0] - ax) * sx, ay + (center[1] - ay) * sy]
        along_x = abs(math.cos(figure["angle"])) >= abs(math.sin(figure["angle"]))
        scale_w, scale_h = (sx, sy) if along_x else (sy, sx)
        half = [half[0] * abs(scale_w), half[1] * abs(scale_h)]
        return make_figure(
            kind, _box_points(center, half), width, figure["erase"], figure["angle"]
        )

    points = [[ax + (x - ax) * sx, ay + (y - ay) * sy] for x, y in figure["points"]]
    return make_figure(kind, points, width, figure["erase"], figure["angle"])


# GPU packing --------------------------------------------------------------


def _bounds(kind, points, width, angle):
    """Bounding box in pixel-proportional units, containing everything within
    the figure: the shader skips a figure whose box is farther from a pixel
    than the distance that pixel already has."""
    if kind in ("rect", "ellipse"):
        (cx, cy), (hx, hy) = points
        c, s = abs(math.cos(angle)), abs(math.sin(angle))
        ex, ey = hx * c + hy * s, hx * s + hy * c
        return cx - ex, cy - ey, cx + ex, cy + ey
    xs, ys = points[:, 0], points[:, 1]
    grow = width / 2 if kind == "stroke" else 0.0
    return xs.min() - grow, ys.min() - grow, xs.max() + grow, ys.max() + grow


def pack_figures(figures, aspect=FRAME_ASPECT):
    """The figures as (texels, count): texels is a float32 (rows, DATA_WIDTH,
    4) array for an RGBA32F texture, laid out for figures_sdf.glsl.

    Per figure, HEADER_TEXELS texels at HEADER_TEXELS * index:
        (kind code, erase, first point, point count)
        (width, angle, 0, 0)
        (bounding box min x, min y, max x, max y)
    then every figure's points, one per texel, from HEADER_TEXELS * count on.
    A rect or ellipse has two points: its centre and its half size.
    All in pixel-proportional units (x * aspect, y), y down.
    """
    headers, all_points = [], []
    start = 0
    for figure in figures:
        kind = figure["kind"]
        if kind in ("rect", "ellipse"):
            center, half = box_of(figure)
            points = np.array(
                [[center[0] * aspect, center[1]], [half[0] * aspect, half[1]]]
            )
        else:
            points = np.asarray(figure["points"], dtype=np.float64).reshape(-1, 2)
            if len(points) == 0 or (kind == "shape" and len(points) < 3):
                continue
            points = points * [aspect, 1.0]
        count = len(points)
        headers += [
            (KIND_CODES[kind], float(figure["erase"]), start, count),
            (figure["width"], figure["angle"], 0.0, 0.0),
            _bounds(kind, points, figure["width"], figure["angle"]),
        ]
        all_points.append(np.column_stack([points, np.zeros((count, 2))]))
        start += count

    count = len(headers) // HEADER_TEXELS
    texels = np.array(headers, dtype=np.float32).reshape(-1, 4)
    if all_points:
        texels = np.concatenate([texels, np.concatenate(all_points).astype(np.float32)])
    rows = max(1, -(-len(texels) // DATA_WIDTH))
    out = np.zeros((rows * DATA_WIDTH, 4), dtype=np.float32)
    out[: len(texels)] = texels
    return out.reshape(rows, DATA_WIDTH, 4), count
