"""Output mapping data: geometry, files, the phone format."""

import json

import numpy as np
import pytest

from output_mapping.layout import (
    UNIT,
    MappingLayout,
    Shape,
    apply_homography,
    homography,
    is_convex,
    layout_from_phone,
)

KEYSTONE = [(0.1, 0.05), (0.9, 0.0), (1.0, 1.0), (0.0, 0.95)]


def test_homography_maps_the_four_corners():
    matrix = homography(UNIT, KEYSTONE)
    for source, target in zip(UNIT, KEYSTONE):
        np.testing.assert_allclose(apply_homography(matrix, source), target, atol=1e-9)


def test_homography_is_perspective_not_affine():
    # The centre of a keystone is not the average of its corners: an affine
    # split along the diagonal would put it there and bend the picture.
    matrix = homography(UNIT, KEYSTONE)
    centre = apply_homography(matrix, (0.5, 0.5))
    assert not np.allclose(centre, np.mean(KEYSTONE, axis=0), atol=1e-3)


def test_convexity():
    assert is_convex(UNIT) and is_convex(list(reversed(UNIT)))
    assert not is_convex([(0, 0), (1, 1), (1, 0), (0, 1)])  # bow tie
    assert not is_convex([(0, 0), (0.5, 0), (1, 0), (0, 1)])  # collapsed


def test_identity_detection():
    assert MappingLayout().isIdentity()
    assert not MappingLayout([Shape(dst=KEYSTONE)]).isIdentity()
    assert not MappingLayout([Shape(), Shape()]).isIdentity()


def test_shape_needs_four_corners():
    with pytest.raises(ValueError):
        Shape(dst=[(0, 0), (1, 0), (1, 1)])


def test_save_and_load_round_trip(tmp_path):
    path = tmp_path / "mapping.json"
    layout = MappingLayout(
        [Shape(dst=KEYSTONE), Shape(src=[(0, 0), (0.5, 0), (0.5, 0.5), (0, 0.5)])]
    )
    layout.save(path)
    loaded = MappingLayout.load(path)
    assert [s.to_dict() for s in loaded.shapes] == [s.to_dict() for s in layout.shapes]
    assert json.loads(path.read_text())["version"] == 1
    assert not path.with_suffix(".json.tmp").exists()


@pytest.mark.parametrize(
    "content", [None, "not json", '{"shapes": [{"dst": [[0, 0]]}]}']
)
def test_unreadable_file_falls_back_to_identity(tmp_path, content):
    path = tmp_path / "mapping.json"
    if content is not None:
        path.write_text(content)
    assert MappingLayout.load(path).isIdentity()


def flat(points):
    return [c for p in points for c in p]


PHONE_UNIT = [(0, 0), (0, 1), (1, 1), (1, 0)]


def test_phone_identity_is_identity():
    assert layout_from_phone([flat(PHONE_UNIT), flat(PHONE_UNIT)]).isIdentity()


def test_phone_crop_lands_where_the_old_renderer_put_it():
    # Output quad: the right half of the screen. Crop: the left half of the
    # picture. The old renderer stretched the whole picture onto the right
    # half and showed only the crop: the left half of the picture ends up on
    # the left half of that right half, i.e. x from 0.5 to 0.75.
    right_half = [(0.5, 0), (0.5, 1), (1, 1), (1, 0)]
    left_crop = [(0, 0), (0, 1), (0.5, 1), (0.5, 0)]
    layout = layout_from_phone([flat(right_half), flat(left_crop)])
    (shape,) = layout.shapes
    np.testing.assert_allclose(shape.src, [(0, 0), (0.5, 0), (0.5, 1), (0, 1)])
    np.testing.assert_allclose(shape.dst, [(0.5, 0), (0.75, 0), (0.75, 1), (0.5, 1)])


def test_phone_pairs_outputs_with_crops_by_halves():
    a, b = [(0, 0), (0, 0.5), (0.5, 0.5), (0.5, 0)], [
        (0.5, 0.5),
        (0.5, 1),
        (1, 1),
        (1, 0.5),
    ]
    layout = layout_from_phone([flat(a), flat(b), flat(PHONE_UNIT), flat(PHONE_UNIT)])
    assert len(layout.shapes) == 2
    np.testing.assert_allclose(layout.shapes[1].dst[0], (0.5, 0.5))


def test_phone_skips_non_quads():
    five = [(0, 0), (0, 1), (0.5, 1), (1, 1), (1, 0)]
    assert layout_from_phone([flat(five), flat(five)]).isIdentity()
