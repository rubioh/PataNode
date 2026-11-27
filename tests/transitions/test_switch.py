"""Switch: exactly one input is ever visible, for every mode."""

import moderngl
import numpy as np
import pytest

from program.transitions.switch.switch import MODES, Switch

WIN_SIZE = (64, 36)
GREEN = (0, 255, 0, 255)
RED = (255, 0, 0, 255)


@pytest.fixture(scope="module")
def ctx():
    try:
        context = moderngl.create_standalone_context()
    except Exception as error:
        pytest.skip(f"no usable GL context: {error}")
    yield context
    context.release()


@pytest.fixture(scope="module")
def setup(ctx):
    def solid(rgba):
        return ctx.texture((8, 8), 4, np.tile(np.array(rgba, np.uint8), 64).tobytes())

    program = Switch(ctx=ctx, win_size=WIN_SIZE)
    # The dissolve and scanline glow is white, which would read as "both
    # inputs visible" in colour checks; tested on its own below.
    program.edge = 0.0
    target = ctx.texture(WIN_SIZE, 4, dtype="f4")
    program.connectFbos([ctx.framebuffer(color_attachments=[target])])
    yield program, solid(GREEN), solid(RED)
    program.release()


def render(setup, mode, t, **params):
    program, a, b = setup
    program.mode = float(mode)
    program.t = t
    for name, value in params.items():
        setattr(program, name, value)
    pixels = program.render([a, b]).read()
    return np.frombuffer(pixels, dtype="f4").reshape(WIN_SIZE[1], WIN_SIZE[0], 4)


@pytest.mark.parametrize("mode", range(len(MODES)), ids=MODES)
def test_t0_shows_only_a(setup, mode):
    px = render(setup, mode, 0.0)
    np.testing.assert_allclose(px[18, 32], [0, 1, 0, 1], atol=0.01)
    assert px[..., 0].max() < 0.01


@pytest.mark.parametrize("mode", range(len(MODES)), ids=MODES)
def test_t1_shows_only_b(setup, mode):
    px = render(setup, mode, 1.0)
    np.testing.assert_allclose(px[18, 32], [1, 0, 0, 1], atol=0.01)
    assert px[..., 1].max() < 0.01


@pytest.mark.parametrize("mode", range(len(MODES)), ids=MODES)
def test_swap_point_is_empty(setup, mode):
    assert render(setup, mode, 0.5)[..., 3].max() < 0.01


@pytest.mark.parametrize("mode", range(len(MODES)), ids=MODES)
@pytest.mark.parametrize("t", [0.1, 0.3, 0.45, 0.55, 0.7, 0.9])
def test_never_both_visible(setup, mode, t):
    px = render(setup, mode, t)
    assert px[..., 0].max() < 0.01 or px[..., 1].max() < 0.01


def test_gap_blanks_around_swap(setup):
    assert render(setup, 0, 0.4, gap=0.3)[..., 3].max() < 0.01
    assert render(setup, 0, 0.3, gap=0.3)[..., 3].max() > 0.5
    setup[0].gap = 0.0


def test_missing_input_renders_transparent(setup):
    program, a, _ = setup
    program.mode, program.t = 0.0, 1.0
    px = np.frombuffer(program.render([a, None]).read(), dtype="f4")
    assert px.max() < 0.01


def test_slide_b_enters_from_the_side_opposite_to_a_exit(setup):
    # A leaves to the right (direction 0), so B arrives from the left.
    a_px = render(setup, 3, 0.25, direction=0.0, ease=0.0)
    b_px = render(setup, 3, 0.75, direction=0.0, ease=0.0)
    assert a_px[18, 2, 3] < 0.01 and a_px[18, -2, 3] > 0.99
    assert b_px[18, 2, 3] > 0.99 and b_px[18, -2, 3] < 0.01
    setup[0].ease = 1.0


def test_mode_b_lets_b_arrive_differently(setup):
    # A shrinks, B slides in from the left: at t = 0.75 B is shifted, not
    # scaled, so its left edge is covered and its right edge is still empty.
    px = render(setup, 0, 0.75, mode_b=3.0, direction=0.0, ease=0.0)
    assert px[18, 2, 3] > 0.99 and px[18, -2, 3] < 0.01

    # Leaving side still uses `mode`: shrinking keeps A centred.
    px = render(setup, 0, 0.25)
    assert px[18, 32, 3] > 0.99 and px[18, 2, 3] < 0.01
    setup[0].mode_b, setup[0].ease = -1.0, 1.0


def test_mode_b_below_zero_follows_mode(setup):
    same = render(setup, 3, 0.75, mode_b=-1.0, direction=0.0)
    explicit = render(setup, 3, 0.75, mode_b=3.0, direction=0.0)
    np.testing.assert_allclose(same, explicit)
    setup[0].mode_b = -1.0


@pytest.mark.parametrize("mode,t", [("dissolve", 0.3), ("scanline", 0.4)])
def test_glow_is_white_and_only_while_leaving(setup, mode, t):
    index = MODES.index(mode)
    px = render(setup, index, t, edge=1.0, ease=0.0)
    # Both inputs have no blue: any blue is the white glow.
    assert px[..., 2].max() > 0.5
    assert render(setup, index, 0.0)[..., 2].max() < 0.01
    assert render(setup, index, 0.5)[..., 3].max() < 0.01
    setup[0].edge, setup[0].ease = 0.0, 1.0


@pytest.mark.parametrize("t", [0.05, 0.1, 0.2, 0.9])
def test_no_bleed_from_the_opposite_edge(ctx, t):
    # Red on the left half only, in a repeating texture like every FBO. A
    # fetch near the right edge must not wrap around and pick up the red.
    w, h = 192, 108
    pixels = np.zeros((h, w, 4), "f4")
    pixels[:, : w // 2] = (1, 0, 0, 1)
    source = ctx.texture((w, h), 4, pixels.tobytes(), dtype="f4")
    assert source.repeat_x

    program = Switch(ctx=ctx, win_size=(w, h))
    target = ctx.texture((w, h), 4, dtype="f4")
    program.connectFbos([ctx.framebuffer(color_attachments=[target])])
    program.mode, program.ease, program.t = 0.0, 0.0, t
    out = np.frombuffer(program.render([source, source]).read(), "f4")
    out = out.reshape(h, w, 4)
    assert out[:, w // 2 + 2 :, 0].max() < 1e-3
    program.release()
