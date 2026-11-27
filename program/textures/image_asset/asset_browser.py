"""Thumbnail browser opened by double-clicking an Image Asset node.

Shows every image of a folder as a thumbnail; picking one returns the folder
plus that image's index, so the node keeps the whole folder and `index` can
still cycle through it. "Image file..." returns a single file instead.

Thumbnails are decoded one per event-loop tick after the window is shown: the
partner logos are up to 6423 px wide, and decoding the whole folder up front
would freeze the window for most of a second before it even appears.
"""

from pathlib import Path

from PyQt5.QtCore import QSize, Qt, QTimer
from PyQt5.QtGui import QColor, QIcon, QImageReader, QPainter, QPixmap
from PyQt5.QtWidgets import (
    QAbstractItemView,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QListView,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QVBoxLayout,
)

THUMB_SIZE = QSize(200, 112)
CHECKER = 10


def checkerboard(size):
    """A grey checkerboard, so both white and black logos stay visible."""
    pixmap = QPixmap(size)
    pixmap.fill(QColor(70, 70, 70))
    painter = QPainter(pixmap)
    for y in range(0, size.height(), CHECKER):
        for x in range(0, size.width(), CHECKER):
            if (x // CHECKER + y // CHECKER) % 2:
                painter.fillRect(x, y, CHECKER, CHECKER, QColor(100, 100, 100))
    painter.end()
    return pixmap


def thumbnail(path, size=THUMB_SIZE):
    """The image fitted into `size`, centred over a checkerboard."""
    pixmap = checkerboard(size)
    reader = QImageReader(str(path))
    reader.setAutoTransform(True)
    image = reader.read()
    if image.isNull():
        return pixmap

    image = image.scaled(size, Qt.KeepAspectRatio, Qt.SmoothTransformation)
    painter = QPainter(pixmap)
    painter.drawImage(
        (size.width() - image.width()) // 2,
        (size.height() - image.height()) // 2,
        image,
    )
    painter.end()
    return pixmap


class AssetBrowser(QDialog):
    """After exec() == Accepted, `selected_path` and `selected_index` hold the
    choice: a folder and an index into it, or a single file and 0."""

    def __init__(self, folder, current_index=0, list_images=None, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Image Asset")
        self.resize(940, 620)

        self._list_images = list_images
        self.folder = None
        self.selected_path = None
        self.selected_index = 0
        self._pending = []

        self.folder_label = QLabel()
        self.folder_label.setTextInteractionFlags(Qt.TextSelectableByMouse)

        folder_button = QPushButton("Select folder...")
        folder_button.clicked.connect(self.chooseFolder)
        file_button = QPushButton("Image file...")
        file_button.setToolTip("Use a single image instead of a folder")
        file_button.clicked.connect(self.chooseFile)

        top = QHBoxLayout()
        top.addWidget(self.folder_label, 1)
        top.addWidget(folder_button)
        top.addWidget(file_button)

        self.grid = QListWidget()
        self.grid.setViewMode(QListView.IconMode)
        self.grid.setIconSize(THUMB_SIZE)
        cell = QSize(THUMB_SIZE.width() + 24, THUMB_SIZE.height() + 44)
        self.grid.setGridSize(cell)
        # The app's dark theme pins every QListView item to 22px high, which
        # crops the thumbnails to a strip and hides their names.
        self.grid.setStyleSheet(
            f"QListView::item {{ height: {cell.height() - 8}px;"
            f" width: {cell.width() - 8}px; }}"
        )
        self.grid.setResizeMode(QListView.Adjust)
        self.grid.setMovement(QListView.Static)
        self.grid.setWordWrap(False)
        self.grid.setTextElideMode(Qt.ElideMiddle)
        self.grid.setSelectionMode(QAbstractItemView.SingleSelection)
        self.grid.itemDoubleClicked.connect(lambda _item: self.accept())
        self.grid.currentItemChanged.connect(self._updateButtons)

        self.empty_label = QLabel("No image in this folder")
        self.empty_label.setAlignment(Qt.AlignCenter)
        self.empty_label.hide()

        self.buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        self.buttons.button(QDialogButtonBox.Ok).setText("Use asset")
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)

        layout = QVBoxLayout(self)
        layout.addLayout(top)
        layout.addWidget(self.grid, 1)
        layout.addWidget(self.empty_label)
        layout.addWidget(self.buttons)

        self._loader = QTimer(self)
        self._loader.setInterval(0)
        self._loader.timeout.connect(self._loadNextThumbnail)

        self.setFolder(folder, current_index)

    def setFolder(self, folder, current_index=0):
        self.folder = Path(folder)
        self.folder_label.setText(str(self.folder))
        self.grid.clear()

        paths = self._list_images(self.folder) if self.folder.is_dir() else []
        placeholder = QIcon(checkerboard(THUMB_SIZE))
        self._pending = []

        for path in paths:
            item = QListWidgetItem(placeholder, path.name)
            item.setToolTip(path.name)
            item.setTextAlignment(Qt.AlignHCenter | Qt.AlignTop)
            self.grid.addItem(item)
            self._pending.append((item, path))

        self.empty_label.setVisible(not paths)
        self.grid.setVisible(bool(paths))

        if paths:
            row = current_index % len(paths)
            self.grid.setCurrentRow(row)
            self.grid.scrollToItem(self.grid.item(row))
            self._loader.start()
        else:
            self._loader.stop()

        self._updateButtons()

    def _loadNextThumbnail(self):
        if not self._pending:
            self._loader.stop()
            return
        item, path = self._pending.pop(0)
        item.setIcon(QIcon(thumbnail(path)))

    def _updateButtons(self, *_):
        self.buttons.button(QDialogButtonBox.Ok).setEnabled(self.grid.currentRow() >= 0)

    def chooseFolder(self):
        folder = QFileDialog.getExistingDirectory(
            self, "Choose a folder of images", str(self.folder)
        )
        if folder:
            self.setFolder(folder)

    def chooseFile(self, *_, filters="Images (*.png *.jpg *.jpeg *.bmp *.webp)"):
        chosen, _ = QFileDialog.getOpenFileName(
            self, "Choose an image", str(self.folder), filters
        )
        if chosen:
            self.selected_path = Path(chosen)
            self.selected_index = 0
            super().accept()

    def accept(self):
        row = self.grid.currentRow()
        if row < 0:
            return
        self.selected_path = self.folder
        self.selected_index = row
        super().accept()

    def done(self, result):
        self._loader.stop()
        super().done(result)
