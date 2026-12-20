# Bonsai Salad — annotations tool

"""Live previews: a dimension drawn by Bonsai's own DimensionDecorator, and curves being drawn."""

from types import SimpleNamespace

from bonsai import tool
from bonsai.bim.module.drawing.data import DecoratorData, DrawingsData
from bonsai.bim.module.drawing.decoration import (
    BaseDecorator,
    DecorationsHandler,
    DimensionDecorator,
    worldspace_to_winspace,
)
from bpy_extras.view3d_utils import location_3d_to_region_2d
from mathutils import Vector

_KEY = "bonsai_salad.dimension_preview"
# What DecoratorData.get_dimension_data gives a dimension with no styling psets, as a new one has.
_NEW_DIMENSION = {
    "dimension_style": "arrow",
    "show_description_only": False,
    "suppress_zero_inches": False,
    "text_prefix": "",
    "text_suffix": "",
    "fill_bg": False,
    "custom_unit": "",
    "classes": ["IfcAnnotation", "PredefinedType-DIMENSION"],
}


class DimensionPreview(DimensionDecorator):
    def __init__(self):
        super().__init__()
        # The drawing font is loaded by the handler, not the decorator; its size calibration assumes it.
        self.font_id = DecorationsHandler().decorators[self.objecttype].font_id
        self.vertices = []
        self.indices = []

    def get_path_geom(self, obj, topo=True):
        return self.vertices, self.indices, []

    def draw_labels(self, context, obj, vertices, indices):
        # Bonsai's own also reads the element's Description, and a preview has no element yet.
        region, region3d = context.region, context.region_data
        offset = self.get_viewport_drawing_scale(context) * 3
        for i0, i1 in indices:
            v0, v1 = Vector(vertices[i0]), Vector(vertices[i1])
            p0 = location_3d_to_region_2d(region, region3d, v0)
            p1 = location_3d_to_region_2d(region, region3d, v1)
            if not p0 or not p1:
                return
            text_dir = p1 - p0
            if text_dir.length < 1:
                continue
            perpendicular = Vector((-text_dir.y, text_dir.x)).normalized()
            self.draw_label(
                context=context,
                text=self.format_value(context, (v1 - v0).length),
                pos=p0 + text_dir * 0.5 + perpendicular * offset,
                text_dir=text_dir,
                box_alignment="bottom-middle",
                multiline=True,
                multiline_to_bottom=False,
            )

    def draw(self, context, chain, guides):
        """`chain`: world points of the dimension line; `guides`: world point pairs to the picked points."""
        if not DrawingsData.is_loaded:
            DrawingsData.load()
        dimensions = DecoratorData.data.setdefault("dimension", {})
        dimensions[_KEY] = _NEW_DIMENSION
        try:
            self.vertices = [tuple(p) for p in chain]
            self.indices = [(i, i + 1) for i in range(len(chain) - 1)]
            self.decorate(context, SimpleNamespace(name=_KEY))
            if guides:
                colour = tool.Blender.get_addon_preferences().decorations_colour
                self.draw_lines(
                    context, None, worldspace_to_winspace(guides, context),
                    [(i, i + 1) for i in range(0, len(guides), 2)],
                    color=(colour[0], colour[1], colour[2], colour[3] * 0.4),
                )
        finally:
            dimensions.pop(_KEY, None)


class CurvePreview(BaseDecorator):
    """A curve being drawn, in the colour of Bonsai's decorations."""

    def draw(self, context, points):
        colour = tool.Blender.get_addon_preferences().decorations_colour
        self.draw_lines(
            context, None, worldspace_to_winspace(points, context),
            [(i, i + 1) for i in range(len(points) - 1)], color=tuple(colour),
        )
