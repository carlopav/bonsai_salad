# Bonsai Salad — annotations tool

import bpy
import ifcopenshell.util.unit
from bonsai import tool
from bonsai.bim.ifc import IfcStore
from bonsai.bim.module.model.decorator import PolylineDecorator
from bonsai.bim.module.model.polyline import PolylineOperator
from bonsai.core import drawing as core_drawing
from mathutils import Vector

from .core import dimension, linework
from .preview import CurvePreview, DimensionPreview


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


def _add_annotation(context, drawing, object_type, at, relating_type=None):
    """Bonsai's own annotation, placed through the cursor (Bonsai puts it there)."""
    cursor = context.scene.cursor.location.copy()
    try:
        context.scene.cursor.location = at
        return core_drawing.add_annotation(
            tool.Ifc, tool.Collector, tool.Drawing, drawing=drawing,
            object_type=object_type, relating_type=relating_type, enable_editing=False,
        )
    finally:
        context.scene.cursor.location = cursor


def _drawing_poll(cls, context):
    if context.space_data is None or context.space_data.type != "VIEW_3D":
        return False
    if not tool.Ifc.get() or not tool.Drawing.is_drawing_active():
        cls.poll_message_set("No drawing active.")
        return False
    return True


def _select_only(context, obj):
    for selected in context.selected_objects:
        selected.select_set(False)
    obj.select_set(True)
    context.view_layer.objects.active = obj


def _to_object(obj, world):
    """World points -> object-local points in project units, on the object's plane."""
    unit = ifcopenshell.util.unit.calculate_unit_scale(tool.Ifc.get())
    to_object = obj.matrix_world.inverted()
    return [(p.x / unit, p.y / unit, 0.0) for p in (to_object @ w for w in world)]


class _Draw(PolylineOperator):
    """Bonsai's polyline with its snapping, on the plane of the active drawing."""

    bl_options = {"REGISTER", "UNDO"}
    poll = classmethod(_drawing_poll)
    previews = False  # True: _paint draws over the viewport

    def __init__(self, *args, **kwargs):
        bpy.types.Operator.__init__(self, *args, **kwargs)
        PolylineOperator.__init__(self)
        self.picked = []  # camera-local (x, y) of the points taken from Bonsai's polyline
        self.handle = None
        self._kept = 0  # points left in Bonsai's polyline

    def invoke(self, context, event):
        return IfcStore.execute_ifc_operator(self, context, event, method="INVOKE")

    def modal(self, context, event):
        return IfcStore.execute_ifc_operator(self, context, event, method="MODAL")

    def _invoke(self, context, event):
        self.camera = context.scene.camera
        self.drawing = tool.Drawing.get_document_props().get_active_drawing()
        self.to_camera = self.camera.matrix_world.inverted()
        self.z = None  # camera-local depth: that of the first point
        if not self._start(context):
            return {"CANCELLED"}
        PolylineOperator.invoke(self, context, event)
        if self.previews:
            self.handle = bpy.types.SpaceView3D.draw_handler_add(self._draw, (context,), "WINDOW", "POST_PIXEL")
        return {"RUNNING_MODAL"}

    def _start(self, context):
        """Set up before drawing; False cancels."""
        return True

    def cleanup(self, context):
        if self.handle is not None:
            bpy.types.SpaceView3D.draw_handler_remove(self.handle, "WINDOW")
            self.handle = None
        PolylineOperator.cleanup(self, context)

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
        """Move a point Bonsai just inserted into _add_point, keeping only it in Bonsai's polyline:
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
        self._add_point(xy)

    def _add_point(self, xy):
        self.picked.append(xy)

    def _undo_point(self):
        if self.picked:
            self.picked.pop()
        self._restart_polyline()

    def _restart_polyline(self):
        tool.Polyline.clear_polyline()
        self._kept = 0
        if not self.picked:
            self.z = None

    def _begin_modal(self, context, event, instructions):
        """Bonsai's per-event handling up to the clicks; PASS_THROUGH for view navigation."""
        PolylineDecorator.update(event, self.tool_state, self.input_ui, self.snapping_points[0])
        tool.Blender.update_viewport()
        self.handle_lock_axis(context, event)
        if event.type in {"MIDDLEMOUSE", "WHEELUPMOUSE", "WHEELDOWNMOUSE"}:
            self.handle_mouse_move(context, event)
            return {"PASS_THROUGH"}
        self.handle_instructions(context, instructions, [f"Snap: {self.snapping_points[0]['type']}"], overwrite=True)
        self.handle_mouse_move(context, event)
        self.choose_axis(event)
        self.handle_snap_selection(context, event)
        return None

    def _draw(self, context):
        try:
            self._paint(context)
        except Exception as error:  # a draw handler must never raise; say why once
            if not getattr(self, "_draw_failed", False):
                self._draw_failed = True
                print(f"Bonsai Salad {self.bl_label} preview:", repr(error))

    def _paint(self, context):
        pass


class _DrawDimension(_Draw):
    """CAD-style dimension: two snapped points, the dimension follows the mouse, a click places it;
    further clicks continue the chain, Enter/Esc/right click ends it."""

    direction_of = None  # dimension.aligned_direction or dimension.orthogonal_direction
    previews = True

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.line_at = None  # camera-local (x, y) the dimension line passes through, once placed
        self.direction = None  # frozen at placement

    def _start(self, context):
        self.preview = DimensionPreview()
        return True

    def _add_point(self, xy):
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
        self._restart_polyline()

    def _preview(self):
        """(dimensioned points, direction, line point) to show now, or None."""
        mouse = self._mouse()
        if self.line_at is None:
            if len(self.picked) < 2 or mouse is None:
                return None
            return self.picked, type(self).direction_of(self.picked, mouse), mouse
        points = self.picked + ([mouse] if mouse is not None else [])
        return points, self.direction, self.line_at

    def _modal(self, context, event):
        step = "first point" if not self.picked else "second point" if len(self.picked) < 2 else (
            "dimension line position" if self.line_at is None else "next point (Enter/Esc ends)")
        instructions = {
            step.capitalize(): {"icons": True, "keys": ["MOUSE_LMB"]},
            "Modify Snap Point": {"icons": True, "keys": ["EVENT_M"]},
            "Distance Input": {"icons": True, "keys": ["EVENT_D"]},
            "Undo Point": {"icons": True, "keys": ["EVENT_BACKSPACE"]},
            ("Finish" if self.line_at is not None else "Cancel"): {"icons": True, "keys": ["EVENT_ESC"]},
        }
        if (result := self._begin_modal(context, event, instructions)) is not None:
            return result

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

    def _paint(self, context):
        preview = self._preview()
        if preview is None or preview[1] is None:
            return
        points, d, at = preview
        chain = dimension.project(points, d, at)
        if len(chain) < 2:
            return
        guides = []
        for p in points:
            guides += [self._world(p), self._world(dimension.foot(p, d, at))]
        self.preview.draw(context, [self._world(p) for p in chain], guides)

    def _create(self, context):
        chain = dimension.project(self.picked, self.direction, self.line_at) if self.direction else []
        if len(chain) < 2:
            self.report({"WARNING"}, "The points coincide along the dimension: nothing to dimension.")
            return
        world = [self._world(p) for p in chain]
        obj = _add_annotation(context, self.drawing, "DIMENSION", world[0])
        if not dimension.write_points(tool.Ifc.get(), tool.Ifc.get_entity(obj), _to_object(obj, world)):
            self.report({"ERROR"}, f"{obj.name} created, but it has no polycurve to write the points to.")
            return
        tool.Geometry.reload_representation(obj)
        _select_only(context, obj)


class _DrawLinework(_Draw):
    """A curve added to a LINEWORK annotation of the chosen type: a new one, or an existing one."""

    def _start(self, context):
        if tool.Ifc.get().schema == "IFC2X3":
            self.report({"ERROR"}, "IFC2X3 has no indexed polycurves: use Bonsai's Annotation tool.")
            return False
        line_type = context.scene.bonsai_salad_annotations.line_type
        self.relating_type = tool.Ifc.get().by_id(int(line_type)) if line_type not in {"", "0"} else None
        if self.relating_type and tool.Drawing.get_annotation_representation(self.relating_type):
            self.report({"ERROR"}, f"{self.relating_type.Name} has its own geometry: place it with Bonsai's Annotation tool.")
            return False
        return True

    def _write(self, context, world, segments):
        """Add the curve through `world` points, with 1-based `segments`, to the annotation."""
        obj = self._existing(context) if context.scene.bonsai_salad_annotations.add_to_existing else None
        new = obj is None
        if new:
            obj = _add_annotation(context, self.drawing, "LINEWORK", world[0], self.relating_type)
        if not linework.add_curve(tool.Ifc.get(), tool.Ifc.get_entity(obj), _to_object(obj, world), segments, replace=new):
            self.report({"ERROR"}, f"{obj.name} has no curve set to add the line to.")
            return
        tool.Geometry.reload_representation(obj)
        _select_only(context, obj)

    def _existing(self, context):
        """The drawing's annotation of the chosen type to add to, if any and not in edit mode."""
        element = linework.existing_linework(
            tool.Drawing.get_drawing_group(self.drawing),
            self.relating_type,
            prefer=[tool.Ifc.get_entity(o) for o in context.selected_objects],
        )
        obj = tool.Ifc.get_object(element) if element else None
        return obj if obj and obj.mode == "OBJECT" else None


class _DrawLine(_DrawLinework):
    """Bonsai's polyline as it is, kept as one curve."""

    def _points(self):
        """Bonsai's points, on the drawing-parallel plane of the first one."""
        points = [Vector((p.x, p.y, p.z)) for p in self._polyline_points() or []]
        if not points:
            return []
        self.z = self._local(points[0])[1]
        return [self._world(self._local(p)[0]) for p in points]

    def _finish(self, context):
        points, segments = linework.polyline(self._points())
        if segments:
            self._write(context, [Vector(p) for p in points], segments)
        self.cleanup(context)
        return {"FINISHED"}

    def _modal(self, context, event):
        instructions = {
            "Point": {"icons": True, "keys": ["MOUSE_LMB"]},
            "Modify Snap Point": {"icons": True, "keys": ["EVENT_M"]},
            "Distance Input": {"icons": True, "keys": ["EVENT_D"]},
            "Close": {"icons": True, "keys": ["EVENT_C"]},
            "Undo Point": {"icons": True, "keys": ["EVENT_BACKSPACE"]},
            "Finish": {"icons": True, "keys": ["EVENT_RETURN"]},
        }
        if (result := self._begin_modal(context, event, instructions)) is not None:
            return result

        # As in CAD, Enter, right click and Esc keep what is drawn.
        if not self.tool_state.is_input_on and event.value == "RELEASE":
            if event.type in {"RET", "NUMPAD_ENTER", "RIGHTMOUSE", "ESC"} and len(self._polyline_points() or []) >= 2:
                return self._finish(context)
            if event.type in {"RET", "NUMPAD_ENTER", "RIGHTMOUSE"}:
                return {"RUNNING_MODAL"}

        self.handle_keyboard_input(context, event)
        self.handle_inserting_polyline(context, event)
        if event.type == "C" and event.value == "PRESS" and linework.is_closed(self._points()):
            return self._finish(context)
        cancel = self.handle_cancelation(context, event)
        if cancel is not None:
            return cancel
        return {"RUNNING_MODAL"}


class _DrawArc(_DrawLinework):
    """Three-point arc, as in CAD: start, a point on the arc, end."""

    previews = True

    def _start(self, context):
        self.preview = CurvePreview()
        return super()._start(context)

    def _modal(self, context, event):
        step = ("start", "point on the arc", "end")[min(len(self.picked), 2)]
        instructions = {
            step.capitalize(): {"icons": True, "keys": ["MOUSE_LMB"]},
            "Modify Snap Point": {"icons": True, "keys": ["EVENT_M"]},
            "Distance Input": {"icons": True, "keys": ["EVENT_D"]},
            "Undo Point": {"icons": True, "keys": ["EVENT_BACKSPACE"]},
            "Cancel": {"icons": True, "keys": ["EVENT_ESC"]},
        }
        if (result := self._begin_modal(context, event, instructions)) is not None:
            return result

        if not self.tool_state.is_input_on:
            if event.value == "RELEASE" and event.type == "BACK_SPACE":
                self._undo_point()
                return {"RUNNING_MODAL"}
            if event.type in {"C", "BACK_SPACE", "RET", "NUMPAD_ENTER", "RIGHTMOUSE"}:  # ours, not Bonsai's
                return {"RUNNING_MODAL"}

        self.handle_keyboard_input(context, event)
        self.handle_inserting_polyline(context, event)
        self._take_new_point()
        if len(self.picked) == 3:
            self._create(context)
            self.cleanup(context)
            return {"FINISHED"}
        cancel = self.handle_cancelation(context, event)
        if cancel is not None:
            return cancel
        return {"RUNNING_MODAL"}

    def _paint(self, context):
        mouse = self._mouse()
        if len(self.picked) != 2 or mouse is None:
            return
        self.preview.draw(context, [self._world(p) for p in linework.arc_points(*self.picked, mouse)])

    def _create(self, context):
        arc = linework.arc(*self.picked)
        if arc is None:
            self.report({"WARNING"}, "The three points are in line: no arc through them.")
            return
        points, segments = arc
        self._write(context, [self._world(p) for p in points], segments)


class BONSAI_SALAD_OT_draw_line(_DrawLine, bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bonsai_salad.draw_line"
    bl_label = "Line"
    bl_description = (
        "Line annotation in the active drawing, of the chosen type, with Bonsai's snapping.\n"
        "Click the points, C closes, Enter/Esc/right click ends"
    )


class BONSAI_SALAD_OT_draw_arc(_DrawArc, bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bonsai_salad.draw_arc"
    bl_label = "Arc"
    bl_description = (
        "Arc annotation in the active drawing, of the chosen type, with Bonsai's snapping.\n"
        "Click the start, a point on the arc and the end. Written as a true IFC arc"
    )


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
    BONSAI_SALAD_OT_draw_line,
    BONSAI_SALAD_OT_draw_arc,
)
