import ifcopenshell
import ifcopenshell.api.root

from annotations.core import dimension


def _dimension(f, coords, segments=None):
    element = ifcopenshell.api.root.create_entity(f, ifc_class="IfcAnnotation", predefined_type="DIMENSION")
    points = f.createIfcCartesianPointList3D(coords)
    curve = f.createIfcIndexedPolyCurve(points, segments)
    context = f.createIfcGeometricRepresentationContext(None, "Model", 3, 1e-5, f.createIfcAxis2Placement3D(f.createIfcCartesianPoint((0.0, 0.0, 0.0))))
    rep = f.createIfcShapeRepresentation(context, "Annotation", "Annotation2D", [f.createIfcGeometricCurveSet([curve])])
    element.Representation = f.createIfcProductDefinitionShape(None, None, [rep])
    return element, curve


def test_flip_reverses_points_and_segments():
    f = ifcopenshell.file(schema="IFC4")
    segments = [f.createIfcLineIndex((1, 2)), f.createIfcLineIndex((2, 3))]
    element, curve = _dimension(f, [(0.0, 0.0, 0.0), (1.0, 0.0, 0.0), (3.0, 0.0, 0.0)], segments)
    assert dimension.is_dimension(element)
    assert dimension.flip(f, element)
    assert [p[0] for p in curve.Points.CoordList] == [3.0, 1.0, 0.0]
    assert [tuple(s.wrappedValue) for s in curve.Segments] == [(1, 2), (2, 3)]


def test_shared_point_list_is_copied():
    f = ifcopenshell.file(schema="IFC4")
    element, curve = _dimension(f, [(0.0, 0.0, 0.0), (2.0, 0.0, 0.0)])
    other = f.createIfcIndexedPolyCurve(curve.Points, None)
    dimension.flip(f, element)
    assert other.Points.CoordList[0][0] == 0.0
    assert curve.Points.CoordList[0][0] == 2.0


def test_reverse_segments_with_arc():
    assert dimension.reverse_segments([("IfcLineIndex", (1, 2)), ("IfcArcIndex", (2, 3, 4))], 4) == [
        ("IfcArcIndex", (1, 2, 3)),
        ("IfcLineIndex", (3, 4)),
    ]


def test_aligned_direction_is_readable():
    assert dimension.aligned_direction([(2.0, 0.0), (0.0, 0.0)]) == (1.0, 0.0)
    assert dimension.aligned_direction([(0.0, 3.0), (0.0, 0.0)]) == (0.0, 1.0)
    assert dimension.aligned_direction([(1.0, 1.0), (1.0, 1.0)]) is None


def test_orthogonal_direction_follows_the_mouse():
    points = [(0.0, 0.0), (4.0, 1.0)]
    assert dimension.orthogonal_direction(points, (2.0, 3.0)) == (1.0, 0.0)  # above: horizontal
    assert dimension.orthogonal_direction(points, (6.0, 0.5)) == (0.0, 1.0)  # beside: vertical


def test_project_sorts_and_drops_duplicates():
    chain = dimension.project([(3.0, 0.0), (0.0, 0.0), (3.0, 2.0), (1.0, 5.0)], (1.0, 0.0), (0.0, -1.0))
    assert chain == [(0.0, -1.0), (1.0, -1.0), (3.0, -1.0)]
    assert dimension.foot((2.0, 7.0), (1.0, 0.0), (0.0, -1.0)) == (2.0, -1.0)


def test_write_points_replaces_the_chain():
    f = ifcopenshell.file(schema="IFC4")
    element, curve = _dimension(f, [(0.0, 0.0, 0.0), (1.0, 0.0, 0.0)], [f.createIfcLineIndex((1, 2))])
    assert dimension.write_points(f, element, [(0.0, 0.0, 0.0), (1.0, 0.0, 0.0), (2.5, 0.0, 0.0)])
    assert len(curve.Points.CoordList) == 3 and curve.Segments is None
