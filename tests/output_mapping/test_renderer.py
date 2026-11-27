"""Output mapping renderer on a real GL context."""

import moderngl
import numpy as np
import pytest

from output_mapping import OutputMapping
from output_mapping.layout import MappingLayout, Shape
from output_mapping.renderer import MappingRenderer

W, H = 64, 36


@pytest.fixture(scope="module")
def ctx():
    try:
        context = moderngl.create_standalone_context()
    except Exception as error:
        pytest.skip(f"no usable GL context: {error}")
    yield context
    context.release()


@pytest.fixture
def picture(ctx):
    """Left half red, right half green; GL rows bottom-up, top rows blue."""
    pixels = np.zeros((H, W, 4), "f4")
    pixels[..., 3] = 1
    pixels[:, : W // 2, 0] = 1
    pixels[:, W // 2 :, 1] = 1
    pixels[H - 4 :, :, 2] = 1  # top 4 rows (GL rows count from the bottom)
    texture = ctx.texture((W, H), 4, pixels.tobytes(), dtype="f4")
    yield texture
    texture.release()


def render(ctx, layout, picture):
    renderer = MappingRenderer(ctx, layout)
    out = renderer.apply(picture)
    data = np.frombuffer(out.read(), np.uint8 if out.dtype == "f1" else "f4")
    pixels = data.reshape(H, W, 4)[::-1]  # top row first
    renderer.release()
    return out, pixels


def at(pixels, x, y):
    """Normalised (y-down) position to a colour 0..1."""
    value = pixels[min(int(y * H), H - 1), min(int(x * W), W - 1)]
    return value / 255.0 if value.dtype == np.uint8 else value


def test_identity_is_free(ctx, picture):
    out, _ = render(ctx, MappingLayout(), picture)
    assert out is picture


def test_swap_halves_through_crops(ctx, picture):
    left, right = [(0, 0), (0.5, 0), (0.5, 1), (0, 1)], [
        (0.5, 0),
        (1, 0),
        (1, 1),
        (0.5, 1),
    ]
    layout = MappingLayout([Shape(dst=left, src=right), Shape(dst=right, src=left)])
    _, px = render(ctx, layout, picture)
    np.testing.assert_allclose(at(px, 0.25, 0.5)[:3], [0, 1, 0], atol=0.01)
    np.testing.assert_allclose(at(px, 0.75, 0.5)[:3], [1, 0, 0], atol=0.01)


def test_top_stays_on_top(ctx, picture):
    _, px = render(
        ctx, MappingLayout([Shape(dst=[(0, 0), (1, 0), (1, 1), (0, 0.999)])]), picture
    )
    assert at(px, 0.5, 0.02)[2] > 0.9 and at(px, 0.5, 0.9)[2] < 0.1


def test_outside_shapes_is_black(ctx, picture):
    small = [(0.25, 0.25), (0.75, 0.25), (0.75, 0.75), (0.25, 0.75)]
    _, px = render(ctx, MappingLayout([Shape(dst=small)]), picture)
    np.testing.assert_allclose(at(px, 0.05, 0.5), [0, 0, 0, 1], atol=0.01)
    np.testing.assert_allclose(at(px, 0.3, 0.5)[:3], [1, 0, 0], atol=0.01)


def test_later_shapes_draw_on_top(ctx, picture):
    left_crop = [(0, 0), (0.5, 0), (0.5, 1), (0, 1)]
    right_crop = [(0.5, 0), (1, 0), (1, 1), (0.5, 1)]
    layout = MappingLayout([Shape(src=left_crop), Shape(src=right_crop)])
    _, px = render(ctx, layout, picture)
    np.testing.assert_allclose(at(px, 0.5, 0.5)[:3], [0, 1, 0], atol=0.01)


def test_invalid_shapes_are_skipped(ctx, picture):
    bow_tie = [(0, 0), (1, 1), (1, 0), (0, 1)]
    _, px = render(ctx, MappingLayout([Shape(dst=bow_tie)]), picture)
    assert px[..., :3].max() == 0


def test_wireframe_draws_white_edges(ctx, picture):
    small = [(0.25, 0.25), (0.75, 0.25), (0.75, 0.75), (0.25, 0.75)]
    layout = MappingLayout([Shape(dst=small)], wireframe=True)
    _, px = render(ctx, layout, picture)
    assert (px[..., :3].min(axis=-1) == 255).any()


def test_identity_with_wireframe_still_renders(ctx, picture):
    out, _ = render(ctx, MappingLayout(wireframe=True), picture)
    assert out is not picture


def test_edits_are_picked_up(ctx, picture):
    layout = MappingLayout([Shape(dst=[(0, 0), (0.5, 0), (0.5, 1), (0, 1)])])
    renderer = MappingRenderer(ctx, layout)
    renderer.apply(picture)
    layout.shapes[0].dst = [(0.5, 0), (1, 0), (1, 1), (0.5, 1)]
    layout.changed()
    px = np.frombuffer(renderer.apply(picture).read(), np.uint8).reshape(H, W, 4)[::-1]
    # The whole picture now squeezed into the right half: x 0.6 shows its
    # red left side.
    assert at(px, 0.25, 0.5)[:3].max() == 0 and at(px, 0.6, 0.5)[0] > 0.9
    renderer.release()


def test_output_mapping_from_phone_saves(ctx, tmp_path):
    path = tmp_path / "global.json"
    mapping = OutputMapping(ctx, path)
    unit = [0, 0, 0, 1, 1, 1, 1, 0]
    right = [0.5, 0, 0.5, 1, 1, 1, 1, 0]
    mapping.setFromPhone(True, [right, unit])
    assert mapping.layout.wireframe
    assert mapping.renderer.layout is mapping.layout
    assert not MappingLayout.load(path).isIdentity()
