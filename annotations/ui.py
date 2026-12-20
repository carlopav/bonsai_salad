# Bonsai Salad — annotations tool

import bpy
from bonsai import tool
from natsort import natsorted

_LINE_TYPES = []  # Blender needs the enum strings kept alive


def _line_types(self, context):
    ifc_file = tool.Ifc.get()
    types = [t for t in ifc_file.by_type("IfcTypeProduct") if tool.Drawing.is_annotation_object_type(t, "LINEWORK")] if ifc_file else []
    items = natsorted(((str(t.id()), t.Name or "Unnamed", t.Description or "") for t in types), key=lambda x: x[1])
    _LINE_TYPES[:] = [("0", "Untyped", "")] + items
    return _LINE_TYPES


class AnnotationsProperties(bpy.types.PropertyGroup):
    line_type: bpy.props.EnumProperty(
        name="Type", description="LINEWORK annotation type of the new lines, as in Bonsai", items=_line_types
    )
    add_to_existing: bpy.props.BoolProperty(
        name="Add to Existing",
        description="Add the lines to an annotation of the same type in the active drawing\n"
        "(the selected one, if there are more), instead of making a new one",
        default=False,
    )


class AnnotationsPanel(bpy.types.Panel):
    bl_label = "Annotations"
    bl_idname = "BONSAI_SALAD_PT_annotations"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "Bonsai Salad"
    bl_parent_id = "BONSAI_SALAD_PT_drawings"
    bl_order = 3
    bl_options = {"DEFAULT_CLOSED"}

    def draw(self, context):
        props = context.scene.bonsai_salad_annotations
        self.layout.label(text="Dimensions")
        row = self.layout.row(align=True)
        row.operator("bonsai_salad.draw_orthogonal_dimension", text="Linear", icon="DRIVER_DISTANCE")
        row.operator("bonsai_salad.draw_aligned_dimension", text="Aligned", icon="DRIVER_DISTANCE")
        row.operator("bonsai_salad.flip_dimension", text="Flip", icon="ARROW_LEFTRIGHT")
        self.layout.label(text="Linework")
        row = self.layout.row(align=True)
        row.prop(props, "add_to_existing", text="")
        row.operator("bonsai_salad.draw_line", icon="SNAP_MIDPOINT")
        row.operator("bonsai_salad.draw_arc", icon="SPHERECURVE")
        row.prop(props, "line_type", text="")


classes = (AnnotationsProperties, AnnotationsPanel)
