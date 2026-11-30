"""Squircles: the drawn-figure distance field, its blending in Buffer A, and
the figure editor's undo/redo plumbing."""

import copy
import math
import os
from types import SimpleNamespace

import moderngl
import numpy as np
import pytest

from program.scene.squircles.figures import (
    DATA_WIDTH,
    box_of,
    make_figure,
    pack_figures,
    rotate_figure,
    sanitize,
    scale_figure,
)
from program.scene.squircles.palette import (
    DEFAULT_PALETTE,
    default_palette,
    palette_colors,
    sanitize_palette,
)
from program.scene.squircles.squircles import Squircles

W, H = 64, 36


# Figure field (figures_sdf.glsl) -----------------------------------------

ASPECT = 16 / 9
FIELD_WIN = (640, 360)  # the field is rendered at half: 320 x 180


def field_program(ctx):
    program = Squircles(ctx=ctx, win_size=FIELD_WIN)
    program.connectFbos(
        [
            ctx.framebuffer(color_attachments=[ctx.texture(FIELD_WIN, 4, dtype="f4")])
            for _ in range(3)
        ]
    )
    return program


def static_field(program, figures):
    """The figures' field in frame heights, top row first, and the
    pixel-proportional position (x * aspect, y down) of each texel centre."""
    program.setFigures(figures)
    program.render({"time": 1.0})
    width, height = program.static_texture.size
    field = np.frombuffer(program.static_texture.read(), dtype="f4")
    field = field.reshape(height, width)[::-1] / 7.0
    ys, xs = np.mgrid[0:height, 0:width]
    points = np.stack([(xs + 0.5) / width * ASPECT, (ys + 0.5) / height], axis=-1)
    return field, points


def to_local(points, center, angle):
    """Pixel-proportional points into a figure's own frame (rotated by -angle)."""
    c, s = math.cos(angle), math.sin(angle)
    q = points - center
    return np.stack([q[..., 0] * c + q[..., 1] * s, -q[..., 0] * s + q[..., 1] * c], -1)


def exact_box(points, center, half, angle):
    q = np.abs(to_local(points, center, angle)) - half
    outside = np.hypot(np.maximum(q[..., 0], 0), np.maximum(q[..., 1], 0))
    return outside + np.minimum(np.maximum(q[..., 0], q[..., 1]), 0)


def exact_ellipse(points, center, half, angle, samples=40000):
    """By brute force: the nearest of many points on the outline."""
    from scipy.spatial import cKDTree

    t = np.linspace(0, 2 * np.pi, samples, endpoint=False)
    c, s = math.cos(angle), math.sin(angle)
    local = np.stack([half[0] * np.cos(t), half[1] * np.sin(t)], 1)
    outline = local @ np.array([[c, s], [-s, c]]) + center
    distance, _ = cKDTree(outline).query(points.reshape(-1, 2))
    q = to_local(points, center, angle)
    inside = (q[..., 0] / half[0]) ** 2 + (q[..., 1] / half[1]) ** 2 < 1
    return np.where(inside, -1, 1) * distance.reshape(points.shape[:-1])


def assert_matches(field, exact, tolerance=2e-5):
    """Within tolerance frame heights (2e-5 is 0.02 px at 1080p) near the
    edge, where it shows, and well beyond it, where the rings follow it."""
    near = np.abs(exact) < 0.5
    assert np.abs(field - exact)[near].max() < tolerance


def test_no_figures_is_far_everywhere(ctx):
    field, _ = static_field(field_program(ctx), [])
    assert np.all(field * 7.0 == 1e3)


def test_circle_is_exact(ctx):
    circle = make_figure(
        "ellipse", [[0.5 - 0.25 / ASPECT, 0.25], [0.5 + 0.25 / ASPECT, 0.75]]
    )
    field, points = static_field(field_program(ctx), [circle])
    exact = np.hypot(points[..., 0] - 0.5 * ASPECT, points[..., 1] - 0.5) - 0.25
    assert_matches(field, exact)


def test_rotated_thin_ellipse_is_exact(ctx):
    # The old rasterised field drew curves as pixel staircases; the closed
    # form ellipse distance loses precision this thin in float.
    ellipse = make_figure("ellipse", [[0.3, 0.45], [0.7, 0.55]], angle=0.6)
    field, points = static_field(field_program(ctx), [ellipse])
    exact = exact_ellipse(points, [0.5 * ASPECT, 0.5], (0.2 * ASPECT, 0.05), 0.6)
    assert_matches(field, exact, tolerance=4e-5)  # the reference's sampling


def test_rotated_rect_is_exact(ctx):
    rect = make_figure("rect", [[0.35, 0.3], [0.65, 0.7]], angle=0.4)
    field, points = static_field(field_program(ctx), [rect])
    exact = exact_box(points, [0.5 * ASPECT, 0.5], (0.15 * ASPECT, 0.2), 0.4)
    assert_matches(field, exact)


def test_freeform_square_matches_the_rect(ctx):
    corners = [[0.35, 0.3], [0.65, 0.3], [0.65, 0.7], [0.35, 0.7]]
    program = field_program(ctx)
    shape, _ = static_field(program, [make_figure("shape", corners)])
    rect, _ = static_field(program, [make_figure("rect", [corners[0], corners[2]])])
    assert np.abs(shape - rect).max() < 2e-5


def test_stroke_is_exact(ctx):
    stroke = make_figure("stroke", [[0.2, 0.5], [0.8, 0.5]], width=0.05)
    field, points = static_field(field_program(ctx), [stroke])
    a, b = np.array([0.2 * ASPECT, 0.5]), np.array([0.8 * ASPECT, 0.5])
    h = np.clip(((points - a) @ (b - a)) / ((b - a) @ (b - a)), 0, 1)[..., None]
    exact = np.linalg.norm(points - a - h * (b - a), axis=-1) - 0.025
    assert_matches(field, exact)


def test_long_stroke_spanning_texture_rows(ctx):
    # More points than one row of the figure texture holds.
    t = np.linspace(0, 1, 3 * DATA_WIDTH)
    points = np.stack([0.1 + 0.8 * t, 0.5 + 0.2 * np.sin(t * 6)], 1)
    stroke = make_figure("stroke", points, width=0.02)
    texels, count = pack_figures([stroke])
    assert count == 1 and texels.shape[0] > 3
    field, grid = static_field(field_program(ctx), [stroke])
    centre = (0.5 * ASPECT, 0.5 + 0.2 * np.sin(3))  # t = 0.5
    i = int(centre[1] * field.shape[0])
    j = int(centre[0] / ASPECT * field.shape[1])
    assert field[i, j] < 0


def test_eraser_cuts_only_what_came_before(ctx):
    circle = make_figure("ellipse", [[0.3, 0.2], [0.7, 0.8]])
    eraser = make_figure("stroke", [[0.3, 0.5], [0.7, 0.5]], width=0.1, erase=True)
    later = make_figure("rect", [[0.48, 0.47], [0.52, 0.53]])
    field, _ = static_field(field_program(ctx), [circle, eraser, later])
    height, width = field.shape

    def at(x, y):
        return field[int(y * height), int(x * width)]

    assert at(0.42, 0.5) > 0  # the circle, erased
    assert at(0.5, 0.5) < 0  # drawn after the eraser: kept
    assert at(0.5, 0.3) < 0  # the circle away from the eraser


def test_figures_off_the_box_do_not_change_the_field(ctx):
    # The shader skips figures by bounding box: one far away must leave the
    # field exactly as without it wherever the other figure is nearer.
    near = make_figure("ellipse", [[0.1, 0.1], [0.3, 0.4]])
    far = make_figure("rect", [[0.8, 0.7], [0.9, 0.9]])
    program = field_program(ctx)
    alone, _ = static_field(program, [near])
    both, _ = static_field(program, [near, far])
    closer_to_near = alone < 0.2
    assert np.array_equal(alone[closer_to_near], both[closer_to_near])


def two_circles(gap):
    """Two circles of radius 0.15 frame heights, side by side with gap
    between them, and the point midway."""
    r, cy = 0.15, 0.5
    left_x = 0.5 * ASPECT - r - gap / 2
    right_x = 0.5 * ASPECT + r + gap / 2

    def circle(cx):
        return make_figure(
            "ellipse", [[(cx - r) / ASPECT, cy - r], [(cx + r) / ASPECT, cy + r]]
        )

    return [circle(left_x), circle(right_x)]


def midpoint_value(field):
    height, width = field.shape
    return field[height // 2, width // 2]


def test_figures_merge_smoothly(ctx):
    program = field_program(ctx)
    circles = two_circles(gap=0.02)
    program.figure_smooth = 0.0
    hard, points = static_field(program, circles)
    program.figure_smooth = 0.6  # map units: 0.086 frame heights
    smooth, _ = static_field(program, circles)
    # Hard: exactly the nearer circle; the gap stays open.
    centres = [0.5 * ASPECT - 0.16, 0.5 * ASPECT + 0.16]
    exact = np.minimum(
        *[np.hypot(points[..., 0] - cx, points[..., 1] - 0.5) - 0.15 for cx in centres]
    )
    assert_matches(hard, exact, tolerance=1e-4)  # k is 1e-4 map units, not 0
    assert midpoint_value(hard) > 0
    # Smooth: a bridge fills the gap.
    assert midpoint_value(smooth) < 0
    # Far from the junction the circles keep their exact shape.
    height, width = hard.shape
    left_edge = hard[height // 2, : width // 4]
    assert np.array_equal(left_edge, smooth[height // 2, : width // 4])


def test_changing_figure_smooth_redraws_the_field(ctx):
    program = field_program(ctx)
    program.setFigures(two_circles(gap=0.02))
    program.figure_smooth = 0.0
    program.render({"time": 1.0})
    width, height = program.static_texture.size
    before = np.frombuffer(program.static_texture.read(), dtype="f4").copy()
    program.figure_smooth = 0.6  # no setFigures: the value alone must redraw
    program.render({"time": 1.0})
    after = np.frombuffer(program.static_texture.read(), dtype="f4")
    assert not np.array_equal(before, after)


def test_overlapping_figures_keep_the_deeper_inside(ctx):
    # A pixel inside one figure and inside the next one's box used to skip
    # that figure: inside the overlap the field kept the first one's
    # shallower distance (what Carve mode's holes are shaped by).
    program = field_program(ctx)
    program.figure_smooth = 0.0
    big = make_figure("rect", [[0.1, 0.1], [0.9, 0.9]])
    r = 0.2
    deep = make_figure(
        "ellipse", [[0.75 - r / ASPECT, 0.5 - r], [0.75 + r / ASPECT, 0.5 + r]]
    )
    field, points = static_field(program, [big, deep])
    box = exact_box(points, [0.5 * ASPECT, 0.5], (0.4 * ASPECT, 0.4), 0.0)
    circle = np.hypot(points[..., 0] - 0.75 * ASPECT, points[..., 1] - 0.5) - r
    assert_matches(field, np.minimum(box, circle))


@pytest.mark.parametrize("kind", ["stroke", "shape", "rect", "ellipse"])
def test_every_kind_draws(ctx, kind):
    points = [[0.3, 0.3], [0.7, 0.35], [0.5, 0.7]]
    if kind in ("rect", "ellipse"):
        points = [points[0], points[-1]]
    field, _ = static_field(field_program(ctx), [make_figure(kind, points, width=0.05)])
    assert (field < 0).any()


def test_pack_figures_skips_what_cannot_draw():
    figures = [
        make_figure("shape", [[0.1, 0.1], [0.2, 0.2]]),  # not a polygon yet
        make_figure("stroke", []),
        make_figure("rect", [[0.1, 0.1], [0.3, 0.3]], angle=0.5),
    ]
    texels, count = pack_figures(figures)
    assert count == 1
    header = texels.reshape(-1, 4)
    assert header[0, 0] == 2 and header[0, 3] == 2  # rect, two points
    assert header[1, 1] == pytest.approx(0.5)  # its angle


def test_sanitize_keeps_angles_and_upgrades_old_figures():
    old = {"kind": "ellipse", "points": [[0, 0], [1, 1]], "width": 0.03}
    assert sanitize([old])[0]["angle"] == 0.0
    turned = make_figure("rect", [[0, 0], [1, 1]], angle=1.0)
    assert sanitize([turned]) == [turned]
    # Only rects and ellipses carry an angle; strokes rotate their points.
    assert make_figure("stroke", [[0, 0]], angle=1.0)["angle"] == 0.0


def test_sanitize_drops_malformed_figures():
    good = make_figure("rect", [[0, 0], [1, 1]])
    figures = sanitize([good, {"kind": "star", "points": []}, {"points": []}, None])
    assert figures == [good]


# Program ----------------------------------------------------------------


@pytest.fixture(scope="module")
def ctx():
    try:
        context = moderngl.create_standalone_context()
    except Exception as error:
        pytest.skip(f"no usable GL context: {error}")
    yield context
    context.release()


def make_program(ctx):
    program = Squircles(ctx=ctx, win_size=(W, H))
    program.connectFbos(
        [
            ctx.framebuffer(color_attachments=[ctx.texture((W, H), 4, dtype="f4")])
            for _ in range(3)
        ]
    )
    return program


def terrace_index(program, mode, figures):
    """Buffer A's green channel: 0 inside the shapes, terrace + 1 outside."""
    program.static_mode = mode
    program.setFigures(figures)
    program.render({"time": 3.0})
    data = np.frombuffer(program.fbos[0].color_attachments[0].read(), dtype="f4")
    return data.reshape(H, W, 4)[..., 1]


FULL_FRAME = [make_figure("rect", [[-0.1, -0.1], [1.1, 1.1]])]


def test_declared_uniforms_are_bound(ctx):
    program = make_program(ctx)
    uniforms = program.programs_uniforms.uniforms
    assert set(uniforms["sdf_"]) == {
        "iTime",
        "iResolution",
        "static_sdf",
        "static_mode",
        "static_smooth",
        "shape_count",
        "static_color_blend",
        "static_priority",
        "terrace_min",
        "terrace_max",
        "wander",
        "wander_speed",
    }


def test_merge_fills_the_drawn_area(ctx):
    program = make_program(ctx)
    assert np.all(terrace_index(program, 0.0, FULL_FRAME) == 0)


def test_carve_empties_the_drawn_area(ctx):
    program = make_program(ctx)
    assert np.all(terrace_index(program, 1.0, FULL_FRAME) > 0)


def buffer_a(program, time=3.0):
    program.render({"time": time})
    data = np.frombuffer(program.fbos[0].color_attachments[0].read(), dtype="f4")
    return data.reshape(H, W, 4)


def test_shape_count_adds_shapes(ctx):
    program = make_program(ctx)
    assert program.shape_count == 16.0
    inside = {}
    for count in (0.0, 4.0, 4.5, 5.0, 16.0):
        program.shape_count = count
        inside[count] = buffer_a(program)[..., 1] == 0
    assert not inside[0.0].any()
    # A union only grows: every count covers what a smaller one did.
    assert np.all(inside[16.0] >= inside[4.0])
    # Half a shape is on its way in: between four and five.
    assert inside[4.0].sum() <= inside[4.5].sum() <= inside[5.0].sum()


def test_static_weight_follows_the_figures(ctx):
    program = make_program(ctx)
    program.setFigures([])
    assert np.all(buffer_a(program)[..., 2] == 0)

    program.setFigures([make_figure("rect", [[0, 0], [0.5, 1]])])
    weight = buffer_a(program)[..., 2]
    # Image rows start at the bottom; the figure covers the left half.
    assert weight[:, : W // 4].mean() > 0.9
    assert weight[:, -W // 8 :].mean() < weight[:, : W // 4].mean()


def test_priority_gives_the_figure_its_own_colour_inside(ctx):
    program = make_program(ctx)
    # A figure over the whole centre, where moving shapes overlap it.
    figure = make_figure("ellipse", [[0.2, 0.1], [0.8, 0.9]])
    program.setFigures([figure])
    # Buffer A rows start at the bottom: y up from 0 to 1.
    ys, xs = np.mgrid[0:H, 0:W]
    u, v = (xs + 0.5) / W, 1 - (ys + 0.5) / H
    deep_inside = ((u - 0.5) / 0.3) ** 2 + ((v - 0.5) / 0.4) ** 2 < 0.6

    program.static_priority = 0.0
    even = buffer_a(program, time=20.0)[..., 2]
    program.static_priority = 1.0
    dominant = buffer_a(program, time=20.0)[..., 2]

    assert np.all(dominant[deep_inside] > 0.99)
    assert np.all(dominant >= even - 1e-6)
    # Moving shapes overlapping the figure did take colour from it before.
    assert even[deep_inside].min() < 0.99


def test_priority_changes_nothing_without_figures(ctx):
    program = make_program(ctx)
    program.setFigures([])
    program.static_priority = 0.0
    even = buffer_a(program).copy()
    program.static_priority = 1.0
    assert np.array_equal(buffer_a(program), even)


def ring_density(program, time):
    """Rings per unit of distance in Buffer A, recovered from its channels:
    outside the shapes, terrace index + 1 = floor(d * X) + 1."""
    data = buffer_a(program, time)
    outside = data[..., 0] > 0
    d, index = data[..., 0][outside], data[..., 1][outside]
    for x in np.arange(0.05, 12.0, 0.01):
        if np.mean(np.floor(d * x) + 1 == index) > 0.99:
            return x
    return None


def test_terrace_rings_breathe_between_min_and_max(ctx):
    program = make_program(ctx)
    program.terrace_min, program.terrace_max = 2.0, 2.0
    assert ring_density(program, 0.0) == pytest.approx(2.0, abs=0.02)
    assert ring_density(program, 9.0) == pytest.approx(2.0, abs=0.02)

    program.terrace_min, program.terrace_max = 0.5, 8.0
    # cos(0) = 1: the max; cos(pi) at t = pi / 0.17: the min.
    assert ring_density(program, 0.0) == pytest.approx(8.0, abs=0.05)
    assert ring_density(program, math.pi / 0.17) == pytest.approx(0.5, abs=0.02)


def shape_centres(program, times):
    """Centroid of the inside of Buffer A at each time, in frame units from
    the centre (x right, y up); None when nothing is on screen."""
    centres = []
    ys, xs = np.mgrid[0:H, 0:W]
    for t in times:
        inside = buffer_a(program, t)[..., 1] == 0
        if not inside.any():
            centres.append(None)
            continue
        centres.append(
            (
                (xs[inside].mean() + 0.5) / H - W / H / 2,
                (ys[inside].mean() + 0.5) / H - 0.5,
            )
        )
    return centres


def test_wander_roams_the_whole_frame(ctx):
    program = make_program(ctx)
    program.shape_count = 1.0  # the big first shape alone
    program.wander = 1.0
    program.wander_speed = 0.2
    centres = shape_centres(program, np.arange(0, 600, 6.0))
    seen = [c for c in centres if c is not None]
    assert len(seen) >= 0.9 * len(centres)
    quadrants = {(x > 0, y > 0) for x, y in seen}
    assert len(quadrants) == 4
    # Not an orbit: its distance from the centre varies freely.
    radii = np.hypot(*np.array(seen).T)
    assert radii.max() > 2.5 * max(radii.min(), 0.02)


def test_wander_zero_keeps_the_original_motion(ctx):
    program = make_program(ctx)
    program.shape_count = 1.0
    original = [buffer_a(program, t)[..., 1].copy() for t in (5.0, 50.0)]
    program.wander = 1.0
    wandering = buffer_a(program, 50.0)[..., 1].copy()
    assert not np.array_equal(wandering, original[1])
    program.wander = 0.0
    again = [buffer_a(program, t)[..., 1] for t in (5.0, 50.0)]
    for a, b in zip(original, again):
        assert np.array_equal(a, b)


def test_colour_offset_only_touches_the_figures(ctx):
    program = make_program(ctx)

    def frame(offset):
        program.static_time_offset = offset
        texture = program.render({"time": 7.0})
        return np.frombuffer(texture.read(), dtype="f4").reshape(H, W, 4)

    program.setFigures([])
    assert np.array_equal(frame(0.0), frame(3.0))

    program.setFigures([make_figure("rect", [[0, 0], [0.5, 1]])])
    changed = np.abs(frame(0.0) - frame(3.0)).max(axis=2) > 1e-3
    assert changed[:, : W // 4].mean() > 0.5


def test_output_is_clamped_and_finite(ctx):
    program = make_program(ctx)
    program.setFigures([make_figure("ellipse", [[0.2, 0.2], [0.6, 0.8]])])
    texture = program.render({"time": 12.0})
    rgba = np.frombuffer(texture.read(), dtype="f4")
    assert np.isfinite(rgba).all()
    assert rgba.min() >= 0.0 and rgba.max() <= 1.0


# Editor -----------------------------------------------------------------


@pytest.fixture(scope="module")
def qapp():
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PyQt5.QtWidgets import QApplication

    return QApplication.instance() or QApplication([])


class FakeNode:
    def __init__(self, program):
        self.program = program
        self.figures = []
        self.palette = default_palette()
        self.scene = SimpleNamespace(history=None)

    def setFigures(self, figures):
        self.figures = sanitize(figures)

    def setPalette(self, palette):
        self.palette = sanitize_palette(palette)
        self.program.palette = self.palette


def test_editor_undo_redo_clear(ctx, qapp):
    from program.scene.squircles.figure_editor import FigureEditorWindow

    node = FakeNode(make_program(ctx))
    editor = FigureEditorWindow(node)
    rect = make_figure("rect", [[0.1, 0.1], [0.4, 0.4]])
    ellipse = make_figure("ellipse", [[0.5, 0.5], [0.9, 0.9]])

    editor.endFigure(rect)
    editor.endFigure(ellipse)
    assert node.figures == [rect, ellipse]

    editor.undo()
    assert node.figures == [rect]
    editor.redo()
    assert node.figures == [rect, ellipse]

    editor.clear()
    assert node.figures == []
    editor.undo()
    assert node.figures == [rect, ellipse]


def test_editor_writes_look_controls_as_expressions(ctx, qapp):
    from program.scene.squircles.figure_editor import FigureEditorWindow

    node = FakeNode(make_program(ctx))
    editor = FigureEditorWindow(node)
    assert editor.spins["shape_count"][0].value() == 16.0
    editor.spins["shape_count"][0].setValue(8)
    editor.spins["static_time_offset"][0].setValue(4.5)
    apd = node.program.adaptable_parameters_dict
    assert apd["sdf_program"]["shape_count"]["eval_function"]["value"] == "8.0"
    assert apd["shade_program"]["static_time_offset"]["eval_function"]["value"] == "4.5"


def test_editor_writes_blend_as_expressions(ctx, qapp):
    from program.scene.squircles.figure_editor import FigureEditorWindow

    node = FakeNode(make_program(ctx))
    editor = FigureEditorWindow(node)
    editor.mode_box.setCurrentIndex(1)
    editor.spins["static_smooth"][0].setValue(0.75)
    apd = node.program.adaptable_parameters_dict["sdf_program"]
    assert apd["static_mode"]["eval_function"]["value"] == "1.0"
    assert apd["static_smooth"]["eval_function"]["value"] == "0.75"


def mouse(canvas, kind, frame_point, shift=False):
    """Send a left-button mouse event at a frame-relative point."""
    mouse_at(canvas, kind, canvas.toWidget(frame_point), shift)


def mouse_at(canvas, kind, pos, shift=False):
    """Send a left-button mouse event at a widget position."""
    from PyQt5.QtCore import QEvent, Qt
    from PyQt5.QtGui import QMouseEvent
    from PyQt5.QtWidgets import QApplication

    event_type = {
        "press": QEvent.MouseButtonPress,
        "move": QEvent.MouseMove,
        "release": QEvent.MouseButtonRelease,
    }[kind]
    buttons = Qt.NoButton if kind == "release" else Qt.LeftButton
    modifiers = Qt.ShiftModifier if shift else Qt.NoModifier
    event = QMouseEvent(event_type, pos, Qt.LeftButton, buttons, modifiers)
    QApplication.sendEvent(canvas, event)


def select_tool(editor):
    editor.tool_group.button(0).click()
    assert editor.tool()[0] == "select"


def make_editor(ctx, figures):
    from program.scene.squircles.figure_editor import FigureEditorWindow

    node = FakeNode(make_program(ctx))
    node.setFigures(figures)
    editor = FigureEditorWindow(node)
    editor.resize(960, 640)
    editor.canvas.resize(960, 540)
    return node, editor


def test_select_and_drag_moves_the_figure(ctx, qapp):
    rect = make_figure("rect", [[0.1, 0.1], [0.3, 0.3]])
    node, editor = make_editor(ctx, [rect])
    select_tool(editor)

    mouse(editor.canvas, "press", [0.2, 0.2])
    assert editor.selected == 0
    mouse(editor.canvas, "move", [0.4, 0.5])
    mouse(editor.canvas, "move", [0.6, 0.7])
    mouse(editor.canvas, "release", [0.6, 0.7])

    moved = node.figures[0]["points"]
    assert moved[0] == pytest.approx([0.5, 0.6], abs=1e-3)
    assert moved[1] == pytest.approx([0.7, 0.8], abs=1e-3)

    # One undo step for the whole drag.
    editor.undo()
    assert np.allclose(node.figures[0]["points"], rect["points"])


def test_click_selects_topmost_and_does_not_add_undo_step(ctx, qapp):
    below = make_figure("rect", [[0.1, 0.1], [0.5, 0.5]])
    above = make_figure("ellipse", [[0.2, 0.2], [0.4, 0.4]])
    node, editor = make_editor(ctx, [below, above])
    select_tool(editor)

    mouse(editor.canvas, "press", [0.3, 0.3])
    mouse(editor.canvas, "release", [0.3, 0.3])
    assert editor.selected == 1
    assert editor._undo == []

    mouse(editor.canvas, "press", [0.12, 0.12])  # outside the ellipse
    mouse(editor.canvas, "release", [0.12, 0.12])
    assert editor.selected == 0

    mouse(editor.canvas, "press", [0.9, 0.9])  # empty space
    mouse(editor.canvas, "release", [0.9, 0.9])
    assert editor.selected is None


def test_strokes_are_selectable_and_deletable(ctx, qapp):
    stroke = make_figure("stroke", [[0.1, 0.5], [0.9, 0.5]], width=0.01)
    node, editor = make_editor(ctx, [stroke])
    select_tool(editor)

    mouse(editor.canvas, "press", [0.5, 0.5])
    mouse(editor.canvas, "release", [0.5, 0.5])
    assert editor.selected == 0

    editor.deleteSelected()
    assert node.figures == []
    assert editor.selected is None
    editor.undo()
    assert node.figures == [stroke]


def size_of(figure):
    points = np.asarray(figure["points"])
    return points.max(axis=0) - points.min(axis=0)


def drag_handle(editor, handle, dx, dy, shift=False):
    """Drag a resize handle of the selected figure by (dx, dy) widget pixels."""
    from PyQt5.QtCore import QPointF

    canvas = editor.canvas
    box = canvas.selectionBox(editor.selectedFigure())
    start = canvas.handlePositions(box)[handle]
    end = start + QPointF(dx, dy)
    mouse_at(canvas, "press", start)
    mouse_at(canvas, "move", (start + end) / 2, shift)
    mouse_at(canvas, "move", end, shift)
    mouse_at(canvas, "release", end, shift)


def selected_editor(ctx, figure):
    node, editor = make_editor(ctx, [figure])
    select_tool(editor)
    editor.select(0)
    return node, editor


def test_corner_handle_scales_from_the_opposite_corner(ctx, qapp):
    rect = make_figure("rect", [[0.2, 0.2], [0.4, 0.4]])
    node, editor = selected_editor(ctx, rect)
    # The rect is 192 x 108 px; grow it by about that much.
    drag_handle(editor, "bottom_right", 192, 108)

    resized = node.figures[0]
    assert size_of(resized) == pytest.approx([0.4, 0.4], abs=0.02)
    assert resized["points"][0] == pytest.approx([0.2, 0.2], abs=0.01)

    editor.undo()
    assert np.allclose(node.figures[0]["points"], rect["points"])


def test_side_handle_scales_one_axis(ctx, qapp):
    rect = make_figure("ellipse", [[0.4, 0.4], [0.6, 0.6]])
    node, editor = selected_editor(ctx, rect)
    drag_handle(editor, "left", -192, 50)  # the vertical drag is ignored

    width, height = size_of(node.figures[0])
    assert width == pytest.approx(0.4, abs=0.02)
    assert height == pytest.approx(0.2, abs=1e-6)
    assert node.figures[0]["points"][1][0] == pytest.approx(0.6, abs=0.01)


def test_shift_keeps_proportions(ctx, qapp):
    rect = make_figure("rect", [[0.2, 0.2], [0.4, 0.4]])
    node, editor = selected_editor(ctx, rect)
    drag_handle(editor, "bottom_right", 192, 0, shift=True)

    width, height = size_of(node.figures[0])
    assert width == pytest.approx(0.4, abs=0.02)
    assert height == pytest.approx(width, abs=0.02)


def test_resizing_a_stroke_scales_its_thickness(ctx, qapp):
    stroke = make_figure("stroke", [[0.2, 0.3], [0.4, 0.5]], width=0.04)
    node, editor = selected_editor(ctx, stroke)
    box = editor.canvas.selectionBox(stroke)
    drag_handle(editor, "bottom_right", box.width(), box.height())

    assert node.figures[0]["width"] == pytest.approx(0.08, rel=0.05)


def test_resize_cannot_collapse_a_figure(ctx, qapp):
    rect = make_figure("rect", [[0.2, 0.2], [0.4, 0.4]])
    node, editor = selected_editor(ctx, rect)
    box = editor.canvas.selectionBox(rect)
    drag_handle(editor, "right", -box.width(), 0)  # onto the anchor

    assert size_of(node.figures[0])[0] > 0


# Rotation -----------------------------------------------------------------


# 0.2 x 0.2 frame units is 192 x 108 pixels at 16:9.
UPRIGHT = make_figure("rect", [[0.4, 0.4], [0.6, 0.6]])


def test_rotation_keeps_rects_and_ellipses(ctx):
    turned = rotate_figure(UPRIGHT, [0.5, 0.5], 0.7)
    assert turned["kind"] == "rect"
    assert turned["angle"] == pytest.approx(0.7)
    # Turned around its own centre: the box is unchanged.
    assert np.allclose(turned["points"], UPRIGHT["points"])

    program = field_program(ctx)
    upright, _ = static_field(program, [UPRIGHT])
    rotated, _ = static_field(program, [turned])
    assert (rotated < 0).sum() == pytest.approx((upright < 0).sum(), rel=0.02)


def test_quarter_turn_swaps_pixel_width_and_height(ctx):
    turned = rotate_figure(UPRIGHT, [0.5, 0.5], math.pi / 2)
    field, _ = static_field(field_program(ctx), [turned])
    rows, cols = np.nonzero(field < 0)
    height, width = field.shape
    # 108 px wide and 192 px tall at 1920 x 1080; within a field texel.
    assert (np.ptp(cols) + 1) / width == pytest.approx(108 / 960, abs=1.5 / width)
    assert (np.ptp(rows) + 1) / height == pytest.approx(192 / 540, abs=1.5 / height)


def test_rotation_moves_the_box_around_another_pivot():
    turned = rotate_figure(UPRIGHT, [0.3, 0.5], math.pi)
    center, half = box_of(turned)
    assert center == pytest.approx([0.1, 0.5])
    assert half == pytest.approx([0.1, 0.1])


def test_scaling_a_rotated_rect_stretches_its_own_axes():
    turned = make_figure("rect", [[0.4, 0.4], [0.6, 0.6]], angle=math.pi / 2)
    # A horizontal stretch on screen is the rect's height once turned 90.
    wider = scale_figure(turned, [0.5, 0.5], 2.0, 1.0)
    assert wider["kind"] == "rect" and wider["angle"] == turned["angle"]
    center, half = box_of(wider)
    assert center == pytest.approx([0.5, 0.5])
    assert half == pytest.approx([0.1, 0.2])


def test_full_turn_is_identity_and_strokes_keep_their_width():
    stroke = make_figure("stroke", [[0.1, 0.2], [0.3, 0.6]], width=0.05)
    turned = rotate_figure(stroke, [0.2, 0.4], 2 * math.pi)
    assert np.allclose(turned["points"], stroke["points"])
    assert turned["kind"] == "stroke" and turned["width"] == 0.05


def test_editor_outline_follows_the_angle(ctx, qapp):
    from PyQt5.QtCore import QPointF

    # A true square on screen (0.2 frame heights a side), turned into a
    # diamond: |x| + |y| <= 0.1 * sqrt(2) around its centre.
    half_w = 0.1 / ASPECT
    square = make_figure("rect", [[0.5 - half_w, 0.4], [0.5 + half_w, 0.6]])
    turned = rotate_figure(square, [0.5, 0.5], math.pi / 4)
    _node, editor = make_editor(ctx, [turned])
    canvas = editor.canvas
    area = canvas.areaPath(turned)
    centre, unit = canvas.toWidget([0.5, 0.5]), canvas.frameRect().height()

    def at(dx, dy):  # offsets in frame heights
        return centre + QPointF(dx * unit, dy * unit)

    assert not area.contains(at(0.09, 0.09))  # the upright square's corner
    assert area.contains(at(0.13, 0.0))  # past its edge, inside the diamond
    assert area.contains(at(0.0, -0.13))


def drag_knob(editor, degrees, shift=False):
    """Drag the rotate knob of the selected figure by an angle on screen."""
    from PyQt5.QtCore import QPointF

    canvas = editor.canvas
    box = canvas.selectionBox(editor.selectedFigure())
    knob, _base = canvas.rotateKnob(box)
    center = box.center()
    radius = math.hypot(knob.x() - center.x(), knob.y() - center.y())
    start = math.atan2(knob.y() - center.y(), knob.x() - center.x())
    mouse_at(canvas, "press", knob)
    for step in (0.5, 1.0):
        angle = start + math.radians(degrees) * step
        pos = center + QPointF(radius * math.cos(angle), radius * math.sin(angle))
        mouse_at(canvas, "move", pos, shift)
    mouse_at(canvas, "release", pos, shift)


def test_knob_rotates_around_the_centre(ctx, qapp):
    node, editor = selected_editor(ctx, UPRIGHT)
    drag_knob(editor, 90)

    turned = node.figures[0]
    assert turned["kind"] == "rect"
    assert turned["angle"] == pytest.approx(math.pi / 2, abs=0.02)
    assert np.allclose(turned["points"], UPRIGHT["points"], atol=0.01)

    editor.undo()
    assert node.figures == [UPRIGHT]


def test_shift_snaps_rotation_to_15_degrees(ctx, qapp):
    node, editor = selected_editor(ctx, UPRIGHT)
    drag_knob(editor, 50, shift=True)

    assert node.figures[0]["angle"] == pytest.approx(math.radians(45), abs=1e-6)


def test_snapping_back_to_upright_gives_angle_zero(ctx, qapp):
    node, editor = selected_editor(ctx, UPRIGHT)
    drag_knob(editor, 5, shift=True)  # snaps to 0
    assert node.figures[0]["angle"] == pytest.approx(0.0, abs=1e-9)


# Scenes saved before a uniform existed ------------------------------------


def test_scene_saved_before_new_uniforms_still_binds_them(ctx):
    """A scene saved before shape_count & co. existed restores a binding table
    without them. They must keep their default binding: dropping them leaves
    the GL uniforms at 0, i.e. no moving shapes at all, whatever the
    parameter is set to."""
    saved = make_program(ctx)
    old_bindings = copy.deepcopy(saved.getUniformsBinding()._all_bindings)
    for name in ("shape_count", "static_color_blend"):
        del old_bindings["sdf_"][name]
    del old_bindings["shade_"]["static_time_offset"]
    # And a customised binding the restore must keep.
    old_bindings["sdf_"]["static_smooth"]["param_name"] = "static_mode"

    program = make_program(ctx)
    program.restoreUniformsBinding(old_bindings)
    program.static_mode = 0.25
    program.render({"time": 3.0})

    assert program.sdf_program["shape_count"].value == 16.0
    assert program.sdf_program["static_color_blend"].value == 1.0
    assert program.shade_program["static_time_offset"].value == 2.0
    assert program.sdf_program["static_smooth"].value == 0.25


# Palette ------------------------------------------------------------------


def test_default_palette_is_the_original_shaders():
    a, b, c, d = (np.array(DEFAULT_PALETTE[k]) for k in "abcd")
    t = np.linspace(0, 1, 7)
    original = a + b * np.cos(6.28318 * (c * t[:, None] + d * 0.1))
    assert np.allclose(palette_colors(default_palette(), t), original, atol=1e-4)


def test_sanitize_palette_falls_back_per_field():
    palette = sanitize_palette(
        {"a": [1, 0, 0], "b": "nope", "c": [1, 2], "hue_shift": "30"}
    )
    assert palette["a"] == [1.0, 0.0, 0.0]
    assert palette["b"] == DEFAULT_PALETTE["b"]
    assert palette["c"] == DEFAULT_PALETTE["c"]
    assert palette["hue_shift"] == 30.0
    assert sanitize_palette(None) == default_palette()
    # A copy: editing it must not change the defaults.
    sanitize_palette(None)["a"][0] = 9.0
    assert DEFAULT_PALETTE["a"][0] == 0.204


def final_frame(program):
    texture = program.render({"time": 7.0})
    return np.frombuffer(texture.read(), dtype="f4").reshape(H, W, 4)


def test_palette_reaches_the_shader(ctx):
    program = make_program(ctx)
    default = final_frame(program).copy()

    shifted = default_palette()
    shifted["hue_shift"] = 60.0
    program.palette = shifted
    assert not np.allclose(final_frame(program), default, atol=1e-3)

    program.palette = default_palette()
    assert np.array_equal(final_frame(program), default)


def test_full_hue_turn_is_the_default(ctx):
    program = make_program(ctx)
    default = final_frame(program).copy()
    turned = default_palette()
    turned["hue_shift"] = 360.0
    program.palette = turned
    assert np.allclose(final_frame(program), default, atol=1e-4)


def test_palette_tab_edits_and_resets(ctx, qapp):
    from program.scene.squircles.figure_editor import FigureEditorWindow

    node = FakeNode(make_program(ctx))
    editor = FigureEditorWindow(node)
    panel = editor.palette_panel
    assert editor.tabs.tabText(1) == "Palette"

    panel.spins["a", 0].setValue(0.5)
    panel.hue_spin.setValue(-20.0)
    assert node.palette["a"] == [0.5, 0.396, 0.643]
    assert node.palette["hue_shift"] == -20.0
    assert panel.hue_slider.value() == -20

    panel.reset()
    assert node.palette == default_palette()
    assert panel.spins["a", 0].value() == pytest.approx(0.204)
    assert panel.hue_spin.value() == 0.0
