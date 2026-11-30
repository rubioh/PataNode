import copy

import numpy as np

from program.program_conf import (
    SQUARE_VERT_PATH,
    CTXError,
    GLSLImplementationError,
    UnuseUniformError,
    get_square_vertex_data,
)

DEBUG = False
DEBUG_EVAL = False

# The expression an unmodified uniform carries: "pass the bound value
# through". It is what the overwhelming majority of uniforms hold, on every
# node, on every frame.
IDENTITY_EXPRESSION = "x"

# Compiled inspector expressions, keyed by their source string. eval() on a
# str reparses and recompiles it at every call -- 5.2 us against 0.27 us for a
# cached code object, measured on the target machine. At ~27 programs x
# several uniforms x 60 Hz that was 2.0-2.6 ms per frame, about 40% of all the
# CPU time spent in paintGL.
#
# Keyed by the string rather than by (program, uniform) so that editing an
# expression invalidates nothing: a changed string is simply a miss, compiled
# once. A string that fails to compile is cached as None, so a typo costs one
# compile instead of one exception per uniform per frame.
_COMPILED_EXPRESSIONS = {}


def _compiled_expression(source):
    """The code object for `source`, or None if it cannot be compiled."""
    try:
        return _COMPILED_EXPRESSIONS[source]
    except KeyError:
        pass

    try:
        code = compile(source, "<uniform expression>", "eval")
    except Exception:
        code = None

    _COMPILED_EXPRESSIONS[source] = code
    return code


class ProgramBase:
    def __init__(self, ctx=None, major_version=3, minor_version=3, win_size=(960, 540)):
        if ctx is None:
            raise CTXError(
                "No moderngl ctx given to the program class '%s'"
                % self.__class__.__name__
            )
        else:
            self.ctx = ctx

        self._title = None

        self.major_version = major_version
        self.minor_version = minor_version

        self.win_size = win_size
        self._output_fbo = None
        self.vao = None

        # FBOs specification
        self.fbos_win_size = []
        self.fbos_components = []
        self.fbos_dtypes = []
        self.fbos_depth_requirement = []
        self.fbos_num_textures = []
        self._required_fbos = 1
        self.fbos = None

        self.vertex_shader_glsl_paths = []
        self.fragment_shader_glsl_paths = []

        self.adaptable_parameters_dict = {}
        self.cpu_adaptable_parameters_dict = {}
        self.programs_uniforms = ProgramsUniforms(self)

        self.previous_programs = {}
        self.previous_vaos = {}

        # Flags for rendering
        self._already_called = False

    ########################
    # Protected parameters #
    ########################
    @property
    def required_fbos(self):
        return self._required_fbos

    @required_fbos.setter
    def required_fbos(self, value):
        self._required_fbos = value

    @property
    def title(self):
        return self._title

    @title.setter
    def title(self, value):
        self._title = value

    @property
    def win_size(self):
        return self._win_size

    @win_size.setter
    def win_size(self, value):
        self._width = value[0]
        self._height = value[1]
        self._win_size = (self._width, self._height)

    @property
    def already_called(self):
        return self._already_called

    @already_called.setter
    def already_called(self, value):
        self._already_called = value

    ###########################################

    ###############################
    # Loading and Programs Things #
    ###############################
    def initProgram(self, reload=False):
        """
        Initialize all the programs for the rendering
        each program and relativ vao are instanciate with loadProgramToCtx with name :
            {name}program and {name}vao
        """
        raise NotImplementedError

    def loadProgramToCtx(
        self,
        vert_path,
        frag_path,
        reload=False,
        name="",
        vao_binding=None,
        varyings=None,
    ):
        """
        Create a program named {name}program
               a vao     named {name}vao
               a uniforms dictionnary corresponding to the program
        On reloading :
            Do some stuff to register the previous working state of the program
            in order to reinstanciate it if the new version failed to compile/execute
        """
        if DEBUG:
            print(
                "ProgramBase::loadProgramToCtx  loading program %s" % name,
                " with vert_path %s and frag_path %s" % (vert_path, frag_path),
                " with varyings %s and vao_binding %s"
                % (str(varyings), str(vao_binding)),
            )

        vert = open(vert_path, "r").read()
        frag = None
        self.name = name

        if frag_path is not None:
            frag = open(frag_path, "r").read()

        if not reload:
            if vert_path != SQUARE_VERT_PATH:
                self.vertex_shader_glsl_paths.append(vert_path)
            else:
                setattr(self, name + "vbo", self.ctx.buffer(get_square_vertex_data()))

            if frag_path is not None:
                self.fragment_shader_glsl_paths.append(frag_path)

        # Instanciate the vertex buffer object {name}vbo
        if varyings is None:
            program = self.ctx.program(vertex_shader=vert, fragment_shader=frag)
        else:
            program = self.ctx.program(
                vertex_shader=vert, fragment_shader=frag, varyings=varyings
            )

        if vao_binding is None:
            vao = self.ctx.vertex_array(
                program, [(getattr(self, name + "vbo"), "2f", "in_position")]
            )
        else:
            vao = self.ctx.vertex_array(program, vao_binding)

        if reload:
            # Save a copy of the previous program on reload
            self.storePreviousProgramVersion(program, vao, name)
            # TODO: self.storePreviousUniformsBinding()
        else:
            setattr(self, name + "program", program)
            setattr(self, name + "vao", vao)

        self.adaptable_parameters_dict[name + "program"] = {}
        self.cpu_adaptable_parameters_dict[name + "program"] = {}

        if frag is None:
            frag = ""

        if vert_path == SQUARE_VERT_PATH:
            vert = "\n"

        self.initUniformsForProgram(frag + vert, name, reload)

        if reload:
            self.reloadUniformsBinding(None, name)

    def storePreviousProgramVersion(self, program, vao, name):
        # Program
        setattr(self, name + "program_old", getattr(self, name + "program"))
        setattr(self, name + "program", program)
        self.previous_programs[name] = getattr(self, name + "program_old")

        # VAO
        setattr(self, name + "vao_old", getattr(self, name + "vao"))
        setattr(self, name + "vao", vao)
        self.previous_vaos[name] = getattr(self, name + "vao_old")

        if DEBUG:
            print(
                "New program version is",
                getattr(self, name + "program"),
                "\nOld program version is",
                getattr(self, name + "program_old"),
            )

    def releasePreviousProgramVersion(self):
        for key, program in self.previous_programs.items():
            program.release()

        for key, vao in self.previous_vaos.items():
            vao.release()

        # Useless, but you never know..
        self.previous_programs = {}
        self.previous_vaos = {}

    def reloadPreviousProgramVersion(self):
        for name, program in self.previous_programs.items():
            if DEBUG:
                print(
                    "Program",
                    name,
                    "with reference",
                    getattr(self, name + "program"),
                    "is reloaded with",
                    program,
                )

            setattr(self, name + "program", program)

        for name, vao in self.previous_vaos.items():
            if DEBUG:
                print(
                    "VAO",
                    name,
                    "with reference",
                    getattr(self, name + "vao"),
                    "is reloaded with",
                    vao,
                )

            setattr(self, name + "program", program)
            setattr(self, name + "vao", vao)

        self.bindUniform(None)

    def reloadProgram(self):
        self.releasePreviousProgramVersion()
        self.initProgram(reload=True)

    def reloadProgramSafely(self):
        if DEBUG:
            print("Program %s: start reloading safely" % self.__class__.__name__)
            print(self.vbo, self.vao, self.program)

        # Try to reload the program
        try:
            self.reloadProgram()
        except Exception:
            raise GLSLImplementationError

        # Try to bind uniforms to the program
        try:
            self.bindUniform(None)  # TODO: remove None here
        except Exception:
            self.reloadPreviousUniformsState()
            raise UnuseUniformError

        if DEBUG:
            print(self.vbo, self.vao, self.program)
            print(
                "Program %s: success while reloading program" % self.__class__.__name__
            )

    def getGLSLCodePath(self):
        return self.vertex_shader_glsl_paths + self.fragment_shader_glsl_paths

    ###########################################

    ##############
    # FBO Things #
    ##############
    def getFBOSpecifications(self):
        dr = None

        if len(self.fbos_depth_requirement):
            dr = self.fbos_depth_requirement

        if len(self.fbos_num_textures) == 0.0:
            self.fbos_num_textures = [1 for i in range(len(self.fbos_win_size))]

        return (
            self.fbos_win_size,
            self.fbos_components,
            self.fbos_dtypes,
            dr,
            self.fbos_num_textures,
        )

    def connectFbos(self, fbos=None):
        assert len(fbos) == self.required_fbos
        self.fbos = fbos
        return True

    ###########################################

    #####################
    # Parameters Things #
    #####################
    def initAdaptableParameters(
        self,
        name="no_name",
        uniform_name="no_name",
        program_name="program",
        value=0,
        minimum=0,
        maximum=1,
        type="f4",
        widget_type="Slider",
    ):
        if uniform_name not in self.adaptable_parameters_dict[program_name].keys():
            self.adaptable_parameters_dict[program_name][uniform_name] = {}

        uniform_parameters = self.adaptable_parameters_dict[program_name][uniform_name]
        uniform_parameters[name] = {
            "name": name,
            "type": type,
            #           "minimum": minimum,
            #           "maximum": maximum,
            #           "type":  type,
            "value": value,
            "connect": lambda v: self.setAdaptableParameters(
                program_name, uniform_name, name, v
            ),
            "widget": widget_type,
        }

    def initParameterDoc(
        self,
        uniform_name,
        description,
        default=None,
        minimum=None,
        maximum=None,
        program_name=None,
    ):
        """
        Attach a human explanation to a uniform, surfaced as a tooltip in the Gpu
        parameters panel. Uniforms are discovered by parsing the shader source, so
        without this there is nothing to show beyond the name.

        description : what the parameter does, in plain language
        default     : the value shipped in initParams
        minimum     : lowest useful setting
        maximum     : an exaggerated setting, to show the effect at full strength

        Call from initParams. program_name defaults to every program declaring the
        uniform, so authors do not have to track which pass owns which name.
        """
        apd = self.adaptable_parameters_dict
        targets = [program_name] if program_name is not None else list(apd.keys())

        for pname in targets:
            uniform_parameters = apd.get(pname, {}).get(uniform_name)

            if uniform_parameters is None:
                continue

            if "eval_function" not in uniform_parameters:
                continue

            uniform_parameters["eval_function"]["doc"] = {
                "description": description,
                "default": default,
                "minimum": minimum,
                "maximum": maximum,
            }

    def protectAdaptableParameters(self, protected):
        apd = self.adaptable_parameters_dict
        for program_name in apd.keys():
            for uniform_name in apd[program_name].keys():
                gui_uni = apd[program_name][uniform_name]["eval_function"]
                # Match on the uniform itself. This used to compare gui_uni["name"],
                # which is always the literal "eval_function", so nothing was ever
                # protected and every panel listed its texture samplers.
                gui_uni["protected"] = uniform_name in protected

    def setCpuAdaptableParameters(self, progam_name, name, value):
        self.cpu_adaptable_parameters_dict[progam_name][name]["eval_function"][
            "value"
        ] = value

    #
    #       if self.cpu_adaptable_parameters_dict[progam_name][name]["eval_function"]["callback"]:
    #           self.cpu_adaptable_parameters_dict[progam_name][name]["eval_function"]["callback"](value)

    def add_text_edit_cpu_adaptable_parameter(self, name, value, callback=None):
        uniform_parameters = self.cpu_adaptable_parameters_dict[self.name + "program"]
        uniform_parameters[name] = {
            "eval_function": {
                "name": name,
                "value": value,
                "type": "str",
                "connect": lambda v: self.setCpuAdaptableParameters(
                    self.name + "program", name, v
                ),
                #               "callback": callback,
                "widget": "TextEdit",
            }
        }

    def add_float_cpu_adaptable_parameter(self, name, value, callback=None):
        uniform_parameters = self.cpu_adaptable_parameters_dict[self.name + "program"]
        uniform_parameters[name] = {
            "eval_function": {
                "name": name,
                "value": value,
                "type": "float",
                "connect": lambda v: self.setCpuAdaptableParameters(
                    self.name + "program", name, v
                ),
                #               "callback": callback,
                "widget": "TextEdit",
            }
        }

    def initUniformsAdaptableParameters(self, program_name, uniform_name):
        self.initAdaptableParameters(
            name="eval_function",
            uniform_name=uniform_name,
            program_name=program_name,
            value="x",
            minimum=0.25,
            maximum=4.0,
            type="f4",
            widget_type="TextEdit",
        )

    def getAdaptableEvaluationForUniform(self, program_name, uniform_name, x):
        evaluation = self.adaptable_parameters_dict[program_name][uniform_name][
            "eval_function"
        ]["value"]

        # The common case, short-circuited before any eval machinery runs.
        if evaluation == IDENTITY_EXPRESSION:
            try:
                return float(x)
            except Exception:
                return x

        # Anything that is not a string never evaluated before either: eval()
        # raised TypeError on it and the fallback below returned the raw value.
        code = _compiled_expression(evaluation) if isinstance(evaluation, str) else None

        try:
            # Same call site as before, so an expression still sees this
            # module's globals (numpy as np) and these locals (x).
            modified_data = eval(code)
            modified_data = float(modified_data)
        except Exception:
            if DEBUG_EVAL:
                print(
                    "eval_function",
                    evaluation,
                    "is not correct.",
                    self.__class__.__name__,
                    "for uniform",
                    uniform_name,
                )
                print("giving raw input in uniforms", uniform_name)

            modified_data = x

        return modified_data

    def getSingleCpuParameters(self, name):
        return self.getCpuAdaptableParameters()["program"][name]["eval_function"][
            "value"
        ]

    def getCpuAdaptableParameters(self):
        return self.cpu_adaptable_parameters_dict

    def getGpuAdaptableParameters(self):
        return self.adaptable_parameters_dict

    def setAdaptableParameters(self, program_name, uniform_name, params, value):
        """
        params : Parameters name (str)
        value : float or anything...
        """
        if DEBUG:
            print("Params", params, "set to value", value, "for programs", program_name)

        self.adaptable_parameters_dict[program_name][uniform_name][params][
            "value"
        ] = value

    ###########################################

    ###################
    # Uniforms Things #
    ###################
    def initUniformsForProgram(self, _file, program_name, reload=False):
        self.programs_uniforms.addProgram(_file, program_name, reload=False)

    def initUniformsBinding(self, binding, program_name):
        self.programs_uniforms.initBinding(program_name, binding, False)

    def reloadUniformsBinding(self, binding, program_name):
        """
        For reloading purpose
        """
        self.programs_uniforms.initBinding(program_name, binding, True)

    def reloadPreviousUniformsState(self):
        """
        When reloading purpose failed
        """
        self.programs_uniforms.reloadPreviousUniformsState()

    def restoreUniformsBinding(self, bindings):
        """
        Deserialize purpose
        """
        self.programs_uniforms.restoreUniformsBinding(bindings)

    def getUniformsBinding(self):
        return self.programs_uniforms.getUniformsBinding()

    def addProtectedUniforms(self, uniforms_name):
        self.programs_uniforms.addProtectedUniforms(uniforms_name)
        # Re-apply against the accumulated list, not just this batch: a second call
        # would otherwise clear the protection granted by the first.
        self.protectAdaptableParameters(self.programs_uniforms.protected)

    def bindUniform(self, af):
        self.already_called = True

        try:
            self.program["iResolution"] = self.win_size
        except Exception:
            pass

    def isCalled(self):
        self.already_called = True

    #########################
    def render(self, *args):
        raise NotImplementedError


class UniformsLookup:
    """
    Uses when we need to expose the uniforms (GUI purpose)
    self.uniforms for the GUI
    self._all_bindings for serialization purposes
    """

    def __init__(self, uniforms, callback, protected):
        self.protected = protected
        self._all_bindings = None
        self.uniforms = self.protect(uniforms)
        self.callback = callback

    def protect(self, uniforms):
        uniforms_copy = copy.deepcopy(uniforms)

        if DEBUG:
            print("Lookup uniforms :", uniforms)

        self._all_bindings = copy.deepcopy(uniforms)

        for program in uniforms_copy.keys():
            for to_protect in self.protected:
                if to_protect in uniforms_copy[program].keys():
                    del uniforms_copy[program][to_protect]

        return uniforms_copy

    def update(self, uniforms):
        del self._all_bindings
        del self.uniforms
        self.uniforms = self.protect(uniforms)

    def __getitem__(self, key):
        return self.uniforms[key]

    def __len__(self):
        return len(self.uniforms)

    def __iter__(self):
        return iter(self.uniforms)


class ProgramsUniforms:
    def __init__(self, parent=None):
        self.parent = parent
        self.init_binding = {}
        self.uniforms = {}
        # What the GPU last received, per program and uniform. Deliberately
        # a sibling of self.uniforms rather than a key inside it: the
        # uniforms dict is deepcopied into UniformsLookup._all_bindings and
        # serialized into the .pn file, so anything stored there becomes
        # part of the saved format (and an ndarray value makes it unsavable).
        self.last_values = {}
        self.programs = {}
        self.lookup = None
        self.protected = ["iResolution"]

    def addProgram(self, file, program_name, reload=False):
        """
        Add Uniforms for program 'program_name' by reading the file fragment programs
        if reload : store the previous state of uniforms binding before reloading it
        """
        if reload:
            self.previous_programs = self.programs
            self.previous_uniforms = self.uniforms
            self.programs = {}
            self.uniforms = {}
            self.last_values = {}

        self.uniforms[program_name] = {}
        self.last_values[program_name] = {}
        self.programs[program_name] = getattr(self.parent, program_name + "program")
        file_lines = file.split(";")

        for line in file_lines:
            if "uniform" in line:
                tmp = line.split(" ")
                uniform_name = tmp[2]
                type = None
                self.addUniform(program_name, uniform_name, type)

    def addUniform(self, program_name, uniform_name, type_name):
        """
        Add the uniforms 'uniform_name' in the uniforms dictitonnary
        """
        self.uniforms[program_name][uniform_name] = {
            "type": type_name,
            "param_name": None,
        }

        if uniform_name not in self.protected:
            self.parent.initUniformsAdaptableParameters(
                program_name + "program", uniform_name
            )

    def addProtectedUniforms(self, uniforms_name):
        """
        Add protected uniforms (protect from binding change)
        """
        self.protected += uniforms_name

    def getUniformsBinding(self):
        """
        Get the uniforms binding in order to expose it (without protected uniforms)
        """
        if self.lookup is None:
            self.lookup = UniformsLookup(
                self.uniforms, self.changeBinding, self.protected
            )
        else:
            self.lookup.update(self.uniforms)

        return self.lookup

    def initBinding(self, program_name, binding, reload=False):
        """
        Initialize the binding (params to uniforms) for program 'program_name'
        """
        if reload:
            self.uniforms[program_name] = self.init_binding[program_name]
            return

        uniforms = self.uniforms[program_name]

        for uniform_name, param_name in binding.items():
            if DEBUG:
                print(uniforms)
                print(uniform_name, param_name)

            uniforms[uniform_name]["type"] = None
            uniforms[uniform_name]["param_name"] = param_name

        self.init_binding[program_name] = copy.deepcopy(uniforms)

    def reloadPreviousUniformsState(self):
        """
        Reload the previous state of binding (use when the program is reloaded)
        """
        del self.uniforms
        del self.programs
        self.uniforms = self.previous_uniforms
        self.program = self.previous_programs

    def changeBinding(self, program_name, uniform_name, param_name, type):
        """
        Change the binding of uniform 'uniform_name' to the parameters 'param_name'
        if type is 'audio_features' it will look in the audio_features dict to get it
        """
        if param_name == "default":
            uniforms = self.uniforms[program_name]
            uniforms[uniform_name]["type"] = None
            uniforms[uniform_name]["param_name"] = self.init_binding[program_name][
                uniform_name
            ]["param_name"]
        else:
            uniforms = self.uniforms[program_name]
            uniforms[uniform_name]["type"] = type if type == "audio_features" else None
            uniforms[uniform_name]["param_name"] = param_name

    def restoreUniformsBinding(self, bindings):
        """
        For deserialize purpose only

        Saved bindings win, but a uniform the shader declares and the save
        does not know about (it was added after the scene was saved) keeps its
        default binding. Replacing the table outright dropped such uniforms
        from binding entirely, so the GPU left them at 0 whatever their
        parameter said.
        """
        merged = copy.deepcopy(bindings)

        for program_name, uniforms in self.uniforms.items():
            saved = merged.setdefault(program_name, {})

            for uniform_name, info in uniforms.items():
                if uniform_name not in saved:
                    saved[uniform_name] = copy.deepcopy(info)

        self.uniforms = merged

    def bindUniformToProgram(self, audio_features, program_name=""):
        """
        bind all the uniforms to the program 'program_name' for rendering
        """
        program = self.programs[program_name]

        if DEBUG:
            print(
                "Bind uniforms to program :",
                program,
                "with name",
                program_name,
                "for node",
                self.parent.__class__.__name__,
            )

        for uniform_name, info in self.uniforms[program_name].items():
            if info["param_name"] is not None:  # ie if this uniform is set to a params
                if uniform_name not in self.protected:
                    if info["type"] == "audio_features":
                        if audio_features is not None:
                            data = audio_features[info["param_name"]]
                    else:
                        data = getattr(self.parent, info["param_name"])

                    modified_data = self.parent.getAdaptableEvaluationForUniform(
                        program_name + "program", uniform_name, data
                    )

                    # What the GPU actually receives, kept so preview widgets
                    # can show the effective value rather than the raw
                    # attribute -- the two differ under an Inspector
                    # expression or an audio binding. Stored outside
                    # self.uniforms, which is what gets serialized.
                    self.last_values.setdefault(program_name, {})[
                        uniform_name
                    ] = modified_data

                    if DEBUG:
                        print(
                            "ProgramUniform::bindUniformToProgram Trying to bind parameters",
                            info["param_name"],
                            "with value",
                            modified_data,
                            "to uniform",
                            uniform_name,
                            "in program",
                            program_name + "program",
                            " for node ",
                            self.parent.__class__.__name__,
                        )

                    program[uniform_name] = modified_data
                else:
                    data = getattr(self.parent, info["param_name"])

                    if isinstance(data, np.ndarray):
                        program[uniform_name].write(data)
                    else:
                        program[uniform_name] = data
