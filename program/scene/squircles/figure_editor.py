"""Window of a Squircles node, opened by double-clicking it: a live preview
of the shader above two tabs, Figures (drawing, below) and Palette (see
palette_panel.py).

Draw static figures straight over a live preview of the shader: the moving
squircles merge with (or are carved by) whatever is drawn, so the effect is
visible while drawing.

Select picks the topmost figure under the mouse; drag to move it, drag one of
its eight handles to scale it (Shift on a corner keeps its proportions), drag
the round knob above it to rotate it (Shift snaps to 15 degrees), Delete to
remove it. Rects and ellipses keep their kind when rotated: they carry an
angle, and the shader draws them exactly. Every finished draw, move, resize or delete is one undo
step.

Frames reach the preview the same two ways as the Transform preview:
- while the node is wired towards a Screen, its render() hands each frame to
  offerFrame() -- the GL context is current there, so reading back is safe;
- when nothing has arrived for a moment (node not wired yet), the window's
  own timer makes the GL context current and renders the node by itself.

Figures are edited as a list of plain dicts (see figures.py) and pushed to the
node on every change; the node recomputes the distance field and uploads it on
its next render.
"""

import copy
import math
import time

from PyQt5.QtCore import QPointF, QRectF, Qt, QTimer
from PyQt5.QtGui import (
    QBrush,
    QColor,
    QKeySequence,
    QPainter,
    QPainterPath,
    QPainterPathStroker,
    QPen,
    QTransform,
)
from PyQt5.QtWidgets import (
    QButtonGroup,
    QComboBox,
    QDoubleSpinBox,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QShortcut,
    QSizePolicy,
    QSlider,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from gpu.readback import get_reader, make_context_current, to_qimage
from program.scene.squircles.figures import make_figure, rotate_figure, scale_figure
from program.scene.squircles.palette_panel import PalettePanel

# Bigger than the Transform preview: this one is drawn on.
PREVIEW_SIZE = (480, 270)
ASPECT = PREVIEW_SIZE[0] / PREVIEW_SIZE[1]
REFRESH_S = 0.05
STANDALONE_AFTER_S = 0.25
# Recompute the distance field at most this often while dragging.
LIVE_UPDATE_S = 0.04
# Freehand points closer than this (in frame heights) are dropped.
MIN_POINT_SPACING = 0.004
UNDO_LIMIT = 100

# tool id, label, figure kind (None: not a drawing tool), erase
TOOLS = [
    ("select", "Select", None, False),
    ("brush", "Brush", "stroke", False),
    ("shape", "Freeform", "shape", False),
    ("rect", "Rectangle", "rect", False),
    ("ellipse", "Ellipse", "ellipse", False),
    ("eraser", "Eraser", "stroke", True),
]
DEFAULT_TOOL = 1  # Brush
MODES = ["Merge", "Carve"]

# Shader parameters with a spin box in the window:
# (uniform, program, label, minimum, maximum, step, decimals, row)
SPINS = [
    ("static_smooth", "sdf_", "Smoothness", 0.0, 3.0, 0.05, 2, "blend"),
    ("static_priority", "sdf_", "Figure priority", 0.0, 1.0, 0.05, 2, "blend"),
    ("figure_smooth", "figures_", "Figure merge", 0.0, 2.0, 0.05, 2, "blend"),
    ("shape_count", "sdf_", "Moving shapes", 0.0, 32.0, 1.0, 1, "look"),
    ("static_time_offset", "shade_", "Colour offset (s)", -10.0, 10.0, 0.1, 2, "look"),
    ("static_color_blend", "sdf_", "Colour blend", 0.05, 4.0, 0.05, 2, "look"),
    ("terrace_min", "sdf_", "Rings min", 0.1, 10.0, 0.1, 2, "rings"),
    ("terrace_max", "sdf_", "Rings max", 0.1, 10.0, 0.1, 2, "rings"),
    ("wander", "sdf_", "Wander", 0.0, 1.0, 0.05, 2, "rings"),
    ("wander_speed", "sdf_", "Wander speed", 0.0, 0.5, 0.01, 3, "rings"),
]
# Thin strokes are hard to click: grab them at least this wide, in pixels.
MIN_GRAB_WIDTH = 8.0
# Selection box margin around the figure, and resize handle size, in pixels.
SELECTION_PAD = 4.0
HANDLE_SIZE = 8.0
HANDLE_GRAB = 12.0
# A resize never shrinks a figure below this fraction of its size, so it can
# always be grabbed and grown again.
MIN_SCALE = 0.02
# Rotate knob: distance above the selection box, radius, and Shift snapping.
ROTATE_OFFSET = 24.0
ROTATE_RADIUS = 5.0
ROTATE_SNAP = math.radians(15.0)
ROTATE = "rotate"

# Resize handles: name -> position in the selection box (0 left/top, 1
# right/bottom). The opposite position is the fixed anchor; 0.5 on an axis
# means that axis is not scaled.
HANDLES = {
    "top_left": (0.0, 0.0),
    "top": (0.5, 0.0),
    "top_right": (1.0, 0.0),
    "right": (1.0, 0.5),
    "bottom_right": (1.0, 1.0),
    "bottom": (0.5, 1.0),
    "bottom_left": (0.0, 1.0),
    "left": (0.0, 0.5),
}
HANDLE_CURSORS = {
    "top_left": Qt.SizeFDiagCursor,
    "bottom_right": Qt.SizeFDiagCursor,
    "top_right": Qt.SizeBDiagCursor,
    "bottom_left": Qt.SizeBDiagCursor,
    "top": Qt.SizeVerCursor,
    "bottom": Qt.SizeVerCursor,
    "left": Qt.SizeHorCursor,
    "right": Qt.SizeHorCursor,
}


def _clamp_scale(scale):
    if abs(scale) >= MIN_SCALE:
        return scale
    return MIN_SCALE if scale >= 0 else -MIN_SCALE


FILL = QColor(255, 255, 255, 60)
ERASE = QColor(255, 80, 80, 90)
OUTLINE = QColor(255, 255, 255, 170)
SELECTED = QColor(255, 200, 40)


class FigureCanvas(QWidget):
    """The live preview, with the figures drawn over it and mouse drawing."""

    def __init__(self, editor):
        super().__init__()
        self.editor = editor
        self.image = None
        self.current = None  # figure being drawn
        self._move = None  # figure being moved or resized by the Select tool
        self.setMinimumSize(PREVIEW_SIZE[0], PREVIEW_SIZE[1])
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.setCursor(Qt.CrossCursor)
        self.setMouseTracking(True)
        self._hover = None

    # Geometry -----------------------------------------------------------

    def frameRect(self):
        """Where the 16:9 frame sits in the widget, letterboxed."""
        width, height = self.width(), self.height()
        if width / height > ASPECT:
            frame_w, frame_h = height * ASPECT, height
        else:
            frame_w, frame_h = width, width / ASPECT
        return QRectF((width - frame_w) / 2, (height - frame_h) / 2, frame_w, frame_h)

    def toFrame(self, pos):
        rect = self.frameRect()
        return [
            (pos.x() - rect.x()) / rect.width(),
            (pos.y() - rect.y()) / rect.height(),
        ]

    def toWidget(self, point):
        rect = self.frameRect()
        return QPointF(
            rect.x() + point[0] * rect.width(), rect.y() + point[1] * rect.height()
        )

    # Painting -----------------------------------------------------------

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.fillRect(self.rect(), QColor(30, 30, 30))
        rect = self.frameRect()

        if self.image is not None:
            painter.drawImage(rect, self.image)
        else:
            painter.fillRect(rect, Qt.black)
            painter.setPen(QColor(160, 160, 160))
            painter.drawText(rect, Qt.AlignCenter, "Waiting for the shader...")

        painter.setClipRect(rect)
        if self.editor.show_outlines.isChecked():
            for figure in self.editor.figures:
                self.paintFigure(painter, figure, current=False)
        if self.current is not None:
            self.paintFigure(painter, self.current, current=True)
        selected = self.editor.selectedFigure()
        if selected is not None:
            # Unclipped: the rotate knob may sit in the letterbox.
            painter.setClipping(False)
            self.paintSelection(painter, selected)
            painter.setClipRect(rect)
        self.paintBrushCursor(painter)
        painter.end()

    def outlinePath(self, figure):
        """The figure's centre line (strokes) or outline, in widget pixels."""
        points = [self.toWidget(p) for p in figure["points"]]
        path = QPainterPath()
        if not points:
            return path
        kind = figure["kind"]
        if kind in ("stroke", "shape"):
            path.moveTo(points[0])
            for point in points[1:]:
                path.lineTo(point)
            if len(points) == 1:
                # A dot: give the stroker a segment to put round caps on.
                path.lineTo(points[0] + QPointF(0.01, 0.0))
            if kind == "shape":
                path.closeSubpath()
        else:
            box = QRectF(points[0], points[-1]).normalized()
            if kind == "rect":
                path.addRect(box)
            else:
                path.addEllipse(box)
            if figure["angle"]:
                # Widget pixels are square like the output's, and y points
                # down in both: Qt's clockwise degrees match the angle.
                center = box.center()
                turn = QTransform()
                turn.translate(center.x(), center.y())
                turn.rotate(math.degrees(figure["angle"]))
                turn.translate(-center.x(), -center.y())
                path = turn.map(path)
        return path

    def areaPath(self, figure, minimum_width=0.0):
        """The area the figure covers: what is painted, and what is clicked."""
        path = self.outlinePath(figure)
        if figure["kind"] != "stroke":
            return path
        stroker = QPainterPathStroker()
        stroker.setWidth(
            max(figure["width"] * self.frameRect().height(), minimum_width)
        )
        stroker.setCapStyle(Qt.RoundCap)
        stroker.setJoinStyle(Qt.RoundJoin)
        return stroker.createStroke(path)

    def paintFigure(self, painter, figure, current):
        color = ERASE if figure["erase"] else FILL
        if figure["kind"] == "stroke":
            painter.setPen(Qt.NoPen)
        else:
            outline = OUTLINE if current else color.lighter()
            painter.setPen(QPen(outline, 1.0, Qt.DashLine))
        painter.setBrush(QBrush(color))
        path = self.areaPath(figure)
        if figure["kind"] == "stroke":
            # Merge the stroke's overlapping segments so the fill stays even.
            path = path.simplified()
        painter.drawPath(path)

    def selectionBox(self, figure):
        """The selected figure's box in widget pixels; handles sit on it."""
        pad = SELECTION_PAD
        return self.areaPath(figure).boundingRect().adjusted(-pad, -pad, pad, pad)

    def handlePositions(self, box):
        return {
            name: QPointF(box.x() + fx * box.width(), box.y() + fy * box.height())
            for name, (fx, fy) in HANDLES.items()
        }

    def rotateKnob(self, box):
        """(knob centre, point on the box it hangs from). Above the box,
        or below it when there is no room left above."""
        x = box.center().x()
        if box.top() - ROTATE_OFFSET - ROTATE_RADIUS >= 0:
            return QPointF(x, box.top() - ROTATE_OFFSET), QPointF(x, box.top())
        return QPointF(x, box.bottom() + ROTATE_OFFSET), QPointF(x, box.bottom())

    def handleAt(self, pos):
        """The selected figure's handle under pos: a HANDLES name, ROTATE,
        or None."""
        figure = self.editor.selectedFigure()
        if figure is None or self.editor.tool()[2] is not None:
            return None
        box = self.selectionBox(figure)
        knob, _base = self.rotateKnob(box)
        if math.hypot(pos.x() - knob.x(), pos.y() - knob.y()) <= HANDLE_GRAB / 2:
            return ROTATE
        half = HANDLE_GRAB / 2
        for name, center in self.handlePositions(box).items():
            if abs(pos.x() - center.x()) <= half and abs(pos.y() - center.y()) <= half:
                return name
        return None

    def paintSelection(self, painter, figure):
        area = self.areaPath(figure).simplified()
        painter.setBrush(Qt.NoBrush)
        painter.setPen(QPen(SELECTED, 2.0))
        painter.drawPath(area)
        box = self.selectionBox(figure)
        painter.setPen(QPen(SELECTED, 1.0, Qt.DashLine))
        painter.drawRect(box)
        if self.editor.tool()[2] is not None:
            return
        painter.setPen(QPen(SELECTED, 1.0))
        knob, base = self.rotateKnob(box)
        painter.drawLine(base, knob)
        painter.setBrush(QBrush(Qt.white))
        painter.drawEllipse(knob, ROTATE_RADIUS, ROTATE_RADIUS)
        half = HANDLE_SIZE / 2
        for center in self.handlePositions(box).values():
            painter.drawRect(
                QRectF(center.x() - half, center.y() - half, HANDLE_SIZE, HANDLE_SIZE)
            )

    def figureAt(self, pos):
        """Index of the topmost figure under a widget position, or None."""
        figures = self.editor.figures
        for index in reversed(range(len(figures))):
            if self.areaPath(figures[index], MIN_GRAB_WIDTH).contains(pos):
                return index
        return None

    def paintBrushCursor(self, painter):
        tool = self.editor.tool()
        if self._hover is None or tool[2] != "stroke":
            return
        radius = self.editor.brushWidth() * self.frameRect().height() / 2
        painter.setPen(QPen(OUTLINE, 1.0))
        painter.setBrush(Qt.NoBrush)
        painter.drawEllipse(self._hover, radius, radius)

    # Mouse --------------------------------------------------------------

    def mousePressEvent(self, event):
        if event.button() != Qt.LeftButton:
            return
        _tool_id, _label, kind, erase = self.editor.tool()
        point = self.toFrame(event.pos())

        if kind is None:
            # Handles first: they overlap the edge of the figure they resize.
            handle = self.handleAt(QPointF(event.pos()))
            if handle == ROTATE:
                self._startRotate(QPointF(event.pos()), point)
                return
            if handle is not None:
                self._startResize(handle, point)
                return
            index = self.figureAt(QPointF(event.pos()))
            self.editor.select(index)
            if index is not None:
                figure = self.editor.figures[index]
                self._move = {
                    "mode": "move",
                    "index": index,
                    "start": point,
                    "points": copy.deepcopy(figure["points"]),
                    "width": figure["width"],
                    "moved": False,
                }
                self.setCursor(Qt.ClosedHandCursor)
            return

        if kind in ("rect", "ellipse"):
            points = [point, point]
        else:
            points = [point]
        self.current = make_figure(kind, points, self.editor.brushWidth(), erase)
        self.editor.beginFigure()
        self.update()

    def mouseMoveEvent(self, event):
        self._hover = QPointF(event.pos())
        if self._move is not None:
            point = self.toFrame(event.pos())
            shift = bool(event.modifiers() & Qt.ShiftModifier)
            if self._move["mode"] == "resize":
                self._dragResize(point, keep_aspect=shift)
            elif self._move["mode"] == "rotate":
                self._dragRotate(QPointF(event.pos()), point, snap=shift)
            else:
                self._dragSelection(point)
            return
        if self.current is None:
            self.updateCursor()
            self.update()
            return
        point = self.toFrame(event.pos())
        points = self.current["points"]
        if self.current["kind"] in ("rect", "ellipse"):
            points[-1] = point
        else:
            last = points[-1]
            if (
                abs(point[0] - last[0]) * ASPECT + abs(point[1] - last[1])
                < MIN_POINT_SPACING
            ):
                return
            points.append(point)
        self.editor.figureChanged(self.current)
        self.update()

    def _startDragging(self, move, point):
        """True once the mouse has really moved. The undo snapshot is taken
        then, so a plain click does not leave an empty undo step."""
        if move["moved"]:
            return True
        if point == move["start"]:
            return False
        self.editor.beginMove()
        move["moved"] = True
        return True

    def _dragSelection(self, point):
        move = self._move
        if not self._startDragging(move, point):
            return
        dx = point[0] - move["start"][0]
        dy = point[1] - move["start"][1]
        figure = self.editor.figures[move["index"]]
        figure["points"] = [[x + dx, y + dy] for x, y in move["points"]]
        self.editor.figuresMoved()
        self.update()

    def _startResize(self, handle, point):
        index = self.editor.selected
        figure = self.editor.figures[index]
        box = self.selectionBox(figure)
        fx, fy = HANDLES[handle]
        corner = self.toFrame(box.topLeft())
        far = self.toFrame(box.bottomRight())
        size = (far[0] - corner[0], far[1] - corner[1])
        grabbed = [corner[0] + fx * size[0], corner[1] + fy * size[1]]
        self._move = {
            "mode": "resize",
            "index": index,
            "start": point,
            # Where the cursor sits relative to the handle centre, so the
            # figure does not jump when the handle is grabbed off-centre.
            "offset": [grabbed[0] - point[0], grabbed[1] - point[1]],
            "handle": grabbed,
            "anchor": [corner[0] + (1 - fx) * size[0], corner[1] + (1 - fy) * size[1]],
            "axes": (fx != 0.5, fy != 0.5),
            "points": copy.deepcopy(figure["points"]),
            "width": figure["width"],
            "angle": figure["angle"],
            "moved": False,
        }
        self.setCursor(HANDLE_CURSORS[handle])

    def _dragResize(self, point, keep_aspect=False):
        move = self._move
        if not self._startDragging(move, point):
            return
        target = [point[0] + move["offset"][0], point[1] + move["offset"][1]]
        anchor, handle = move["anchor"], move["handle"]
        scale_x_axis, scale_y_axis = move["axes"]
        sx = sy = 1.0
        if scale_x_axis and handle[0] != anchor[0]:
            sx = _clamp_scale((target[0] - anchor[0]) / (handle[0] - anchor[0]))
        if scale_y_axis and handle[1] != anchor[1]:
            sy = _clamp_scale((target[1] - anchor[1]) / (handle[1] - anchor[1]))
        if keep_aspect and scale_x_axis and scale_y_axis:
            magnitude = max(abs(sx), abs(sy))
            sx = magnitude if sx >= 0 else -magnitude
            sy = magnitude if sy >= 0 else -magnitude

        original = dict(
            self.editor.figures[move["index"]],
            points=move["points"],
            width=move["width"],
            angle=move["angle"],
        )
        self.editor.figures[move["index"]] = scale_figure(original, anchor, sx, sy)
        self.editor.figuresMoved()
        self.update()

    def _startRotate(self, pos, point):
        index = self.editor.selected
        figure = self.editor.figures[index]
        center = self.selectionBox(figure).center()
        self._move = {
            "mode": "rotate",
            "index": index,
            "start": point,
            # Angles are measured in widget pixels, which are square.
            "center_widget": center,
            "center": self.toFrame(center),
            "start_angle": math.atan2(pos.y() - center.y(), pos.x() - center.x()),
            "figure": copy.deepcopy(figure),
            "moved": False,
        }
        self.setCursor(Qt.ClosedHandCursor)

    def _dragRotate(self, pos, point, snap=False):
        move = self._move
        if not self._startDragging(move, point):
            return
        center = move["center_widget"]
        angle = math.atan2(pos.y() - center.y(), pos.x() - center.x())
        angle -= move["start_angle"]
        if snap:
            angle = round(angle / ROTATE_SNAP) * ROTATE_SNAP
        rotated = rotate_figure(move["figure"], move["center"], angle)
        self.editor.figures[move["index"]] = rotated
        self.editor.figuresMoved()
        self.update()

    def mouseReleaseEvent(self, event):
        if event.button() != Qt.LeftButton:
            return
        if self._move is not None:
            moved, self._move = self._move["moved"], None
            if moved:
                self.editor.endMove()
            self.updateCursor()
            return
        if self.current is None:
            return
        figure, self.current = self.current, None
        self.editor.endFigure(figure)
        self.update()

    def updateCursor(self):
        handle = self.handleAt(self._hover) if self._hover is not None else None
        if self.editor.tool()[2] is not None:
            self.setCursor(Qt.CrossCursor)
        elif handle == ROTATE:
            self.setCursor(Qt.PointingHandCursor)
        elif handle is not None:
            self.setCursor(HANDLE_CURSORS[handle])
        elif self._hover is not None and self.figureAt(self._hover) is not None:
            self.setCursor(Qt.OpenHandCursor)
        else:
            self.setCursor(Qt.ArrowCursor)

    def leaveEvent(self, event):
        self._hover = None
        self.update()
        super().leaveEvent(event)


class FigureEditorWindow(QWidget):
    def __init__(self, node):
        super().__init__(None, Qt.Tool)
        self.node = node
        self.setWindowTitle("Squircles")
        self.figures = copy.deepcopy(node.figures)
        self._undo = []
        self._redo = []
        self._last_frame = 0.0
        self._last_offer = 0.0
        self._last_live_update = 0.0
        self.selected = None  # index into self.figures

        self.canvas = FigureCanvas(self)

        # Tools
        tools = QHBoxLayout()
        self.tool_group = QButtonGroup(self)
        for index, (_tool_id, label, _kind, _erase) in enumerate(TOOLS):
            button = QPushButton(label)
            button.setCheckable(True)
            button.setChecked(index == DEFAULT_TOOL)
            self.tool_group.addButton(button, index)
            tools.addWidget(button)
        self.tool_group.buttonClicked.connect(self._onToolChanged)
        tools.addSpacing(12)
        tools.addWidget(QLabel("Brush"))
        self.width_slider = QSlider(Qt.Horizontal)
        self.width_slider.setRange(2, 200)  # thousandths of the frame height
        self.width_slider.setValue(40)
        self.width_slider.setMaximumWidth(160)
        tools.addWidget(self.width_slider)
        tools.addStretch(1)

        # Blend with the moving shapes
        blend = QHBoxLayout()
        blend.addWidget(QLabel("Figures"))
        self.mode_box = QComboBox()
        self.mode_box.addItems(MODES)
        self.mode_box.currentIndexChanged.connect(
            lambda i: self.setUniform("static_mode", float(i))
        )
        blend.addWidget(self.mode_box)

        # Moving shapes and colours
        look = QHBoxLayout()
        rings = QHBoxLayout()
        rows = {"blend": blend, "look": look, "rings": rings}
        self.spins = {}
        for uniform, program, label, low, high, step, decimals, row in SPINS:
            spin = QDoubleSpinBox()
            spin.setRange(low, high)
            spin.setSingleStep(step)
            spin.setDecimals(decimals)
            spin.valueChanged.connect(
                lambda v, u=uniform, p=program: self.setUniform(u, v, p)
            )
            rows[row].addSpacing(12)
            rows[row].addWidget(QLabel(label))
            rows[row].addWidget(spin)
            self.spins[uniform] = (spin, program)
        look.addStretch(1)
        rings.addStretch(1)
        blend.addSpacing(12)
        self.show_outlines = QPushButton("Show outlines")
        self.show_outlines.setCheckable(True)
        self.show_outlines.setChecked(True)
        self.show_outlines.toggled.connect(lambda _v: self.canvas.update())
        blend.addWidget(self.show_outlines)
        blend.addStretch(1)

        undo = QPushButton("Undo")
        undo.clicked.connect(self.undo)
        redo = QPushButton("Redo")
        redo.clicked.connect(self.redo)
        delete = QPushButton("Delete")
        delete.clicked.connect(self.deleteSelected)
        clear = QPushButton("Clear")
        clear.clicked.connect(self.clear)
        for button in (undo, redo, delete, clear):
            blend.addWidget(button)

        QShortcut(QKeySequence.Undo, self, self.undo)
        QShortcut(QKeySequence.Redo, self, self.redo)
        QShortcut(QKeySequence.Delete, self, self.deleteSelected)
        QShortcut(QKeySequence(Qt.Key_Backspace), self, self.deleteSelected)

        figures_tab = QWidget()
        figures_layout = QVBoxLayout(figures_tab)
        figures_layout.addLayout(tools)
        figures_layout.addLayout(blend)
        figures_layout.addLayout(look)
        figures_layout.addLayout(rings)
        figures_layout.addStretch(1)

        self.palette_panel = PalettePanel(node)

        # The preview stays above the tabs, so palette edits show live too.
        self.tabs = QTabWidget()
        self.tabs.addTab(figures_tab, "Figures")
        self.tabs.addTab(self.palette_panel, "Palette")

        layout = QVBoxLayout(self)
        layout.addWidget(self.canvas, 1)
        layout.addWidget(self.tabs)

        self._timer = QTimer(self)
        self._timer.timeout.connect(self._tick)
        self.resize(960, 720)
        self.refresh()

    # Tools --------------------------------------------------------------

    def tool(self):
        return TOOLS[max(self.tool_group.checkedId(), 0)]

    def brushWidth(self):
        return self.width_slider.value() / 1000.0

    def _onToolChanged(self, _button):
        if self.tool()[2] is not None:
            self.select(None)
        self.canvas.updateCursor()
        self.canvas.update()

    # Selection ----------------------------------------------------------

    def select(self, index):
        self.selected = index
        self.canvas.update()

    def selectedFigure(self):
        if self.selected is None or self.selected >= len(self.figures):
            return None
        return self.figures[self.selected]

    def _keepSelectionValid(self):
        if self.selected is not None and self.selected >= len(self.figures):
            self.selected = None

    def beginMove(self):
        self._snapshot()
        self._last_live_update = 0.0

    def figuresMoved(self):
        now = time.monotonic()
        if now - self._last_live_update < LIVE_UPDATE_S:
            return
        self._last_live_update = now
        self._push()

    def endMove(self):
        self._commit()

    def deleteSelected(self):
        if self.selectedFigure() is None:
            return
        self._snapshot()
        del self.figures[self.selected]
        self.selected = None
        self._commit()
        self.canvas.update()

    # Figures ------------------------------------------------------------

    def _snapshot(self):
        self._undo.append(copy.deepcopy(self.figures))
        del self._undo[:-UNDO_LIMIT]
        self._redo.clear()

    def _push(self, extra=None):
        figures = self.figures + ([extra] if extra is not None else [])
        self.node.setFigures(figures)

    def _commit(self):
        """Push the figures and mark the scene modified (undoable there too)."""
        self._push()
        history = getattr(self.node.scene, "history", None)
        if history is not None:
            history.storeHistory("Squircles figures", setModified=True)

    def beginFigure(self):
        self._last_live_update = 0.0

    def figureChanged(self, figure):
        now = time.monotonic()
        if now - self._last_live_update < LIVE_UPDATE_S:
            return
        self._last_live_update = now
        self._push(figure)

    def endFigure(self, figure):
        if figure["kind"] == "shape" and len(figure["points"]) < 3:
            self._push()
            return
        self._snapshot()
        self.figures.append(figure)
        self._commit()

    def undo(self):
        if not self._undo:
            return
        self._redo.append(self.figures)
        self.figures = self._undo.pop()
        self._keepSelectionValid()
        self._commit()
        self.canvas.update()

    def redo(self):
        if not self._redo:
            return
        self._undo.append(self.figures)
        self.figures = self._redo.pop()
        self._keepSelectionValid()
        self._commit()
        self.canvas.update()

    def clear(self):
        if not self.figures:
            return
        self._snapshot()
        self.figures = []
        self.selected = None
        self._commit()
        self.canvas.update()

    # Blend parameters ---------------------------------------------------

    @property
    def program(self):
        # Not cached: the node replaces its program on reload or resize.
        return self.node.program

    def _expression(self, name, program="sdf_"):
        return self.program.adaptable_parameters_dict[program + "program"][name][
            "eval_function"
        ]

    def uniformValue(self, name, program="sdf_"):
        try:
            return float(self._expression(name, program)["value"])
        except (TypeError, ValueError, KeyError):
            pass
        last = self.program.programs_uniforms.last_values.get(program, {})
        try:
            return float(last.get(name, getattr(self.program, name)))
        except (TypeError, ValueError):
            return 0.0

    def setUniform(self, name, value, program="sdf_"):
        # Written as the inspector expression, which is what a scene saves.
        self._expression(name, program)["value"] = repr(round(float(value), 6))

    def refresh(self):
        """Mirror the node into the window without writing back."""
        if self.canvas.current is None and self.canvas._move is None:
            self.figures = copy.deepcopy(self.node.figures)
            self._keepSelectionValid()
        widgets = [self.mode_box] + [spin for spin, _p in self.spins.values()]
        for widget in widgets:
            widget.blockSignals(True)
        self.mode_box.setCurrentIndex(
            min(max(int(round(self.uniformValue("static_mode"))), 0), 1)
        )
        for uniform, (spin, program) in self.spins.items():
            spin.setValue(self.uniformValue(uniform, program))
        for widget in widgets:
            widget.blockSignals(False)
        self.palette_panel.refresh()
        self.canvas.update()

    # Frames -------------------------------------------------------------

    def offerFrame(self, texture, ctx):
        """Called from the node's render(), GL context current. Throttled."""
        now = time.monotonic()
        self._last_offer = now
        if now - self._last_frame < REFRESH_S:
            return
        self._capture(texture, ctx)

    def _capture(self, texture, ctx):
        self.canvas.image = to_qimage(get_reader(ctx, PREVIEW_SIZE).read(texture))
        self._last_frame = time.monotonic()
        self.canvas.update()

    def _tick(self):
        if time.monotonic() - self._last_offer < STANDALONE_AFTER_S:
            return
        # Not wired towards a Screen: nothing renders this node, so do it.
        if not make_context_current(self.node.scene):
            return
        texture = self.node.renderStandalone()
        if texture is not None:
            self._capture(texture, self.node.scene.ctx)

    def showEvent(self, event):
        super().showEvent(event)
        self.refresh()
        self._timer.start(int(REFRESH_S * 1000))

    def hideEvent(self, event):
        # Covers closing too: Qt hides the widget while accepting a close.
        self._timer.stop()
        super().hideEvent(event)
