"""Palette tab of the Squircles node window.

Edits the node's cosine palette (see palette.py): a hue shift for quick
moves, the four RGB coefficients for full control, a strip previewing the
result, and a reset to the original shader's palette. Changes go to the node
at once; the live preview above the tabs shows them on the next frame.
"""

import copy

import numpy as np
from PyQt5.QtCore import Qt, QTimer
from PyQt5.QtGui import QImage, QPainter
from PyQt5.QtWidgets import (
    QDoubleSpinBox,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSlider,
    QVBoxLayout,
    QWidget,
)

from program.scene.squircles.palette import (
    COEFFICIENTS,
    default_palette,
    palette_colors,
)

# coefficient, label, tooltip, minimum, maximum, step
ROWS = [
    ("a", "Base", "Average colour of the palette", -1.0, 2.0, 0.01),
    ("b", "Amplitude", "How far colours swing around the base", -1.0, 2.0, 0.01),
    ("c", "Frequency", "Colour cycles per palette loop, per channel", 0.0, 4.0, 0.05),
    (
        "d",
        "Phase",
        "Where each channel starts its cycle (x 0.1 of a loop)",
        -10.0,
        10.0,
        0.05,
    ),
]
CHANNELS = ("R", "G", "B")
# Scene history is stamped once the edits pause, not on every spin step.
HISTORY_DELAY_MS = 500


class PaletteStrip(QWidget):
    """One loop of the palette, left to right."""

    def __init__(self):
        super().__init__()
        self.palette = default_palette()
        self.setMinimumHeight(28)

    def setPalette(self, palette):
        self.palette = palette
        self.update()

    def paintEvent(self, event):
        width = max(self.width(), 1)
        colors = palette_colors(self.palette, (np.arange(width) + 0.5) / width)
        row = (np.clip(colors, 0, 1) * 255).astype(np.uint8)
        pixels = np.ascontiguousarray(row)
        image = QImage(pixels.data, width, 1, width * 3, QImage.Format_RGB888)
        painter = QPainter(self)
        painter.drawImage(self.rect(), image)
        painter.end()


class PalettePanel(QWidget):
    def __init__(self, node):
        super().__init__()
        self.node = node

        self.strip = PaletteStrip()

        hue = QHBoxLayout()
        hue.addWidget(QLabel("Hue shift"))
        self.hue_slider = QSlider(Qt.Horizontal)
        self.hue_slider.setRange(-180, 180)
        self.hue_spin = QDoubleSpinBox()
        self.hue_spin.setRange(-180.0, 180.0)
        self.hue_spin.setSingleStep(1.0)
        self.hue_spin.setDecimals(1)
        self.hue_spin.setSuffix(" deg")
        self.hue_slider.valueChanged.connect(lambda v: self.hue_spin.setValue(float(v)))
        self.hue_spin.valueChanged.connect(self._onHue)
        hue.addWidget(self.hue_slider, 1)
        hue.addWidget(self.hue_spin)

        grid = QGridLayout()
        for column, channel in enumerate(CHANNELS):
            grid.addWidget(QLabel(channel), 0, column + 1, Qt.AlignCenter)
        self.spins = {}
        for row, (key, label, tip, low, high, step) in enumerate(ROWS, start=1):
            name = QLabel(label)
            name.setToolTip(tip)
            grid.addWidget(name, row, 0)
            for channel in range(3):
                spin = QDoubleSpinBox()
                spin.setRange(low, high)
                spin.setSingleStep(step)
                spin.setDecimals(3)
                spin.setToolTip(tip)
                spin.valueChanged.connect(
                    lambda v, k=key, c=channel: self._onCoefficient(k, c, v)
                )
                grid.addWidget(spin, row, channel + 1)
                self.spins[key, channel] = spin

        reset = QPushButton("Reset to default")
        reset.setToolTip("Back to the original shader's palette")
        reset.clicked.connect(self.reset)
        buttons = QHBoxLayout()
        buttons.addStretch(1)
        buttons.addWidget(reset)

        layout = QVBoxLayout(self)
        layout.addWidget(self.strip)
        layout.addLayout(hue)
        layout.addLayout(grid)
        layout.addLayout(buttons)
        layout.addStretch(1)

        self._history_timer = QTimer(self)
        self._history_timer.setSingleShot(True)
        self._history_timer.timeout.connect(self._storeHistory)

        self.refresh()

    # Edits --------------------------------------------------------------

    def _palette(self):
        """A copy of the node's palette to edit."""
        return copy.deepcopy(self.node.palette)

    def _apply(self, palette):
        self.node.setPalette(palette)
        self.strip.setPalette(self.node.palette)
        self._history_timer.start(HISTORY_DELAY_MS)

    def _onHue(self, value):
        self.hue_slider.blockSignals(True)
        self.hue_slider.setValue(int(round(value)))
        self.hue_slider.blockSignals(False)
        palette = self._palette()
        palette["hue_shift"] = float(value)
        self._apply(palette)

    def _onCoefficient(self, key, channel, value):
        palette = self._palette()
        palette[key][channel] = float(value)
        self._apply(palette)

    def reset(self):
        self._apply(default_palette())
        self.refresh()

    def _storeHistory(self):
        history = getattr(self.node.scene, "history", None)
        if history is not None:
            history.storeHistory("Squircles palette", setModified=True)

    # Mirror -------------------------------------------------------------

    def refresh(self):
        """Mirror the node's palette into the controls without writing back."""
        palette = self.node.palette
        widgets = [self.hue_slider, self.hue_spin, *self.spins.values()]
        for widget in widgets:
            widget.blockSignals(True)
        self.hue_spin.setValue(palette["hue_shift"])
        self.hue_slider.setValue(int(round(palette["hue_shift"])))
        for key in COEFFICIENTS:
            for channel in range(3):
                self.spins[key, channel].setValue(palette[key][channel])
        for widget in widgets:
            widget.blockSignals(False)
        self.strip.setPalette(palette)
