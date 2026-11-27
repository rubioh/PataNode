"""Draws a MappingLayout: the final picture warped onto the output shapes.

Each shape is drawn as its output quad; every pixel inside it computes where
it comes from in the picture with the shape's homography, so the warp is
perspective-correct (no bend along the quad's diagonal, unlike splitting it
into two affinely textured triangles).
"""

import moderngl
import numpy as np

from output_mapping.layout import homography

_VERTEX = """
#version 330 core
in vec2 in_dst;
void main()
{
    // Layout coordinates are y-down, clip space is y-up.
    gl_Position = vec4(in_dst.x * 2.0 - 1.0, 1.0 - in_dst.y * 2.0, 0.0, 1.0);
}
"""

_FRAGMENT = """
#version 330 core
out vec4 color;
uniform sampler2D source;
uniform mat3 dst_to_src;
uniform vec2 resolution;
uniform vec4 outline;
void main()
{
    if (outline.a > 0.0) {
        color = outline;
        return;
    }
    vec2 dst = vec2(gl_FragCoord.x / resolution.x, 1.0 - gl_FragCoord.y / resolution.y);
    vec3 h = dst_to_src * vec3(dst, 1.0);
    vec2 src = h.xy / h.z;
    if (h.z <= 0.0 || any(lessThan(src, vec2(0.0))) || any(greaterThan(src, vec2(1.0)))) {
        discard;
    }
    // Back to GL's y-up texture rows, half a texel inside so linear
    // filtering never wraps to the opposite edge of the repeating texture.
    vec2 half_texel = 0.5 / vec2(textureSize(source, 0));
    color = texture(source, clamp(vec2(src.x, 1.0 - src.y), half_texel, 1.0 - half_texel));
}
"""

OUTLINE_COLOR = (1.0, 1.0, 1.0, 1.0)
CORNER_SIZE = 9.0


class MappingRenderer:
    def __init__(self, ctx, layout):
        self.ctx = ctx
        self.layout = layout
        self.program = ctx.program(vertex_shader=_VERTEX, fragment_shader=_FRAGMENT)
        self.target = None
        self.fbo = None
        self._shapes = []  # (vao, vbo, dst_to_src column-major bytes)
        self._built = None  # (layout object, version) the geometry is for

    def _rebuild(self):
        for vao, vbo, _ in self._shapes:
            vao.release()
            vbo.release()
        self._shapes = []

        for shape in self.layout.shapes:
            if not shape.isValid():
                continue
            matrix = homography(shape.dst, shape.src)
            corners = np.array(shape.dst, dtype="f4")
            vbo = self.ctx.buffer(corners.tobytes())
            vao = self.ctx.vertex_array(self.program, [(vbo, "2f", "in_dst")])
            # GLSL mat3 is column-major: numpy's transpose, row by row.
            self._shapes.append((vao, vbo, matrix.T.astype("f4").tobytes()))

        self._built = (self.layout, self.layout.version)

    def _ensureTarget(self, size):
        if self.target is not None and self.target.size == size:
            return
        if self.fbo is not None:
            self.fbo.release()
            self.target.release()
        self.target = self.ctx.texture(size, 4, dtype="f1")
        self.fbo = self.ctx.framebuffer(color_attachments=[self.target])

    def apply(self, texture):
        """The mapped picture, or `texture` itself when there is nothing to
        map. GL context must be current (it is, inside a frame)."""
        layout = self.layout
        if layout.isIdentity() and not layout.wireframe:
            return texture

        if self._built != (layout, layout.version):
            self._rebuild()
        self._ensureTarget(texture.size)

        self.fbo.use()
        self.fbo.clear(0.0, 0.0, 0.0, 1.0)
        self.program["resolution"] = texture.size
        self.program["source"] = 0
        self.program["outline"] = (0.0, 0.0, 0.0, 0.0)
        texture.use(0)
        for vao, _vbo, matrix in self._shapes:
            self.program["dst_to_src"].write(matrix)
            vao.render(moderngl.TRIANGLE_FAN)

        if layout.wireframe:
            self.program["outline"] = OUTLINE_COLOR
            self.ctx.point_size = CORNER_SIZE
            for vao, _vbo, _matrix in self._shapes:
                vao.render(moderngl.LINE_LOOP)
                vao.render(moderngl.POINTS)

        return self.target

    def release(self):
        for vao, vbo, _ in self._shapes:
            vao.release()
            vbo.release()
        self._shapes = []
        if self.fbo is not None:
            self.fbo.release()
            self.target.release()
        self.program.release()
