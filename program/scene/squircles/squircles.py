import time
from os.path import dirname, join

import moderngl

from node.node_conf import register_node
from node.shader_node_base import Scene, ShaderNode
from program.program_base import ProgramBase
from program.program_conf import SQUARE_VERT_PATH, name_to_opcode, register_program
from program.scene.squircles.figures import pack_figures, sanitize
from program.scene.squircles.palette import default_palette, sanitize_palette

OP_CODE_SQUIRCLES = name_to_opcode("squircles")

# Texture units the passes read their previous pass from.
FIGURE_DATA_UNIT = 12
STATIC_UNIT = 13
SDF_UNIT = 14
SHADE_UNIT = 15

# Moving squircles: the original shader has 16, MAX_SHAPES in squircles_sdf.glsl
# bounds the loop.
DEFAULT_SHAPE_COUNT = 16.0
MAX_SHAPES = 32


@register_program(OP_CODE_SQUIRCLES)
class Squircles(ProgramBase):
    """
    Port of a three-pass Shadertoy:
      sdf_   (Buffer A) smooth union of drifting squircles, cut into terraces
      shade_ (Buffer B) per-terrace palette + bump lighting from the terrace height
      ""     (Image)    3-tap anti-aliasing

    plus a static distance field of figures drawn in the node's editor, which
    Buffer A blends with the moving squircles.
    """

    def __init__(self, ctx=None, major_version=3, minor_version=3, win_size=(960, 540)):
        super().__init__(ctx, major_version, minor_version, win_size)
        self.title = "Squircles"

        self.initProgram()
        self.initFBOSpecifications()
        self.initUniformsBinding()
        self.initParams()
        self.initStaticTexture()

    def initFBOSpecifications(self):
        # f4 everywhere: Buffer A stores raw distances and terrace indices,
        # and Buffer B derives normals from it, so 8-bit would band badly.
        self.required_fbos = 3
        fbos_specification = [[self.win_size, 4, "f4"]] * 3

        for specification in fbos_specification:
            self.fbos_win_size.append(specification[0])
            self.fbos_components.append(specification[1])
            self.fbos_dtypes.append(specification[2])

    def initProgram(self, reload=False):
        here = dirname(__file__)
        self.loadProgramToCtx(
            SQUARE_VERT_PATH, join(here, "squircles_sdf.glsl"), reload, name="sdf_"
        )
        self.loadProgramToCtx(
            SQUARE_VERT_PATH,
            join(here, "squircles_shade.glsl"),
            reload,
            name="shade_",
        )
        self.loadProgramToCtx(
            SQUARE_VERT_PATH, join(here, "squircles_aa.glsl"), reload, name=""
        )
        # Not a per-frame pass: renders the drawn figures' exact distance
        # field into static_texture when they change.
        self.loadProgramToCtx(
            SQUARE_VERT_PATH,
            join(here, "figures_sdf.glsl"),
            reload,
            name="figures_",
        )

    def initUniformsBinding(self):
        binding = {
            "iTime": "iTime",
            "iResolution": "iResolution",
            "static_sdf": "static_channel",
            "static_mode": "static_mode",
            "static_smooth": "static_smooth",
            "shape_count": "shape_count",
            "static_color_blend": "static_color_blend",
            "static_priority": "static_priority",
            "terrace_min": "terrace_min",
            "terrace_max": "terrace_max",
            "wander": "wander",
            "wander_speed": "wander_speed",
        }
        super().initUniformsBinding(binding, program_name="sdf_")
        binding = {
            "iTime": "iTime",
            "iResolution": "iResolution",
            "iChannel0": "sdf_channel",
            "static_time_offset": "static_time_offset",
        }
        super().initUniformsBinding(binding, program_name="shade_")
        binding = {"iResolution": "iResolution", "iChannel0": "shade_channel"}
        super().initUniformsBinding(binding, program_name="")
        binding = {"figure_smooth": "figure_smooth"}
        super().initUniformsBinding(binding, program_name="figures_")
        # The palette is edited in the node window's Palette tab and saved
        # with the node, not driven from the parameters panel.
        self.addProtectedUniforms(
            [
                "iChannel0",
                "static_sdf",
                "figure_data",
                "figure_count",
                "frame_aspect",
                "palette_a",
                "palette_b",
                "palette_c",
                "palette_d",
                "hue_shift",
            ]
        )

    def initParams(self):
        self.iTime = 0.0
        self.iResolution = self.win_size
        self.sdf_channel = SDF_UNIT
        self.shade_channel = SHADE_UNIT
        self.static_channel = STATIC_UNIT
        self.static_mode = 0.0
        self.static_smooth = 0.4
        self.shape_count = DEFAULT_SHAPE_COUNT
        self.static_time_offset = 2.0
        self.static_color_blend = 1.0
        self.static_priority = 0.75
        self.figure_smooth = 0.3
        self.terrace_min = 1.0
        self.terrace_max = 5.0
        self.wander = 0.0
        self.wander_speed = 0.08
        self.palette = default_palette()

        doc = self.initParameterDoc
        doc(
            "shape_count",
            "How many squircles move around. 16 is the original shader; 0 "
            "leaves only the drawn figures. Fractions shrink the last shape "
            "in or out, so the count can be animated smoothly.",
            DEFAULT_SHAPE_COUNT,
            0.0,
            float(MAX_SHAPES),
        )
        doc(
            "static_time_offset",
            "Seconds the drawn figures' colour animation runs ahead of the "
            "moving shapes'. 0 colours them alike; the palette loops every "
            "10 s, so 5 gives the most different colours.",
            2.0,
            0.0,
            5.0,
        )
        doc(
            "static_color_blend",
            "Width of the colour blend between figures and moving shapes, in "
            "shape units, measured on their distance fields. Small gives a "
            "crisp colour seam, large a long gradient.",
            1.0,
            0.05,
            4.0,
        )
        doc(
            "static_priority",
            "How much the drawn figures dominate the moving shapes near them. "
            "0 blends both evenly; 1 keeps the figures' outline crisp (the "
            "moving shapes melt into them) and gives them their own colour "
            "even where a moving shape overlaps.",
            0.75,
            0.0,
            1.0,
        )
        doc(
            "terrace_min",
            "Fewest terrace rings per unit of distance: the most zoomed-in "
            "the contour rings get as they breathe. Shapes keep their size.",
            1.0,
            0.1,
            10.0,
        )
        doc(
            "terrace_max",
            "Most terrace rings per unit of distance: the most zoomed-out. "
            "Set equal to terrace_min to stop the breathing.",
            5.0,
            0.1,
            10.0,
        )
        doc(
            "wander",
            "0 is the original motion: shapes orbit the centre locked to "
            "their spin, on looping paths. 1 lets each shape roam the whole "
            "frame on its own non-repeating path, spinning in place. In "
            "between crossfades the two.",
            0.0,
            0.0,
            1.0,
        )
        doc(
            "wander_speed",
            "How fast wandering shapes travel; each shape varies around it. "
            "At 0.08 a shape crosses about half the frame in 15 s.",
            0.08,
            0.0,
            0.5,
        )
        doc(
            "figure_smooth",
            "How smoothly drawn figures merge with each other, and how "
            "rounded an eraser's cut is, in shape units like static_smooth. "
            "0 joins them with a hard seam.",
            0.3,
            0.0,
            2.0,
        )
        doc(
            "static_mode",
            "How the drawn figures meet the moving shapes: 0 merges them "
            "(the shapes melt into the figures), 1 carves the figures out of "
            "the shapes. Double-click the node to draw.",
            0.0,
            0.0,
            1.0,
        )
        doc(
            "static_smooth",
            "Width of the blend where figures and moving shapes meet, in "
            "shape units. 0 is a hard seam.",
            0.4,
            0.0,
            2.0,
        )

    def initStaticTexture(self):
        # Half the output resolution: the field is exact at every texel and
        # smooth between them, so linear filtering loses next to nothing.
        size = (max(1, self.win_size[0] // 2), max(1, self.win_size[1] // 2))
        self.static_texture = self.ctx.texture(size, 1, dtype="f4")
        self.static_texture.filter = (moderngl.LINEAR, moderngl.LINEAR)
        self.static_texture.repeat_x = False
        self.static_texture.repeat_y = False
        self.static_fbo = self.ctx.framebuffer(color_attachments=[self.static_texture])
        self.figure_data = None
        self.static_version = None
        self._figure_smooth_drawn = None
        self.setFigures([])

    def setFigures(self, figures, version=None):
        """Upload the figures for figures_sdf.glsl; the field itself is
        rendered at the start of the next render(). Needs the GL context
        current: call it from render()."""
        texels, count = pack_figures(
            figures, aspect=self.win_size[0] / self.win_size[1]
        )
        size = (texels.shape[1], texels.shape[0])
        if self.figure_data is None or self.figure_data.size != size:
            if self.figure_data is not None:
                self.figure_data.release()
            self.figure_data = self.ctx.texture(size, 4, dtype="f4")
            self.figure_data.filter = (moderngl.NEAREST, moderngl.NEAREST)
        self.figure_data.write(texels.tobytes())
        self.figure_count = count
        self.static_version = version
        self._figures_dirty = True

    def renderFigures(self):
        """The drawn figures' distance field into static_texture."""
        program = self.figures_program
        program["iResolution"] = self.static_texture.size
        program["figure_data"] = FIGURE_DATA_UNIT
        program["figure_count"] = self.figure_count
        program["frame_aspect"] = self.win_size[0] / self.win_size[1]
        self.figure_data.use(FIGURE_DATA_UNIT)
        self.static_fbo.use()
        self.figures_vao.render()
        self._figures_dirty = False

    def updateParams(self, af):
        if not af:
            return

        self.iTime = af["time"]

    def bindUniform(self, af):
        super().bindUniform(af)
        self.programs_uniforms.bindUniformToProgram(af, program_name="sdf_")
        self.programs_uniforms.bindUniformToProgram(af, program_name="shade_")
        self.programs_uniforms.bindUniformToProgram(af, program_name="")
        self.programs_uniforms.bindUniformToProgram(af, program_name="figures_")

    def render(self, af=None):
        self.updateParams(af)
        self.bindUniform(af)

        self.bindPalette()
        # The figures pass runs only on change; figure_smooth may be driven
        # by an expression, so its effective value counts as one.
        smooth = self.programs_uniforms.last_values.get("figures_", {}).get(
            "figure_smooth"
        )
        if smooth != self._figure_smooth_drawn:
            self._figures_dirty = True
        if self._figures_dirty:
            self._figure_smooth_drawn = smooth
            self.renderFigures()
        self.static_texture.use(STATIC_UNIT)
        self.fbos[0].use()
        self.sdf_vao.render()

        # Buffer B samples Buffer A at half-pixel offsets for its normals,
        # which only works with linear filtering.
        sdf = self.fbos[0].color_attachments[0]
        sdf.filter = (moderngl.LINEAR, moderngl.LINEAR)
        sdf.use(SDF_UNIT)
        self.fbos[1].use()
        self.shade_vao.render()

        self.fbos[1].color_attachments[0].use(SHADE_UNIT)
        self.fbos[2].use()
        self.vao.render()
        return self.fbos[2].color_attachments[0]

    def bindPalette(self):
        palette = self.palette
        for key in ("a", "b", "c", "d"):
            self.shade_program["palette_" + key] = tuple(palette[key])
        self.shade_program["hue_shift"] = float(palette["hue_shift"])

    def norender(self):
        return self.fbos[2].color_attachments[0]


@register_node(OP_CODE_SQUIRCLES)
class SquirclesNode(ShaderNode, Scene):
    """Double-click to draw static figures the moving squircles flow around."""

    op_title = "Squircles"
    op_code = OP_CODE_SQUIRCLES
    content_label = ""
    content_label_objname = "shader_squircles"

    def __init__(self, scene):
        # Before super(): base-class setup may serialize the node.
        self.figures = []
        self.palette = default_palette()
        self._figures_version = 0
        self._standalone_epoch = time.monotonic()
        super().__init__(scene, inputs=[], outputs=[3])
        self.program = Squircles(ctx=self.scene.ctx, win_size=(1920, 1080))
        self.eval()

    # Figures ------------------------------------------------------------

    def setFigures(self, figures):
        """Replace the drawn figures. Cheap: the upload and the GPU pass that
        turns them into a distance field wait for the next render, where the
        GL context is current."""
        self.figures = sanitize(figures)
        self._figures_version += 1

    def setPalette(self, palette):
        """Replace the palette; None or anything malformed falls back to the
        default (the original shader's palette)."""
        self.palette = sanitize_palette(palette)

    def _syncStaticTexture(self):
        # Compared on every frame: also catches a program rebuilt by
        # reload_program / changeWindowSize, whose field starts empty.
        if self.program.static_version != self._figures_version:
            self.program.setFigures(self.figures, self._figures_version)

    def serialize(self):
        res = super().serialize()
        res["figures"] = [dict(figure) for figure in self.figures]
        res["palette"] = sanitize_palette(self.palette)
        return res

    def deserialize(self, data, hashmap={}, restore_id=True, restore_window_size=True):
        res = super().deserialize(data, hashmap, restore_id, restore_window_size)
        self.setFigures(data.get("figures", []))
        self.setPalette(data.get("palette"))
        if self._preview_window is not None:
            self._preview_window.refresh()
        return res

    # Editor -------------------------------------------------------------

    def onDoubleClicked(self, event):
        # Imported here: the module must stay importable without a GUI for tests.
        from program.scene.squircles.figure_editor import FigureEditorWindow

        if self._preview_window is None:
            self._preview_window = FigureEditorWindow(self)
        self._preview_window.show()
        self._preview_window.raise_()
        self._preview_window.activateWindow()

    def renderStandalone(self):
        """Render outside the frame loop, for the editor of a node that is not
        wired towards a Screen. The GL context must be current."""
        if self.program.fbos is None:
            return None
        self._syncStaticTexture()
        # Shared, not copied: the program reads it at render time, and a
        # program rebuilt by reload_program picks it up the same way.
        self.program.palette = self.palette
        # No audio features outside the frame loop: keep the shapes moving on
        # the wall clock so the drawing can be seen meeting them.
        self.program.iTime = time.monotonic() - self._standalone_epoch
        return self.program.render(None)

    # Rendering ----------------------------------------------------------

    def render(self, audio_features=None):
        if self.program.already_called:
            return self.program.norender()

        if audio_features:
            # Standalone renders continue from the graph's clock.
            self._standalone_epoch = time.monotonic() - audio_features["time"]
        self._syncStaticTexture()
        # Shared, not copied: the program reads it at render time, and a
        # program rebuilt by reload_program picks it up the same way.
        self.program.palette = self.palette
        output = self.program.render(audio_features)

        if self.isPreviewWindowVisible():
            self._preview_window.offerFrame(output, self.scene.ctx)
        return output
