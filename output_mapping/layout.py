"""The global output mapping as plain data: no GL, no Qt.

Coordinates are normalised to the frame, (0, 0) top-left, (1, 1)
bottom-right, y pointing down -- the editor's and the phone's convention.

A layout is a list of shapes drawn in order (later shapes on top). Each shape
takes the part of the picture inside its 4 `src` corners and lands it on the
4 `dst` corners of the output, with a true perspective warp, so a keystone
needs nothing more than dragging `dst` corners. Corners go clockwise from the
top-left: top-left, top-right, bottom-right, bottom-left.
"""

import json
import os
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

UNIT = ((0.0, 0.0), (1.0, 0.0), (1.0, 1.0), (0.0, 1.0))

REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_PATH = REPO_ROOT / "saved" / "global_mapping.json"

FORMAT_VERSION = 1


def _corners(points):
    corners = [(float(x), float(y)) for x, y in points]
    if len(corners) != 4:
        raise ValueError(f"a shape needs 4 corners, got {len(corners)}")
    return corners


@dataclass
class Shape:
    dst: list = field(default_factory=lambda: list(UNIT))
    src: list = field(default_factory=lambda: list(UNIT))

    def __post_init__(self):
        self.dst = _corners(self.dst)
        self.src = _corners(self.src)

    def to_dict(self):
        return {"dst": [list(p) for p in self.dst], "src": [list(p) for p in self.src]}

    @classmethod
    def from_dict(cls, data):
        return cls(dst=data["dst"], src=data["src"])

    def isValid(self):
        """Both quads convex and not collapsed: a warp exists between them."""
        return is_convex(self.dst) and is_convex(self.src)


class MappingLayout:
    """Shapes plus a change counter the renderer watches.

    Mutate shapes in place, then call changed(): the renderer rebuilds its
    geometry on the next frame. Replacing `shapes` wholesale also works.
    """

    def __init__(self, shapes=None, wireframe=False):
        self.shapes = list(shapes) if shapes is not None else [Shape()]
        self.wireframe = wireframe
        self.version = 0

    def changed(self):
        self.version += 1

    def isIdentity(self):
        """One shape showing the whole picture on the whole output: the
        mapping would change nothing, so it can be skipped entirely."""
        if len(self.shapes) != 1:
            return False
        shape = self.shapes[0]
        return np.allclose(shape.dst, UNIT, atol=1e-6) and np.allclose(
            shape.src, UNIT, atol=1e-6
        )

    def reset(self):
        self.shapes = [Shape()]
        self.changed()

    # Files ---------------------------------------------------------------

    def to_dict(self):
        return {
            "version": FORMAT_VERSION,
            "shapes": [shape.to_dict() for shape in self.shapes],
        }

    @classmethod
    def from_dict(cls, data):
        return cls([Shape.from_dict(s) for s in data.get("shapes", [])])

    def save(self, path=DEFAULT_PATH):
        """Write atomically: a crash mid-write must not lose the venue setup."""
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(path.suffix + ".tmp")
        tmp.write_text(json.dumps(self.to_dict(), indent=2))
        os.replace(tmp, path)

    @classmethod
    def load(cls, path=DEFAULT_PATH):
        """The saved layout, or the identity layout if there is none or it
        cannot be read -- the show must still go on."""
        try:
            return cls.from_dict(json.loads(Path(path).read_text()))
        except (OSError, ValueError, KeyError, TypeError):
            return cls()


# Geometry --------------------------------------------------------------------


def is_convex(points, eps=1e-9):
    """Strictly convex quad, either winding. Degenerate quads have no warp."""
    signs = []
    for i in range(4):
        (ax, ay), (bx, by), (cx, cy) = (
            points[i],
            points[(i + 1) % 4],
            points[(i + 2) % 4],
        )
        cross = (bx - ax) * (cy - by) - (by - ay) * (cx - bx)
        if abs(cross) < eps:
            return False
        signs.append(cross > 0)
    return all(signs) or not any(signs)


def homography(source, target):
    """The 3x3 perspective transform sending the 4 `source` points onto the
    4 `target` points: target ~ H @ (x, y, 1)."""
    rows, rhs = [], []
    for (x, y), (u, v) in zip(source, target):
        rows.append([x, y, 1, 0, 0, 0, -u * x, -u * y])
        rows.append([0, 0, 0, x, y, 1, -v * x, -v * y])
        rhs.extend([u, v])
    h = np.linalg.solve(np.array(rows, float), np.array(rhs, float))
    return np.append(h, 1.0).reshape(3, 3)


def apply_homography(matrix, point):
    x, y, w = matrix @ np.array([point[0], point[1], 1.0])
    return (x / w, y / w)


# Phone ---------------------------------------------------------------------------


def layout_from_phone(polygons):
    """Convert what the phone's /update_mapping sends.

    The phone sends flat [x0, y0, x1, y1, ...] polygons: first every output
    quad, then every crop ("scissor") quad, in the same order. Its renderer
    stretched the whole picture onto the output quad and showed only what lay
    inside the crop. The same picture, as a shape: the crop quad as `src`,
    and as `dst` where the crop corners land under that stretch.

    Quads with other than 4 corners are skipped: the old renderer could not
    draw them either (it indexed past its 4 texture corners).
    """
    half = len(polygons) // 2
    shapes = []
    for flat_dst, flat_src in zip(polygons[:half], polygons[half:]):
        if len(flat_dst) != 8 or len(flat_src) != 8:
            continue
        dst_quad = list(zip(flat_dst[0::2], flat_dst[1::2]))
        src = list(zip(flat_src[0::2], flat_src[1::2]))
        # The phone draws its quads from the top-left going down the left
        # edge (its rectangles are (0,0) (0,1) (1,1) (1,0)); match the
        # stretch to that order rather than assuming ours.
        phone_unit = [(0.0, 0.0), (0.0, 1.0), (1.0, 1.0), (1.0, 0.0)]
        try:
            stretch = homography(phone_unit, dst_quad)
        except np.linalg.LinAlgError:
            continue
        dst = [apply_homography(stretch, p) for p in src]
        # Phone order TL, BL, BR, TR to ours, TL, TR, BR, BL.
        reorder = [0, 3, 2, 1]
        shapes.append(
            Shape(dst=[dst[i] for i in reorder], src=[src[i] for i in reorder])
        )
    return MappingLayout(shapes or [Shape()])
