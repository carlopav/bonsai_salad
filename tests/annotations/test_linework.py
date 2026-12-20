import math

import ifcopenshell
import ifcopenshell.api
import pytest

from annotations.core import linework


def test_open_polyline_drops_repeated_points():
    verts, segments = linework.polyline([(0, 0, 0), (1, 0, 0), (1, 0, 0), (1, 1, 0)])
    assert verts == [(0, 0, 0), (1, 0, 0), (1, 1, 0)]
    assert segments == [("IfcLineIndex", (1, 2)), ("IfcLineIndex", (2, 3))]


def test_closed_polyline_ends_on_its_first_point():
    points = [(0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 0, 0)]
    assert linework.is_closed(points)
    verts, segments = linework.polyline(points)
    assert verts == [(0, 0, 0), (1, 0, 0), (1, 1, 0)]
    assert segments[-1] == ("IfcLineIndex", (3, 1))


def test_back_and_forth_is_not_closed():
    assert not linework.is_closed([(0, 0, 0), (1, 0, 0), (0, 0, 0)])


def test_single_point_has_no_segments():
    assert linework.polyline([(0, 0, 0), (0, 0, 0)]) == ([(0, 0, 0)], [])


def test_arc_center():
    assert linework.arc_center((1, 0), (0, 1), (-1, 0)) == pytest.approx((0, 0))
    assert linework.arc_center((3, 2), (2, 3), (1, 2)) == pytest.approx((2, 2))
    assert linework.arc_center((0, 0), (1, 0), (2, 0)) is None
    assert linework.arc_center((0, 0), (1, 1), (0, 0)) is None


@pytest.mark.parametrize("through, side", [((0, 1), 1), ((0, -1), -1)])
def test_arc_points_go_through_the_middle_point(through, side):
    points = linework.arc_points((1, 0), through, (-1, 0), count=4)
    assert points[0] == pytest.approx((1, 0)) and points[-1] == pytest.approx((-1, 0))
    assert points[2] == pytest.approx((0, side))
    assert all(math.hypot(*p) == pytest.approx(1) for p in points)


def test_arc_longer_than_half_a_circle():
    # From 0° clockwise through -90° to 90°: three quarters of a circle.
    points = linework.arc_points((1, 0), (0, -1), (0, 1), count=3)
    assert [c for p in points for c in p] == pytest.approx([1, 0, 0, -1, -1, 0, 0, 1])


def test_arc_segments():
    assert linework.arc((1, 0), (0, 1), (-1, 0)) == ([(1, 0), (0, 1), (-1, 0)], [("IfcArcIndex", (1, 2, 3))])
    assert linework.arc((0, 0), (1, 0), (2, 0)) is None


def _drawing_with_lines():
    f = ifcopenshell.file(schema="IFC4")
    group = ifcopenshell.api.run("root.create_entity", f, ifc_class="IfcGroup")
    dashed = ifcopenshell.api.run("root.create_entity", f, ifc_class="IfcTypeProduct", name="Dashed")
    dashed.ApplicableOccurrence = "IfcAnnotation/LINEWORK"

    def line(relating_type=None, object_type="LINEWORK"):
        e = ifcopenshell.api.run("root.create_entity", f, ifc_class="IfcAnnotation")
        e.ObjectType = object_type
        if relating_type:
            ifcopenshell.api.run("type.assign_type", f, related_objects=[e], relating_type=relating_type)
        ifcopenshell.api.run("group.assign_group", f, products=[e], group=group)
        return e

    return group, dashed, line


def test_existing_linework_matches_the_type():
    group, dashed, line = _drawing_with_lines()
    line(object_type="DIMENSION")
    untyped = line()
    typed = line(dashed)
    assert linework.existing_linework(group, dashed) == typed
    assert linework.existing_linework(group, None) == untyped


def test_existing_linework_prefers_the_selected_one():
    group, dashed, line = _drawing_with_lines()
    first, second = line(dashed), line(dashed)
    assert linework.existing_linework(group, dashed) == first
    assert linework.existing_linework(group, dashed, prefer=[None, second]) == second


def test_no_existing_linework_of_that_type():
    group, dashed, line = _drawing_with_lines()
    line()
    assert linework.existing_linework(group, dashed) is None


def _annotation_with_curve(f):
    e = ifcopenshell.api.run("root.create_entity", f, ifc_class="IfcAnnotation")
    ctx = f.createIfcGeometricRepresentationContext(None, "Model", 3, 1e-5, f.createIfcAxis2Placement3D(f.createIfcCartesianPoint((0.0, 0.0, 0.0))))
    old = f.createIfcIndexedPolyCurve(f.createIfcCartesianPointList2D(((0.0, 0.0), (1.0, 0.0))))
    rep = f.createIfcShapeRepresentation(ctx, "Annotation", "Annotation2D", [f.createIfcGeometricCurveSet([old])])
    e.Representation = f.createIfcProductDefinitionShape(None, None, [rep])
    return e, rep.Items[0]


def test_add_curve_replaces_the_placeholder_or_appends():
    f = ifcopenshell.file(schema="IFC4")
    e, curve_set = _annotation_with_curve(f)
    assert linework.add_curve(f, e, [(0, 0, 0), (1, 1, 0), (2, 0, 0)], [("IfcArcIndex", (1, 2, 3))], replace=True)
    (arc,) = curve_set.Elements
    assert arc.Points.CoordList == ((0.0, 0.0), (1.0, 1.0), (2.0, 0.0))
    assert arc.Segments[0].is_a("IfcArcIndex")
    assert not f.by_type("IfcCartesianPointList2D")[1:]  # the placeholder's points are gone
    assert linework.add_curve(f, e, [(0, 0, 0), (0, 3, 0)], [("IfcLineIndex", (1, 2))])
    assert len(curve_set.Elements) == 2


def test_add_curve_without_curve_set():
    f = ifcopenshell.file(schema="IFC4")
    e = ifcopenshell.api.run("root.create_entity", f, ifc_class="IfcAnnotation")
    assert not linework.add_curve(f, e, [(0, 0, 0), (1, 0, 0)], [("IfcLineIndex", (1, 2))])
