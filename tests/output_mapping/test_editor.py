"""Output mapping editor, driven with real mouse and key events offscreen."""

import os

import moderngl
import numpy as np
import pytest

from output_mapping import OutputMapping
from output_mapping.layout import UNIT, MappingLayout


@pytest.fixture(scope="module")
def qapp():
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PyQt5.QtWidgets import QApplication

    yield QApplication.instance() or QApplication([])


@pytest.fixture(scope="module")
def ctx():
    try:
        context = moderngl.create_standalone_context()
    except Exception as error:
        pytest.skip(f"no usable GL context: {error}")
    yield context
    context.release()


@pytest.fixture
def editor(qapp, ctx, tmp_path):
    from output_mapping.editor import OutputMappingWindow

    mapping = OutputMapping(ctx, tmp_path / "global.json")
    window = OutputMappingWindow(mapping)
    window.resize(1000, 600)
    window.show()
    qapp.processEvents()
    yield window
    window.close()


def drag(editor, start, end):
    from PyQt5.QtCore import QPoint, Qt
    from PyQt5.QtTest import QTest

    canvas = editor.canvas
    a, b = canvas.toWidget(start).toPoint(), canvas.toWidget(end).toPoint()
    QTest.mousePress(canvas, Qt.LeftButton, Qt.NoModifier, a)
    # QTest.mouseMove does not carry the button state: send the event.
    from PyQt5.QtCore import QEvent
    from PyQt5.QtGui import QMouseEvent

    move = QMouseEvent(
        QEvent.MouseMove, QPoint(b), Qt.LeftButton, Qt.LeftButton, Qt.NoModifier
    )
    canvas.mouseMoveEvent(move)
    QTest.mouseRelease(canvas, Qt.LeftButton, Qt.NoModifier, b)


def test_dragging_a_corner_moves_only_that_corner(editor):
    drag(editor, (1.0, 0.0), (0.9, 0.1))
    shape = editor.layout().shapes[0]
    np.testing.assert_allclose(shape.dst[1], (0.9, 0.1), atol=0.01)
    assert shape.dst[0] == UNIT[0] and shape.src == list(UNIT)
    assert editor.corner == 1


def test_dragging_inside_moves_the_whole_shape(editor):
    drag(editor, (0.5, 0.5), (0.6, 0.5))
    xs = [x for x, _ in editor.layout().shapes[0].dst]
    np.testing.assert_allclose(xs, [0.1, 1.1, 1.1, 0.1], atol=0.01)


def test_source_view_edits_the_crop_and_clamps_to_the_picture(editor):
    editor.setMode("src")
    drag(editor, (1.0, 1.0), (1.3, 0.8))
    shape = editor.layout().shapes[0]
    np.testing.assert_allclose(shape.src[2], (1.0, 0.8), atol=0.01)
    assert shape.dst == list(UNIT)


def test_arrow_keys_nudge_by_output_pixels(editor):
    from PyQt5.QtCore import Qt
    from PyQt5.QtTest import QTest

    editor.select(0, 2)
    QTest.keyClick(editor.canvas, Qt.Key_Left)
    QTest.keyClick(editor.canvas, Qt.Key_Up, Qt.ShiftModifier)
    np.testing.assert_allclose(
        editor.layout().shapes[0].dst[2], (1 - 1 / 1920, 1 - 10 / 1080)
    )


def test_tab_cycles_corners(editor):
    from PyQt5.QtCore import Qt
    from PyQt5.QtTest import QTest

    editor.select(0, 3)
    QTest.keyClick(editor.canvas, Qt.Key_Tab)
    assert editor.corner == 0


def test_add_remove_and_reset(editor):
    editor.addShape()
    assert len(editor.layout().shapes) == 2 and editor.selected == 1
    assert editor.shape_list.count() == 2
    editor.removeShape()
    assert len(editor.layout().shapes) == 1
    drag(editor, (1.0, 0.0), (0.9, 0.1))
    editor.resetAll()
    assert editor.layout().isIdentity()


def test_edits_reach_the_renderer_and_are_saved(editor):
    version = editor.layout().version
    drag(editor, (0.0, 0.0), (0.1, 0.1))
    assert editor.layout().version > version
    editor.save()
    assert not MappingLayout.load(editor.mapping.path).isIdentity()
    assert editor.status.text() == "Saved"


def test_wireframe_checkbox(editor):
    editor.wireframe_box.setChecked(True)
    assert editor.layout().wireframe


def test_follows_a_layout_replaced_by_the_phone(editor):
    unit = [0, 0, 0, 1, 1, 1, 1, 0]
    half = [0, 0, 0, 0.5, 0.5, 0.5, 0.5, 0]
    editor.mapping.setFromPhone(True, [unit, half, unit, unit])
    editor.refreshPicture()
    assert editor.shape_list.count() == 2
    assert editor.wireframe_box.isChecked()
