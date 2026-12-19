# Bonsai Salad — annotations tool

import bpy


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
        col = self.layout.column(align=True)
        col.operator("bonsai_salad.draw_orthogonal_dimension", icon="DRIVER_DISTANCE")
        col.operator("bonsai_salad.draw_aligned_dimension", icon="DRIVER_DISTANCE")
        col.operator("bonsai_salad.flip_dimension", icon="ARROW_LEFTRIGHT")


classes = (AnnotationsPanel,)
