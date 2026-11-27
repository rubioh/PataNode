from os.path import dirname, join

import numpy as np

from node.node_conf import register_node
from node.shader_node_base import ShaderNode, Utils
from program.program_base import ProgramBase
from program.program_conf import SQUARE_VERT_PATH, name_to_opcode, register_program

OP_CODE_SWITCH = name_to_opcode("switch_transition")

# Index of each mode in switch.glsl, for expressions and tests.
MODES = [
    "shrink",
    "zoom",
    "fly",
    "slide",
    "spin",
    "flip",
    "pixelate",
    "iris",
    "slices",
    "blur",
    "chromatic",
    "glitch",
    "dissolve",
    "scanline",
    "blinds",
    "wipe",
    "bounce",
    "mosaic",
    "shatter",
]


@register_program(OP_CODE_SWITCH)
class Switch(ProgramBase):
    """Shows exactly one of two inputs: A at t = 0, B at t = 1, with A leaving
    and B arriving through the effect picked by `mode`."""

    def __init__(self, ctx=None, major_version=3, minor_version=3, win_size=(960, 540)):
        super().__init__(ctx, major_version, minor_version, win_size)
        self.title = "Switch"

        self.addProtectedUniforms(["iChannel0", "iChannel1"])

        self.initParams()
        self.initProgram()
        self.initFBOSpecifications()
        self.initUniformsBinding()

    def initParams(self):
        self.iChannel0 = 1
        self.iChannel1 = 2
        self.t = 0.0
        self.mode = 0.0
        # Below 0: B arrives with the same effect A left with.
        self.mode_b = -1.0
        self.gap = 0.0
        self.ease = 1.0
        self.fade = 0.0
        self.direction = 0.0
        self.turns = 1.0
        self.slices = 12.0
        self.seed = 0.0
        self.edge = 1.0

        # Stands in for an unconnected input.
        self.empty_texture = self.ctx.texture((1, 1), 4, np.zeros(4, np.uint8))

    def initProgram(self, reload=False):
        frag_path = join(dirname(__file__), "switch.glsl")
        self.loadProgramToCtx(SQUARE_VERT_PATH, frag_path, reload)

    def initFBOSpecifications(self):
        self.required_fbos = 1
        self.fbos_win_size.append(self.win_size)
        self.fbos_components.append(4)
        self.fbos_dtypes.append("f4")

    def initUniformsBinding(self):
        names = [
            "t",
            "mode",
            "mode_b",
            "gap",
            "ease",
            "fade",
            "direction",
            "turns",
            "slices",
            "seed",
            "edge",
        ]
        binding = {name: name for name in names}
        binding.update(
            {
                "iResolution": "win_size",
                "iChannel0": "iChannel0",
                "iChannel1": "iChannel1",
            }
        )
        super().initUniformsBinding(binding, program_name="")

        modes = ", ".join(f"{i} {name}" for i, name in enumerate(MODES))
        self.initParameterDoc("t", "0 shows A, 1 shows B, swap at 0.5", 0.0, 0.0, 1.0)
        self.initParameterDoc(
            "mode", f"Effect A leaves with: {modes}", 0.0, 0.0, len(MODES) - 1
        )
        self.initParameterDoc(
            "mode_b",
            "Effect B arrives with, same numbers; -1 follows mode",
            -1.0,
            -1.0,
            len(MODES) - 1,
        )
        self.initParameterDoc(
            "gap", "Blank pause around the swap, as a share of t", 0.0, 0.0, 0.5
        )
        self.initParameterDoc("ease", "0 linear, 1 smooth start and end", 1.0, 0.0, 1.0)
        self.initParameterDoc(
            "fade", "Extra fade-out on top of the effect", 0.0, 0.0, 1.0
        )
        self.initParameterDoc(
            "direction", "Slide, chromatic and wipe angle, degrees", 0.0, 0.0, 360.0
        )
        self.initParameterDoc("turns", "Spin: turns while leaving", 1.0, -3.0, 3.0)
        self.initParameterDoc(
            "slices",
            "Strips for slices and blinds, tile rows for mosaic",
            12.0,
            2.0,
            60.0,
        )
        self.initParameterDoc(
            "seed", "Slices: reshuffles strip speeds", 0.0, 0.0, 100.0
        )
        self.initParameterDoc(
            "edge", "Dissolve and scanline: glow strength", 1.0, 0.0, 2.0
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
        self.fbos[0].clear(0.0, 0.0, 0.0, 0.0)
        self.vao.render()
        return self.fbos[0].color_attachments[0]

    def release(self):
        self.empty_texture.release()


@register_node(OP_CODE_SWITCH)
class SwitchNode(ShaderNode, Utils):
    op_title = "Switch"
    op_code = OP_CODE_SWITCH
    content_label = ""
    content_label_objname = "shader_switch"

    def __init__(self, scene):
        super().__init__(scene, inputs=[1, 2], outputs=[3])
        self.program = Switch(ctx=self.scene.ctx, win_size=(1920, 1080))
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
        # with only B connected B would land in A's slot.
        textures = []
        for index in range(2):
            nodes = self.getInputs(index)
            textures.append(nodes[0].render(audio_features) if nodes else None)

        return self.program.render(textures, audio_features)
