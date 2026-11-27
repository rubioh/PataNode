"""Control window of a Logo Cycle node, opened by double-clicking it.

Stays open beside the graph so transitions can be tried one after the other:
clicking an effect applies it and switches straight away. Everything it sets
lives on the program (CPU settings and the mode/mode_b expressions), so it is
saved with the scene and mirrored in the inspector.
"""

from PyQt5.QtCore import Qt, QTimer
from PyQt5.QtGui import QKeySequence
from PyQt5.QtWidgets import (
    QCheckBox,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QShortcut,
    QVBoxLayout,
    QWidget,
)

from program.textures.image_asset.image_asset import (
    portable_path,
    resolve_path,
)
from program.transitions.logo_cycle.schedule import parse_effects
from program.transitions.switch.switch import MODES

SAME = "same as leave"


class LogoCycleWindow(QWidget):
    def __init__(self, node, parent=None):
        super().__init__(parent, Qt.Tool)
        self.node = node
        self.setWindowTitle("Logo Cycle")
        self.resize(480, 760)

        # Folder
        self.folder_label = QLabel()
        self.folder_label.setWordWrap(True)
        folder_button = QPushButton("Select folder...")
        folder_button.clicked.connect(self.chooseFolder)
        folder_row = QHBoxLayout()
        folder_row.addWidget(self.folder_label, 1)
        folder_row.addWidget(folder_button)

        # Effects
        self.leave_list = QListWidget()
        self.arrive_list = QListWidget()
        for index, name in enumerate(MODES):
            item = QListWidgetItem(f"{index}  {name}")
            item.setFlags(item.flags() | Qt.ItemIsUserCheckable)
            self.leave_list.addItem(item)
        self.arrive_list.addItem(SAME)
        for index, name in enumerate(MODES):
            self.arrive_list.addItem(f"{index}  {name}")

        self.leave_list.itemClicked.connect(self.onEffectClicked)
        self.arrive_list.itemClicked.connect(self.onEffectClicked)
        self.leave_list.itemChanged.connect(self.onPoolChanged)

        lists = QHBoxLayout()
        for title, widget in (
            ("Leave with", self.leave_list),
            ("Arrive with", self.arrive_list),
        ):
            column = QVBoxLayout()
            column.addWidget(QLabel(title))
            column.addWidget(widget)
            lists.addLayout(column)

        self.random_box = QCheckBox("Random effect every switch (from the ticked ones)")
        self.random_box.toggled.connect(self.onRandomToggled)

        effects_box = QGroupBox("Transition")
        effects_layout = QVBoxLayout(effects_box)
        effects_layout.addLayout(lists)
        effects_layout.addWidget(self.random_box)

        # Timing
        self.hold_spin = self._spin(0.0, 600.0, "hold")
        self.duration_spin = self._spin(0.05, 30.0, "duration")
        timing = QFormLayout()
        timing.addRow("Hold (s)", self.hold_spin)
        timing.addRow("Switch (s)", self.duration_spin)

        self.now_label = QLabel()
        switch_button = QPushButton("Switch now  [Space]")
        switch_button.clicked.connect(self.switchNow)
        QShortcut(QKeySequence(Qt.Key_Space), self, activated=self.switchNow)

        layout = QVBoxLayout(self)
        layout.addLayout(folder_row)
        layout.addWidget(effects_box, 1)
        layout.addLayout(timing)
        layout.addWidget(self.now_label)
        layout.addWidget(switch_button)

        # The cycle moves on by itself: keep "Showing" current while open.
        self._timer = QTimer(self)
        self._timer.timeout.connect(self.updateNowLabel)
        self._timer.start(250)

        self.refresh()

    @property
    def program(self):
        # Not cached: the node replaces its program on reload or resize.
        return self.node.program

    def _spin(self, minimum, maximum, setting):
        spin = QDoubleSpinBox()
        spin.setRange(minimum, maximum)
        spin.setSingleStep(0.25)
        spin.setDecimals(2)
        spin.valueChanged.connect(lambda v: self.program.setSetting(setting, v))
        return spin

    def refresh(self):
        """Mirror the program's current state; also called on reopen, since
        the inspector may have changed things in between."""
        program = self.program
        self.folder_label.setText(str(resolve_path(program.setting("path"))))

        for spin, name in ((self.hold_spin, "hold"), (self.duration_spin, "duration")):
            spin.blockSignals(True)
            spin.setValue(program.setting(name))
            spin.blockSignals(False)

        pool = parse_effects(program.setting("effects"), MODES)
        self.leave_list.blockSignals(True)
        for index in range(len(MODES)):
            item = self.leave_list.item(index)
            item.setCheckState(Qt.Checked if index in pool else Qt.Unchecked)
        self.leave_list.blockSignals(False)

        random_on = program.setting("random_effects") >= 0.5
        self.random_box.blockSignals(True)
        self.random_box.setChecked(random_on)
        self.random_box.blockSignals(False)

        fixed = None if random_on else program.fixedEffects()
        if fixed is None:
            self.leave_list.clearSelection()
            self.arrive_list.clearSelection()
        else:
            mode, mode_b = fixed
            self.leave_list.setCurrentRow(mode)
            self.arrive_list.setCurrentRow(0 if mode_b is None else mode_b + 1)

        self.updateNowLabel()

    def updateNowLabel(self):
        showing = self.program.showing
        self.now_label.setText(
            "Showing: -"
            if showing is None
            else f"Showing: {showing[0]} / {showing[1].name}"
        )

    def onEffectClicked(self, _item=None):
        mode = max(self.leave_list.currentRow(), 0)
        arrive = self.arrive_list.currentRow()
        mode_b = None if arrive <= 0 else arrive - 1
        self.leave_list.setCurrentRow(mode)
        if arrive < 0:
            self.arrive_list.setCurrentRow(0)

        self.program.setFixedEffects(mode, mode_b)
        self.random_box.blockSignals(True)
        self.random_box.setChecked(False)
        self.random_box.blockSignals(False)
        self.switchNow()

    def onRandomToggled(self, on):
        if on:
            self.program.setRandomEffects()
            self.leave_list.clearSelection()
            self.arrive_list.clearSelection()
        else:
            self.onEffectClicked()

    def onPoolChanged(self, _item):
        ticked = [
            MODES[i]
            for i in range(len(MODES))
            if self.leave_list.item(i).checkState() == Qt.Checked
        ]
        text = "all" if len(ticked) in (0, len(MODES)) else " ".join(ticked)
        self.program.setSetting("effects", text)

    def switchNow(self):
        self.program.switchNow()

    def chooseFolder(self):
        folder = QFileDialog.getExistingDirectory(
            self,
            "Folder with one subfolder per partner",
            str(resolve_path(self.program.setting("path"))),
        )
        if folder:
            self.program.setPath(portable_path(folder))
            self.folder_label.setText(folder)
