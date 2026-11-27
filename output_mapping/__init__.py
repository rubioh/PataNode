"""Global output mapping: warps the final picture onto the venue's surfaces.

Applied by the Screen node to every graph's output, after everything else,
and saved in its own file (saved/global_mapping.json) rather than in scenes:
the projector setup belongs to the venue, so loading a scene never moves it.

    layout.py    the shapes, as plain data, and the file format
    renderer.py  draws a layout on the GPU
    editor.py    the desktop editor window
"""

from output_mapping.layout import DEFAULT_PATH, MappingLayout, layout_from_phone
from output_mapping.renderer import MappingRenderer


class OutputMapping:
    """What the app holds: the layout, its file, and its renderer."""

    def __init__(self, ctx, path=DEFAULT_PATH):
        self.path = path
        self.layout = MappingLayout.load(path)
        self.renderer = MappingRenderer(ctx, self.layout)
        # The last picture handed to apply(), for the editor's background.
        self.last_input = None
        self.last_output = None

    def apply(self, texture):
        """Called by the Screen node every frame, GL context current."""
        self.last_input = texture
        self.last_output = self.renderer.apply(texture)
        return self.last_output

    def setLayout(self, layout):
        layout.wireframe = self.layout.wireframe
        self.layout = layout
        self.renderer.layout = layout

    def save(self):
        self.layout.save(self.path)

    def setFromPhone(self, wireframe, polygons):
        """The phone's /update_mapping, kept working: converted and saved."""
        self.setLayout(layout_from_phone(polygons))
        self.layout.wireframe = wireframe
        self.save()


__all__ = ["OutputMapping", "MappingLayout", "DEFAULT_PATH"]
