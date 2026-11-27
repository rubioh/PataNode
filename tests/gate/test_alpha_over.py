"""Alpha Over: first input on top, second fills its transparent parts."""

import moderngl
import numpy as np
import pytest

from program.gate.alpha_over.alpha_over import AlphaOver

WIN_SIZE = (8, 8)


@pytest.fixture(scope="module")
def ctx():
    try:
        context = moderngl.create_standalone_context()
    except Exception as error:
        pytest.skip(f"no usable GL context: {error}")
    yield context
    context.release()


@pytest.fixture
def over(ctx):
    program = AlphaOver(ctx=ctx, win_size=WIN_SIZE)
    target = ctx.texture(WIN_SIZE, 4, dtype="f4")
    program.connectFbos([ctx.framebuffer(color_attachments=[target])])
    yield program
    program.release()


@pytest.fixture
def solid(ctx):
    made = []

    def make(rgba):
        texture = ctx.texture((1, 1), 4, np.array(rgba, "f4").tobytes(), dtype="f4")
        made.append(texture)
        return texture

    yield make
    for texture in made:
        texture.release()


def pixel(over, textures):
    data = over.render(textures).read()
    return np.frombuffer(data, dtype="f4").reshape(WIN_SIZE[1], WIN_SIZE[0], 4)[4, 4]


RED = (1.0, 0.0, 0.0, 1.0)
BLUE = (0.0, 0.0, 1.0, 1.0)
CLEAR = (0.0, 0.0, 0.0, 0.0)
HALF_RED = (0.5, 0.0, 0.0, 0.5)  # premultiplied


def test_opaque_top_hides_bottom(over, solid):
    np.testing.assert_allclose(pixel(over, [solid(RED), solid(BLUE)]), RED)


def test_transparent_top_shows_bottom(over, solid):
    np.testing.assert_allclose(pixel(over, [solid(CLEAR), solid(BLUE)]), BLUE)


def test_half_transparent_top_mixes(over, solid):
    np.testing.assert_allclose(
        pixel(over, [solid(HALF_RED), solid(BLUE)]), [0.5, 0.0, 0.5, 1.0], atol=1e-6
    )


def test_straight_alpha_top_is_premultiplied_first(over, solid):
    over.straight = 1.0
    top = solid((1.0, 0.0, 0.0, 0.5))
    np.testing.assert_allclose(
        pixel(over, [top, solid(BLUE)]), [0.5, 0.0, 0.5, 1.0], atol=1e-6
    )


def test_opacity_fades_top_into_bottom(over, solid):
    over.opacity = 0.25
    np.testing.assert_allclose(
        pixel(over, [solid(RED), solid(BLUE)]), [0.25, 0.0, 0.75, 1.0], atol=1e-6
    )


def test_missing_inputs_are_transparent(over, solid):
    np.testing.assert_allclose(pixel(over, [None, solid(BLUE)]), BLUE)
    np.testing.assert_allclose(pixel(over, [solid(HALF_RED), None]), HALF_RED)
