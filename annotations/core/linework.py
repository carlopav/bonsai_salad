# Bonsai Salad — annotations tool: LINEWORK curves, lines and arcs

import math

import ifcopenshell.util.element

SAME = 1e-6


def _same(a, b):
    return all(abs(p - q) <= SAME for p, q in zip(a, b))


def _distinct(points):
    verts = []
    for p in points:
        if not verts or not _same(verts[-1], p):
            verts.append(tuple(p))
    return verts


def is_closed(points):
    """True if the last point is back on the first, around at least a triangle."""
    verts = _distinct(points)
    return len(verts) > 3 and _same(verts[0], verts[-1])


def polyline(points):
    """(points, segments) of a polyline, 1-based IfcLineIndex segments; a last point back on the first closes it."""
    verts = _distinct(points)
    closed = is_closed(verts)
    if closed:
        verts.pop()
    ends = [(i, i + 1) for i in range(1, len(verts))] + ([(len(verts), 1)] if closed else [])
    return verts, [("IfcLineIndex", e) for e in ends]


def arc_center(p0, p1, p2):
    """Center of the circle through three (x, y) points; None if they are in line."""
    (ax, ay), (bx, by), (cx, cy) = p0[:2], p1[:2], p2[:2]
    chord = math.hypot(cx - ax, cy - ay)
    cross = (bx - ax) * (cy - ay) - (by - ay) * (cx - ax)
    if chord <= SAME or abs(cross) <= SAME * chord:
        return None
    d = 2 * cross
    a2, b2, c2 = ax * ax + ay * ay, bx * bx + by * by, cx * cx + cy * cy
    # Circumcenter, with the determinant written as the cross product.
    ux = (a2 * (by - cy) + b2 * (cy - ay) + c2 * (ay - by)) / d
    uy = (a2 * (cx - bx) + b2 * (ax - cx) + c2 * (bx - ax)) / d
    return ux, uy


def arc_points(p0, p1, p2, count=64):
    """(x, y) points along the arc from p0 through p1 to p2; the chord if they are in line."""
    center = arc_center(p0, p1, p2)
    if center is None:
        return [tuple(p0[:2]), tuple(p2[:2])]
    cx, cy = center
    radius = math.hypot(p0[0] - cx, p0[1] - cy)
    a0 = math.atan2(p0[1] - cy, p0[0] - cx)
    a2 = math.atan2(p2[1] - cy, p2[0] - cx)
    counterclockwise = (p1[0] - p0[0]) * (p2[1] - p0[1]) - (p1[1] - p0[1]) * (p2[0] - p0[0]) > 0
    sweep = (a2 - a0) % math.tau if counterclockwise else -((a0 - a2) % math.tau)
    return [
        (cx + radius * math.cos(a0 + sweep * i / count), cy + radius * math.sin(a0 + sweep * i / count))
        for i in range(count + 1)
    ]


def arc(p0, p1, p2):
    """(points, segments) of a three-point arc; None if the points are in line."""
    if arc_center(p0, p1, p2) is None:
        return None
    return [tuple(p) for p in (p0, p1, p2)], [("IfcArcIndex", (1, 2, 3))]


def _curve_set(element):
    for rep in element.Representation.Representations if element.Representation else []:
        for item in rep.Items:
            if item.is_a("IfcGeometricCurveSet"):
                return rep, item
    return None, None


def add_curve(ifc_file, element, points, segments, replace=False):
    """Add a polycurve (object-local points in project units) to the element's curve set,
    or make it the only one; False if the element has no curve set."""
    rep, curve_set = _curve_set(element)
    if curve_set is None:
        return False
    if rep.RepresentationType == "Annotation2D":
        point_list = ifc_file.create_entity(
            "IfcCartesianPointList2D", CoordList=[(float(p[0]), float(p[1])) for p in points]
        )
    else:
        point_list = ifc_file.create_entity(
            "IfcCartesianPointList3D", CoordList=[(float(p[0]), float(p[1]), float(p[2])) for p in points]
        )
    curve = ifc_file.create_entity(
        "IfcIndexedPolyCurve",
        Points=point_list,
        Segments=[ifc_file.create_entity(kind, index) for kind, index in segments],
    )
    old = list(curve_set.Elements)
    curve_set.Elements = [curve] if replace else old + [curve]
    if replace:
        for item in old:
            ifcopenshell.util.element.remove_deep2(ifc_file, item)
    return True


def existing_linework(group, relating_type, prefer=()):
    """A LINEWORK of the drawing group typed by `relating_type` (None: untyped): one in `prefer`, else the oldest."""
    found = sorted([
        e
        for rel in group.IsGroupedBy
        for e in rel.RelatedObjects
        if e.is_a("IfcAnnotation")
        and ifcopenshell.util.element.get_predefined_type(e) == "LINEWORK"
        and ifcopenshell.util.element.get_type(e) == relating_type
    ], key=lambda e: e.id())
    return next((e for e in prefer if e in found), found[0] if found else None)
