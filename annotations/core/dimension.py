# SPDX-FileCopyrightText: 2026 Andràs Marghescu and contributors
# SPDX-License-Identifier: GPL-3.0-or-later
# Adapted from bonsai_btk (dimension.py), https://github.com/modelllogik/bonsai-btk

"""Dimension chains: flip, and the chain built from picked points."""

import math

import ifcopenshell.util.element


def is_dimension(element):
    return bool(
        element
        and element.is_a("IfcAnnotation")
        and ifcopenshell.util.element.get_predefined_type(element) == "DIMENSION"
    )


def poly_curves(element):
    curves = []
    for rep in element.Representation.Representations if element.Representation else []:
        for item in rep.Items:
            for curve in item.Elements if item.is_a("IfcGeometricCurveSet") else [item]:
                if curve.is_a("IfcIndexedPolyCurve"):
                    curves.append(curve)
    return curves


def reverse_segments(segments, n):
    """[(type, (i, j, ...)), ...], 1-based indices -> the same chain reversed."""
    return [(kind, tuple(n + 1 - i for i in reversed(idx))) for kind, idx in reversed(segments)]


def _own_point_list(ifc_file, curve):
    """Copy the point list first if other curves share it."""
    points = curve.Points
    if len(ifc_file.get_inverse(points)) > 1:
        points = ifc_file.create_entity(points.is_a(), CoordList=points.CoordList)
        curve.Points = points
    return points


def flip(ifc_file, element):
    """Reverse every polycurve of the dimension; False if it has none to flip."""
    changed = False
    for curve in poly_curves(element):
        coords = [tuple(p) for p in curve.Points.CoordList]
        if len(coords) < 2:
            continue
        _own_point_list(ifc_file, curve).CoordList = list(reversed(coords))
        if curve.Segments:
            segments = [(s.is_a(), tuple(s.wrappedValue)) for s in curve.Segments]
            curve.Segments = [
                ifc_file.create_entity(kind, idx) for kind, idx in reverse_segments(segments, len(coords))
            ]
        changed = True
    return changed


SAME = 1e-5  # points closer than 0.01 mm are the same


def readable(direction):
    """Left to right, or bottom to top when steeper than 45° (DIN 1356)."""
    dx, dy = direction
    return (-dx, -dy) if (dx < 0 if abs(dx) >= abs(dy) else dy < 0) else (dx, dy)


def project(points, direction, through):
    """Points projected on the line through `through` along `direction`: sorted, duplicates dropped."""
    dx, dy = direction
    tx, ty = through
    ts = sorted((x - tx) * dx + (y - ty) * dy for x, y in points)
    single = []
    for t in ts:
        if not single or t - single[-1] > SAME:
            single.append(t)
    return [(tx + dx * t, ty + dy * t) for t in single]


def aligned_direction(points, at=None):
    """Along the first two distinct points, turned readable; None if they coincide."""
    x0, y0 = points[0]
    for x, y in points[1:]:
        length = math.hypot(x - x0, y - y0)
        if length > SAME:
            return readable(((x - x0) / length, (y - y0) / length))
    return None


def orthogonal_direction(points, at):
    """Horizontal when `at` lies more above/below the points than beside them, else vertical (as in CAD)."""
    xs, ys = [p[0] for p in points], [p[1] for p in points]
    beside = max(min(xs) - at[0], 0.0, at[0] - max(xs))
    above = max(min(ys) - at[1], 0.0, at[1] - max(ys))
    if beside == above:
        return (1.0, 0.0) if max(xs) - min(xs) >= max(ys) - min(ys) else (0.0, 1.0)
    return (1.0, 0.0) if above > beside else (0.0, 1.0)


def foot(point, direction, through):
    """Projection of one point on the dimension line."""
    t = (point[0] - through[0]) * direction[0] + (point[1] - through[1]) * direction[1]
    return (through[0] + direction[0] * t, through[1] + direction[1] * t)


def write_points(ifc_file, element, points):
    """Replace the chain of a new dimension with `points` (object-local, project units); False if it has no polycurve."""
    curves = poly_curves(element)
    if not curves:
        return False
    curve = curves[0]
    point_list = _own_point_list(ifc_file, curve)
    if point_list.is_a("IfcCartesianPointList2D"):
        point_list.CoordList = [(float(p[0]), float(p[1])) for p in points]
    else:
        point_list.CoordList = [(float(p[0]), float(p[1]), float(p[2])) for p in points]
    curve.Segments = None
    return True
