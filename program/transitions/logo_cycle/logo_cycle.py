import random
import time

from node.node_conf import register_node
from node.shader_node_base import ShaderNode, Texture
from program.program_conf import name_to_opcode, register_program
from program.textures.image_asset.image_asset import (
    DEFAULT_PATH,
    ImageAsset,
    list_groups,
)
from program.transitions.logo_cycle.schedule import LogoSchedule, parse_effects
from program.transitions.switch.switch import MODES, Switch

# "logo_cycle" sums to the same opcode as "onkickgate".
OP_CODE_LOGO_CYCLE = name_to_opcode("LogoCycle")

# Settings that are not shader values: they steer the timer and the order.
# Kept as CPU parameters, so they are editable in the inspector and saved with
# the scene. Order here is the order the inspector lists them in.
CYCLE_SETTINGS = {
    "path": DEFAULT_PATH,  # folder with one subfolder per partner
    "hold": 5.0,  # seconds a logo stays on screen
    "duration": 1.5,  # seconds a switch takes
    "shuffle": 1.0,  # 1: partners in random order; 0: alphabetical
    "random_variant": 0.0,  # 1: random logo of the partner; 0: rotate
    "random_effects": 1.0,  # 1: new effect every switch; 0: use mode/mode_b
    "effects": "all",  # effects to draw from: "all" or e.g. "zoom 3 dissolve"
}

# Slide/chromatic directions a random switch may take.
RANDOM_DIRECTIONS = [0.0, 45.0, 90.0, 135.0, 180.0, 225.0, 270.0, 315.0]


def _as_float(value, default):
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


@register_program(OP_CODE_LOGO_CYCLE)
class LogoCycle(Switch):
    """Shows partner logos one after the other, on a timer.

    A Switch whose two inputs are internal Image Asset slots instead of graph
    inputs: the front slot holds the logo on screen, the back slot is loaded
    with the next one when a switch starts. When the switch ends the slots
    trade places and t snaps back to 0 -- invisible, since t = 1 on the old
    front showed exactly what t = 0 on the new front shows.

    Every Switch setting stays in the inspector (mode, ease, gap...); `t` is
    driven by the timer and hidden.
    """

    def __init__(self, ctx=None, major_version=3, minor_version=3, win_size=(960, 540)):
        # Before super().__init__, which ends up calling initProgram.
        self.clock = time.monotonic
        self.rng = random.Random()
        super().__init__(ctx, major_version, minor_version, win_size)
        self.title = "Logo Cycle"

    def initParams(self):
        super().initParams()
        self.addProtectedUniforms(["t"])

        self.slots = [
            ImageAsset(ctx=self.ctx, win_size=self.win_size),
            ImageAsset(ctx=self.ctx, win_size=self.win_size),
        ]
        self.front = 0
        self.schedule = LogoSchedule([])
        self.showing = None  # (partner, path) on screen
        self.coming = None  # (partner, path) arriving during a switch
        self.switching = False
        self.phase_start = None
        self.status = ""
        self._settings_key = None
        self._switch_now = False

    def initProgram(self, reload=False):
        # loadProgramToCtx wipes the CPU parameters: carry their values over
        # a GLSL reload instead of resetting them to the defaults.
        current = self.cpu_adaptable_parameters_dict.get("program", {})
        values = {
            name: current[name]["eval_function"]["value"]
            for name in CYCLE_SETTINGS
            if name in current
        }

        super().initProgram(reload)

        for name, default in CYCLE_SETTINGS.items():
            value = values.get(name, default)
            if isinstance(default, str):
                self.add_text_edit_cpu_adaptable_parameter(name, value)
            else:
                self.add_float_cpu_adaptable_parameter(name, value)

    def initFBOSpecifications(self):
        # Output, then one per slot.
        self.required_fbos = 3
        for _ in range(3):
            self.fbos_win_size.append(self.win_size)
            self.fbos_components.append(4)
            self.fbos_dtypes.append("f4")

    def connectFbos(self, fbos=None):
        super().connectFbos(fbos)
        self.slots[0].connectFbos([fbos[1]])
        self.slots[1].connectFbos([fbos[2]])
        return True

    def setting(self, name):
        value = self.getCpuAdaptableParameters()["program"][name]["eval_function"][
            "value"
        ]
        default = CYCLE_SETTINGS[name]
        return str(value) if isinstance(default, str) else _as_float(value, default)

    def setPath(self, path):
        self.setCpuAdaptableParameters("program", "path", path)

    def _restartIfSettingsChanged(self):
        """A new folder or ordering rule restarts the cycle from scratch."""
        key = (
            self.setting("path"),
            self.setting("shuffle") >= 0.5,
            self.setting("random_variant") >= 0.5,
        )
        if key == self._settings_key:
            return
        self._settings_key = key

        path, shuffle, random_variant = key
        self.schedule = LogoSchedule(
            list_groups(path), shuffle, random_variant, rng=self.rng
        )
        self.switching = False
        self.t = 0.0
        self.phase_start = self.clock()
        self.coming = None
        self.showing = self.schedule.next()

        if self.showing is None:
            self.status = f"No image found at {path}"
            return
        self.status = ""
        self.slots[self.front].setPath(str(self.showing[1]))

    def _pickEffect(self):
        if self.setting("random_effects") < 0.5:
            return
        allowed = parse_effects(self.setting("effects"), MODES)
        self.mode = float(self.rng.choice(allowed))
        self.mode_b = float(self.rng.choice(allowed))
        self.direction = self.rng.choice(RANDOM_DIRECTIONS)
        self.seed = float(self.rng.randrange(1000))

    def _startSwitch(self, now):
        coming = self.schedule.next()
        if coming is None or coming[1] == self.showing[1]:
            # Nothing else to show: keep the logo, check again after a hold.
            self.phase_start = now
            return
        self.coming = coming
        self.slots[1 - self.front].setPath(str(coming[1]))
        self._pickEffect()
        self.switching = True
        self.phase_start = now

    def _endSwitch(self, now):
        self.front = 1 - self.front
        self.showing = self.coming
        self.coming = None
        self.switching = False
        self.t = 0.0
        self.phase_start = now

    ###########################
    # Control window helpers #
    ###########################
    def switchNow(self):
        """Start the next switch on the next frame, without waiting for the
        hold. During a switch, the next one starts as soon as it ends."""
        self._switch_now = True

    def setSetting(self, name, value):
        self.setCpuAdaptableParameters("program", name, value)

    def _expression(self, uniform):
        return self.adaptable_parameters_dict["program"][uniform]["eval_function"]

    def setFixedEffects(self, mode, mode_b=None):
        """Always switch with `mode`, arriving with `mode_b` (None: same).

        Written as the inspector expressions of mode/mode_b rather than as the
        attributes: expressions are what a scene saves, attributes are not.
        """
        self.setSetting("random_effects", 0.0)
        self._expression("mode")["value"] = str(int(mode))
        self._expression("mode_b")["value"] = (
            "-1" if mode_b is None else str(int(mode_b))
        )

    def setRandomEffects(self):
        """Draw a new effect every switch; hands mode/mode_b back to the
        random draw by resetting their expressions to pass-through."""
        self.setSetting("random_effects", 1.0)
        self._expression("mode")["value"] = "x"
        self._expression("mode_b")["value"] = "x"

    def fixedEffects(self):
        """(mode, mode_b or None) when fixed in the expressions, else None."""
        try:
            mode = int(float(self._expression("mode")["value"]))
            mode_b = int(float(self._expression("mode_b")["value"]))
        except (TypeError, ValueError):
            return None
        return mode, (None if mode_b < 0 else mode_b)

    def updateCycle(self):
        self._restartIfSettingsChanged()
        if self.showing is None:
            return

        now = self.clock()
        elapsed = now - self.phase_start

        if not self.switching:
            self.t = 0.0
            if self._switch_now or elapsed >= max(self.setting("hold"), 0.0):
                self._switch_now = False
                self._startSwitch(now)
            return

        duration = max(self.setting("duration"), 1e-3)
        if elapsed >= duration:
            self._endSwitch(now)
        else:
            self.t = elapsed / duration

    def render(self, textures=None, af=None):
        self.updateCycle()
        front = self.slots[self.front].render()
        # Outside a switch only the front is visible (t = 0): skip the back.
        back = self.slots[1 - self.front].render() if self.switching else front
        return super().render([front, back], af)

    def release(self):
        super().release()
        for slot in self.slots:
            slot.release()


@register_node(OP_CODE_LOGO_CYCLE)
class LogoCycleNode(ShaderNode, Texture):
    op_title = "Logo Cycle"
    op_code = OP_CODE_LOGO_CYCLE
    content_label = ""
    content_label_objname = "logo_cycle"

    def __init__(self, scene):
        super().__init__(scene, inputs=[], outputs=[3])
        self._window = None
        self.program = LogoCycle(ctx=self.scene.ctx, win_size=(1920, 1080))
        self.eval()

    def refreshStatusTooltip(self):
        if self.grNode is None:
            return
        program = self.program
        if program.status or program.showing is None:
            tooltip = program.status
        else:
            partner, path = program.showing
            tooltip = f"{partner}: {path.name}"
        if self.grNode.toolTip() != tooltip:
            self.grNode.setToolTip(tooltip)

    def onDoubleClicked(self, event):
        # Imported here: the module must stay importable without a GUI for tests.
        from program.transitions.logo_cycle.cycle_window import LogoCycleWindow

        if self._window is None:
            self._window = LogoCycleWindow(self)
        else:
            self._window.refresh()
        self._window.show()
        self._window.raise_()
        self._window.activateWindow()

    def reload_program(self):
        old = self.program
        super().reload_program()
        old.release()

    def remove(self):
        if self._window is not None:
            self._window.close()
            self._window = None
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
