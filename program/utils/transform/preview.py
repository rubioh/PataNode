"""Live preview window of a Transform node, opened by double-clicking it.

Shows the node's output over a checkerboard with a control per parameter.
Values are written as the parameters' inspector expressions (a plain number),
which is what a scene saves; the attributes would be lost on reload.

Frames reach the window two ways:
- while the node is wired towards a Screen, its render() hands each frame to
  offerFrame() -- the GL context is current there, so reading back is safe;
- when nothing has arrived for a moment (node not wired yet), the window's
  own timer makes the GL context current and renders the node by itself.

The GPU readback itself lives in gpu/readback.py, shared with other features.
"""

import math
import time

from PyQt5.QtCore import Qt, QTimer
from PyQt5.QtGui import QColor, QPainter, QPixmap
from PyQt5.QtWidgets import (
    QComboBox,
    QDoubleSpinBox,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QSlider,
    QVBoxLayout,
    QWidget,
)

from gpu.readback import get_reader, make_context_current, to_qimage

# Read back small (see gpu/readback.py), shown at twice that size.
PREVIEW_SIZE = (160, 90)
DISPLAY_SCALE = 2
REFRESH_S = 0.05
# Without frames from the graph for this long, render the node ourselves.
STANDALONE_AFTER_S = 0.25
SLIDER_STEPS = 1000

# name, label, minimum, maximum, default, logarithmic
PARAMETERS = [
    ("offset_x", "Offset X", -1.0, 1.0, 0.0, False),
    ("offset_y", "Offset Y", -1.0, 1.0, 0.0, False),
    ("zoom", "Zoom", 0.05, 8.0, 1.0, True),
    ("rotate", "Rotate (deg)", -180.0, 180.0, 0.0, False),
    ("pivot_x", "Pivot X", 0.0, 1.0, 0.5, False),
    ("pivot_y", "Pivot Y", 0.0, 1.0, 0.5, False),
]
WRAP_CHOICES = ["Transparent", "Repeat", "Mirror"]


def checkerboard(width, height, cell=12):
    pixmap = QPixmap(width, height)
    pixmap.fill(QColor(70, 70, 70))
    painter = QPainter(pixmap)
    for y in range(0, height, cell):
        for x in range(0, width, cell):
            if (x // cell + y // cell) % 2:
                painter.fillRect(x, y, cell, cell, QColor(100, 100, 100))
    painter.end()
    return pixmap


class TransformPreviewWindow(QWidget):
    def __init__(self, node):
        super().__init__(None, Qt.Tool)
        self.node = node
        self.setWindowTitle("Transform")
        self._last_frame = 0.0
        self._last_offer = 0.0
        self._image = None

        self.view = QLabel()
        self.view.setAlignment(Qt.AlignCenter)
        self.view.setMinimumSize(
            PREVIEW_SIZE[0] * DISPLAY_SCALE, PREVIEW_SIZE[1] * DISPLAY_SCALE
        )
        self.view.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.view.setText("No input connected")

        grid = QGridLayout()
        self.controls = {}
        for row, (name, label, low, high, default, log) in enumerate(PARAMETERS):
            slider = QSlider(Qt.Horizontal)
            slider.setRange(0, SLIDER_STEPS)
            spin = QDoubleSpinBox()
            spin.setRange(low, high)
            spin.setDecimals(3)
            spin.setSingleStep(0.01 if high - low <= 2 else 0.1)
            slider.valueChanged.connect(lambda v, n=name: self._onSlider(n, v))
            spin.valueChanged.connect(lambda v, n=name: self._onSpin(n, v))
            grid.addWidget(QLabel(label), row, 0)
            grid.addWidget(slider, row, 1)
            grid.addWidget(spin, row, 2)
            self.controls[name] = (slider, spin, low, high, log)

        self.wrap_box = QComboBox()
        self.wrap_box.addItems(WRAP_CHOICES)
        self.wrap_box.currentIndexChanged.connect(
            lambda i: self.setValue("wrap", float(i))
        )
        grid.addWidget(QLabel("Outside"), len(PARAMETERS), 0)
        grid.addWidget(self.wrap_box, len(PARAMETERS), 1, 1, 2)
        grid.setColumnStretch(1, 1)

        reset = QPushButton("Reset")
        reset.clicked.connect(self.reset)
        buttons = QHBoxLayout()
        buttons.addStretch(1)
        buttons.addWidget(reset)

        layout = QVBoxLayout(self)
        layout.addWidget(self.view, 1)
        layout.addLayout(grid)
        layout.addLayout(buttons)

        self._timer = QTimer(self)
        self._timer.timeout.connect(self._tick)

        self.refresh()

    # Parameters ---------------------------------------------------------

    @property
    def program(self):
        # Not cached: the node replaces its program on reload or resize.
        return self.node.program

    def _expression(self, name):
        return self.program.adaptable_parameters_dict["program"][name]["eval_function"]

    def value(self, name):
        """The number the parameter is set to: its expression if that is a
        plain number, else the value the shader last received."""
        try:
            return float(self._expression(name)["value"])
        except (TypeError, ValueError):
            pass
        last = self.program.programs_uniforms.last_values.get("", {})
        try:
            return float(last.get(name, getattr(self.program, name)))
        except (TypeError, ValueError):
            return 0.0

    def setValue(self, name, value):
        self._expression(name)["value"] = repr(round(float(value), 6))

    def reset(self):
        """Back to pass-through expressions and the default attributes."""
        for name, *_rest in PARAMETERS:
            self._expression(name)["value"] = "x"
        self._expression("wrap")["value"] = "x"
        self.refresh()

    def refresh(self):
        """Mirror the program into the controls without writing back."""
        for name, (slider, spin, low, high, log) in self.controls.items():
            value = self.value(name)
            for widget in (slider, spin):
                widget.blockSignals(True)
            spin.setValue(value)
            slider.setValue(self._toSlider(value, low, high, log))
            for widget in (slider, spin):
                widget.blockSignals(False)

        self.wrap_box.blockSignals(True)
        self.wrap_box.setCurrentIndex(min(max(int(round(self.value("wrap"))), 0), 2))
        self.wrap_box.blockSignals(False)

    @staticmethod
    def _toSlider(value, low, high, log):
        value = min(max(value, low), high)
        if log:
            t = math.log(value / low) / math.log(high / low)
        else:
            t = (value - low) / (high - low)
        return int(round(t * SLIDER_STEPS))

    @staticmethod
    def _fromSlider(position, low, high, log):
        t = position / SLIDER_STEPS
        return low * (high / low) ** t if log else low + t * (high - low)

    def _onSlider(self, name, position):
        _slider, spin, low, high, log = self.controls[name]
        value = self._fromSlider(position, low, high, log)
        spin.blockSignals(True)
        spin.setValue(value)
        spin.blockSignals(False)
        self.setValue(name, value)

    def _onSpin(self, name, value):
        slider, _spin, low, high, log = self.controls[name]
        slider.blockSignals(True)
        slider.setValue(self._toSlider(value, low, high, log))
        slider.blockSignals(False)
        self.setValue(name, value)

    # Frames -------------------------------------------------------------

    def offerFrame(self, texture, ctx):
        """Called from the node's render(), GL context current. Throttled."""
        now = time.monotonic()
        self._last_offer = now
        if now - self._last_frame < REFRESH_S:
            return
        self._capture(texture, ctx)

    def _capture(self, texture, ctx):
        self._image = to_qimage(get_reader(ctx, PREVIEW_SIZE).read(texture))
        self._last_frame = time.monotonic()
        self._showImage()

    def _showImage(self):
        size = self.view.size()
        image = self._image.scaled(size, Qt.KeepAspectRatio, Qt.SmoothTransformation)
        pixmap = checkerboard(image.width(), image.height())
        painter = QPainter(pixmap)
        painter.drawImage(0, 0, image)
        painter.end()
        self.view.setPixmap(pixmap)

    def _tick(self):
        if time.monotonic() - self._last_offer < STANDALONE_AFTER_S:
            return
        # Not wired towards a Screen: nothing renders this node, so do it.
        if not make_context_current(self.node.scene):
            return
        texture = self.node.renderStandalone()
        if texture is None:
            self._image = None
            self.view.setText("No input connected")
            return
        self._capture(texture, self.node.scene.ctx)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self._image is not None:
            self._showImage()

    def showEvent(self, event):
        super().showEvent(event)
        self.refresh()
        self._timer.start(int(REFRESH_S * 1000))

    def hideEvent(self, event):
        # Covers closing too: Qt hides the widget while accepting a close.
        self._timer.stop()
        super().hideEvent(event)
