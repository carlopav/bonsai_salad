"""
Integration tests for ifc_dxf export pipeline.

Each IFC file in tests/ifc_dxf/files/ is a self-contained test fixture
covering a specific scenario.  The parametrized test exports every drawing
found in the file and runs basic sanity checks.  Case-specific assertions
are added as needed for each fixture.

Run with:
    python -m pytest tests/ifc_dxf/test_export.py -v

Requires: pytest, ifcopenshell, ezdxf, shapely (optional but recommended).
"""

import os
import sys
import pytest
import ifcopenshell
import ifcopenshell.geom
import ifcopenshell.guid
import ezdxf

# conftest.py at repo root registered bpy/ifc_dxf stubs before any package
# __init__.py was imported, so normal ifc_dxf.core imports work here.
_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_FILES_DIR = os.path.join(os.path.dirname(__file__), "files")
_OUT_DIR = os.path.join(_REPO_ROOT, "output", "test_runs")
_TEMPLATE_PATH = os.path.join(_REPO_ROOT, "ifc_dxf", "templates", "ifc_dxf_template_metric.dxf")

from ifc_dxf.core.ifc_query import find_drawings
# Import from the concrete subpackage, not the package root: the test harness
# (root conftest.py) stubs `ifc_dxf.core` as an empty namespace and never runs
# its real __init__.py, so the `export_drawing` alias defined there is absent.
from ifc_dxf.core.approximate import export_drawing
from ifc_dxf.core.accurate import export_drawing as export_drawing_accurate
from ifc_dxf.core.accurate import pipeline as accurate_pipeline
from ifc_dxf.core import layers


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _ifc_files():
    """Collect all .ifc fixtures in tests/ifc_dxf/files/."""
    if not os.path.isdir(_FILES_DIR):
        return []
    return sorted(
        f for f in os.listdir(_FILES_DIR) if f.lower().endswith(".ifc")
    )


def _output_path(ifc_name, drawing_name):
    os.makedirs(_OUT_DIR, exist_ok=True)
    safe = drawing_name.replace(" ", "_").replace("/", "-")
    stem = os.path.splitext(ifc_name)[0]
    return os.path.join(_OUT_DIR, f"{stem}__{safe}.dxf")


def _build_has_edge_classification():
    """True when this ifcopenshell build knows the #3668 SVG settings."""
    settings = ifcopenshell.geom.settings()
    try:
        settings.set("svg-use-edge-classification", True)
    except Exception:
        return False
    return True


# ---------------------------------------------------------------------------
# Parametrized smoke test: export every drawing in every IFC fixture
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("ifc_filename", _ifc_files())
def test_export_all_drawings(ifc_filename, tmp_path):
    """Export every drawing in the IFC fixture and verify the output DXF."""
    ifc_path = os.path.join(_FILES_DIR, ifc_filename)
    ifc = ifcopenshell.open(ifc_path)

    drawings = find_drawings(ifc)
    assert drawings, f"No drawings found in {ifc_filename}"

    for drawing, pset in drawings:
        out = _output_path(ifc_filename, drawing.Name or "unnamed")
        export_drawing(ifc, drawing, pset, out, wall_mode="shapely")

        assert os.path.isfile(out), f"Output DXF not created for {drawing.Name}"
        assert os.path.getsize(out) > 1000, f"Output DXF suspiciously small for {drawing.Name}"

        doc = ezdxf.readfile(out)
        msp = doc.modelspace()
        assert len(list(msp)) > 0, f"Model space is empty for {drawing.Name}"


@pytest.mark.parametrize("ifc_filename", _ifc_files())
def test_export_all_drawings_accurate(ifc_filename, tmp_path):
    """Same smoke test through the accurate (global HLR oracle) pipeline."""
    ifc_path = os.path.join(_FILES_DIR, ifc_filename)
    ifc = ifcopenshell.open(ifc_path)

    drawings = find_drawings(ifc)
    assert drawings, f"No drawings found in {ifc_filename}"

    for drawing, pset in drawings:
        out = _output_path(ifc_filename, (drawing.Name or "unnamed") + "_accurate")
        export_drawing_accurate(ifc, drawing, pset, out)

        assert os.path.isfile(out), f"Output DXF not created for {drawing.Name}"
        assert os.path.getsize(out) > 1000, f"Output DXF suspiciously small for {drawing.Name}"

        doc = ezdxf.readfile(out)
        assert len(list(doc.modelspace())) > 0, f"Model space is empty for {drawing.Name}"


# ---------------------------------------------------------------------------
# Case-specific assertions
# ---------------------------------------------------------------------------

class TestEdgeClassification:
    """SVG edge classification (IfcOpenShell PR #8608, issue #3668).

    The serializer writes the class on each <path>, so the pure parsing side
    and the crease-mask bypass are testable without a classifying build.
    """

    IFC = "test_ifc_01.ifc"

    SVG = (
        '<svg xmlns="http://www.w3.org/2000/svg" '
        'xmlns:ifc="http://www.ifcopenshell.org/ns">'
        '<g class="projection IfcWall" ifc:guid="0aaa">'
        '<path d="M0,0 L1000,0" class="sharp"/>'
        '<path d="M0,0 L0,1000 M0,1000 L1000,1000" class="crease"/>'
        '<path d="M2000,0 L3000,0"/>'
        '</g></svg>'
    )

    def _drawing(self):
        ifc = ifcopenshell.open(os.path.join(_FILES_DIR, self.IFC))
        drawing, pset = find_drawings(ifc)[0]
        return ifc, drawing, pset

    def test_path_class_reaches_line_records(self):
        """The class lives on the <path>, not the <g>, and applies to each of
        its subpaths; an unclassified path yields None."""
        out = accurate_pipeline._parse_hlr_svg(self.SVG, 0.0, 0.0, 1000.0)
        lines = out["0aaa"]["lines"]
        assert [cls for _pts, cls in lines] == ["sharp", "crease", "crease", None]
        assert lines[0][0] == [(0.0, 0.0), (1.0, 0.0)]

    def test_lines_group_by_class(self):
        out = accurate_pipeline._parse_hlr_svg(self.SVG, 0.0, 0.0, 1000.0)
        groups = accurate_pipeline._group_lines_by_class(out["0aaa"]["lines"])
        assert sorted(groups, key=str) == [None, "crease", "sharp"]
        assert len(groups["crease"]) == 2
        assert accurate_pipeline._count_edge_classes(out) == {
            "crease": 2, "sharp": 1, "unclassified": 1}

    def test_settings_come_from_the_drawing_pset(self):
        """Same source as Bonsai: EPset_Drawing, with its property defaults."""
        assert accurate_pipeline._edge_classification_settings({}) == {
            "svg-use-edge-classification": False,
            "svg-render-crease-edges": True,
            "svg-valley-angle-min-degrees": 12.0,
            "svg-render-sharp-edges": True,
            "svg-ridge-angle-min-degrees": 45.0,
            "svg-emit-flush-edges": False,
        }
        values = accurate_pipeline._edge_classification_settings(
            {"UseEdgeClassification": True, "RenderFlush": True,
             "ValleyAngleMinDegrees": 20})
        assert values["svg-use-edge-classification"] is True
        assert values["svg-emit-flush-edges"] is True
        assert values["svg-valley-angle-min-degrees"] == 20.0
        assert values["svg-ridge-angle-min-degrees"] == 45.0  # untouched default

    def test_setup_serialiser_reports_availability(self):
        """With the drawing opted in, the flag mirrors what this ifcopenshell
        build accepts; on older builds gs.set() raises and the pipeline falls
        back to the crease mask."""
        ifc, drawing, pset = self._drawing()
        settings = accurate_pipeline._edge_classification_settings(
            {"UseEdgeClassification": True})
        _gs, _buf, _ser, flag = accurate_pipeline._setup_serialiser(
            ifc, drawing, 0.01, pset.get("TargetView", "PLAN_VIEW"), settings)
        assert flag is _build_has_edge_classification()

    def test_setup_serialiser_opt_out(self):
        """A drawing without UseEdgeClassification keeps the old linework."""
        ifc, drawing, pset = self._drawing()
        _gs, _buf, _ser, flag = accurate_pipeline._setup_serialiser(
            ifc, drawing, 0.01, pset.get("TargetView", "PLAN_VIEW"),
            accurate_pipeline._edge_classification_settings({}))
        assert flag is False

    def test_no_second_geometry_pass(self):
        """The serializer owns the linework filtering; the pipeline must not
        re-derive it from a second geometry pass (removed ago 2026)."""
        assert not hasattr(accurate_pipeline, "_build_keep_edge_masks")
        assert not hasattr(accurate_pipeline, "_filter_lines_by_mask")

    @pytest.mark.parametrize("flush", [True, False])
    def test_render_flush_is_the_drawings_call(self, flush, tmp_path):
        """RenderFlush is honoured, not second-guessed: either way the export
        goes through and draws whatever the serializer emitted."""
        ifc, drawing, pset = self._drawing()
        out = str(tmp_path / f"flush_{flush}.dxf")
        accurate_pipeline.export_drawing(
            ifc, drawing, dict(pset, RenderFlush=flush), out)
        assert len(list(ezdxf.readfile(out).modelspace())) > 0


class TestLayersAndRoles:
    """Layer = IFC class, entity style = drawing role (core/layers.py)."""

    IFC = "test_ifc_01.ifc"
    _SUFFIXES = ("_Section", "_View", "_Overhead", "_Hatches")

    def _export(self, tmp_path, accurate):
        ifc = ifcopenshell.open(os.path.join(_FILES_DIR, self.IFC))
        drawing, pset = find_drawings(ifc)[0]
        out = str(tmp_path / ("acc.dxf" if accurate else "app.dxf"))
        tpl = _TEMPLATE_PATH if os.path.isfile(_TEMPLATE_PATH) else None
        if accurate:
            export_drawing_accurate(ifc, drawing, pset, out, template_path=tpl)
        else:
            export_drawing(ifc, drawing, pset, out, wall_mode="shapely",
                           template_path=tpl)
        return ezdxf.readfile(out)

    def test_template_declares_classes_only(self):
        """The template carries one layer per IFC class -- no role suffixes."""
        doc = ezdxf.readfile(_TEMPLATE_PATH)
        names = [l.dxf.name for l in doc.layers]
        assert not [n for n in names if n.endswith(self._SUFFIXES)]
        assert "IfcWall" in names and "IfcSlab" in names
        # Deprecated classes are left to runtime creation.
        assert "IfcWallStandardCase" not in names

    def test_apply_role_writes_the_style(self):
        doc = ezdxf.new("R2010")
        msp = doc.modelspace()
        for role, (color, linetype, lineweight) in layers.ROLE_STYLES.items():
            e = msp.add_line((0, 0), (1, 0))
            layers.apply_role(e, role)
            assert (e.dxf.color, e.dxf.linetype, e.dxf.lineweight) == (
                color, linetype, lineweight), role

    def test_ensure_layer_creates_but_never_restyles(self):
        doc = ezdxf.new("R2010")
        existing = doc.layers.add("IfcWall_Hatches")
        existing.color = 42
        layers.ensure_layer(doc, "IfcWall_Hatches", "hatch")
        assert doc.layers.get("IfcWall_Hatches").color == 42, "restyled a declared layer"

        layers.ensure_layer(doc, "IfcRoof_Hatches", "hatch")
        created = doc.layers.get("IfcRoof_Hatches")
        assert created.color == 254 and created.dxf.lineweight == 9

        # A class the template leaves out (deprecated, or simply unforeseen).
        layers.ensure_layer(doc, "IfcWallStandardCase")
        assert doc.layers.get("IfcWallStandardCase").dxf.lineweight == 9

    @pytest.mark.parametrize("accurate", [True, False])
    def test_every_used_layer_is_declared(self, accurate, tmp_path):
        """The regression this whole scheme exists for: an entity on a layer
        the document never declares gets CAD defaults, silently."""
        doc = self._export(tmp_path, accurate)
        declared = {l.dxf.name for l in doc.layers}
        used = {e.dxf.layer for e in doc.modelspace()}
        for block in doc.blocks:
            used |= {e.dxf.layer for e in block}
        assert used - declared == set()

    @pytest.mark.parametrize("accurate", [True, False])
    def test_roles_reach_the_entities(self, accurate, tmp_path):
        """Cut walls print thick, everything viewed thin -- on the class layer."""
        doc = self._export(tmp_path, accurate)
        walls = [e for e in doc.modelspace() if e.dxf.layer == "IfcWall"]
        assert walls, "no wall geometry on the IfcWall layer"
        section = layers.ROLE_STYLES["section"]
        cut = [e for e in walls
               if (e.dxf.color, e.dxf.linetype, e.dxf.lineweight) == section]
        assert cut, "cut walls carry no section style"

    def test_view_linework_is_not_buried_under_a_hatched_cut(self, tmp_path):
        """A cut wall reports both its section loop and a projection of the
        same prism; the section is drawn fused and hatched, so the duplicate
        must not survive underneath it."""
        import shapely, shapely.ops
        doc = self._export(tmp_path, accurate=True)
        section = layers.ROLE_STYLES["section"]
        view = layers.ROLE_STYLES["view"]
        cut_areas = []
        for e in doc.modelspace():
            if e.dxftype() != "LWPOLYLINE" or not e.closed:
                continue
            if (e.dxf.color, e.dxf.linetype, e.dxf.lineweight) != section:
                continue
            pts = [(p[0], p[1]) for p in e.get_points()]
            if len(pts) >= 3:
                poly = shapely.Polygon(pts)
                cut_areas.append(poly if poly.is_valid else poly.buffer(0))
        assert cut_areas, "no hatched cut in this drawing"
        buried = shapely.ops.unary_union(cut_areas)
        for e in doc.modelspace():
            if e.dxftype() != "LWPOLYLINE":
                continue
            if (e.dxf.color, e.dxf.linetype, e.dxf.lineweight) != view:
                continue
            pts = [(p[0], p[1]) for p in e.get_points()]
            if len(pts) > 1:
                assert not buried.covers(shapely.LineString(pts)), (
                    f"view linework buried under the cut on {e.dxf.layer}")

    def test_blocks_are_bylayer(self, tmp_path):
        """A BLOCK reads everything from its layer: the INSERT carries no
        explicit colour/linetype/lineweight, its content stays BYBLOCK."""
        doc = self._export(tmp_path, accurate=False)
        inserts = [e for e in doc.modelspace() if e.dxftype() == "INSERT"]
        assert inserts
        for ins in inserts:
            assert ins.dxf.color == 256, "INSERT carries an explicit colour"
            assert ins.dxf.linetype == "BYLAYER"
            assert ins.dxf.lineweight == -1  # BYLAYER
        # Only the blocks we generate; the template ships its own (cartiglio,
        # markers) and those keep whatever BricsCAD authored.
        for name in {ins.dxf.name for ins in inserts}:
            for e in doc.blocks.get(name):
                if e.dxftype() in ("LINE", "ARC", "CIRCLE", "ELLIPSE", "LWPOLYLINE"):
                    assert e.dxf.color == 0, f"block {name} content is not BYBLOCK"

    def test_overhead_symbol_lives_on_its_own_layer(self, tmp_path):
        """A window filling an opening above the cut plane draws dashed -- via
        the layer, since its INSERT cannot be styled."""
        doc = self._export(tmp_path, accurate=False)
        color, linetype, lineweight = layers.ROLE_STYLES["overhead"]
        overhead = [e for e in doc.modelspace()
                    if e.dxf.layer.endswith("_Overhead")]
        assert overhead, "no overhead entity found"
        for e in overhead:
            layer = doc.layers.get(e.dxf.layer)
            assert (layer.color, layer.dxf.linetype, layer.dxf.lineweight) == (
                color, linetype, lineweight)


class TestMaterialFusionKey:
    """Grouping walls for fusion by "material" must mean the whole assignment.

    Real case (2T-Fontane): WAL390-Divisorio Garage and WAL330-Muri esterni
    garage are different wall types with different layer stacks, but both start
    with 'Controparete in cartongesso' — keyed by the first material they fused
    into one outline, while walls of the same type mirrored would not.
    """

    def _layered_wall(self, ifc, first, second):
        layers_ = [ifc.createIfcMaterialLayer(ifc.createIfcMaterial(name), t, None)
                   for name, t in ((first, 0.02), (second, 0.2))]
        layer_set = ifc.createIfcMaterialLayerSet(layers_, None)
        usage = ifc.createIfcMaterialLayerSetUsage(layer_set, "AXIS2", "POSITIVE", 0.0)
        wall = ifc.createIfcWall(ifcopenshell.guid.new(), None, "Wall")
        ifc.createIfcRelAssociatesMaterial(
            ifcopenshell.guid.new(), None, None, None, [wall], usage)
        return wall

    def test_same_first_layer_different_stack_does_not_fuse(self):
        from ifc_dxf.core.ifc_query import get_material_key, get_material_name

        ifc = ifcopenshell.file(schema="IFC4")
        a = self._layered_wall(ifc, "Controparete in cartongesso", "Calcestruzzo armato")
        b = self._layered_wall(ifc, "Controparete in cartongesso", "Laterizio")

        assert get_material_name(a) == get_material_name(b), "premise: same first layer"
        assert get_material_key(a) != get_material_key(b), (
            "different layer stacks must not share a fusion group")

    def test_single_material_keys_by_name(self):
        from ifc_dxf.core.ifc_query import get_material_key

        ifc = ifcopenshell.file(schema="IFC4")
        wall = ifc.createIfcWall(ifcopenshell.guid.new(), None, "Wall")
        ifc.createIfcRelAssociatesMaterial(
            ifcopenshell.guid.new(), None, None, None, [wall],
            ifc.createIfcMaterial("Calcestruzzo armato"))
        assert get_material_key(wall) == "Calcestruzzo armato"


class TestSpatialZones:
    """test_ifc_02_spatial_zone.ifc — the same plan with an IfcSpatialZone
    enclosing the room.

    Zones take no part in the visibility pass: they are outlined from their
    authored footprint on a no-plot layer, and never occlude. What these tests
    lock is that handling. They do *not* reproduce the occlusion that motivated
    it: written into the HLR scene, a real project's zones hid 59 of 84
    furniture and all 13 sanitary terminals (2T-Fontane, drawing
    0GBxUdA8nE5BbFy9k81SHQ), but this synthetic zone does not occlude, so the
    trigger is some property of those zones that is not reproduced here.
    """

    IFC = "test_ifc_02_spatial_zone.ifc"

    def _export(self, tmp_path):
        ifc = ifcopenshell.open(os.path.join(_FILES_DIR, self.IFC))
        drawing, pset = find_drawings(ifc)[0]
        out = str(tmp_path / "zone.dxf")
        tpl = _TEMPLATE_PATH if os.path.isfile(_TEMPLATE_PATH) else None
        export_drawing_accurate(ifc, drawing, pset, out, template_path=tpl)
        return ezdxf.readfile(out)

    def test_zone_contents_are_drawn(self, tmp_path):
        doc = self._export(tmp_path)
        layers_used = {e.dxf.layer for e in doc.modelspace()}
        assert "IfcFurniture" in layers_used, "the zone swallowed the furniture"
        assert "IfcSanitaryTerminal" in layers_used

    def test_zone_stays_out_of_the_hlr_pass(self, tmp_path):
        """The guarantee that makes the occlusion impossible in the first
        place: no zone is ever written to the serializer."""
        ifc = ifcopenshell.open(os.path.join(_FILES_DIR, self.IFC))
        drawing, pset = find_drawings(ifc)[0]
        zones = [e for e in ifc.by_type("IfcSpatialZone")]
        assert zones, "fixture carries no zone"
        assert all(accurate_pipeline._is_space_volume(z) for z in zones)
        out, _n, _t, _f = accurate_pipeline._run_hlr_scene(
            ifc, drawing, zones, 0.01, "PLAN_VIEW",
            accurate_pipeline._edge_classification_settings(pset))
        assert not [z for z in zones if z.GlobalId in out]

    def test_zone_is_outlined_on_a_noplot_layer(self, tmp_path):
        doc = self._export(tmp_path)
        outline = [e for e in doc.modelspace() if e.dxf.layer == "IfcSpatialZone"]
        assert outline, "the zone has no boundary polyline"
        assert all(e.dxftype() == "LWPOLYLINE" for e in outline)
        assert doc.layers.get("IfcSpatialZone").dxf.plot == 0


class TestAnnotativeText:
    """test_ifc_01.ifc with its TEXT annotation turned 90 degrees.

    An annotative TEXT is drawn from its context data, not from the entity, so
    the two must agree -- and the CAD app must have nothing left to resize it
    with when the text is edited.
    """

    IFC = "test_ifc_01.ifc"

    def _export(self, tmp_path, rotate=False):
        ifc = ifcopenshell.open(os.path.join(_FILES_DIR, self.IFC))
        ann = next(a for a in ifc.by_type("IfcAnnotation") if a.ObjectType == "TEXT")
        if rotate:
            placement = ann.ObjectPlacement.RelativePlacement
            placement.RefDirection = ifc.createIfcDirection((0.0, 1.0, 0.0))
        drawing, pset = find_drawings(ifc)[0]
        out = str(tmp_path / "text.dxf")
        tpl = _TEMPLATE_PATH if os.path.isfile(_TEMPLATE_PATH) else None
        export_drawing(ifc, drawing, pset, out, wall_mode="shapely", template_path=tpl)
        return ezdxf.readfile(out)

    @staticmethod
    def _annotative_texts(doc):
        """[(TEXT entity, {group code: value} of its *A1 context data)]."""
        found = []
        for e in doc.modelspace().query("TEXT"):
            if not e.has_extension_dict:
                continue
            d = e.get_extension_dict().dictionary
            if "AcDbContextDataManager" not in d:
                continue
            scales = d["AcDbContextDataManager"]["ACDB_ANNOTATIONSCALES"]
            for key in scales.keys():
                ctx = scales.get(key)
                tags = {t.code: t.value
                        for sub in ctx.xtags.subclasses for t in sub}
                found.append((e, tags))
        return found

    def test_context_data_repeats_the_entity_rotation(self, tmp_path):
        """Group 50 is in degrees here like everywhere else in DXF.

        Written in radians, a text turned 90 degrees came out at 1.57 degrees --
        visually unrotated, since BricsCAD draws the context data.
        """
        doc = self._export(tmp_path, rotate=True)
        texts = self._annotative_texts(doc)
        assert texts, "no annotative TEXT in the export"
        for entity, tags in texts:
            assert abs(entity.dxf.rotation - 90.0) < 1e-3, \
                "the annotation's own 90 degree turn was lost"
            assert abs(tags[50] - entity.dxf.rotation) < 1e-6, \
                f"context data rotation {tags[50]} != entity {entity.dxf.rotation}"

    def test_fixed_height_text_styles_are_annotative(self, tmp_path):
        """The styles hold the paper height (small = 1.8 mm), which the CAD only
        multiplies by the annotation scale for an *annotative* style. Plain, that
        fixed height overrides the entity height and DIMTXT, and every text and
        dimension collapses to paper size as soon as it is edited."""
        doc = self._export(tmp_path)
        checked = 0
        for style in doc.styles:
            if not style.dxf.get("height", 0.0):
                continue
            assert style.has_extension_dict, \
                f"fixed-height style {style.dxf.name} is not annotative"
            xrec = style.get_extension_dict().dictionary.get("AcadAnnotative")
            assert xrec is not None, \
                f"fixed-height style {style.dxf.name} lacks AcadAnnotative"
            assert [t.value for t in xrec.tags if t.code == 1070] == [1, 1]
            checked += 1
        assert checked, "no fixed-height text style in the export"

    def test_text_height_matches_its_style_at_the_drawing_scale(self, tmp_path):
        """Entity height (model) == style height (paper) / scale factor: the two
        must agree, or an annotative regen resizes the text."""
        doc = self._export(tmp_path)
        scale = 0.01  # the fixture's drawing is 1:100
        for entity, _tags in self._annotative_texts(doc):
            paper = doc.styles.get(entity.dxf.style).dxf.get("height", 0.0)
            if not paper:
                continue
            assert abs(entity.dxf.height - paper / scale) < 1e-9, \
                f"{entity.dxf.text!r}: {entity.dxf.height} != {paper}/{scale}"


# Tag sequence of the scale representation of an annotative aligned dimension,
# transcribed from a DXF written by BricsCAD itself. None = value carried over
# from the exported entity (handles, block name, points), asserted separately.
# Order and group codes are the contract: BricsCAD reads this object positionally
# and silently ignores one it does not recognise, which is how the dimensions
# ended up flagged annotative with an empty annotation scale field.
_BRICSCAD_DIM_CONTEXT_TAGS = [
    (100, "AcDbObjectContextData"), (70, 3), (290, 1),
    (100, "AcDbAnnotScaleObjectContextData"), (340, None),
    (100, "AcDbDimensionObjectContextData"),
    (2, None),                    # this scale's picture block
    (293, 0),
    (10, None),                   # text midpoint
    (294, 1), (140, 0.0), (298, 0), (291, 0),
    (70, 0), (292, 0), (71, 0), (280, 0), (295, 0), (296, 0), (297, 0),
    (100, "AcDbAlignedDimensionObjectContextData"),
    (11, None),                   # dimension line defpoint
]

_ANNOTATIVE_DIM_EXPORTS = {}


def _annotative_dim_export(scale_name):
    """Export the basic-plan fixture at scale_name, once per session."""
    if scale_name not in _ANNOTATIVE_DIM_EXPORTS:
        denom = int(scale_name.split(":")[1])
        ifc = ifcopenshell.open(os.path.join(_FILES_DIR, "test_ifc_01.ifc"))
        drawing, pset = find_drawings(ifc)[0]
        pset = {**pset, "Scale": f"1/{denom}", "HumanScale": scale_name}
        out = _output_path("test_ifc_01.ifc", f"annotative_dim_1_{denom}")
        tpl = _TEMPLATE_PATH if os.path.isfile(_TEMPLATE_PATH) else None
        export_drawing(ifc, drawing, pset, out, wall_mode="shapely", template_path=tpl)
        _ANNOTATIVE_DIM_EXPORTS[scale_name] = ezdxf.readfile(out)
    return _ANNOTATIVE_DIM_EXPORTS[scale_name]


class TestAnnotativeDimensions:
    """test_ifc_01.ifc exported at several scales, none of them its own 1:100.

    A DIMENSION is annotative only if the CAD can read the scale representation
    hanging off it: BricsCAD then shows e.g. "1:200" in the entity's annotative
    scale field and redraws it at that scale. When it cannot, the field stays
    empty and an edit redraws the dimension at paper size -- 200x too small.

    What the CAD needs is not obvious from the DXF reference, so these tests
    lock the export against a dimension BricsCAD wrote itself.
    """

    @pytest.fixture(autouse=True, params=["1:50", "1:100", "1:200"])
    def export(self, request):
        self.scale = request.param
        self.doc = _annotative_dim_export(self.scale)
        self.dims = list(self.doc.modelspace().query("DIMENSION"))
        assert self.dims, "no DIMENSION in the export"

    @staticmethod
    def _context_data(dim):
        """The dimension's *A1 scale representation object."""
        d = dim.get_extension_dict().dictionary
        scales = d["AcDbContextDataManager"]["ACDB_ANNOTATIONSCALES"]
        return scales.get("*A1")

    def test_dimension_style_is_annotative(self):
        """DIMSCALE 0 alone is not enough: BricsCAD writes the AnnotativeData
        payload on the style twice, as an extension-dict XRECORD and as XDATA."""
        for name in {d.dxf.dimstyle for d in self.dims}:
            style = self.doc.dimstyles.get(name)
            assert style.dxf.get("dimscale", 1.0) == 0.0, \
                f"dimstyle {name} has a fixed DIMSCALE"
            assert style.has_extension_dict, f"dimstyle {name} is not annotative"
            xrec = style.get_extension_dict().dictionary.get("AcadAnnotative")
            assert xrec is not None, f"dimstyle {name} lacks the AcadAnnotative XRECORD"
            assert [t.value for t in xrec.tags if t.code == 1070] == [1, 1]
            xdata = style.get_xdata("AcadAnnotative")
            assert [t.value for t in xdata if t.code == 1070] == [1, 1], \
                f"dimstyle {name} lacks the AcadAnnotative XDATA"

    def test_context_data_class_is_declared(self):
        """An object of an undeclared class is unknown to the CAD, which drops
        it -- leaving the dimension flagged annotative with nothing behind it."""
        for dim in self.dims:
            ctx = self._context_data(dim)
            assert ctx.dxftype() == "ACDB_ALDIMOBJECTCONTEXTDATA_CLASS", \
                f"context data written as {ctx.dxftype()}"
            self.doc.classes.get(ctx.dxftype())  # raises if not in CLASSES

    def test_dimension_is_written_as_an_aligned_dimension(self):
        """The context data class describes an aligned dimension (dimtype 1);
        ezdxf's default is the rotated variant (dimtype 0), whose context data
        is a different, undeclared class."""
        for dim in self.dims:
            assert dim.dxf.dimtype & 15 == 1, \
                f"dimtype {dim.dxf.dimtype & 15} is not an aligned dimension"

    def test_context_data_repeats_the_entity_points(self):
        """Group 10 of the context data is the *text* midpoint and group 11 of
        the aligned subclass the dimension-line defpoint -- the entity's two
        points the other way round. Swapped, BricsCAD draws the dimension from
        nonsense and the scale field stays empty."""
        for dim in self.dims:
            tags = [(t.code, t.value)
                    for sub in self._context_data(dim).xtags.subclasses for t in sub]
            values = dict(tags)
            assert values[2] == dim.dxf.geometry, "context data names another block"
            text_pt = ezdxf.math.Vec2(values[10])
            dim_pt = ezdxf.math.Vec2(values[11])
            assert text_pt.isclose(ezdxf.math.Vec2(dim.dxf.text_midpoint)), \
                f"context data text point {text_pt} != {dim.dxf.text_midpoint}"
            assert dim_pt.isclose(ezdxf.math.Vec2(dim.dxf.defpoint)), \
                f"context data dimension point {dim_pt} != {dim.dxf.defpoint}"

    def test_context_data_points_at_the_current_annotation_scale(self):
        """The 340 handle must resolve to the SCALE named by CANNOSCALE, or the
        annotative scale field comes out empty whatever the drawing scale.

        Resolved by the scale's *name* (group 300), not by its dictionary key:
        AutoCAD keys these entries A0, A1, ... and only a scale this exporter
        added itself is keyed by its name -- see dxf_template._scale_entries.
        """
        from ifc_dxf.core.dxf_template import _scale_entries

        scale_list = self.doc.rootdict["ACAD_SCALELIST"]
        wanted = {h: n for n, h in _scale_entries(scale_list).items()}
        for dim in self.dims:
            assert dim.has_extension_dict, "DIMENSION carries no context data"
            d = dim.get_extension_dict().dictionary
            scales = d["AcDbContextDataManager"]["ACDB_ANNOTATIONSCALES"]
            for key in scales.keys():
                ctx = scales.get(key)
                handles = [t.value for sub in ctx.xtags.subclasses
                           for t in sub if t.code == 340]
                assert handles, "context data references no SCALE"
                assert wanted.get(handles[0]) == self.scale, \
                    f"context data points at {wanted.get(handles[0])!r}, not {self.scale}"

    def test_context_data_matches_the_bricscad_tag_sequence(self):
        """Group codes, order and constants exactly as BricsCAD writes them.

        The regression guard proper: the CAD reads this object positionally, so
        a tag added, dropped or moved silently costs the whole annotative scale
        representation -- with no warning anywhere, in BricsCAD or in the audit.
        """
        for dim in self.dims:
            ctx = self._context_data(dim)
            # subclasses[0] holds the object header (type, handle, owner)
            actual = [(t.code, t.value)
                      for sub in ctx.xtags.subclasses[1:] for t in sub]
            assert [c for c, _ in actual] == [c for c, _ in _BRICSCAD_DIM_CONTEXT_TAGS], \
                "context data tag sequence drifted from the BricsCAD reference"
            for (code, expected), (_, value) in zip(_BRICSCAD_DIM_CONTEXT_TAGS, actual):
                if expected is not None:
                    assert value == expected, f"group {code}: {value!r} != {expected!r}"


@pytest.mark.parametrize("accurate", [True, False])
def test_metric_dimension_text_keeps_its_decimals(accurate, tmp_path):
    """The template's DIMRND 0 means "no rounding" in DXF but "drop the
    fraction" to ezdxf, which baked 2.50 m as "2,00"."""
    ifc = ifcopenshell.open(os.path.join(_FILES_DIR, "test_ifc_01.ifc"))
    drawing, pset = find_drawings(ifc)[0]
    out = str(tmp_path / "dims.dxf")
    if accurate:
        export_drawing_accurate(ifc, drawing, pset, out, template_path=_TEMPLATE_PATH)
    else:
        export_drawing(ifc, drawing, pset, out, wall_mode="shapely",
                       template_path=_TEMPLATE_PATH)
    doc = ezdxf.readfile(out)
    texts = sorted(t.text for d in doc.modelspace().query("DIMENSION")
                   for t in doc.blocks.get(d.dxf.geometry).query("MTEXT"))
    assert texts == ["0,50", "2,50"]


def test_fallback_dimstyle_is_annotative(tmp_path):
    """Without a template the export builds its own dimension style, and is then
    the only source of both annotative flags and of the CLASS declaration -- the
    shipped template carries its own, which would otherwise hide a regression.

    template_path=None means "use the shipped template", so only a missing path
    actually drops the export onto the fallback.
    """
    ifc = ifcopenshell.open(os.path.join(_FILES_DIR, "test_ifc_01.ifc"))
    drawing, pset = find_drawings(ifc)[0]
    out = str(tmp_path / "no_template.dxf")
    export_drawing(ifc, drawing, pset, out, wall_mode="shapely",
                   template_path=str(tmp_path / "no_such_template.dxf"))
    doc = ezdxf.readfile(out)
    assert "BONSAI_DIM" in doc.dimstyles, "the export still used a template"

    dims = list(doc.modelspace().query("DIMENSION"))
    assert dims, "no DIMENSION in the template-less export"
    for name in {d.dxf.dimstyle for d in dims}:
        style = doc.dimstyles.get(name)
        assert style.dxf.get("dimscale", 1.0) == 0.0, \
            f"fallback dimstyle {name} has a fixed DIMSCALE"
        assert style.has_extension_dict and \
            style.get_extension_dict().dictionary.get("AcadAnnotative") is not None, \
            f"fallback dimstyle {name} lacks the AcadAnnotative XRECORD"
        assert [t.value for t in style.get_xdata("AcadAnnotative") if t.code == 1070] \
            == [1, 1], f"fallback dimstyle {name} lacks the AcadAnnotative XDATA"
    # the context data class is not in ezdxf's own CLASS_DEFINITIONS
    doc.classes.get("ACDB_ALDIMOBJECTCONTEXTDATA_CLASS")


def _add_extruded_pipe(ifc, direction, name="TestPipe",
                       location=(1.0, 1.0, 0.0), radius=0.04,
                       thickness=0.001, depth=2.5):
    """Add an IfcPipeSegment: hollow circle profile extruded along `direction`."""
    body_ctx = next(c for c in ifc.by_type("IfcGeometricRepresentationSubContext")
                    if c.ContextIdentifier == "Body" and c.ContextType == "Model")
    storey = ifc.by_type("IfcBuildingStorey")[0]

    def pt(*c):
        return ifc.createIfcCartesianPoint([float(v) for v in c])

    def dr(*c):
        return ifc.createIfcDirection([float(v) for v in c])

    solid = ifc.createIfcExtrudedAreaSolid(
        ifc.createIfcCircleHollowProfileDef("AREA", "PIPE_TEST", None,
                                            radius, thickness),
        ifc.createIfcAxis2Placement3D(pt(0, 0, 0), dr(0, 0, 1), dr(1, 0, 0)),
        dr(*direction), depth,
    )
    pipe = ifc.createIfcPipeSegment(
        ifcopenshell.guid.new(), None, name, None, None,
        ifc.createIfcLocalPlacement(
            storey.ObjectPlacement,
            ifc.createIfcAxis2Placement3D(pt(*location), dr(0, 0, 1), dr(1, 0, 0))),
        ifc.createIfcProductDefinitionShape(
            None, None,
            [ifc.createIfcShapeRepresentation(body_ctx, "Body", "SweptSolid", [solid])]),
        None, None,
    )
    rel = ifc.by_type("IfcRelContainedInSpatialStructure")[0]
    rel.RelatedElements = list(rel.RelatedElements) + [pipe]
    return pipe


class TestExtrudedCircularProfile:
    """A circular profile extruded along the view axis is a circle in plan.

    Tessellating it instead costs a Ø80 pipe two 52-vertex polylines that trace
    the same 26-gon twice -- visibly faceted, and not a circle to snap to. The
    authored profile is the shape; the mesh is only a fallback.
    """

    PLACEMENT = (1.0, 1.0, 0.0)

    def _export(self, tmp_path, direction):
        """Export the fixture with one pipe added; also return where the pipe's
        placement lands in drawing coordinates (the camera has its own origin)."""
        import numpy as np
        from ifc_dxf.core.camera import camera_matrix_inv_col_major

        ifc = ifcopenshell.open(os.path.join(_FILES_DIR, "test_ifc_01.ifc"))
        pipe = _add_extruded_pipe(ifc, direction, location=self.PLACEMENT)
        drawing, pset = find_drawings(ifc)[0]
        out = str(tmp_path / "pipe.dxf")
        tpl = _TEMPLATE_PATH if os.path.isfile(_TEMPLATE_PATH) else None
        export_drawing(ifc, drawing, pset, out, wall_mode="shapely", template_path=tpl)

        cam_inv = np.array(camera_matrix_inv_col_major(drawing)).reshape(4, 4, order="F")
        expected = cam_inv @ np.array([*self.PLACEMENT, 1.0])
        return ezdxf.readfile(out), pipe.GlobalId, (expected[0], expected[1])

    @staticmethod
    def _entities_of(doc, gid):
        from ezdxf.lldxf.const import DXFValueError

        found = []
        for e in doc.modelspace():
            try:
                tags = e.get_xdata("IFC_DXF")
            except DXFValueError:
                continue
            if gid in [t.value for t in tags if t.code == 1000][1:]:
                found.append(e)
        return found

    def test_vertical_pipe_exports_as_circles(self, tmp_path):
        """Outer and inner wall of the pipe, as native CIRCLE entities."""
        doc, gid, (cx, cy) = self._export(tmp_path, (0.0, 0.0, 1.0))
        entities = self._entities_of(doc, gid)
        assert entities, "the pipe is missing from the export"
        assert {e.dxftype() for e in entities} == {"CIRCLE"}, \
            f"pipe exported as {sorted(e.dxftype() for e in entities)}"

        radii = sorted(round(e.dxf.radius, 6) for e in entities)
        assert radii == [0.039, 0.04], f"radii {radii} are not the profile's"
        for e in entities:
            assert abs(e.dxf.center.x - cx) < 1e-6 and abs(e.dxf.center.y - cy) < 1e-6, \
                f"circle at {e.dxf.center}, not at the pipe's placement ({cx}, {cy})"

    def test_pipe_across_the_view_keeps_the_tessellation(self, tmp_path):
        """The profile is the plan shape only when it faces the viewer. Extruded
        across the view the pipe reads as a rectangle, which the profile cannot
        describe -- so that case must stay on the mesh fallback."""
        doc, gid, _ = self._export(tmp_path, (1.0, 0.0, 0.0))
        entities = self._entities_of(doc, gid)
        assert entities, "the pipe is missing from the export"
        assert "CIRCLE" not in {e.dxftype() for e in entities}, \
            "a pipe extruded across the view was drawn as its profile"


class TestCase01BasicPlan:
    """test_ifc_01.ifc — basic 1:100 plan: walls, door, window, slab, furniture."""

    IFC = "test_ifc_01.ifc"

    @pytest.fixture(autouse=True)
    def export(self):
        ifc = ifcopenshell.open(os.path.join(_FILES_DIR, self.IFC))
        drawings = find_drawings(ifc)
        drawing, pset = drawings[0]
        self.out = _output_path(self.IFC, drawing.Name)
        tpl = _TEMPLATE_PATH if os.path.isfile(_TEMPLATE_PATH) else None
        self.has_template = tpl is not None
        export_drawing(ifc, drawing, pset, self.out, wall_mode="shapely", template_path=tpl)
        self.doc = ezdxf.readfile(self.out)
        self.ifc = ifc

    def test_dxf_has_lwpolylines(self):
        """Walls exported as LWPOLYLINE (shapely mode)."""
        msp = self.doc.modelspace()
        polys = [e for e in msp if e.dxftype() == "LWPOLYLINE"]
        assert len(polys) >= 1

    def test_dxf_has_inserts(self):
        """Door and windows exported as INSERT blocks."""
        msp = self.doc.modelspace()
        inserts = [e for e in msp if e.dxftype() == "INSERT"]
        assert len(inserts) >= 2

    def test_dxf_has_hatch(self):
        """Section walls produce HATCH fill."""
        msp = self.doc.modelspace()
        hatches = [e for e in msp if e.dxftype() == "HATCH"]
        assert len(hatches) >= 1

    def test_dxf_has_dimension(self):
        """Dimension annotation produces DIMENSION entity."""
        msp = self.doc.modelspace()
        dims = [e for e in msp if e.dxftype() == "DIMENSION"]
        assert len(dims) >= 1

    def test_dxf_passes_ezdxf_audit(self):
        """Exported DXF is structurally clean per ezdxf's Auditor."""
        from ifc_dxf.core.audit import audit_dxf_file
        is_clean, report = audit_dxf_file(self.out)
        assert is_clean, report

    def test_hatch_boundaries_have_no_duplicate_vertices(self):
        """No HATCH boundary polyline has consecutive duplicate vertices.

        ezdxf's Auditor does not check this, but BricsCAD's audit rejects it,
        so assert it explicitly (locks in _dedup_ring)."""
        msp = self.doc.modelspace()
        for hatch in (e for e in msp if e.dxftype() == "HATCH"):
            for path in hatch.paths:
                verts = getattr(path, "vertices", None)
                if not verts:
                    continue
                pts = [(round(v[0], 6), round(v[1], 6)) for v in verts]
                for a, b in zip(pts, pts[1:] + pts[:1]):
                    assert a != b, f"duplicate hatch vertex {a} on layer {hatch.dxf.layer}"

    def test_entities_carry_ifc_xdata(self):
        """Geometry carries IFC identity as XDATA under appid IFC_DXF.

        Layout: first 1000-string = IfcClass, following 1000-strings = one
        GlobalId per contributing element (fused walls list several). Every
        GlobalId must resolve in the source IFC to an element of that class.
        The DXF counterpart of Bonsai's SVG ifc:guid/class attributes.
        """
        from ezdxf.lldxf.const import DXFValueError

        msp = self.doc.modelspace()
        tagged = set()
        for e in msp:
            try:
                tags = e.get_xdata("IFC_DXF")
            except DXFValueError:
                continue
            values = [t.value for t in tags if t.code == 1000]
            assert len(values) >= 2, \
                f"IFC_DXF XDATA needs class + >=1 guid, got {values}"
            cls, gids = values[0], values[1:]
            assert cls.startswith("Ifc"), f"bad IFC class {cls!r}"
            for g in gids:
                element = self.ifc.by_guid(g)  # raises if unknown guid
                assert element.is_a() == cls, \
                    f"XDATA class {cls} != element class {element.is_a()} ({g})"
            tagged.add(e.dxf.handle)

        # Every INSERT (plan symbols, tag blocks) and HATCH must be tagged;
        # wall outlines (LWPOLYLINE) too, except untagged auxiliary lines.
        for e in msp:
            if e.dxftype() in ("INSERT", "HATCH"):
                assert e.dxf.handle in tagged, \
                    f"{e.dxftype()} on layer {e.dxf.layer} lacks IFC_DXF XDATA"
        polys_tagged = [e for e in msp
                        if e.dxftype() == "LWPOLYLINE" and e.dxf.handle in tagged]
        assert polys_tagged, "no LWPOLYLINE carries IFC_DXF XDATA"

    def test_annotation_context_data_has_owner(self):
        """Every annotation context-data object has a non-null owner handle.

        Guards the Owner Id (0) defect BricsCAD's audit flagged and repaired."""
        ctx_types = (
            "ACDB_TEXTOBJECTCONTEXTDATA_CLASS",
            "ACDB_DIMENSIONOBJECTCONTEXTDATA_CLASS",
        )
        for obj in self.doc.objects:
            if obj.dxftype() in ctx_types:
                owner = obj.dxf.get("owner", None)
                assert owner not in (None, "0"), \
                    f"{obj.dxftype()} has invalid owner {owner!r}"

    def test_a1_layout_cartiglio_date(self):
        """A1 paper-space layout has a date TEXT entity (cartiglio filled)."""
        if not self.has_template:
            pytest.skip("Template not found — cartiglio test skipped")
        for layout_name in self.doc.layouts.names():
            if layout_name == "Model":
                continue
            layout = self.doc.layouts.get(layout_name)
            texts = [e for e in layout if e.dxftype() == "TEXT"]
            date_texts = [
                e for e in texts
                if e.dxf.get("text", "").count(".") == 2  # dd.mm.yyyy
            ]
            assert date_texts, "No date text found in paper-space layout"
            return
        pytest.skip("No paper-space layout in DXF")


class TestProjectUnits:
    """The DXF is written in the IFC project's own length unit.

    Real case (Restaurant_E_Washington, a FOOT project): placements, curves and
    annotations came out in feet while everything ifcopenshell's geometry
    engine produced -- HLR cuts, camera extents, opening footprints -- stayed in
    metres: one drawing at two scales, under a header claiming metres. The
    metric fixture converted to another unit must export as the metric export
    scaled by the unit ratio, layer for layer, with the header to match.
    """

    IFC = "test_ifc_01.ifc"
    UNITS = [("FOOT", 0.3048, 2), ("MILLIMETER", 0.001, 4)]

    def _export(self, tmp_path, unit, accurate):
        import ifcopenshell.util.unit
        ifc = ifcopenshell.open(os.path.join(_FILES_DIR, self.IFC))
        if unit != "METER":
            ifc = ifcopenshell.util.unit.convert_file_length_units(ifc, unit)
        drawing, pset = find_drawings(ifc)[0]
        out = str(tmp_path / f"{unit}_{'acc' if accurate else 'app'}.dxf")
        tpl = _TEMPLATE_PATH if os.path.isfile(_TEMPLATE_PATH) else None
        if accurate:
            export_drawing_accurate(ifc, drawing, pset, out, template_path=tpl)
        else:
            export_drawing(ifc, drawing, pset, out, wall_mode="shapely", template_path=tpl)
        return ezdxf.readfile(out)

    @staticmethod
    def _layer_extents(doc):
        """Per-layer bounding boxes, dimensions left out: a dimension's text is
        the measured value, whose length legitimately changes with the unit
        ("2.40" m, "2400.00" mm), so its box does not scale -- its definition
        points are compared instead (_dim_points)."""
        from ezdxf import bbox
        by_layer = {}
        for e in doc.modelspace():
            if e.dxftype() != "DIMENSION":
                by_layer.setdefault(e.dxf.layer, []).append(e)
        return {layer: bbox.extents(ents) for layer, ents in by_layer.items()}

    @staticmethod
    def _dim_points(doc):
        """Definition points of every DIMENSION, flattened in a stable order."""
        dims = sorted((tuple(e.dxf.defpoint2), tuple(e.dxf.defpoint3))
                      for e in doc.modelspace().query("DIMENSION"))
        return [c for pair in dims for point in pair for c in point]

    @pytest.mark.parametrize("accurate", [True, False])
    @pytest.mark.parametrize("unit,metres,insunits", UNITS)
    def test_export_scales_with_the_project_unit(self, unit, metres, insunits,
                                                 accurate, tmp_path):
        ref = self._export(tmp_path, "METER", accurate)
        doc = self._export(tmp_path, unit, accurate)
        assert ref.header["$INSUNITS"] == 6
        assert doc.header["$INSUNITS"] == insunits
        assert doc.header["$MEASUREMENT"] == (0 if unit == "FOOT" else 1)

        ref_ext, ext = self._layer_extents(ref), self._layer_extents(doc)
        assert set(ext) == set(ref_ext)
        k = 1.0 / metres
        for layer, want in ref_ext.items():
            if not want.has_data:
                continue
            got = ext[layer]
            for g, w in ((got.extmin, want.extmin), (got.extmax, want.extmax)):
                assert g.isclose(w * k, abs_tol=1e-3 * k), \
                    f"{layer}: {g} != {w} x {k:g}"

        ref_dims = self._dim_points(ref)
        assert ref_dims, "fixture carries no dimension"
        assert self._dim_points(doc) == pytest.approx(
            [v * k for v in ref_dims], abs=1e-6 * k)

    @pytest.mark.parametrize("unit,metres,insunits", UNITS)
    def test_paper_sizes_follow_the_drawing_unit(self, unit, metres, insunits,
                                                 tmp_path):
        """Text styles hold paper heights and dimension styles paper lengths,
        both in drawing units: they convert with the geometry, or every
        annotation plots at the wrong size."""
        ref = self._export(tmp_path, "METER", accurate=False)
        doc = self._export(tmp_path, unit, accurate=False)
        k = 1.0 / metres
        for style in ref.styles:
            height = style.dxf.get("height", 0.0)
            if height:
                assert doc.styles.get(style.dxf.name).dxf.height == \
                    pytest.approx(height * k)
        name = "dimensions_metric_m"
        assert doc.dimstyles.get(name).dxf.dimtxt == \
            pytest.approx(ref.dimstyles.get(name).dxf.dimtxt * k)
        ref_heights = sorted(e.dxf.height for e in ref.modelspace().query("TEXT"))
        heights = sorted(e.dxf.height for e in doc.modelspace().query("TEXT"))
        assert ref_heights
        assert heights == pytest.approx([h * k for h in ref_heights])


class TestDrawingFilters:
    """EPset_Drawing Include/Exclude, evaluated the way Bonsai evaluates them.

    Real case (Restaurant_E_Washington): Exclude = `IfcElement,
    "EPset_Status"."Status" = "DEMOLISH" + ... + "EPset_Status"."Status" =
    "OTHER" + ...`. From ifcopenshell 0.8.1 a filter group without a class
    starts from every product; 0.8.0 started it empty, so the OTHER furniture
    stayed in the headless export while Bonsai hid it.
    """

    IFC = "test_ifc_01.ifc"

    def _drawing(self):
        ifc = ifcopenshell.open(os.path.join(_FILES_DIR, self.IFC))
        drawing, pset = find_drawings(ifc)[0]
        return ifc, drawing, pset

    def test_classless_exclude_group_removes_its_elements(self):
        from ifc_dxf.core import ifc_query
        if not ifc_query._selector_starts_classless_groups():
            pytest.skip("ifcopenshell predates 0.8.1: class-less filter groups match nothing")
        ifc, drawing, pset = self._drawing()
        furniture = next(e for e in ifc_query.get_elements(ifc, drawing, pset)
                         if e.is_a("IfcFurniture"))
        # Second group, no class of its own -- the shape of the real filter.
        # The first group must match something: up to ifcopenshell 0.8.5 a
        # group with no results makes the selector skip the ones after it
        # (IfcOpenShell #8128, fixed after 0.8.5).
        query = f'IfcSlab + GlobalId="{furniture.GlobalId}"'
        kept = ifc_query.get_elements(ifc, drawing, dict(pset, Exclude=query))
        assert furniture not in kept

    def test_old_selector_is_reported(self, monkeypatch, capsys):
        from ifc_dxf.core import ifc_query
        monkeypatch.setattr(ifc_query, "_selector_starts_classless_groups", lambda: False)
        ifc, drawing, pset = self._drawing()
        ifc_query.get_elements(ifc, drawing, dict(pset, Exclude='GlobalId="x"'))
        assert "predates 0.8.1" in capsys.readouterr().out


class TestSlabOcclusionFailsOpen:
    """_is_occluded_by_slab must not hide an element whose height it cannot read.

    The rule used to compare the element's *placement origin* against the slab
    top. Furniture, curtain walls and plates are placed at the structural
    datum, below the top of the floor slab they stand on, so the slab holding
    them up counted as covering them. Only IfcExtrudedAreaSolid yields a height
    (_wall_z_range returns None otherwise), so this applied to most of a plan:
    on a real project (Restaurant_E_Washington, FLOOR PLAN - 1ST FLOOR) it sent
    376 of 640 elements to Bucket C -- 141 furniture, 84 curtain wall, 10 doors
    -- with nothing said about it. Only 2 of those were skipped for the
    documented reason, a missing 2D representation.
    """

    SLAB_TOP = 1.0
    SLABS = None

    def setup_method(self):
        import shapely
        from ifc_dxf.core import geometry as geom
        self.geom = geom
        square = shapely.Polygon([(0, 0), (10, 0), (10, 10), (0, 10)])
        self.SLABS = [(self.SLAB_TOP, square)]

    def test_unknown_height_is_drawn(self):
        """The regression: no height means draw it, not hide it."""
        assert not self.geom._is_occluded_by_slab(5, 5, None, self.SLABS)

    def test_element_below_the_slab_is_hidden(self):
        """A real height that is under the slab still occludes."""
        assert self.geom._is_occluded_by_slab(5, 5, self.SLAB_TOP - 0.5, self.SLABS)

    def test_element_rising_above_the_slab_is_drawn(self):
        """Standing on the floor, not buried under it."""
        assert not self.geom._is_occluded_by_slab(5, 5, self.SLAB_TOP + 0.5, self.SLABS)

    def test_outside_the_footprint_is_drawn(self):
        """Courtyards and atria are never excluded."""
        assert not self.geom._is_occluded_by_slab(50, 50, self.SLAB_TOP - 0.5, self.SLABS)

    def test_no_slabs_means_no_occlusion(self):
        assert not self.geom._is_occluded_by_slab(5, 5, self.SLAB_TOP - 0.5, [])


class TestMappedBlocksFollowTheirGeometry:
    """Two instances of one type with different mapped geometry need two blocks.

    place_plan_symbol shares a BLOCK whenever the representation is inherited
    from the type *or* is a mapped item. The block was keyed on the type alone,
    which is right only in the first case: an instance can carry its own
    IfcMappedItem pointing at its own IfcRepresentationMap, and one type can
    front many of them. A Revit curtain wall does exactly that -- on
    Restaurant_E_Washington (FLOOR PLAN - 1ST FLOOR) 167 curtain walls drawing
    68 distinct geometries collapsed into 5 blocks, one of them serving 120
    instances built from 36 different sources, so 119 of them drew the wrong
    shape at their own placement. IfcPlate collapsed 51 geometries into 3.
    """

    def test_distinct_sources_give_distinct_keys(self):
        from ifc_dxf.core.ifc_query import mapping_source_key

        class _Item:
            def __init__(self, src_id):
                self._src = type("S", (), {"id": lambda s, i=src_id: i})()
            def is_a(self, cls):
                return cls == "IfcMappedItem"
            @property
            def MappingSource(self):
                return self._src

        class _Repr:
            def __init__(self, ids):
                self.Items = [_Item(i) for i in ids]

        assert mapping_source_key(_Repr([11])) != mapping_source_key(_Repr([22]))

    def test_same_source_gives_the_same_key(self):
        """Instances that really do share geometry must still share a block."""
        from ifc_dxf.core.ifc_query import mapping_source_key

        class _Item:
            def __init__(self, src_id):
                self._src = type("S", (), {"id": lambda s, i=src_id: i})()
            def is_a(self, cls):
                return cls == "IfcMappedItem"
            @property
            def MappingSource(self):
                return self._src

        class _Repr:
            def __init__(self, ids):
                self.Items = [_Item(i) for i in ids]

        assert mapping_source_key(_Repr([7])) == mapping_source_key(_Repr([7]))
        # order must not matter
        assert mapping_source_key(_Repr([7, 9])) == mapping_source_key(_Repr([9, 7]))

    def test_unmapped_representation_has_no_key(self):
        """Geometry inherited from the type keeps keying on the type."""
        from ifc_dxf.core.ifc_query import mapping_source_key

        class _Solid:
            def is_a(self, cls):
                return cls == "IfcExtrudedAreaSolid"

        class _Repr:
            Items = [_Solid()]

        assert mapping_source_key(_Repr()) is None


class TestFlippedPlacementsMirror:
    """A placement can be reflected, and a rotation alone cannot say so.

    _compute_insert read only the element's local X axis, so a frame with local
    Z pointing down -- a reflection in plan -- was written as a plain rotation
    and the symbol came out mirrored, looking like an arbitrary extra turn. A
    Revit curtain wall places its mullions this way: on Restaurant_E_Washington
    (FLOOR PLAN - 1ST FLOOR) 91 of 167 curtain wall inserts need the reflection,
    including 1ki9Mtsev30R$mP0bQaNma and 1ki9Mtsev30R$mP0bQaNsv.
    """

    @staticmethod
    def _wm(cols):
        """Flat column-major 4x4 from three 3-vectors, origin at zero."""
        import numpy as np
        m = np.eye(4)
        for i, c in enumerate(cols):
            m[:3, i] = c
        return list(m.flatten(order="F"))

    def _insert(self, cols):
        import numpy as np
        from ifc_dxf.core.dxf_template import _compute_insert
        return _compute_insert(self._wm(cols), np.eye(4))

    def test_upright_placement_is_not_mirrored(self):
        _pos, _rot, mirrored = self._insert([(1, 0, 0), (0, 1, 0), (0, 0, 1)])
        assert mirrored is False

    def test_rotated_upright_placement_is_not_mirrored(self):
        import math
        a = math.radians(30.0)
        cols = [(math.cos(a), math.sin(a), 0), (-math.sin(a), math.cos(a), 0), (0, 0, 1)]
        _pos, rot, mirrored = self._insert(cols)
        assert mirrored is False
        assert rot == pytest.approx(30.0)

    def test_flipped_placement_is_mirrored(self):
        """The real curtain wall frame: local Z points down."""
        cols = [(0.2561, 0.9667, 0), (0.9667, -0.2561, 0), (0, 0, -1)]
        _pos, rot, mirrored = self._insert(cols)
        assert mirrored is True
        assert rot == pytest.approx(75.162, abs=0.01)

    def test_rotation_plus_mirror_reproduces_the_frame(self):
        """rotation + yscale -1 must rebuild the original 2x2 exactly."""
        import math
        import numpy as np
        cols = [(0.2561, 0.9667, 0), (0.9667, -0.2561, 0), (0, 0, -1)]
        _pos, rot, mirrored = self._insert(cols)
        assert mirrored
        t = math.radians(rot)
        rebuilt = np.array([[math.cos(t), math.sin(t)],
                            [math.sin(t), -math.cos(t)]])
        original = np.array([[cols[0][0], cols[1][0]],
                             [cols[0][1], cols[1][1]]])
        assert np.abs(rebuilt - original).max() < 1e-4


class TestReflectedPlanKeepsTextWithItsLinework:
    """A reflected ceiling plan reflects in Y. The SVG serializer is told so
    (``svg-mirror-y``), and the camera inverse has to carry the same reflection
    or the two halves of the drawing end up in different frames: the linework
    comes back mirrored while annotations stay where the unmirrored projection
    put them. One real RCP drew all 48 of its light tags on the wrong side of
    the plan, every one of them at the exactly-right coordinates for a plan
    view that was not being drawn.
    """

    @staticmethod
    def _set_target_view(ifc, drawing, target_view):
        """Rewrite the drawing's EPset_Drawing.TargetView in place."""
        for rel in drawing.IsDefinedBy or []:
            pset = getattr(rel, "RelatingPropertyDefinition", None)
            if not (pset and pset.is_a("IfcPropertySet")
                    and pset.Name == "EPset_Drawing"):
                continue
            for prop in pset.HasProperties:
                if prop.Name == "TargetView":
                    prop.NominalValue = ifc.create_entity(
                        "IfcLabel", wrappedValue=target_view)
                    return
        raise AssertionError("fixture has no EPset_Drawing.TargetView to set")

    def _camera(self, target_view):
        import numpy as np
        from ifc_dxf.core.camera import camera_matrix_inv_col_major

        ifc = ifcopenshell.open(os.path.join(_FILES_DIR, "test_ifc_01.ifc"))
        drawing, _pset = find_drawings(ifc)[0]
        self._set_target_view(ifc, drawing, target_view)
        return np.array(camera_matrix_inv_col_major(drawing)).reshape(
            4, 4, order="F")

    def test_reflected_view_mirrors_the_camera_inverse(self):
        """Only Y is negated, and only for the reflected view."""
        import numpy as np
        from ifc_dxf.core.camera import projection_is_mirrored

        plan = self._camera("PLAN_VIEW")
        rcp = self._camera("REFLECTED_PLAN_VIEW")
        assert not projection_is_mirrored(plan)
        assert projection_is_mirrored(rcp)
        assert np.abs(np.diag([1.0, -1.0, 1.0, 1.0]) @ plan - rcp).max() < 1e-12

    def test_the_reflection_is_kept_out_of_the_plan_rotation(self):
        """plan_symbols turns block-local arc angles by cam_rot_deg, which can
        only describe a rotation, so camera_plan_rotation hands it one -- the
        reflection travels on the INSERT instead (_compute_insert)."""
        import numpy as np
        from ifc_dxf.core.camera import camera_plan_rotation

        for target_view in ("PLAN_VIEW", "REFLECTED_PLAN_VIEW"):
            cam_R, _rot = camera_plan_rotation(self._camera(target_view))
            assert np.linalg.det(cam_R) > 0, \
                f"{target_view}: cam_R still reflects, arc angles will be wrong"

    def test_a_mirrored_camera_flips_the_insert(self):
        """Mirror . Rot(a) == Rot(-a) . Mirror: the camera's reflection turns
        the angle around and flips the handedness on top of the element's own."""
        import numpy as np
        from ifc_dxf.core.dxf_template import _compute_insert

        # A placement turned 30 degrees in plan, at (2, 3).
        t = np.radians(30.0)
        wm = np.eye(4)
        wm[:2, :2] = [[np.cos(t), -np.sin(t)], [np.sin(t), np.cos(t)]]
        wm[:3, 3] = (2.0, 3.0, 0.0)
        wm_flat = list(wm.flatten(order="F"))

        plan_pos, plan_rot, plan_mirrored = _compute_insert(wm_flat, np.eye(4))
        rcp_pos, rcp_rot, rcp_mirrored = _compute_insert(
            wm_flat, np.diag([1.0, -1.0, 1.0, 1.0]))

        assert plan_pos[1] == pytest.approx(-rcp_pos[1])
        assert plan_pos[0] == pytest.approx(rcp_pos[0])
        assert plan_rot == pytest.approx(-rcp_rot)
        assert plan_mirrored is False and rcp_mirrored is True

    def _export(self, tmp_path, target_view):
        """Accurate export of the fixture under one target view.

        The accurate pipeline is the one that can disagree with itself: its
        linework comes from the serializer and its annotations from the camera
        inverse. Returns (text_position, wall_linework_bbox).
        """
        ifc = ifcopenshell.open(os.path.join(_FILES_DIR, "test_ifc_01.ifc"))
        drawing, _pset = find_drawings(ifc)[0]
        self._set_target_view(ifc, drawing, target_view)
        drawing, pset = find_drawings(ifc)[0]   # re-read with the new view
        out = str(tmp_path / f"{target_view}.dxf")
        tpl = _TEMPLATE_PATH if os.path.isfile(_TEMPLATE_PATH) else None
        export_drawing_accurate(ifc, drawing, pset, out, template_path=tpl)

        doc = ezdxf.readfile(out)
        texts = [e for e in doc.modelspace() if e.dxftype() == "TEXT"
                 and e.dxf.layer == "IfcAnnotation_Text"]
        assert texts, f"{target_view}: the fixture's TEXT annotation is missing"
        ys = [p[1] for e in doc.modelspace() if e.dxftype() == "LWPOLYLINE"
              and e.dxf.layer == "IfcWall" for p in e.get_points("xy")]
        assert ys, f"{target_view}: no wall linework to compare the text against"
        return (texts[0].dxf.insert.x, texts[0].dxf.insert.y), (min(ys), max(ys))

    def test_text_and_linework_reflect_together(self, tmp_path):
        """Both halves move, so the text keeps its place on the plan."""
        (_px, plan_text_y), (plan_lo, plan_hi) = self._export(tmp_path, "PLAN_VIEW")
        (_rx, rcp_text_y), (rcp_lo, rcp_hi) = self._export(
            tmp_path, "REFLECTED_PLAN_VIEW")

        assert rcp_lo == pytest.approx(-plan_hi, abs=1e-6), \
            "the wall linework did not reflect"
        assert rcp_hi == pytest.approx(-plan_lo, abs=1e-6)
        assert rcp_text_y == pytest.approx(-plan_text_y, abs=1e-6), \
            "the text stayed in the plan frame while the linework reflected"
        # What the reader actually sees: the gap from the text to the walls.
        assert (rcp_text_y - rcp_lo) == pytest.approx(plan_hi - plan_text_y,
                                                      abs=1e-6)


def _add_horizontal_slab(ifc, z, name, ifc_class="IfcCovering",
                         size=4.0, thickness=0.1):
    """Add a flat square plate of `ifc_class` with its underside at `z`."""
    body_ctx = next(c for c in ifc.by_type("IfcGeometricRepresentationSubContext")
                    if c.ContextIdentifier == "Body" and c.ContextType == "Model")
    storey = ifc.by_type("IfcBuildingStorey")[0]

    def pt(*c):
        return ifc.createIfcCartesianPoint([float(v) for v in c])

    def dr(*c):
        return ifc.createIfcDirection([float(v) for v in c])

    solid = ifc.createIfcExtrudedAreaSolid(
        ifc.createIfcRectangleProfileDef("AREA", name, None, size, size),
        ifc.createIfcAxis2Placement3D(pt(0, 0, 0), dr(0, 0, 1), dr(1, 0, 0)),
        dr(0.0, 0.0, 1.0), thickness,
    )
    element = ifc.create_entity(
        ifc_class, ifcopenshell.guid.new(), None, name, None, None,
        ifc.createIfcLocalPlacement(
            storey.ObjectPlacement,
            ifc.createIfcAxis2Placement3D(pt(0.0, 0.0, z), dr(0, 0, 1), dr(1, 0, 0))),
        ifc.createIfcProductDefinitionShape(
            None, None,
            [ifc.createIfcShapeRepresentation(body_ctx, "Body", "SweptSolid", [solid])]),
        None,
    )
    rel = ifc.by_type("IfcRelContainedInSpatialStructure")[0]
    rel.RelatedElements = list(rel.RelatedElements) + [element]
    return element


class TestFootprintPaintingFollowsTheCamera:
    """Which of two stacked ceilings you see depends on which way you look.

    Footprint recomposition resolves slabs/coverings/roofs with a painter's
    algorithm instead of HLR, so unlike the rest of the accurate pipeline it
    does not inherit the camera's view direction -- it has to read it. Written
    as "highest wins" it is right for a plan and backwards for a reflected
    ceiling plan, which looks up: one real RCP lost 47 of its 52 ceilings
    behind the slabs and roof above them, two of which were reported as simply
    missing.
    """

    @staticmethod
    def _stack():
        """Two overlapping coverings, one 1 m above the other.

        The file is returned and has to stay referenced for as long as the
        entities are used: on the 0.9 lane `util.placement.get_placement` goes
        through the geometry kernel, so entities whose file has been collected
        are a hard crash (access violation), not an exception. 0.8's pure-Python
        get_local_placement never notices.
        """
        ifc = ifcopenshell.open(os.path.join(_FILES_DIR, "test_ifc_01.ifc"))
        lower = _add_horizontal_slab(ifc, 2.5, "LOWER CEILING")
        upper = _add_horizontal_slab(ifc, 3.5, "UPPER CEILING")
        candidates = [(e, e.GlobalId, None) for e in (lower, upper)]
        return ifc, candidates, lower.GlobalId, upper.GlobalId

    @staticmethod
    def _camera(looking_up):
        """A zenithal camera inverse, looking down (plan) or up (RCP)."""
        import numpy as np
        return np.diag([1.0, 1.0, -1.0, 1.0]) if looking_up else np.eye(4)

    def _painted(self, looking_up):
        ifc, candidates, lower_gid, upper_gid = self._stack()
        entries, fallback = accurate_pipeline._recompose_plan_footprints(
            candidates, self._camera(looking_up), None)
        assert not fallback, "both footprints are extruded areas and must extract"
        assert ifc is not None  # keep the file alive past the call -- see _stack
        return {gid for gid, _cls, _layer, _ext, _holes in entries}, lower_gid, upper_gid

    def test_a_plan_keeps_the_higher_ceiling(self):
        """Looking down, the upper one hides the lower: unchanged behaviour."""
        painted, lower_gid, upper_gid = self._painted(looking_up=False)
        assert upper_gid in painted
        assert lower_gid not in painted, \
            "a plan should not see a ceiling under another one"

    def test_a_reflected_plan_keeps_the_lower_ceiling(self):
        """Looking up, the lower one is the one in front."""
        painted, lower_gid, upper_gid = self._painted(looking_up=True)
        assert lower_gid in painted, \
            "the RCP dropped the ceiling nearest the viewer"
        assert upper_gid not in painted, \
            "the RCP drew a ceiling hidden behind a lower one"


class TestScaleListHasNoDuplicates:
    """ACAD_SCALELIST entries are keyed A0, A1, ... with the scale's name inside.

    Deduplicating on the dictionary key therefore recognises none of the
    template's own 17 scales and adds a second copy of every one this exporter
    also knows: a real export carried 53 entries with twelve duplicate name
    pairs (two 1:1, two 1:2, ...). The same mistake made the returned
    name -> handle map miss every template scale, so a drawing whose scale the
    template already had could only find its SCALE object because the duplicate
    had just been added under its name.
    """

    @staticmethod
    def _names(doc):
        import collections
        from ifc_dxf.core.dxf_template import _scale_entries

        scale_list = doc.rootdict["ACAD_SCALELIST"]
        counts = collections.Counter()
        for key in scale_list.keys():
            obj = scale_list.get(key)
            for subclass in obj.xtags.subclasses:
                for tag in subclass:
                    if tag.code == 300:
                        counts[tag.value] += 1
        return counts, _scale_entries(scale_list)

    @pytest.mark.parametrize("human_scale", ["1:50", "1:100", "1:200"])
    def test_every_scale_is_listed_once(self, human_scale):
        doc = _annotative_dim_export(human_scale)
        counts, _by_name = self._names(doc)
        dupes = {n: c for n, c in counts.items() if c > 1}
        assert not dupes, f"ACAD_SCALELIST lists these scales twice: {dupes}"

    @pytest.mark.parametrize("human_scale", ["1:50", "1:100", "1:200"])
    def test_the_drawings_own_scale_resolves_by_name(self, human_scale):
        """What the writer looks up to make an entity annotative."""
        doc = _annotative_dim_export(human_scale)
        _counts, by_name = self._names(doc)
        assert human_scale in by_name, \
            f"{human_scale} is not resolvable by name; have {sorted(by_name)[:8]}..."
        assert doc.entitydb.get(by_name[human_scale]) is not None, \
            "the name resolves to a handle that is not in the database"

    def test_the_template_scales_are_reused_not_re_added(self):
        """The template ships 17; a metric export must not grow a second set."""
        import ezdxf

        template = ezdxf.readfile(_TEMPLATE_PATH)
        shipped, _ = self._names(template)
        exported, _ = self._names(_annotative_dim_export("1:100"))
        for name, count in shipped.items():
            assert exported[name] == 1, \
                f"template scale {name!r} appears {exported[name]}x in the export"


class TestStrayGeometryIsNotDrawn:
    """A drawing is what its camera sees.

    The SVG serializer projects whatever it is handed and nothing trims the
    result to the frame; Bonsai gets away with that because an SVG viewport
    clips at render time, and a DXF has none. Worse than the clutter, $EXTMIN /
    $EXTMAX and the saved viewport come from the drawn geometry, so a single
    stray element resizes the view for everyone who opens the file. One real
    plan had two degenerate elements (an IfcFurniture and an IfcDoor, both named
    "0", neither typed) ~1800 ft out: a 131 ft frame became 1926 ft, leaving the
    plan a sliver 3% of the window wide with its room labels piled together.
    """

    FRAME = (-10.0, 10.0, -5.0, 5.0)

    def _doc(self):
        import ezdxf

        doc = ezdxf.new(setup=True)
        msp = doc.modelspace()
        for layer in ("IfcWall", "IfcAnnotation_Text"):
            if layer not in doc.layers:
                doc.layers.add(layer)
        return doc, msp

    def test_geometry_clear_of_the_frame_goes(self):
        from ifc_dxf.core.dxf_writer import _cull_outside_the_drawing

        doc, msp = self._doc()
        inside = msp.add_lwpolyline([(0, 0), (1, 1)], dxfattribs={"layer": "IfcWall"})
        stray = msp.add_lwpolyline([(1800, 0), (1801, 1)], dxfattribs={"layer": "IfcWall"})
        assert _cull_outside_the_drawing(msp, self.FRAME) == 1
        kept = list(msp)
        assert inside in kept and stray not in kept

    def test_geometry_crossing_the_border_is_kept_whole(self):
        """Only entities that miss the frame entirely go, and nothing is
        altered -- a wall running off the edge still reads as one wall."""
        from ifc_dxf.core.dxf_writer import _cull_outside_the_drawing

        doc, msp = self._doc()
        crosser = msp.add_lwpolyline([(0, 0), (40, 0)], dxfattribs={"layer": "IfcWall"})
        assert _cull_outside_the_drawing(msp, self.FRAME) == 0
        assert list(crosser.get_points("xy")) == [(0.0, 0.0), (40.0, 0.0)]

    def test_annotations_are_never_culled(self):
        """A tag is placed for the reader, not by the geometry: one leading off
        the frame is a drafting decision, not stray linework."""
        from ifc_dxf.core.dxf_writer import _cull_outside_the_drawing

        doc, msp = self._doc()
        tag = msp.add_text("NOTE", dxfattribs={"layer": "IfcAnnotation_Text"})
        tag.set_placement((500, 500))
        assert _cull_outside_the_drawing(msp, self.FRAME) == 0
        assert tag in list(msp)

    def test_an_undeterminable_extent_is_kept(self):
        """_entity_bbox returning None means 'unknown', and nothing is dropped
        on a guess."""
        from ifc_dxf.core import dxf_writer

        doc, msp = self._doc()
        stray = msp.add_lwpolyline([(1800, 0), (1801, 1)], dxfattribs={"layer": "IfcWall"})
        original = dxf_writer._entity_bbox
        try:
            dxf_writer._entity_bbox = lambda _e: None
            assert dxf_writer._cull_outside_the_drawing(msp, self.FRAME) == 0
        finally:
            dxf_writer._entity_bbox = original
        assert stray in list(msp)

    @staticmethod
    def _add_degenerate_element(ifc, offset=400.0):
        """An element whose placement is in view but whose geometry is not.

        Frustum culling admits an element on its placement origin, so this is
        the case that reaches the writer: the real ones were an IfcFurniture and
        an IfcDoor named "0" whose geometry sat ~1800 ft from the plan. Offsetting
        the solid's own Position, rather than the placement, is what reproduces
        it -- place the element far away instead and culling drops it earlier,
        which is why an earlier version of this test could not fail.
        """
        body_ctx = next(c for c in ifc.by_type("IfcGeometricRepresentationSubContext")
                        if c.ContextIdentifier == "Body" and c.ContextType == "Model")
        storey = ifc.by_type("IfcBuildingStorey")[0]

        def pt(*c):
            return ifc.createIfcCartesianPoint([float(v) for v in c])

        def dr(*c):
            return ifc.createIfcDirection([float(v) for v in c])

        solid = ifc.createIfcExtrudedAreaSolid(
            ifc.createIfcRectangleProfileDef("AREA", "STRAY", None, 2.0, 2.0),
            # the offset lives here, not in the ObjectPlacement
            ifc.createIfcAxis2Placement3D(pt(offset, offset, 0), dr(0, 0, 1), dr(1, 0, 0)),
            dr(0.0, 0.0, 1.0), 1.0,
        )
        element = ifc.create_entity(
            "IfcFurniture", ifcopenshell.guid.new(), None, "0", None, None,
            ifc.createIfcLocalPlacement(
                storey.ObjectPlacement,
                ifc.createIfcAxis2Placement3D(pt(1.0, 1.0, 0.0), dr(0, 0, 1), dr(1, 0, 0))),
            ifc.createIfcProductDefinitionShape(
                None, None,
                [ifc.createIfcShapeRepresentation(body_ctx, "Body", "SweptSolid", [solid])]),
            None,
        )
        rel = ifc.by_type("IfcRelContainedInSpatialStructure")[0]
        rel.RelatedElements = list(rel.RelatedElements) + [element]
        return element

    def test_the_saved_view_follows_the_drawing_not_the_stray(self, tmp_path):
        """End to end: a far-off element must not resize the saved view."""
        import ezdxf

        ifc = ifcopenshell.open(os.path.join(_FILES_DIR, "test_ifc_01.ifc"))
        far = self._add_degenerate_element(ifc)
        drawing, pset = find_drawings(ifc)[0]
        out = str(tmp_path / "stray.dxf")
        tpl = _TEMPLATE_PATH if os.path.isfile(_TEMPLATE_PATH) else None
        export_drawing(ifc, drawing, pset, out, wall_mode="shapely", template_path=tpl)

        doc = ezdxf.readfile(out)
        gids = set()
        for e in doc.modelspace():
            try:
                tags = e.get_xdata("IFC_DXF")
            except Exception:
                continue
            gids.update(t.value for t in tags if t.code == 1000)
        assert far.GlobalId not in gids, "the stray element was drawn"

        extmax = doc.header["$EXTMAX"]
        assert extmax[0] < 100 and extmax[1] < 100, \
            f"the saved view still reaches the stray element: $EXTMAX {extmax}"


class TestDimensionBlocksAreNotLeftOver:
    """Every exported file carried nine dimension geometry blocks it never used.

    Both templates ship `*D` blocks for sample dimensions, and clearing the
    template modelspace orphans all of them -- one plan's DXF held 14 `*D`
    blocks for its 5 dimensions. Dead weight in every export, and confusing to
    anyone auditing the file.

    The deletion cannot lean on ezdxf: `delete_block`'s safe mode refuses every
    `*`-prefixed block outright, since a DIMENSION names its geometry block in
    group 2 rather than with an INSERT. The reference scan is the safety check,
    so these tests exist to prove it does not take a live block with it.
    """

    @staticmethod
    def _export(tmp_path, name="dims.dxf"):
        import ezdxf

        ifc = ifcopenshell.open(os.path.join(_FILES_DIR, "test_ifc_01.ifc"))
        drawing, pset = find_drawings(ifc)[0]
        out = str(tmp_path / name)
        tpl = _TEMPLATE_PATH if os.path.isfile(_TEMPLATE_PATH) else None
        export_drawing(ifc, drawing, pset, out, wall_mode="shapely", template_path=tpl)
        return ezdxf.readfile(out)

    @staticmethod
    def _blocks_and_refs(doc):
        blocks = {b.name for b in doc.blocks if b.name.startswith("*D")}
        refs = set()
        for layout_name in doc.layouts.names():
            for e in doc.layouts.get(layout_name):
                if e.dxftype() == "DIMENSION":
                    name = e.dxf.get("geometry", None)
                    if name:
                        refs.add(name)
        return blocks, refs

    def test_no_unused_dimension_block_survives(self, tmp_path):
        doc = self._export(tmp_path)
        blocks, refs = self._blocks_and_refs(doc)
        assert blocks == refs, (
            f"{len(blocks - refs)} unused dimension block(s) left in the export: "
            f"{sorted(blocks - refs)}")

    def test_every_dimension_keeps_its_geometry(self, tmp_path):
        """The point of the exercise: a dimension whose block went missing is
        the very defect that makes dimensions vanish in AutoCAD, and ezdxf's
        auditor deletes such a dimension outright."""
        from ezdxf.audit import Auditor

        doc = self._export(tmp_path)
        dims = list(doc.modelspace().query("DIMENSION"))
        assert dims, "no DIMENSION in the export"
        for dim in dims:
            name = dim.dxf.get("geometry", None)
            assert name, "DIMENSION lost its geometry block reference"
            block = doc.blocks.get(name)
            assert block is not None, f"geometry block {name} was deleted"
            assert len(list(block)) > 0, f"geometry block {name} is empty"

        auditor = Auditor(doc)
        auditor.run()
        removed = [f for f in auditor.fixes if "DIMENSION" in f.message]
        assert not removed, f"the auditor rejected a dimension: {[f.message for f in removed]}"

    def test_an_annotative_picture_block_is_not_purged(self, tmp_path):
        """An annotative dimension also names its per-scale picture block in the
        context data (group 2). A scan that missed those would delete a block
        the scale representation still points at."""
        doc = self._export(tmp_path)
        blocks, _refs = self._blocks_and_refs(doc)
        named_in_context = set()
        for obj in doc.objects:
            if "OBJECTCONTEXTDATA" not in obj.dxftype():
                continue
            for subclass in getattr(obj, "xtags").subclasses:
                for tag in subclass:
                    if (tag.code == 2 and isinstance(tag.value, str)
                            and tag.value.startswith("*D")):
                        named_in_context.add(tag.value)
        assert named_in_context, "no annotative picture block found to check"
        assert named_in_context <= blocks, \
            f"context data points at deleted block(s): {sorted(named_in_context - blocks)}"


_TABLE_PATH = os.path.join(_REPO_ROOT, "ifc_dxf", "templates", "layer_styles.csv")


class TestLayerTable:
    """One CSV says which layer an element lands on, and how that layer looks.

    Before this, the layer was always the bare IFC class and every entity
    carried an explicit colour for its drawing role, so the layer list told a
    drafter nothing and an office's own layer names were unreachable. Now
    (class, PredefinedType) maps to a layer name, that layer carries colour,
    linetype and lineweight, and entity *colour* goes BYLAYER. Lineweight and
    linetype stay on the entity so the cut still reads heavier than the view.
    """

    def test_the_shipped_table_matches_the_seed(self):
        """The CSV is generated from SEED_LAYERS, so the two must not drift."""
        from ifc_dxf.core import layer_styles

        table = layer_styles.load_table(_TABLE_PATH)
        shipped = {(r.ifc_class, r.predefined_type): (r.layer, r.color)
                   for r in table.rules}
        seeded = {(c, (t or "").upper()): (layer, color)
                  for c, t, layer, color, _lt, _lw, _n in layer_styles.SEED_LAYERS}
        assert shipped == seeded, (
            "ifc_dxf/templates/layer_styles.csv is out of step with "
            "layer_styles.SEED_LAYERS; regenerate it with write_table_template")

    def test_the_table_is_sorted_by_ifc_class(self):
        """Asked for explicitly: the file reads in class order."""
        from ifc_dxf.core import layer_styles

        classes = [r.ifc_class.lower() for r in layer_styles.load_table(_TABLE_PATH).rules]
        assert classes == sorted(classes), "rows are not in IFC class order"

    def test_layer_names_and_colours_are_unique(self):
        """Two layers sharing a colour, or two rows claiming one layer, defeat
        the point: distinct things stop being distinguishable."""
        from ifc_dxf.core import layer_styles

        rules = layer_styles.load_table(_TABLE_PATH).rules
        for field in ("layer", "color"):
            seen = {}
            for rule in rules:
                value = getattr(rule, field)
                key = (rule.ifc_class, rule.predefined_type)
                assert value not in seen, \
                    f"{key} and {seen[value]} share {field} {value!r}"
                seen[value] = key

    @pytest.mark.parametrize("text,expected", [
        ("7", 7), (" 30 ", 30), ("255", 255), ("1", 1),
        ("#4C9BE8", (76, 155, 232)), ("4c9be8", (76, 155, 232)),
        ("0", None),            # BYBLOCK: not a layer colour
        ("256", None),          # BYLAYER: nor is this
        ("-3", None), ("300", None), ("", None), ("mauve", None), (None, None),
    ])
    def test_parse_color(self, text, expected):
        from ifc_dxf.core import layer_styles

        assert layer_styles.parse_color(text) == expected

    @pytest.mark.parametrize("text,expected", [
        ("0.25", 25), ("0.13", 13), ("0.35", 35), ("0.5", 50), ("0.09", 9),
        ("0.26", 25),           # snapped to the nearest weight DXF allows
        ("", None), ("heavy", None), ("-1", None), (None, None),
    ])
    def test_parse_lineweight(self, text, expected):
        """Written in mm, stored in hundredths."""
        from ifc_dxf.core import layer_styles

        assert layer_styles.parse_lineweight(text) == expected

    def test_a_predefined_type_gets_its_own_layer(self):
        """The headline: IfcWall + MOVABLE lands on its own layer."""
        from ifc_dxf.core import layer_styles

        table = layer_styles.load_table(_TABLE_PATH)
        assert table.layer_for("IfcWall", "MOVABLE") == "A-WALL-TEMP"
        assert table.layer_for("IfcWall", "movable") == "A-WALL-TEMP", \
            "PredefinedType matching must ignore case"
        assert table.layer_for("IfcWall", None) == "IfcWall", \
            "no type falls back to the class's own row"
        assert table.layer_for("IfcWall", "SOLIDWALL") == "IfcWall", \
            "an unlisted type falls back to the class's own row"
        assert table.layer_for("IfcNotAClass", None) == "IfcNotAClass", \
            "an unlisted class keeps the bare class name"

    def test_a_typed_layer_carries_its_own_style(self):
        from ifc_dxf.core import layer_styles

        table = layer_styles.load_table(_TABLE_PATH)
        assert table.style_for("A-WALL-TEMP") == (32, "Dashed", 18)
        assert table.style_for("IfcWall") == (30, "Continuous", 25)
        assert table.style_for("IfcWall_Hatches") is None, \
            "derived layers have no row, so they keep their material colour"

    @staticmethod
    def _export(tmp_path, table_path, name=None):
        import ezdxf
        from ifc_dxf.core import layer_styles

        ifc = ifcopenshell.open(os.path.join(_FILES_DIR, "test_ifc_01.ifc"))
        drawing, pset = find_drawings(ifc)[0]
        out = str(tmp_path / (name or f"table_{bool(table_path)}.dxf"))
        tpl = _TEMPLATE_PATH if os.path.isfile(_TEMPLATE_PATH) else None
        table = layer_styles.load_table(table_path) if table_path else None
        export_drawing(ifc, drawing, pset, out, wall_mode="shapely",
                       template_path=tpl, layer_table=table,
                       layer_table_path=table_path)
        return ezdxf.readfile(out)

    def test_layers_take_the_style_the_table_gives_them(self, tmp_path):
        from ifc_dxf.core import layer_styles

        doc = self._export(tmp_path, _TABLE_PATH)
        table = layer_styles.load_table(_TABLE_PATH)
        checked = 0
        for layer in doc.layers:
            style = table.style_for(layer.dxf.name)
            if style is None:
                continue
            color, linetype, lineweight = style
            assert layer.color == color, \
                f"{layer.dxf.name} is colour {layer.color}, not {color}"
            assert layer.dxf.linetype == linetype, \
                f"{layer.dxf.name} is linetype {layer.dxf.linetype}, not {linetype}"
            assert layer.dxf.lineweight == lineweight, \
                f"{layer.dxf.name} is weight {layer.dxf.lineweight}, not {lineweight}"
            checked += 1
        assert checked >= 5, f"only {checked} table layers were in the export"

    def test_objects_are_drawn_bylayer(self, tmp_path):
        """So an object shows its layer's colour."""
        doc = self._export(tmp_path, _TABLE_PATH)
        explicit = [
            (e.dxftype(), e.dxf.layer, e.dxf.color)
            for e in doc.modelspace()
            if e.dxf.hasattr("color") and e.dxf.color not in (256, 0)
        ]
        assert not explicit, f"entities still carry their own colour: {explicit[:5]}"

    def test_the_role_still_sets_the_lineweight(self, tmp_path):
        """Colour moved to the layer; weight did not, or the cut stops reading
        heavier than the view."""
        doc = self._export(tmp_path, _TABLE_PATH)
        weights = {e.dxf.lineweight for e in doc.modelspace()
                   if e.dxf.hasattr("lineweight")}
        assert 30 in weights, f"no cut-weight linework in the export: {weights}"

    def test_without_a_table_nothing_changes(self, tmp_path):
        """Opting out keeps the bare class layers and the role colours."""
        doc = self._export(tmp_path, None)
        colors = {e.dxf.color for e in doc.modelspace() if e.dxf.hasattr("color")}
        assert colors - {256, 0}, \
            "with no table, entities should still carry their role colour"
        assert "IfcWall" in doc.layers

    def test_a_missing_table_does_not_fail_the_export(self, tmp_path):
        """A layer table is a convenience; losing it must not cost the drawing."""
        doc = self._export(tmp_path, None, name="missing.dxf")
        assert len(list(doc.modelspace())) > 0

    def test_the_occurrence_beats_its_type(self):
        """ifcopenshell's get_predefined_type considers the *type* first, so a
        wall explicitly marked MOVABLE under a SOLIDWALL type would be layered
        SOLIDWALL. For layering the more specific statement wins instead."""
        import ifcopenshell.util.element
        from ifc_dxf.core.ifc_query import predefined_type_for

        ifc = ifcopenshell.open(os.path.join(_FILES_DIR, "test_ifc_01.ifc"))
        wall = ifc.by_type("IfcWall")[0]
        wall.PredefinedType = "MOVABLE"
        assert ifcopenshell.util.element.get_predefined_type(wall) == "SOLIDWALL", \
            "fixture no longer exercises the type-vs-occurrence conflict"
        assert predefined_type_for(wall) == "MOVABLE"

    def test_an_unset_occurrence_falls_back_to_its_type(self):
        import ifcopenshell.util.element
        from ifc_dxf.core.ifc_query import predefined_type_for

        ifc = ifcopenshell.open(os.path.join(_FILES_DIR, "test_ifc_01.ifc"))
        wall = ifc.by_type("IfcWall")[0]
        wall.PredefinedType = None
        assert predefined_type_for(wall) == \
            ifcopenshell.util.element.get_predefined_type(wall)

    def test_a_mapped_element_takes_its_derived_layers_with_it(self, tmp_path):
        """A movable wall draws on A-WALL-TEMP, and its hatch on
        A-WALL-TEMP_Hatches -- the derived name follows the mapped one."""
        import ezdxf
        from ifc_dxf.core import layer_styles

        ifc = ifcopenshell.open(os.path.join(_FILES_DIR, "test_ifc_01.ifc"))
        ifc.by_type("IfcWall")[0].PredefinedType = "MOVABLE"
        drawing, pset = find_drawings(ifc)[0]
        out = str(tmp_path / "movable.dxf")
        tpl = _TEMPLATE_PATH if os.path.isfile(_TEMPLATE_PATH) else None
        table = layer_styles.load_table(_TABLE_PATH)
        export_drawing(ifc, drawing, pset, out, wall_mode="shapely",
                       template_path=tpl, layer_table=table,
                       layer_table_path=_TABLE_PATH)

        drawn = {e.dxf.layer for e in ezdxf.readfile(out).modelspace()}
        assert "A-WALL-TEMP" in drawn, f"movable wall was not remapped: {sorted(drawn)}"
        assert "A-WALL-TEMP_Hatches" in drawn, \
            f"the hatch did not follow the mapped layer: {sorted(drawn)}"
        assert "IfcWall" in drawn, "the untyped walls should stay on IfcWall"

    def test_a_blank_layer_column_means_the_class_name(self, tmp_path):
        """The convention that keeps the file readable: most rows exist only to
        style the class's own layer, so repeating the name in each of them just
        invites typos."""
        from ifc_dxf.core import layer_styles

        csv_path = tmp_path / "blank.csv"
        csv_path.write_text(
            "ifc_class,predefined_type,layer,color,linetype,lineweight,notes\n"
            "IfcWall,,,30,Continuous,0.25,\n"
            "IfcWall,MOVABLE,A-WALL-TEMP,32,Dashed,0.18,\n",
            encoding="utf-8")
        table = layer_styles.load_table(csv_path)
        assert table.layer_for("IfcWall", None) == "IfcWall"
        assert table.layer_for("IfcWall", "MOVABLE") == "A-WALL-TEMP"
        assert table.style_for("IfcWall") == (30, "Continuous", 25), \
            "a blank layer must still be styleable by its class name"

    def test_the_shipped_file_uses_the_blank_convention(self):
        """Not just supported — the generated file is written that way."""
        import csv as _csv

        spelled_out = []
        with open(_TABLE_PATH, encoding="utf-8-sig", newline="") as handle:
            for row in _csv.reader(handle):
                if not row or not row[0].strip() or row[0].startswith("#"):
                    continue
                if row[0].strip().lower() == "ifc_class":
                    continue
                if len(row) > 2 and row[2].strip() == row[0].strip():
                    spelled_out.append(row[0])
        assert not spelled_out, (
            "these rows repeat the class name in the layer column instead of "
            f"leaving it blank: {spelled_out}")

    def test_a_commented_copy_still_loads(self, tmp_path):
        """templates/readme.md tells users they may comment their own copy."""
        from ifc_dxf.core import layer_styles

        csv_path = tmp_path / "commented.csv"
        csv_path.write_text(
            "# our office layers, 2026\n"
            "ifc_class,predefined_type,layer,color,linetype,lineweight,notes\n"
            "IfcWall,,,30,Continuous,0.25,\n"
            "# everything below is provisional\n"
            "IfcWall,MOVABLE,A-WALL-TEMP,32,Dashed,0.18,\n"
            "\n"
            "IfcSlab,,,8,Continuous,0.25,\n",
            encoding="utf-8")
        table = layer_styles.load_table(csv_path)
        assert len(table) == 3, "comments or blank lines were counted as rows"
        assert table.layer_for("IfcWall", "MOVABLE") == "A-WALL-TEMP"
        assert table.layer_for("IfcSlab") == "IfcSlab"

    def test_the_shipped_file_is_plain_csv(self):
        """No commentary and no blank lines: it opens cleanly in a spreadsheet
        and reads as a diff. The documentation lives in templates/readme.md."""
        text = open(_TABLE_PATH, encoding="utf-8-sig").read()
        lines = text.splitlines()
        assert lines[0].startswith("ifc_class,"), \
            f"the first line should be the header, not {lines[0]!r}"
        assert not [l for l in lines if l.startswith("#")], "commentary left in the CSV"
        assert not [l for l in lines if not l.strip()], "blank lines left in the CSV"
