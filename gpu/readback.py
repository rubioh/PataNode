"""Read rendered textures back from the GPU, heavily downscaled.

For previews, thumbnails and anything else on the CPU side that wants to see
what a node rendered. Reading a full frame is expensive (1920x1080 float RGBA
is 33 MB), so everything goes through a small 8-bit target first; at the
default 160x90 a read is 57 KB.

All reads need the GL context current. Inside a node's render() it already
is; anywhere else (a widget timer, a dialog) call make_context_current()
first.

    from gpu.readback import get_reader, make_context_current, to_qimage

    reader = get_reader(ctx)               # shared, 160x90
    pixels = reader.read(texture)          # (90, 160, 4) uint8, top row first
    image = to_qimage(pixels)              # for a QLabel / QPainter
"""

import moderngl
import numpy as np

DEFAULT_SIZE = (160, 90)

# Taps per axis averaged per output pixel. Each tap is a bilinear fetch, so
# 4x4 taps see an 8x8 texel area: enough to shrink 1920 px to 160 (12 texels
# per pixel) without the shimmer a single fetch gives on fine detail.
TAPS = 4

_VERTEX = """
#version 330 core
in vec2 in_position;
void main() { gl_Position = vec4(in_position, 0.0, 1.0); }
"""

_FRAGMENT = (
    """
#version 330 core
out vec4 color;
uniform sampler2D source;
uniform vec2 target_size;
const int TAPS = %d;
void main()
{
    // Average TAPS x TAPS fetches spread evenly over this pixel's footprint.
    vec2 pixel = 1.0 / target_size;
    vec2 corner = (gl_FragCoord.xy - 0.5) * pixel;
    vec4 sum = vec4(0.0);
    for (int y = 0; y < TAPS; y++) {
        for (int x = 0; x < TAPS; x++) {
            vec2 offset = (vec2(x, y) + 0.5) / float(TAPS);
            sum += texture(source, corner + offset * pixel);
        }
    }
    color = clamp(sum / float(TAPS * TAPS), 0.0, 1.0);
}
"""
    % TAPS
)


class TextureReader:
    """Downscales a texture into a small 8-bit target and reads it back."""

    def __init__(self, ctx, size=DEFAULT_SIZE):
        self.ctx = ctx
        self.size = tuple(size)
        self.program = ctx.program(vertex_shader=_VERTEX, fragment_shader=_FRAGMENT)
        quad = np.array([-1, -1, 1, -1, -1, 1, 1, 1], dtype="f4")
        self.vbo = ctx.buffer(quad.tobytes())
        self.vao = ctx.vertex_array(self.program, [(self.vbo, "2f", "in_position")])
        self.target = ctx.texture(self.size, 4, dtype="f1")
        self.fbo = ctx.framebuffer(color_attachments=[self.target])

    def read(self, texture):
        """The texture as a (height, width, 4) uint8 array, top row first.

        Colour is passed through as stored: premultiplied if the producer
        premultiplies (Image Asset, Switch, Logo Cycle, Transform do).
        """
        # Linear for this read only, then restored: the owner may rely on
        # nearest (a depth map, an integer texture...).
        previous = texture.filter
        texture.filter = (moderngl.LINEAR, moderngl.LINEAR)
        try:
            texture.use(0)
            self.program["source"] = 0
            self.program["target_size"] = self.size
            self.fbo.use()
            self.vao.render(moderngl.TRIANGLE_STRIP)
        finally:
            texture.filter = previous

        width, height = self.size
        pixels = np.frombuffer(self.fbo.read(components=4), dtype=np.uint8)
        return pixels.reshape(height, width, 4)[::-1].copy()

    def release(self):
        for resource in (self.fbo, self.target, self.vao, self.vbo, self.program):
            resource.release()


# One reader per (context, size), shared by every caller: the GL objects are
# small but not free, and previews come and go.
_READERS = {}


def get_reader(ctx, size=DEFAULT_SIZE):
    key = (id(ctx), tuple(size))
    reader = _READERS.get(key)
    if reader is None or reader.ctx is not ctx:
        reader = _READERS[key] = TextureReader(ctx, size)
    return reader


def read_texture(ctx, texture, size=DEFAULT_SIZE):
    """Shortcut: get_reader(ctx, size).read(texture)."""
    return get_reader(ctx, size).read(texture)


def make_context_current(owner):
    """Make the app's GL context current from outside the render loop.

    `owner` is a node scene (anything with an `app`) or the app itself.
    Returns False when there is no GL widget to borrow it from (tests,
    startup). The render loop makes the context current again at the start of
    every frame, so leaving it current here is harmless.
    """
    app = getattr(owner, "app", owner)
    widget = getattr(app, "shader_widget", None)
    if widget is None:
        return False
    widget.makeCurrent()
    return True


def to_qimage(pixels, premultiplied=True):
    """A (height, width, 4) uint8 array as a QImage that owns its memory."""
    from PyQt5.QtGui import QImage

    height, width = pixels.shape[:2]
    data = np.ascontiguousarray(pixels)
    image_format = (
        QImage.Format_RGBA8888_Premultiplied
        if premultiplied
        else QImage.Format_RGBA8888
    )
    return QImage(data.data, width, height, width * 4, image_format).copy()
