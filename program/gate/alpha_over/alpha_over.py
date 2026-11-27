from os.path import dirname, join

import numpy as np

from node.node_conf import register_node
from node.shader_node_base import Gate, ShaderNode
from program.program_base import ProgramBase
from program.program_conf import SQUARE_VERT_PATH, name_to_opcode, register_program

OP_CODE_ALPHA_OVER = name_to_opcode("AlphaOver")


@register_program(OP_CODE_ALPHA_OVER)
class AlphaOver(ProgramBase):
    """First input on top, second input showing through its transparency."""

    def __init__(self, ctx=None, major_version=3, minor_version=3, win_size=(960, 540)):
        super().__init__(ctx, major_version, minor_version, win_size)
        self.title = "Alpha Over"

        self.addProtectedUniforms(["iChannel0", "iChannel1"])

        self.initParams()
        self.initProgram()
        self.initFBOSpecifications()
        self.initUniformsBinding()

    def initParams(self):
        self.iChannel0 = 1
        self.iChannel1 = 2
        self.opacity = 1.0
        self.straight = 0.0

        # Stands in for an unconnected input.
        self.empty_texture = self.ctx.texture((1, 1), 4, np.zeros(4, np.uint8))

    def initProgram(self, reload=False):
        frag_path = join(dirname(__file__), "alpha_over.glsl")
        self.loadProgramToCtx(SQUARE_VERT_PATH, frag_path, reload)

    def initFBOSpecifications(self):
        self.required_fbos = 1
        self.fbos_win_size.append(self.win_size)
        self.fbos_components.append(4)
        self.fbos_dtypes.append("f4")

    def initUniformsBinding(self):
        binding = {
            "iResolution": "win_size",
            "iChannel0": "iChannel0",
            "iChannel1": "iChannel1",
            "opacity": "opacity",
            "straight": "straight",
        }
        super().initUniformsBinding(binding, program_name="")
        self.initParameterDoc("opacity", "Fade of the top layer", 1.0, 0.0, 1.0)
        self.initParameterDoc(
            "straight",
            "1 if the top layer is straight alpha; 0 for Image Asset, Switch, Logo Cycle",
            0.0,
            0.0,
            1.0,
        )

    def bindUniform(self, af=None):
        super().bindUniform(af)
        self.programs_uniforms.bindUniformToProgram(af, program_name="")

    def norender(self):
        return self.fbos[0].color_attachments[0]

    def render(self, textures=None, af=None):
        textures = list(textures or [])
        while len(textures) < 2:
            textures.append(None)

        self.bindUniform(af)
        (textures[0] or self.empty_texture).use(1)
        (textures[1] or self.empty_texture).use(2)
        self.fbos[0].use()
        self.vao.render()
        return self.fbos[0].color_attachments[0]

    def release(self):
        self.empty_texture.release()


@register_node(OP_CODE_ALPHA_OVER)
class AlphaOverNode(ShaderNode, Gate):
    op_title = "Alpha Over"
    op_code = OP_CODE_ALPHA_OVER
    content_label = ""
    content_label_objname = "shader_alpha_over"

    def __init__(self, scene):
        super().__init__(scene, inputs=[1, 2], outputs=[3])
        self.program = AlphaOver(ctx=self.scene.ctx, win_size=(1920, 1080))
        self.eval()

    def reload_program(self):
        old = self.program
        super().reload_program()
        old.release()

    def remove(self):
        if self.program is not None:
            self.program.release()
        super().remove()

    def render(self, audio_features=None):
        if self.program.already_called:
            return self.program.norender()

        # Per socket, not getShaderInputs(): that one flattens the sockets, so
        # with only the bottom connected it would be drawn as the top.
        textures = []
        for index in range(2):
            nodes = self.getInputs(index)
            textures.append(nodes[0].render(audio_features) if nodes else None)

        return self.program.render(textures, audio_features)
