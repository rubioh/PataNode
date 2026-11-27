"""Transform: offset, zoom, rotation and wrap, checked through an input whose
colour is its own uv, so each output pixel says where it was sampled from."""

import moderngl
import numpy as np
import pytest

from program.utils.transform.transform import Transform

W, H = 32, 16  # wide on purpose: rotation must not shear


@pytest.fixture(scope="module")
def ctx():
    try:
        context = moderngl.create_standalone_context()
    except Exception as error:
        pytest.skip(f"no usable GL context: {error}")
    yield context
    context.release()


@pytest.fixture
def setup(ctx):
    y, x = np.mgrid[0:H, 0:W]
    uv = np.stack([(x + 0.5) / W, (y + 0.5) / H, np.zeros_like(x), np.ones_like(x)], -1)
    source = ctx.texture((W, H), 4, uv.astype("f4").tobytes(), dtype="f4")
    source.filter = (moderngl.NEAREST, moderngl.NEAREST)

    program = Transform(ctx=ctx, win_size=(W, H))
    target = ctx.texture((W, H), 4, dtype="f4")
    program.connectFbos([ctx.framebuffer(color_attachments=[target])])
    yield program, source
    source.release()


def sample(setup, x, y, **params):
    """Where output pixel (x, y) sampled the input, or None if transparent."""
    program, source = setup
    for name, value in params.items():
        setattr(program, name, value)
    px = np.frombuffer(program.render([source]).read(), "f4").reshape(H, W, 4)[y, x]
    return None if px[3] < 0.5 else px[:2]


def centre(x, y):
    return np.array([(x + 0.5) / W, (y + 0.5) / H])


def test_identity(setup):
    np.testing.assert_allclose(sample(setup, 5, 3), centre(5, 3), atol=1e-6)


def test_offset_moves_the_picture(setup):
    # Shifted a quarter frame right and up: pixel (12, 7) shows what was at (4, 3).
    got = sample(setup, 12, 7, offset_x=0.25, offset_y=0.25)
    np.testing.assert_allclose(got, centre(4, 3), atol=1e-6)


def test_offset_leaves_transparent_edge(setup):
    assert sample(setup, 2, 8, offset_x=0.25) is None


def test_zoom_two_doubles_size_around_centre(setup):
    # Pixel (20, 10) sits 4.5 px right, 2.5 px up of centre; at zoom 2 it
    # samples half as far out, at (18.25, 9.25): texel (18, 9).
    got = sample(setup, 20, 10, zoom=2.0)
    np.testing.assert_allclose(got, centre(18, 9), atol=1e-6)


def test_zoom_out_leaves_transparent_border(setup):
    assert sample(setup, 0, 0, zoom=0.5) is None


def test_pivot_keeps_its_point_fixed(setup):
    got = sample(setup, 0, 0, zoom=3.0, pivot_x=0.5 / W, pivot_y=0.5 / H)
    np.testing.assert_allclose(got, centre(0, 0), atol=1e-6)


def test_rotate_quarter_turn_in_square_pixels(setup):
    # 90 degrees counter-clockwise: what was 4 px right of centre is now 4 px
    # above it. Equal pixel distances despite the 2:1 frame.
    got = sample(setup, 15, 11, rotate=90.0)  # 3.5 px above centre (x=15.5 ~ 16)
    expected = [0.5 + 3.5 / W, 0.5 + 0.5 / H]
    np.testing.assert_allclose(got, expected, atol=0.04)


def test_wrap_repeat_and_mirror(setup):
    repeat = sample(setup, 2, 8, offset_x=0.25, wrap=1.0)
    np.testing.assert_allclose(repeat, centre(2 + 24, 8), atol=1e-6)
    mirror = sample(setup, 2, 8, offset_x=0.25, wrap=2.0)
    np.testing.assert_allclose(mirror, centre(5, 8), atol=1e-6)


# Preview window --------------------------------------------------------------


@pytest.fixture(scope="module")
def qapp():
    import os

    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PyQt5.QtWidgets import QApplication

    yield QApplication.instance() or QApplication([])


@pytest.fixture
def window(qapp, setup, ctx):
    from types import SimpleNamespace

    from program.utils.transform.preview import TransformPreviewWindow

    program, source = setup
    node = SimpleNamespace(program=program, scene=SimpleNamespace(app=None, ctx=ctx))
    window = TransformPreviewWindow(node)
    yield window
    window.close()


def expression(program, name):
    return program.adaptable_parameters_dict["program"][name]["eval_function"]["value"]


def test_window_controls_write_saved_expressions(window, setup):
    program, _ = setup
    _slider, spin, *_ = window.controls["zoom"]
    spin.setValue(2.5)
    assert float(expression(program, "zoom")) == 2.5
    window.wrap_box.setCurrentIndex(2)
    assert float(expression(program, "wrap")) == 2.0

    window.reset()
    assert expression(program, "zoom") == "x"
    assert spin.value() == 1.0


def test_window_zoom_slider_is_logarithmic(window, setup):
    slider, spin, *_ = window.controls["zoom"]
    slider.setValue(slider.maximum() // 2)
    # Halfway on a 0.05..8 log scale is the geometric mean, about 0.63.
    assert abs(spin.value() - (0.05 * 8.0) ** 0.5) < 0.01


def test_window_shows_offered_frames(window, setup, ctx):
    program, source = setup
    window.offerFrame(program.render([source]), ctx)
    assert window.view.pixmap() is not None and not window.view.pixmap().isNull()


@pytest.mark.parametrize(
    "params", [{"zoom": 0.73}, {"zoom": 0.5, "rotate": 3.0}, {"wrap": 2.0, "zoom": 0.7}]
)
def test_no_bleed_from_the_opposite_edge(ctx, params):
    # Red on the left half only, in a repeating texture like every FBO.
    w, h = 192, 108
    pixels = np.zeros((h, w, 4), "f4")
    pixels[:, : w // 2] = (1, 0, 0, 1)
    source = ctx.texture((w, h), 4, pixels.tobytes(), dtype="f4")

    program = Transform(ctx=ctx, win_size=(w, h))
    target = ctx.texture((w, h), 4, dtype="f4")
    program.connectFbos([ctx.framebuffer(color_attachments=[target])])
    for name, value in params.items():
        setattr(program, name, value)
    out = np.frombuffer(program.render([source]).read(), "f4").reshape(h, w, 4)
    # Only rows through the middle: rotation tilts the red/clear boundary.
    middle = out[h // 2 - 2 : h // 2 + 2]
    if params.get("wrap") == 2.0:
        # Mirror: the right side shows the mirrored left (red) past the
        # image edge, but never a blend of both edges inside it.
        assert middle[:, w // 2 + 2 : w // 2 + 20, 0].max() < 1e-3
    else:
        assert middle[:, w // 2 + 4 :, 0].max() < 1e-3
