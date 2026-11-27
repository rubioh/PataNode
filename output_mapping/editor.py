"""Desktop editor for the global output mapping.

Two views of the same shapes:
- Output: where each shape lands on the wall. Drag its corners to align
  with the surface (a keystone is just the four corners of one shape).
- Source: which part of the picture each shape shows (its crop).

Behind the shapes is the live picture: the mapped output in Output view,
the unmapped picture in Source view. Edits show on the projector as you
drag, and are saved to the venue file a moment after you stop.

Mouse: drag a corner, or drag inside a shape to move it whole.
Keys: arrows nudge 1 output pixel (Shift: 10), Tab picks the next corner.
"""

from PyQt5.QtCore import QPointF, QRectF, Qt, QTimer
from PyQt5.QtGui import QBrush, QColor, QPainter, QPen, QPolygonF
from PyQt5.QtWidgets import (
    QButtonGroup,
    QCheckBox,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QPushButton,
    QRadioButton,
    QVBoxLayout,
    QWidget,
)

from gpu.readback import get_reader, make_context_current, to_qimage
from output_mapping.layout import UNIT, Shape

OUTPUT, SOURCE = "dst", "src"

HANDLE_RADIUS = 7
GRAB_DISTANCE = 12
MARGIN = 28
# Corners may go a little past the frame: projectors often overscan.
OUTPUT_LIMITS = (-0.5, 1.5)
PICTURE_SIZE = (320, 180)
PICTURE_REFRESH_MS = 100
SAVE_DELAY_MS = 400
DEFAULT_OUTPUT_SIZE = (1920, 1080)

ACCENT = QColor(79, 158, 238)
IDLE = QColor(200, 200, 200)


def _contains(points, x, y):
    return QPolygonF([QPointF(px, py) for px, py in points]).containsPoint(
        QPointF(x, y), Qt.OddEvenFill
    )


class MappingCanvas(QWidget):
    """Draws the frame, the picture and the shapes; handles dragging."""

    def __init__(self, editor):
        super().__init__(editor)
        self.editor = editor
        self.setMinimumSize(480, 300)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setMouseTracking(False)
        self.picture = None
        self._drag = None  # (shape index, corner or None, start pos, start points)

    # Frame <-> widget coordinates -------------------------------------------

    def frameRect(self):
        width, height = self.editor.outputSize()
        aspect = width / height
        available = self.rect().adjusted(MARGIN, MARGIN, -MARGIN, -MARGIN)
        w = min(available.width(), available.height() * aspect)
        h = w / aspect
        return QRectF(
            available.center().x() - w / 2, available.center().y() - h / 2, w, h
        )

    def toWidget(self, point):
        rect = self.frameRect()
        return QPointF(
            rect.left() + point[0] * rect.width(), rect.top() + point[1] * rect.height()
        )

    def toFrame(self, pos):
        rect = self.frameRect()
        return (
            (pos.x() - rect.left()) / rect.width(),
            (pos.y() - rect.top()) / rect.height(),
        )

    # Painting -----------------------------------------------------------

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.fillRect(self.rect(), QColor(40, 40, 40))

        rect = self.frameRect()
        painter.fillRect(rect, Qt.black)
        if self.picture is not None:
            painter.drawImage(rect, self.picture)
        painter.setPen(QPen(QColor(110, 110, 110), 1, Qt.DashLine))
        painter.drawRect(rect)

        editor = self.editor
        for index, shape in enumerate(editor.layout().shapes):
            if index != editor.selected:
                self._drawShape(painter, index, shape, selected=False)
        if editor.selected is not None and editor.selected < len(
            editor.layout().shapes
        ):
            self._drawShape(
                painter, editor.selected, editor.layout().shapes[editor.selected], True
            )
        painter.end()

    def _drawShape(self, painter, index, shape, selected):
        points = [self.toWidget(p) for p in getattr(shape, self.editor.mode)]
        polygon = QPolygonF(points)

        colour = ACCENT if selected else IDLE
        if not shape.isValid():
            colour = QColor(230, 80, 80)
        painter.setPen(QPen(colour, 2 if selected else 1))
        fill = QColor(colour)
        fill.setAlpha(45 if selected else 15)
        painter.setBrush(QBrush(fill))
        painter.drawPolygon(polygon)

        centre = polygon.boundingRect().center()
        painter.setPen(colour)
        painter.drawText(
            QRectF(centre.x() - 20, centre.y() - 10, 40, 20),
            Qt.AlignCenter,
            str(index + 1),
        )

        if not selected:
            return
        for corner, point in enumerate(points):
            active = corner == self.editor.corner
            painter.setBrush(QBrush(colour if active else QColor(30, 30, 30)))
            painter.setPen(QPen(colour, 2))
            radius = HANDLE_RADIUS + (2 if active else 0)
            painter.drawEllipse(point, radius, radius)

    # Mouse ----------------------------------------------------------------

    def _hitCorner(self, pos):
        editor = self.editor
        shapes = editor.layout().shapes
        order = list(range(len(shapes)))
        if editor.selected is not None and editor.selected in order:
            order.remove(editor.selected)
            order.insert(0, editor.selected)
        for index in order:
            for corner, point in enumerate(getattr(shapes[index], editor.mode)):
                delta = self.toWidget(point) - pos
                if delta.x() ** 2 + delta.y() ** 2 <= GRAB_DISTANCE**2:
                    return index, corner
        return None

    def _hitShape(self, pos):
        x, y = self.toFrame(pos)
        shapes = self.editor.layout().shapes
        for index in reversed(range(len(shapes))):
            if _contains(getattr(shapes[index], self.editor.mode), x, y):
                return index
        return None

    def mousePressEvent(self, event):
        if event.button() != Qt.LeftButton:
            return
        self.setFocus()
        editor = self.editor
        hit = self._hitCorner(event.pos())
        if hit is not None:
            index, corner = hit
        else:
            index, corner = self._hitShape(event.pos()), None
        editor.select(index, corner)
        if index is not None:
            points = list(getattr(editor.layout().shapes[index], editor.mode))
            self._drag = (index, corner, self.toFrame(event.pos()), points)

    def mouseMoveEvent(self, event):
        if self._drag is None:
            return
        index, corner, (x0, y0), points = self._drag
        x, y = self.toFrame(event.pos())
        dx, dy = x - x0, y - y0
        if corner is None:
            moved = [(px + dx, py + dy) for px, py in points]
        else:
            moved = list(points)
            moved[corner] = (points[corner][0] + dx, points[corner][1] + dy)
        self.editor.setPoints(index, moved)

    def mouseReleaseEvent(self, event):
        self._drag = None

    def keyPressEvent(self, event):
        editor = self.editor
        steps = {
            Qt.Key_Left: (-1, 0),
            Qt.Key_Right: (1, 0),
            Qt.Key_Up: (0, -1),
            Qt.Key_Down: (0, 1),
        }
        if event.key() in steps and editor.selected is not None:
            factor = 10 if event.modifiers() & Qt.ShiftModifier else 1
            sx, sy = steps[event.key()]
            editor.nudge(sx * factor, sy * factor)
        elif event.key() == Qt.Key_Tab and editor.selected is not None:
            editor.select(
                editor.selected,
                ((editor.corner or 0) + 1) % 4 if editor.corner is not None else 0,
            )
        else:
            super().keyPressEvent(event)

    def focusNextPrevChild(self, forward):
        # Keep Tab for cycling corners instead of moving widget focus.
        return False


class OutputMappingWindow(QWidget):
    def __init__(self, mapping, app=None):
        super().__init__(None)
        self.mapping = mapping
        self.app = app
        self.mode = OUTPUT
        self.selected = 0
        self.corner = None
        self._seen_layout = mapping.layout
        self.setWindowTitle("Output Mapping")
        self.resize(1100, 640)

        self.canvas = MappingCanvas(self)

        output_button = QRadioButton("Output (wall)")
        source_button = QRadioButton("Source (crop)")
        output_button.setChecked(True)
        self.mode_group = QButtonGroup(self)
        self.mode_group.addButton(output_button)
        self.mode_group.addButton(source_button)
        output_button.toggled.connect(lambda on: self.setMode(OUTPUT if on else SOURCE))

        self.shape_list = QListWidget()
        self.shape_list.currentRowChanged.connect(
            lambda row: self.select(row if row >= 0 else None, None)
        )

        add_button = QPushButton("Add shape")
        add_button.clicked.connect(self.addShape)
        remove_button = QPushButton("Remove shape")
        remove_button.clicked.connect(self.removeShape)
        reset_shape = QPushButton("Reset corners")
        reset_shape.setToolTip("Back to the full frame, in the current view")
        reset_shape.clicked.connect(self.resetShape)
        reset_all = QPushButton("Reset all")
        reset_all.setToolTip("One full-frame shape: no mapping")
        reset_all.clicked.connect(self.resetAll)

        self.wireframe_box = QCheckBox("Wireframe on output")
        self.wireframe_box.setChecked(mapping.layout.wireframe)
        self.wireframe_box.toggled.connect(self.setWireframe)

        help_label = QLabel(
            "Drag a corner, or inside a shape to move it.\n"
            "Arrows: 1 px (Shift: 10 px). Tab: next corner."
        )
        help_label.setWordWrap(True)
        self.status = QLabel()

        side = QVBoxLayout()
        side.addWidget(output_button)
        side.addWidget(source_button)
        side.addSpacing(8)
        side.addWidget(QLabel("Shapes (last is on top)"))
        side.addWidget(self.shape_list, 1)
        for row in ((add_button, remove_button), (reset_shape, reset_all)):
            line = QHBoxLayout()
            for button in row:
                line.addWidget(button)
            side.addLayout(line)
        side.addWidget(self.wireframe_box)
        side.addWidget(help_label)
        side.addWidget(self.status)

        panel = QWidget()
        panel.setLayout(side)
        panel.setFixedWidth(260)

        layout = QHBoxLayout(self)
        layout.addWidget(self.canvas, 1)
        layout.addWidget(panel)

        self._save_timer = QTimer(self)
        self._save_timer.setSingleShot(True)
        self._save_timer.timeout.connect(self.save)

        self._picture_timer = QTimer(self)
        self._picture_timer.timeout.connect(self.refreshPicture)

        self.refreshList()

    # State ----------------------------------------------------------------

    def layout(self):
        return self.mapping.layout

    def outputSize(self):
        texture = self.mapping.last_input
        return tuple(texture.size) if texture is not None else DEFAULT_OUTPUT_SIZE

    def setMode(self, mode):
        self.mode = mode
        self.refreshPicture()
        self.canvas.update()

    def select(self, index, corner=None):
        shapes = self.layout().shapes
        self.selected = (
            index if index is not None and 0 <= index < len(shapes) else None
        )
        self.corner = corner if self.selected is not None else None
        if self.shape_list.currentRow() != (
            self.selected if self.selected is not None else -1
        ):
            self.shape_list.blockSignals(True)
            self.shape_list.setCurrentRow(
                self.selected if self.selected is not None else -1
            )
            self.shape_list.blockSignals(False)
        self.canvas.update()

    def refreshList(self):
        self.shape_list.blockSignals(True)
        self.shape_list.clear()
        for index in range(len(self.layout().shapes)):
            self.shape_list.addItem(f"Shape {index + 1}")
        self.shape_list.blockSignals(False)
        self.select(self.selected if self.selected is not None else 0, self.corner)

    # Edits ----------------------------------------------------------------

    def edited(self):
        self.layout().changed()
        self.canvas.update()
        self.status.setText("Unsaved changes...")
        self._save_timer.start(SAVE_DELAY_MS)

    def setPoints(self, index, points):
        if self.mode == SOURCE:
            # The crop cannot reach past the picture: nothing is there.
            points = [(min(max(x, 0.0), 1.0), min(max(y, 0.0), 1.0)) for x, y in points]
        else:
            low, high = OUTPUT_LIMITS
            points = [
                (min(max(x, low), high), min(max(y, low), high)) for x, y in points
            ]
        setattr(self.layout().shapes[index], self.mode, points)
        self.edited()

    def nudge(self, pixels_x, pixels_y):
        width, height = self.outputSize()
        dx, dy = pixels_x / width, pixels_y / height
        points = list(getattr(self.layout().shapes[self.selected], self.mode))
        targets = range(4) if self.corner is None else [self.corner]
        for corner in targets:
            points[corner] = (points[corner][0] + dx, points[corner][1] + dy)
        self.setPoints(self.selected, points)

    def addShape(self):
        middle = [(0.25, 0.25), (0.75, 0.25), (0.75, 0.75), (0.25, 0.75)]
        self.layout().shapes.append(Shape(dst=middle))
        self.refreshList()
        self.select(len(self.layout().shapes) - 1)
        self.edited()

    def removeShape(self):
        shapes = self.layout().shapes
        if self.selected is None:
            return
        if len(shapes) == 1:
            self.resetAll()
            return
        del shapes[self.selected]
        self.selected = min(self.selected, len(shapes) - 1)
        self.refreshList()
        self.edited()

    def resetShape(self):
        if self.selected is not None:
            self.setPoints(self.selected, list(UNIT))

    def resetAll(self):
        self.layout().shapes[:] = [Shape()]
        self.selected, self.corner = 0, None
        self.refreshList()
        self.edited()

    def setWireframe(self, on):
        self.layout().wireframe = on

    def save(self):
        try:
            self.mapping.save()
            self.status.setText("Saved")
        except OSError as error:
            self.status.setText(f"Could not save: {error}")

    # Picture --------------------------------------------------------------

    def refreshPicture(self):
        # The phone may have replaced the layout meanwhile.
        if self.mapping.layout is not self._seen_layout:
            self._seen_layout = self.mapping.layout
            self.wireframe_box.blockSignals(True)
            self.wireframe_box.setChecked(self.mapping.layout.wireframe)
            self.wireframe_box.blockSignals(False)
            self.refreshList()

        texture = (
            self.mapping.last_output if self.mode == OUTPUT else self.mapping.last_input
        )
        if texture is None or self.app is None or not make_context_current(self.app):
            return
        try:
            pixels = get_reader(self.mapping.renderer.ctx, PICTURE_SIZE).read(texture)
        except Exception:
            # A texture released by a scene change between frames.
            return
        self.canvas.picture = to_qimage(pixels)
        self.canvas.update()

    def showEvent(self, event):
        super().showEvent(event)
        self._picture_timer.start(PICTURE_REFRESH_MS)

    def hideEvent(self, event):
        self._picture_timer.stop()
        if self._save_timer.isActive():
            self._save_timer.stop()
            self.save()
        super().hideEvent(event)
