"""gpu.readback: small, top-row-first reads of any texture."""

import moderngl
import numpy as np
import pytest

from gpu.readback import DEFAULT_SIZE, get_reader, read_texture, to_qimage


@pytest.fixture(scope="module")
def ctx():
    try:
        context = moderngl.create_standalone_context()
    except Exception as error:
        pytest.skip(f"no usable GL context: {error}")
    yield context
    context.release()


def full_hd(ctx, top, bottom, left=None):
    """1920x1080 float texture: `top` above `bottom`, `left` on the left half."""
    pixels = np.zeros((1080, 1920, 4), "f4")
    pixels[:540] = bottom  # GL rows start at the bottom
    pixels[540:] = top
    if left is not None:
        pixels[:, :960] = left
    return ctx.texture((1920, 1080), 4, pixels.tobytes(), dtype="f4")


def test_downscales_to_default_size_top_row_first(ctx):
    texture = full_hd(ctx, top=(1, 1, 1, 1), bottom=(0, 0, 1, 1))
    pixels = read_texture(ctx, texture)
    assert pixels.shape == (DEFAULT_SIZE[1], DEFAULT_SIZE[0], 4)
    assert pixels.dtype == np.uint8
    np.testing.assert_array_equal(pixels[0, 0], [255, 255, 255, 255])
    np.testing.assert_array_equal(pixels[-1, 0], [0, 0, 255, 255])


def test_left_right_kept(ctx):
    texture = full_hd(ctx, (0, 0, 0, 1), (0, 0, 0, 1), left=(1, 0, 0, 1))
    pixels = read_texture(ctx, texture)
    assert pixels[45, 10, 0] == 255 and pixels[45, 150, 0] == 0


def test_averages_fine_detail_instead_of_aliasing(ctx):
    # One-pixel stripes: a single fetch per output pixel would land on
    # whichever stripe it hits; the tap average reads mid grey everywhere.
    stripes = np.zeros((1080, 1920, 4), "f4")
    stripes[..., 3] = 1
    stripes[:, ::2, :3] = 1
    texture = ctx.texture((1920, 1080), 4, stripes.tobytes(), dtype="f4")
    texture.filter = (moderngl.NEAREST, moderngl.NEAREST)
    red = read_texture(ctx, texture)[..., 0].astype(int)
    assert 100 < red.min() and red.max() < 155


def test_restores_the_texture_filter(ctx):
    texture = full_hd(ctx, (1, 1, 1, 1), (0, 0, 0, 1))
    texture.filter = (moderngl.NEAREST, moderngl.NEAREST)
    read_texture(ctx, texture)
    assert texture.filter == (moderngl.NEAREST, moderngl.NEAREST)


def test_readers_are_shared_per_size(ctx):
    assert get_reader(ctx) is get_reader(ctx)
    assert get_reader(ctx, (32, 18)) is not get_reader(ctx)
    assert get_reader(ctx, (32, 18)).read(full_hd(ctx, 0, 0)).shape == (18, 32, 4)


def test_to_qimage_keeps_pixels(ctx):
    pixels = np.zeros((2, 3, 4), np.uint8)
    pixels[0, 1] = (10, 20, 30, 255)
    image = to_qimage(pixels)
    assert (image.width(), image.height()) == (3, 2)
    colour = image.pixelColor(1, 0)
    assert (colour.red(), colour.green(), colour.blue()) == (10, 20, 30)
