# Bonsai Salad — annotations tool

from fractions import Fraction

import bpy
import gpu
import ifcopenshell.util.element
import ifcopenshell.util.unit
from bonsai import tool
from bonsai.bim.ifc import IfcStore
from bonsai.bim.module.model.decorator import PolylineDecorator
from bonsai.bim.module.model.polyline import PolylineOperator
from bonsai.core import drawing as core_drawing
from gpu_extras.batch import batch_for_shader
from mathutils import Vector

from .core import dimension


def _dimension(obj):
    element = tool.Ifc.get_entity(obj)
    return element if dimension.is_dimension(element) else None


class BONSAI_SALAD_OT_flip_dimension(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bonsai_salad.flip_dimension"
    bl_label = "Flip Dimension"
    bl_description = (
        "Reverse the point order of the selected dimensions; the figures turn with it.\n"
        "Rewrites the point list in the IFC. From BTK Tools for Bonsai"
    )
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        if not tool.Ifc.get():
            return False
        if context.scene.BIMGeometryProperties.mode != "OBJECT" or context.mode != "OBJECT":
            cls.poll_message_set("Only in IFC Object Mode.")
            return False
        if not any(_dimension(o) for o in context.selected_objects):
            cls.poll_message_set("No dimension selected.")
            return False
        return True

    def _execute(self, context):
        ifc_file = tool.Ifc.get()
        flipped, without = [], []
        for obj in context.selected_objects:
            element = _dimension(obj)
            if element is None:
                continue
            if dimension.flip(ifc_file, element):
                tool.Geometry.reload_representation(obj)
                flipped.append(obj.name)
            else:
                without.append(obj.name)
        message = "Flipped: " + (", ".join(flipped) or "–")
        if without:
            message += " · without curve: " + ", ".join(without)
        self.report({"INFO"}, message)


def _sheet_ratio(drawing):
    """Sheet mm per model mm, from EPset_Drawing.Scale ('1/50' -> 0.02)."""
    text = ifcopenshell.util.element.get_pset(drawing, "EPset_Drawing", "Scale") or "1/100"
    try:
        return float(Fraction(str(text).replace(":", "/")))
    except (ValueError, ZeroDivisionError):
        return 0.01


class _DrawDimension(PolylineOperator):
    """CAD-style dimension: two snapped points, the dimension follows the mouse, a click places it;
    further clicks continue the chain, Enter/Esc/right click ends it."""

    bl_options = {"REGISTER", "UNDO"}
    direction_of = None  # dimension.aligned_direction or dimension.orthogonal_direction

    @classmethod
    def poll(cls, context):
        if context.space_data is None or context.space_data.type != "VIEW_3D":
            return False
        if not tool.Ifc.get() or not tool.Drawing.is_drawing_active():
            cls.poll_message_set("No drawing active.")
            return False
        return True

    def __init__(self, *args, **kwargs):
        bpy.types.Operator.__init__(self, *args, **kwargs)
        PolylineOperator.__init__(self)
        self.picked = []  # camera-local (x, y) of the dimensioned points
        self.line_at = None  # camera-local (x, y) the dimension line passes through, once placed
        self.direction = None  # frozen at placement
        self.handle = None
        self._kept = 0  # points left in Bonsai's polyline

    def invoke(self, context, event):
        return IfcStore.execute_ifc_operator(self, context, event, method="INVOKE")

    def _invoke(self, context, event):
        self.camera = context.scene.camera
        self.drawing = tool.Drawing.get_document_props().get_active_drawing()
        self.to_camera = self.camera.matrix_world.inverted()
        self.z = None  # camera-local depth of the chain: that of the first point
        self.tick = 1.5 / 1000.0 / _sheet_ratio(self.drawing)
        PolylineOperator.invoke(self, context, event)
        self.handle = bpy.types.SpaceView3D.draw_handler_add(self._draw, (context,), "WINDOW", "POST_VIEW")
        return {"RUNNING_MODAL"}

    def cleanup(self, context):
        if self.handle is not None:
            bpy.types.SpaceView3D.draw_handler_remove(self.handle, "WINDOW")
            self.handle = None
        PolylineOperator.cleanup(self, context)

    def modal(self, context, event):
        return IfcStore.execute_ifc_operator(self, context, event, method="MODAL")

    # ------------------------------------------------------------------ state
    def _local(self, point):
        p = self.to_camera @ point
        return (p.x, p.y), p.z

    def _world(self, xy):
        return self.camera.matrix_world @ Vector((xy[0], xy[1], self.z))

    def _mouse(self):
        snap = tool.Model.get_polyline_props().snap_mouse_point
        return self._local(Vector((snap[0].x, snap[0].y, snap[0].z)))[0] if snap else None

    def _polyline_points(self):
        polyline = tool.Model.get_polyline_props().insertion_polyline
        return polyline[0].polyline_points if polyline else None

    def _take_new_point(self):
        """Move a point Bonsai just inserted into our state, keeping only it in Bonsai's polyline:
        the rubber band still starts there, and Bonsai never rejects a point as backtracking."""
        points = self._polyline_points()
        if not points or len(points) <= self._kept:
            return
        last = points[-1]
        xy, z = self._local(Vector((last.x, last.y, last.z)))
        while len(points) > 1:
            points.remove(0)
        self._kept = 1
        if self.z is None:
            self.z = z
        if self.line_at is None and len(self.picked) >= 2:
            self.direction = type(self).direction_of(self.picked, xy)
            self.line_at = xy
        else:
            self.picked.append(xy)

    def _undo_point(self):
        if self.picked and (self.line_at is None or len(self.picked) > 2):
            self.picked.pop()
        elif self.line_at is not None:
            self.line_at, self.direction = None, None
        tool.Polyline.clear_polyline()
        self._kept = 0
        if not self.picked:
            self.z = None

    def _preview(self):
        """(dimensioned points, direction, line point) to show now, or None."""
        mouse = self._mouse()
        if self.line_at is None:
            if len(self.picked) < 2 or mouse is None:
                return None
            return self.picked, type(self).direction_of(self.picked, mouse), mouse
        points = self.picked + ([mouse] if mouse is not None else [])
        return points, self.direction, self.line_at

    # ------------------------------------------------------------------ modal
    def _modal(self, context, event):
        PolylineDecorator.update(event, self.tool_state, self.input_ui, self.snapping_points[0])
        tool.Blender.update_viewport()
        self.handle_lock_axis(context, event)
        if event.type in {"MIDDLEMOUSE", "WHEELUPMOUSE", "WHEELDOWNMOUSE"}:
            self.handle_mouse_move(context, event)
            return {"PASS_THROUGH"}

        step = "first point" if not self.picked else "second point" if len(self.picked) < 2 else (
            "dimension line position" if self.line_at is None else "next point (Enter/Esc ends)")
        instructions = {
            step.capitalize(): {"icons": True, "keys": ["MOUSE_LMB"]},
            "Modify Snap Point": {"icons": True, "keys": ["EVENT_M"]},
            "Distance Input": {"icons": True, "keys": ["EVENT_D"]},
            "Undo Point": {"icons": True, "keys": ["EVENT_BACKSPACE"]},
            ("Finish" if self.line_at is not None else "Cancel"): {"icons": True, "keys": ["EVENT_ESC"]},
        }
        self.handle_instructions(context, instructions, [f"Snap: {self.snapping_points[0]['type']}"], overwrite=True)
        self.handle_mouse_move(context, event)
        self.choose_axis(event)
        self.handle_snap_selection(context, event)

        if not self.tool_state.is_input_on and event.value == "RELEASE":
            if event.type in {"RET", "NUMPAD_ENTER", "RIGHTMOUSE", "ESC"}:
                if self.line_at is not None:
                    self._create(context)
                    self.cleanup(context)
                    return {"FINISHED"}
                if event.type != "ESC":
                    self.report({"WARNING"}, "Click where the dimension line goes first.")
                    return {"RUNNING_MODAL"}
            if event.type == "BACK_SPACE":
                self._undo_point()
                return {"RUNNING_MODAL"}
        if not self.tool_state.is_input_on and event.type in {"C", "BACK_SPACE"}:  # ours, not Bonsai's
            return {"RUNNING_MODAL"}

        self.handle_keyboard_input(context, event)
        self.handle_inserting_polyline(context, event)
        self._take_new_point()
        cancel = self.handle_cancelation(context, event)
        if cancel is not None:
            return cancel
        return {"RUNNING_MODAL"}

    # ------------------------------------------------------------------ preview
    def _draw(self, context):
        try:
            preview = self._preview()
            if preview is None or preview[1] is None:
                return
            points, d, at = preview
            chain = dimension.project(points, d, at)
            if len(chain) < 2:
                return
            n = (-d[1], d[0])
            lines = [self._world(chain[0]), self._world(chain[-1])]
            for p in points:
                lines += [self._world(p), self._world(dimension.foot(p, d, at))]
            s = self.tick
            for x, y in chain:
                lines += [
                    self._world((x + (d[0] + n[0]) * s, y + (d[1] + n[1]) * s)),
                    self._world((x - (d[0] + n[0]) * s, y - (d[1] + n[1]) * s)),
                ]
            shader = gpu.shader.from_builtin("POLYLINE_UNIFORM_COLOR")
            region = context.region
            shader.uniform_float("viewportSize", (region.width, region.height))
            shader.uniform_float("lineWidth", 1.5)
            shader.uniform_float("color", (1.0, 0.45, 0.0, 1.0))
            gpu.state.blend_set("ALPHA")
            batch_for_shader(shader, "LINES", {"pos": [tuple(v) for v in lines]}).draw(shader)
            gpu.state.blend_set("NONE")
        except Exception:
            pass  # a draw handler must never raise

    # ------------------------------------------------------------------ create
    def _create(self, context):
        chain = dimension.project(self.picked, self.direction, self.line_at) if self.direction else []
        if len(chain) < 2:
            self.report({"WARNING"}, "The points coincide along the dimension: nothing to dimension.")
            return
        world = [self._world(p) for p in chain]
        cursor = context.scene.cursor.location.copy()
        try:
            context.scene.cursor.location = world[0]
            obj = core_drawing.add_annotation(
                tool.Ifc, tool.Collector, tool.Drawing, drawing=self.drawing,
                object_type="DIMENSION", relating_type=None, enable_editing=False,
            )
        finally:
            context.scene.cursor.location = cursor
        ifc_file = tool.Ifc.get()
        unit = ifcopenshell.util.unit.calculate_unit_scale(ifc_file)
        to_object = obj.matrix_world.inverted()
        points = [(p.x / unit, p.y / unit, 0.0) for p in (to_object @ w for w in world)]
        if not dimension.write_points(ifc_file, tool.Ifc.get_entity(obj), points):
            self.report({"ERROR"}, f"{obj.name} created, but it has no polycurve to write the points to.")
            return
        tool.Geometry.reload_representation(obj)
        for selected in context.selected_objects:
            selected.select_set(False)
        obj.select_set(True)
        context.view_layer.objects.active = obj


class BONSAI_SALAD_OT_draw_aligned_dimension(_DrawDimension, bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bonsai_salad.draw_aligned_dimension"
    bl_label = "Aligned Dimension"
    bl_description = (
        "Dimension parallel to its first two points, as in CAD, with Bonsai's snapping.\n"
        "Two points, click to place, further clicks continue the chain, Enter/Esc ends"
    )
    direction_of = staticmethod(dimension.aligned_direction)


class BONSAI_SALAD_OT_draw_orthogonal_dimension(_DrawDimension, bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bonsai_salad.draw_orthogonal_dimension"
    bl_label = "Linear Dimension"
    bl_description = (
        "Horizontal or vertical dimension in the drawing, as in CAD, with Bonsai's snapping.\n"
        "Two points, then move above/below for horizontal or beside for vertical and click to place;\n"
        "further clicks continue the chain, Enter/Esc ends"
    )
    direction_of = staticmethod(dimension.orthogonal_direction)


classes = (
    BONSAI_SALAD_OT_flip_dimension,
    BONSAI_SALAD_OT_draw_aligned_dimension,
    BONSAI_SALAD_OT_draw_orthogonal_dimension,
)
