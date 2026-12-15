# Bonsai Salad -- ifc_dxf tool
# Copyright (C) 2026 Carlo Pavan <carlopav@gmail.com>
# GPL-3.0
#
# Thin Blender wrapper: reads bpy context, calls ifc_dxf.core functions.

import os

import bpy
import numpy as np

from bonsai import tool

from .core import export_drawing_approximate, export_drawing_accurate, find_drawings
from .core.audit import audit_dxf_file


# ---------------------------------------------------------------------------
# Blender / Bonsai context helpers
# ---------------------------------------------------------------------------

def _get_active_drawing():
    """Return the active IfcAnnotation drawing from Bonsai, or None."""
    try:
        item = tool.Drawing.get_active_drawing_item()
        if item is None:
            return None
        return tool.Ifc.get().by_id(item.ifc_definition_id)
    except Exception:
        return None


def _get_camera_obj(drawing):
    """Return the Blender camera object for the given drawing annotation."""
    try:
        return tool.Ifc.get_object(drawing)
    except Exception:
        return None


def _get_target_view(drawing):
    """Return the TargetView string for the given drawing annotation."""
    try:
        return tool.Drawing.get_drawing_target_view(drawing)
    except Exception:
        return "PLAN_VIEW"


# ---------------------------------------------------------------------------
# Blender operator classes
# ---------------------------------------------------------------------------


def _load_layer_table(path):
    """Load the layer table at `path`, or None.

    A missing or unreadable table is reported and the export goes on with the
    bare IFC class as the layer, rather than failing outright over a CSV.
    """
    if not path:
        return None
    try:
        from .core.layer_styles import load_table

        return load_table(path) or None
    except Exception as exc:
        print(f"  Layers     : could not read {os.path.basename(str(path))} "
              f"({type(exc).__name__}) — using the IFC class as the layer")
        return None

class ExportDrawingToDxfOperator(bpy.types.Operator):
    """Export the active Bonsai drawing to DXF (ezdxf, pure Python)."""

    bl_idname = "bim.export_drawing_to_dxf"
    bl_label  = "Export Drawing to DXF"
    bl_options = {"REGISTER"}

    filepath: bpy.props.StringProperty(subtype="FILE_PATH")
    dxf_version: bpy.props.EnumProperty(
        name="DXF Version",
        items=[
            ("R2010", "R2010 (AC1024)", ""),
            ("R2013", "R2013 (AC1027)", ""),
            ("R2018", "R2018 (AC1032)", ""),
        ],
        default="R2010",
    )
    open_after_export: bpy.props.BoolProperty(
        name="Open After Export",
        description="Open the exported file with the system's default application",
        default=False,
    )
    run_audit: bpy.props.BoolProperty(
        name="Audit DXF After Export",
        description="Run ezdxf's structural audit on the written file; if any "
                    "non-compliance is found, warn and copy the report to the "
                    "clipboard",
        default=False,
    )

    @classmethod
    def poll(cls, context):
        return tool.Ifc.get() is not None and _get_active_drawing() is not None

    def _default_filepath(self, drawing):
        try:
            ifc_path = bpy.context.scene.BIMProperties.ifc_file or ""
        except Exception:
            ifc_path = ""
        raw_name = (getattr(drawing, "Name", None) or "drawing") if drawing else "drawing"
        safe_name = "".join(c if c.isalnum() or c in "-_ ." else "_" for c in raw_name)
        if ifc_path:
            ifc_abs = bpy.path.abspath(ifc_path)
            drawings_dir = os.path.join(os.path.dirname(ifc_abs), "drawings")
            base_dir = drawings_dir if os.path.isdir(drawings_dir) else os.path.dirname(ifc_abs)
        else:
            base_dir = ""
        return os.path.join(base_dir, safe_name + ".dxf")

    def invoke(self, context, event):
        self.filepath = self._default_filepath(_get_active_drawing())
        context.window_manager.fileselect_add(self)
        return {"RUNNING_MODAL"}

    def draw(self, context):
        layout = self.layout
        layout.prop(self, "dxf_version")
        layout.prop(self, "open_after_export")
        layout.prop(self, "run_audit")

    def execute(self, context):
        ifc = tool.Ifc.get()
        if ifc is None:
            self.report({"ERROR"}, "No IFC file loaded.")
            return {"CANCELLED"}

        drawing = _get_active_drawing()
        if drawing is None:
            self.report({"ERROR"}, "No active Bonsai drawing found.")
            return {"CANCELLED"}

        raw_path = self.filepath or self._default_filepath(drawing)
        output_path = bpy.path.abspath(raw_path)
        if not output_path.lower().endswith((".dxf", ".dwg")):
            output_path += ".dxf"

        # Read EPset_Drawing pset
        try:
            import ifcopenshell.util.element
            pset = ifcopenshell.util.element.get_psets(drawing).get("EPset_Drawing", {})
        except Exception as exc:
            self.report({"ERROR"}, f"Could not read drawing pset: {exc}")
            return {"CANCELLED"}

        # Determine wall mode
        try:
            import shapely  # noqa: F401
            wall_mode = "shapely"
        except ImportError:
            wall_mode = "flat"

        # Template: the user's own when they picked one. Empty, or the bundled
        # metric default pre-filled at registration, means "the bundled
        # template for the project's units" (metric or imperial) -> None.
        from . import get_template_path
        tpl = getattr(getattr(context.scene, "ifc_dxf", None), "template_path", "") or ""
        template_path = bpy.path.abspath(tpl) if tpl else None
        bundled = get_template_path()
        if template_path and bundled and (
                os.path.normcase(os.path.abspath(template_path))
                == os.path.normcase(os.path.abspath(bundled))):
            template_path = None

        props = context.scene.ifc_dxf
        from . import get_layer_table_path
        chosen = props.layer_table_path or ""
        layer_table_path = None
        if props.use_layer_table:
            layer_table_path = (bpy.path.abspath(chosen) if chosen
                                else get_layer_table_path())
        layer_table = _load_layer_table(layer_table_path)
        if layer_table_path and not layer_table:
            self.report({"WARNING"},
                        f"No usable rows in {os.path.basename(layer_table_path)}; "
                        f"layers keep the IFC class name")
        try:
            if props.export_method == "ACCURATE":
                export_drawing_accurate(
                    ifc, drawing, pset, output_path,
                    template_path=template_path,
                    crease_angle_deg=props.mesh_crease_angle,
                    fuse_by_material=props.fuse_by_material,
                    layer_table=layer_table,
                    layer_table_path=layer_table_path,
                )
            else:
                export_drawing_approximate(
                    ifc, drawing, pset, output_path,
                    wall_mode=wall_mode,
                    template_path=template_path,
                    crease_angle_deg=props.mesh_crease_angle,
                    export_material_layers=props.export_material_layers,
                    fuse_by_material=props.fuse_by_material,
                    layer_table=layer_table,
                    layer_table_path=layer_table_path,
                )
        except Exception as exc:
            self.report({"ERROR"}, f"DXF export failed: {exc}")
            return {"CANCELLED"}

        self.report({"INFO"}, f"Exported to {output_path}")

        if self.run_audit:
            try:
                is_clean, report = audit_dxf_file(output_path)
            except Exception as exc:
                self.report({"WARNING"}, f"DXF audit could not run: {exc}")
            else:
                if is_clean:
                    self.report({"INFO"}, "DXF audit passed: no issues found.")
                else:
                    context.window_manager.clipboard = report
                    self.report(
                        {"WARNING"},
                        "DXF audit found non-compliance -- report copied to "
                        "clipboard.",
                    )

        if self.open_after_export:
            bpy.ops.wm.path_open(filepath=output_path)

        return {"FINISHED"}


class SelectDxfTemplateOperator(bpy.types.Operator):
    """Browse for a DXF template file, starting in the default template folder."""

    bl_idname  = "bim.select_dxf_template"
    bl_label   = "Select DXF Template"
    bl_options = {"REGISTER"}

    filepath: bpy.props.StringProperty(subtype="FILE_PATH")
    filter_glob: bpy.props.StringProperty(default="*.dxf;*.DXF", options={"HIDDEN"})

    def invoke(self, context, event):
        # Start the browser at the current template location (or the built-in default).
        current = bpy.path.abspath(context.scene.ifc_dxf.template_path or "")
        if not current or not os.path.isfile(current):
            from . import get_template_path
            current = get_template_path() or ""
        self.filepath = current
        context.window_manager.fileselect_add(self)
        return {"RUNNING_MODAL"}

    def execute(self, context):
        context.scene.ifc_dxf.template_path = self.filepath
        return {"FINISHED"}


class SelectLayerTableOperator(bpy.types.Operator):
    """Pick the CSV that maps elements to layers and styles those layers."""

    bl_idname = "bim.select_layer_table"
    bl_label = "Select Layer Table CSV"
    bl_options = {"REGISTER", "UNDO"}

    filepath: bpy.props.StringProperty(subtype="FILE_PATH")
    filter_glob: bpy.props.StringProperty(default="*.csv;*.CSV", options={"HIDDEN"})

    def invoke(self, context, event):
        current = bpy.path.abspath(context.scene.ifc_dxf.layer_table_path or "")
        if not current:
            from . import get_layer_table_path
            current = get_layer_table_path() or ""
        self.filepath = current
        context.window_manager.fileselect_add(self)
        return {"RUNNING_MODAL"}

    def execute(self, context):
        context.scene.ifc_dxf.layer_table_path = self.filepath
        return {"FINISHED"}


class IfcDxfProperties(bpy.types.PropertyGroup):
    export_method: bpy.props.EnumProperty(
        name="Method",
        items=[
            ("ACCURATE",
             "Accurate",
             "Matches Bonsai's own SVG export: one global OCC Hidden Line "
             "Removal pass over the whole drawing (ifcopenshell.geom's native "
             "SVG serializer, Bonsai's exact configuration). Elements hidden "
             "under slabs/coverings are omitted like in the SVG; wall/column "
             "sections are fused and hatched; below-cut walls keep only their "
             "visible parts; slabs/coverings/roofs become footprint polylines; "
             "doors, windows, furniture etc. stay native 2D plan symbols "
             "(shared BLOCK per type) when visible. Slower than Approximate "
             "and section linework is tessellated. Default pipeline"),
            ("APPROXIMATE",
             "Approximate",
             "Reads native 2D representations where available (exact arcs/circles/"
             "ellipses, no tessellation) and derives wall/column sections by "
             "projecting extrusion profiles and subtracting openings with Shapely. "
             "Fast, pure Python, no OCC dependency. Assumes vertical extrusions and "
             "does not perform true hidden-line removal, so complex BRep geometry or "
             "non-planar cuts may come out inaccurate"),
        ],
        default="ACCURATE",
    )
    template_path: bpy.props.StringProperty(
        name="DXF Template",
        description="Path to the ifc_dxf_template_metric.dxf used as base for exports",
        subtype="FILE_PATH",
        default="",
    )
    use_layer_table: bpy.props.BoolProperty(
        name="Use Layer Table",
        description=(
            "Put elements on the layers the table names (by IFC class and "
            "PredefinedType), style those layers from it, and draw entities "
            "BYLAYER so objects take their layer's colour. Off uses the bare "
            "IFC class as the layer and the per-role entity colours"
        ),
        default=True,
    )
    layer_table_path: bpy.props.StringProperty(
        name="Layer Table",
        description=(
            "CSV mapping (IFC class, PredefinedType) to a layer name, with that "
            "layer's colour, linetype and lineweight. Leave blank to use the "
            "one bundled with the add-on"
        ),
        subtype="FILE_PATH",
        default="",
    )
    mesh_crease_angle: bpy.props.FloatProperty(
        name="Mesh Crease Angle",
        description="Minimum dihedral angle (degrees) between adjacent faces to draw a shared edge in tessellated meshes",
        default=15.0,
        min=0.0,
        max=180.0,
    )
    export_material_layers: bpy.props.BoolProperty(
        name="Export Material Layers",
        description="Decompose layered walls into per-material-layer polygons",
        default=False,
    )
    fuse_by_material: bpy.props.BoolProperty(
        name="Fuse by Material",
        description=(
            "Fuse touching wall sections only when they share the same material "
            "assignment (for a layered wall, the whole layer set — not just its "
            "first layer). When off, touching fabric of the same class fuses into "
            "one outline whatever it is made of"
        ),
        default=False,
    )


classes = [IfcDxfProperties, SelectDxfTemplateOperator, SelectLayerTableOperator,
           ExportDrawingToDxfOperator]
