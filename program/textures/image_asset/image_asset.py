import math
import os
from os.path import dirname, join
from pathlib import Path

import moderngl
import numpy as np
from PyQt5.QtCore import Qt
from PyQt5.QtGui import QImage

from node.node_conf import register_node
from node.shader_node_base import ShaderNode, Texture
from program.program_base import ProgramBase
from program.program_conf import SQUARE_VERT_PATH, name_to_opcode, register_program

OP_CODE_IMAGE_ASSET = name_to_opcode("image_asset")

REPO_ROOT = Path(__file__).resolve().parents[3]
DEFAULT_PATH = "assets/arkose_partner"

IMAGE_EXTENSIONS = (".png", ".jpg", ".jpeg", ".bmp", ".webp", ".tga", ".gif")

# The partner logos ship at up to 6423 px wide: 48 MB each on the GPU, before
# mipmaps, for an output that is 1920 wide. Downscaled once at load time.
MAX_TEXTURE_SIDE = 2048


def resolve_path(path):
    """A saved path, relative to the repo root unless absolute."""
    path = Path(os.path.expanduser(str(path).strip()))
    return path if path.is_absolute() else REPO_ROOT / path


def portable_path(path):
    """Store paths inside the repo relative to it, so scenes survive a move."""
    path = Path(path).resolve()
    try:
        return str(path.relative_to(REPO_ROOT))
    except ValueError:
        return str(path)


def _images_in(folder):
    return sorted(
        (
            p
            for p in folder.iterdir()
            if p.is_file() and p.suffix.lower() in IMAGE_EXTENSIONS
        ),
        key=lambda p: p.name.lower(),
    )


def list_groups(path):
    """A folder's images grouped by partner: [(name, [paths])].

    Each subfolder holding images is one group, named after it. Images lying
    directly in the folder form one more group, named after the folder. Only
    one level deep: a group is a partner, not a tree. A single file is a group
    of its own. Empty groups are left out; order is by name.
    """
    path = resolve_path(path)

    if path.is_file():
        return [(path.stem, [path])] if path.suffix.lower() in IMAGE_EXTENSIONS else []

    if not path.is_dir():
        return []

    groups = []
    loose = _images_in(path)
    if loose:
        groups.append((path.name, loose))

    subfolders = sorted(
        (p for p in path.iterdir() if p.is_dir()), key=lambda p: p.name.lower()
    )
    for folder in subfolders:
        images = _images_in(folder)
        if images:
            groups.append((folder.name, images))

    return groups


def list_images(path):
    """Every image a path designates, flattened from list_groups: the file
    itself, or the folder's images followed by its subfolders' images."""
    return [image for _, images in list_groups(path) for image in images]


def _decode_image_rgba(path, max_side=MAX_TEXTURE_SIDE):
    """Decode an image to a (h, w, 4) uint8 array, premultiplied alpha, rows
    bottom-up as OpenGL expects. Raises ValueError if it cannot be decoded."""
    image = QImage(str(path))

    if image.isNull():
        raise ValueError(f"cannot read image {path}")

    # Premultiply before scaling: Qt's smooth scaling is only correct on
    # premultiplied data, and so is the GPU's filtering downstream.
    image = image.convertToFormat(QImage.Format_RGBA8888_Premultiplied)

    if max(image.width(), image.height()) > max_side:
        image = image.scaled(
            max_side, max_side, Qt.KeepAspectRatio, Qt.SmoothTransformation
        )

    width, height = image.width(), image.height()
    bits = image.constBits()
    bits.setsize(image.bytesPerLine() * height)
    rows = np.frombuffer(bits, dtype=np.uint8).reshape(height, image.bytesPerLine())
    pixels = rows[:, : width * 4].reshape(height, width, 4)

    # Copy: the array would otherwise point into the QImage's buffer.
    return np.ascontiguousarray(pixels[::-1])


# Decoded images, keyed by path, size limit and modification time: a Logo
# Cycle swaps the image of its slots every few seconds, and decoding a 6423 px
# PNG takes a visible fraction of a second. A changed file is a new key.
_DECODED = {}


def load_image_rgba(path, max_side=MAX_TEXTURE_SIDE):
    """Decode an image to a (h, w, 4) uint8 array, premultiplied alpha, rows
    bottom-up as OpenGL expects. Cached; raises ValueError if it cannot be
    decoded. Callers must not modify the returned array."""
    path = Path(path)
    try:
        key = (str(path.resolve()), max_side, path.stat().st_mtime_ns)
    except OSError:
        raise ValueError(f"cannot read image {path}")

    pixels = _DECODED.get(key)
    if pixels is None:
        pixels = _decode_image_rgba(path, max_side)
        pixels.flags.writeable = False
        _DECODED[key] = pixels
    return pixels


@register_program(OP_CODE_IMAGE_ASSET)
class ImageAsset(ProgramBase):
    """Displays one image out of a file or folder path.

    `path` and `index` are CPU parameters, so they are saved with the scene and
    editable from the inspector. Any change of `path` -- inspector, double-click
    picker, or loading a scene -- is picked up on the next frame.
    """

    def __init__(self, ctx=None, major_version=3, minor_version=3, win_size=(960, 540)):
        super().__init__(ctx, major_version, minor_version, win_size)
        self.title = "Image Asset"

        self.addProtectedUniforms(["image", "image_size"])

        self.initParams()
        self.initProgram()
        self.initFBOSpecifications()
        self.initUniformsBinding()

    def initParams(self):
        self.opacity = 1.0
        self.scale = 1.0
        self.offset_x = 0.0
        self.offset_y = 0.0
        self.image_size = (1.0, 1.0)

        self.path = DEFAULT_PATH
        self.index = 0.0

        self.image_paths = []
        self.images = []  # decoded CPU arrays, one per image path
        self.textures = {}  # uploaded lazily, keyed by image index
        self.status = ""
        self._loaded_path = None

        # Bound whenever there is nothing to show: no file, empty folder,
        # unreadable image.
        self.empty_texture = self.ctx.texture((1, 1), 4, np.zeros(4, np.uint8))

    def initProgram(self, reload=False):
        frag_path = join(dirname(__file__), "image_asset.glsl")
        self.loadProgramToCtx(SQUARE_VERT_PATH, frag_path, reload)

        # loadProgramToCtx wipes the CPU parameters, so a GLSL reload would
        # otherwise lose the chosen path. Re-add them with their current value.
        self.add_text_edit_cpu_adaptable_parameter("path", self.path)
        self.add_float_cpu_adaptable_parameter("index", self.index)

    def initFBOSpecifications(self):
        self.required_fbos = 1
        self.fbos_win_size.append(self.win_size)
        self.fbos_components.append(4)
        self.fbos_dtypes.append("f4")

    def initUniformsBinding(self):
        binding = {
            "iResolution": "win_size",
            "image_size": "image_size",
            "opacity": "opacity",
            "scale": "scale",
            "offset_x": "offset_x",
            "offset_y": "offset_y",
        }
        super().initUniformsBinding(binding, program_name="")
        self.initParameterDoc(
            "opacity", "Fade of the image, alpha included", 1.0, 0.0, 1.0
        )
        self.initParameterDoc(
            "scale", "Size relative to fitting the frame", 1.0, 0.1, 3.0
        )
        self.initParameterDoc(
            "offset_x", "Horizontal shift, in frame widths", 0.0, -0.5, 0.5
        )
        self.initParameterDoc(
            "offset_y", "Vertical shift, in frame heights", 0.0, -0.5, 0.5
        )

    def setPath(self, path):
        self.setCpuAdaptableParameters("program", "path", path)

    def _cpuValue(self, name):
        return self.getCpuAdaptableParameters()["program"][name]["eval_function"][
            "value"
        ]

    def releaseImages(self):
        for texture in self.textures.values():
            texture.release()
        self.textures = {}
        self.images = []
        self.image_paths = []

    def release(self):
        self.releaseImages()
        self.empty_texture.release()

    def loadPath(self, path):
        self.releaseImages()
        self._loaded_path = path
        self.path = path

        paths = list_images(path)
        errors = []

        for image_path in paths:
            try:
                self.images.append(load_image_rgba(image_path))
                self.image_paths.append(image_path)
            except ValueError as error:
                errors.append(str(error))

        if not self.images:
            self.status = f"No image found at {path}"
        elif errors:
            self.status = "; ".join(errors)
        else:
            self.status = ""

    def updateParams(self, af=None):
        path = str(self._cpuValue("path"))
        if path != self._loaded_path:
            self.loadPath(path)

        try:
            self.index = float(self._cpuValue("index"))
        except (TypeError, ValueError):
            pass

    def currentIndex(self):
        """Index wraps around the folder, so a counter can cycle through it."""
        if not self.images:
            return None
        return math.floor(self.index) % len(self.images)

    def currentTexture(self):
        index = self.currentIndex()
        if index is None:
            self.image_size = (1.0, 1.0)
            return self.empty_texture

        texture = self.textures.get(index)
        if texture is None:
            pixels = self.images[index]
            height, width = pixels.shape[:2]
            texture = self.ctx.texture((width, height), 4, pixels.tobytes())
            texture.build_mipmaps()
            texture.filter = (moderngl.LINEAR_MIPMAP_LINEAR, moderngl.LINEAR)
            texture.repeat_x = False
            texture.repeat_y = False
            self.textures[index] = texture

        self.image_size = (float(texture.width), float(texture.height))
        return texture

    def currentImageName(self):
        index = self.currentIndex()
        return None if index is None else self.image_paths[index].name

    def bindUniform(self, af=None):
        super().bindUniform(af)
        self.programs_uniforms.bindUniformToProgram(af, program_name="")

    def norender(self):
        return self.fbos[0].color_attachments[0]

    def render(self, textures=None, af=None):
        self.updateParams(af)
        texture = self.currentTexture()
        self.bindUniform(af)
        self.program["image"] = 0
        texture.use(0)
        self.fbos[0].use()
        self.fbos[0].clear(0.0, 0.0, 0.0, 0.0)
        self.vao.render()
        return self.fbos[0].color_attachments[0]


@register_node(OP_CODE_IMAGE_ASSET)
class ImageAssetNode(ShaderNode, Texture):
    op_title = "Image Asset"
    op_code = OP_CODE_IMAGE_ASSET
    content_label = ""
    content_label_objname = "image_asset"

    def __init__(self, scene):
        super().__init__(scene, inputs=[], outputs=[3])
        self.program = ImageAsset(ctx=self.scene.ctx, win_size=(1920, 1080))
        self.eval()

    def refreshStatusTooltip(self):
        if self.grNode is None:
            return
        name = self.program.currentImageName()
        tooltip = self.program.status or (name or "")
        if self.grNode.toolTip() != tooltip:
            self.grNode.setToolTip(tooltip)

    def onDoubleClicked(self, event):
        # Imported here: the module must stay importable without a GUI for tests.
        from program.textures.image_asset.asset_browser import AssetBrowser

        current = resolve_path(self.program.path)
        folder = current if current.is_dir() else current.parent
        if not folder.is_dir():
            folder = REPO_ROOT / DEFAULT_PATH

        # Opened on a single file, start the grid on that file.
        if current.is_file():
            names = [p.name for p in list_images(folder)]
            index = names.index(current.name) if current.name in names else 0
        else:
            index = self.program.currentIndex() or 0

        browser = AssetBrowser(folder, index, list_images=list_images)
        if not browser.exec():
            return

        self.program.setPath(portable_path(browser.selected_path))
        self.program.setCpuAdaptableParameters(
            "program", "index", float(browser.selected_index)
        )
        self.markDirty()
        self.eval()
        self.refreshStatusTooltip()

    def reload_program(self):
        # The base rebuilds self.program and drops the old one; release its
        # textures, which moderngl never frees on its own here.
        old = self.program
        super().reload_program()
        old.release()

    def remove(self):
        if self.program is not None:
            self.program.release()
        super().remove()

    def evalImplementation(self):
        success = super().evalImplementation()
        self.refreshStatusTooltip()
        return success

    def render(self, audio_features=None):
        if self.program.already_called:
            return self.program.norender()
        texture = self.program.render(None, audio_features)
        self.refreshStatusTooltip()
        return texture
