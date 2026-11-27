from os.path import dirname, join

from node.node_conf import register_node
from node.shader_node_base import ShaderNode, Utils
from program.program_base import ProgramBase
from program.program_conf import SQUARE_VERT_PATH, name_to_opcode, register_program
from program.utils.transform.preview import TransformPreviewWindow

OP_CODE_TRANSFORM = name_to_opcode("Transform")


@register_program(OP_CODE_TRANSFORM)
class Transform(ProgramBase):
    """Offset, zoom and rotate a texture, keeping its alpha."""

    def __init__(self, ctx=None, major_version=3, minor_version=3, win_size=(960, 540)):
        super().__init__(ctx, major_version, minor_version, win_size)
        self.title = "Transform"

        self.addProtectedUniforms(["iChannel0"])

        self.initParams()
        self.initProgram()
        self.initFBOSpecifications()
        self.initUniformsBinding()

    def initParams(self):
        self.iChannel0 = 1
        self.offset_x = 0.0
        self.offset_y = 0.0
        self.zoom = 1.0
        self.rotate = 0.0
        self.pivot_x = 0.5
        self.pivot_y = 0.5
        self.wrap = 0.0

    def initProgram(self, reload=False):
        frag_path = join(dirname(__file__), "transform.glsl")
        self.loadProgramToCtx(SQUARE_VERT_PATH, frag_path, reload)

    def initFBOSpecifications(self):
        self.required_fbos = 1
        self.fbos_win_size.append(self.win_size)
        self.fbos_components.append(4)
        self.fbos_dtypes.append("f4")

    def initUniformsBinding(self):
        names = ["offset_x", "offset_y", "zoom", "rotate", "pivot_x", "pivot_y", "wrap"]
        binding = {name: name for name in names}
        binding.update({"iResolution": "win_size", "iChannel0": "iChannel0"})
        super().initUniformsBinding(binding, program_name="")

        doc = self.initParameterDoc
        doc("offset_x", "Shift right, in frame widths", 0.0, -0.5, 0.5)
        doc("offset_y", "Shift up, in frame heights", 0.0, -0.5, 0.5)
        doc("zoom", "Size: 1 unchanged, 2 twice as big, 0.5 half", 1.0, 0.25, 4.0)
        doc("rotate", "Counter-clockwise, in degrees", 0.0, 0.0, 360.0)
        doc("pivot_x", "Zoom and rotation centre, 0 left to 1 right", 0.5, 0.0, 1.0)
        doc("pivot_y", "Zoom and rotation centre, 0 bottom to 1 top", 0.5, 0.0, 1.0)
        doc(
            "wrap",
            "Outside the image: 0 transparent, 1 repeat, 2 mirror",
            0.0,
            0.0,
            2.0,
        )

    def bindUniform(self, af=None):
        super().bindUniform(af)
        self.programs_uniforms.bindUniformToProgram(af, program_name="")

    def norender(self):
        return self.fbos[0].color_attachments[0]

    def render(self, textures, af=None):
        self.bindUniform(af)
        textures[0].use(1)
        self.fbos[0].use()
        self.vao.render()
        return self.fbos[0].color_attachments[0]


@register_node(OP_CODE_TRANSFORM)
class TransformNode(ShaderNode, Utils):
    op_title = "Transform"
    op_code = OP_CODE_TRANSFORM
    content_label = ""
    content_label_objname = "shader_transform"
    preview_window_class = TransformPreviewWindow

    def __init__(self, scene):
        super().__init__(scene, inputs=[1], outputs=[3])
        self.program = Transform(ctx=self.scene.ctx, win_size=(1920, 1080))
        self.eval()

    def onDoubleClicked(self, event):
        self.setPreviewWindowVisible(True)

    def renderStandalone(self):
        """Render outside the frame loop, for the preview of a node that is
        not wired towards a Screen. The GL context must be current. Uses the
        input's last output rather than re-rendering the input chain."""
        input_nodes = self.getShaderInputs()
        if not input_nodes or self.program.fbos is None:
            return None
        program = getattr(input_nodes[0], "program", None)
        if program is None or program.fbos is None:
            return None
        return self.program.render([program.norender()])

    def render(self, audio_features=None):
        input_nodes = self.getShaderInputs()

        if not input_nodes or self.program.already_called:
            return self.program.norender()

        texture = input_nodes[0].render(audio_features)
        output = self.program.render([texture], audio_features)

        if self.isPreviewWindowVisible():
            self._preview_window.offerFrame(output, self.scene.ctx)
        return output
