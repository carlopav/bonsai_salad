"""Shared DXF writing: _write_dxf, render_preview.

Consumes plain data structures (block defs, wall polygons, annotations, ...)
produced by either the approximate or accurate pipeline. No pipeline-specific
extraction logic lives here.
"""

import os

try:
    import shapely
    import shapely.ops
    _SHAPELY_AVAILABLE = True
except ImportError:
    _SHAPELY_AVAILABLE = False

from . import layer_styles
from .layers import (apply_role, ensure_layer, ensure_linetype, insert_layer,
                     layer_name)
from .dxf_template import (
    _make_text_styles_annotative,
    _populate_scale_list,
    _resolve_text_font,
    _fill_cartiglio,
    _apply_drawing_units,
    _select_sheet,
)
from .units import dxf_insunits, is_imperial
from .annotations import (
    _write_dimension_annotations,
    _write_text_annotations,
)
from .xdata import ensure_xdata_appid, set_ifc_xdata


# ---------------------------------------------------------------------------
# _write_dxf
# ---------------------------------------------------------------------------

def _dedup_ring(pts, tol=0.0005):
    """Drop consecutive duplicate vertices (and a wrap-around closing duplicate).

    Shapely buffer/union with mitre joins can leave coincident vertices in a
    ring; a HATCH boundary polyline with those is rejected by BricsCAD's audit
    ("Polyline Hatch boundary has duplicated vertices"). This collapses points
    within `tol` (default 0.5 mm, matching SNAP_TOL) to a clean ring.
    """
    out = []
    for x, y in pts:
        if out and abs(x - out[-1][0]) <= tol and abs(y - out[-1][1]) <= tol:
            continue
        out.append((x, y))
    # Ring endpoints are stored open here (callers pass coords[:-1]); still guard
    # against the first/last coinciding after the pass above.
    if len(out) >= 2 and abs(out[0][0] - out[-1][0]) <= tol \
            and abs(out[0][1] - out[-1][1]) <= tol:
        out.pop()
    return out


# Entities on these layers are never culled by _cull_outside_the_drawing: a tag
# or dimension is placed for the reader, not by the geometry, and one that leads
# off the frame is a drafting decision rather than stray linework.
_CULL_EXEMPT_LAYER_PREFIX = "IfcAnnotation"

# How far past the drawing frame geometry may reach before it counts as stray,
# as a fraction of the frame's larger side. The frame comes from the camera's
# own body, so content hugging the border can land marginally outside it.
_CULL_MARGIN_FRACTION = 0.02


def _apply_layer_styles(doc, msp, table, path):
    """Style the layers from the table, and hand entity colour to the layer.

    Only the colour moves to the layer: lineweight and linetype stay on the
    entity so the drawing role survives -- see core/layer_styles.
    """
    if not table:
        return
    n_layers = layer_styles.apply_to_document(doc, table, ensure_linetype)
    n_entities = layer_styles.set_entities_bylayer(msp)
    print(f"  Layers     : {n_layers} styled from "
          f"{os.path.basename(str(path))}, {n_entities} entities set BYLAYER")


def _purge_orphan_dimension_blocks(doc):
    """Delete anonymous dimension geometry blocks that nothing points at.

    Both templates ship nine ``*D`` blocks for sample dimensions they no longer
    contain, and clearing the template modelspace orphans every one of them, so
    they rode along in each exported file. Harmless but dead: the DXF of one
    plan carried 14 ``*D`` blocks for its 5 dimensions.

    A DIMENSION names its geometry block in group 2 rather than referencing it
    with an INSERT, so ezdxf cannot see those references: ``delete_block``'s
    safe mode refuses every ``*``-prefixed block outright ("maybe used without
    explicit INSERT entity") and so can never remove one. The scan below is
    therefore the safety check, which is why it has to cover every way a block
    can be named -- every layout, every block definition, and the annotative
    context data. Returns the number removed.
    """
    referenced = set()
    sources = [doc.layouts.get(name) for name in doc.layouts.names()]
    sources += list(doc.blocks)            # dimensions nested inside a block
    for source in sources:
        for entity in source:
            if entity.dxftype() != "DIMENSION":
                continue
            name = entity.dxf.get("geometry", None)
            if name:
                referenced.add(name)

    # An annotative dimension names its per-scale picture block in the context
    # data too -- see annotations._make_dim_annotative, which writes it as
    # group 2. Today that is the dimension's own geometry block, already found
    # above; reading it anyway keeps this honest if a second scale is ever
    # written, since each scale gets a picture block of its own.
    for obj in doc.objects:
        if "OBJECTCONTEXTDATA" not in obj.dxftype():
            continue
        tags = getattr(obj, "xtags", None)
        if tags is None:
            continue
        for subclass in tags.subclasses:
            for tag in subclass:
                if (tag.code == 2 and isinstance(tag.value, str)
                        and tag.value.startswith("*D")):
                    referenced.add(tag.value)

    removed = 0
    for name in [block.name for block in doc.blocks if block.name.startswith("*D")]:
        if name in referenced:
            continue
        try:
            doc.blocks.delete_block(name, safe=False)
        except Exception:
            continue
        removed += 1
    return removed


def _entity_bbox(entity):
    """Return (x_min, x_max, y_min, y_max) for one DXF entity, or None.

    ezdxf's own bbox handles every entity type including INSERT (whose block
    content reaches well past the insertion point) and HATCH. None means "could
    not be determined", and the caller keeps the entity: nothing is dropped on a
    guess.
    """
    try:
        import ezdxf.bbox

        box = ezdxf.bbox.extents([entity], fast=True)
        if not box.has_data:
            return None
        return (box.extmin.x, box.extmax.x, box.extmin.y, box.extmax.y)
    except Exception:
        return None


def _cull_outside_the_drawing(msp, frame):
    """Delete geometry whose bounding box misses the drawing's own frame.

    A drawing is what its camera sees. The SVG serializer projects whatever it
    is handed, though, and nothing trims the result to the frame -- Bonsai gets
    away with that because an SVG viewport clips at render time, and a DXF has
    no such thing. Frustum culling runs on placement origins with a geometry
    AABB rescue, so an element reaching into view is admitted whole, and a
    degenerate one is admitted on an origin that means nothing.

    The cost is not only cosmetic: $EXTMIN/$EXTMAX and the saved viewport are
    computed from the drawn geometry, so one stray element resizes the view for
    everyone who opens the file. In one real plan two degenerate elements (an
    IfcFurniture and an IfcDoor, both named "0" and neither typed) sat ~1800 ft
    out, stretching a 131 ft frame to 1926 ft: zoom-to-extents left the actual
    plan a sliver 3% of the window wide, with every room label piled together.

    Only entities that miss the frame entirely are removed, by bounding box, so
    anything crossing the border is kept whole and no geometry is altered.
    Returns the number of entities deleted.
    """
    x0, x1, y0, y1 = (float(v) for v in frame)
    margin = max(x1 - x0, y1 - y0) * _CULL_MARGIN_FRACTION
    x0, x1, y0, y1 = x0 - margin, x1 + margin, y0 - margin, y1 + margin

    doomed = []
    for entity in msp:
        if str(entity.dxf.get("layer", "")).startswith(_CULL_EXEMPT_LAYER_PREFIX):
            continue
        box = _entity_bbox(entity)
        if box is None:
            continue
        bx0, bx1, by0, by1 = box
        if bx1 < x0 or bx0 > x1 or by1 < y0 or by0 > y1:
            doomed.append(entity)

    for entity in doomed:
        msp.delete_entity(entity)
    return len(doomed)


def _set_extents_from_modelspace(doc, msp, unit_scale=1.0):
    """Recompute $EXTMIN/$EXTMAX and the saved viewport from what is drawn.

    Called after culling, so the view a CAD application opens on is the drawing
    that remains rather than the one that included the strays.
    """
    try:
        import ezdxf.bbox

        box = ezdxf.bbox.extents(msp, fast=True)
        if not box.has_data:
            return
    except Exception:
        return
    xmin, xmax = box.extmin.x, box.extmax.x
    ymin, ymax = box.extmin.y, box.extmax.y
    pad = max((xmax - xmin) * 0.05, (ymax - ymin) * 0.05, 0.5 / unit_scale)
    xmin, xmax, ymin, ymax = xmin - pad, xmax + pad, ymin - pad, ymax + pad
    doc.header["$EXTMIN"] = (xmin, ymin, 0)
    doc.header["$EXTMAX"] = (xmax, ymax, 0)
    doc.set_modelspace_vport(height=ymax - ymin,
                             center=((xmin + xmax) / 2, (ymin + ymax) / 2))


def _write_dxf(output_path, block_defs, block_order, block_inserts,
               flat_edges, wall_polys_by_key,
               annotations=None, cam_inv_np=None,
               template_path=None, scale_factor=0.01,
               drawing_name=None, drawing_identification=None,
               drawing_scale=None, footprint_polys=None,
               wall_layer_polys=None, wall_subdivision_lines=None,
               direct_entities=None, section_patch_union=None,
               unit_scale=1.0, drawing_size=None, drawing_pset=None,
               clip_frame=None, layer_table=None, layer_table_path=None):
    """Write all collected drawing data to a DXF file using ezdxf.

    When template_path is provided the document is cloned from the template
    (layers, dimstyles, layouts already configured); otherwise a minimal
    document is created with basic layer defaults.

    Layers name the IFC class; the drawing role (section/view/overhead) is
    written as an explicit style on each entity -- see core/layers.py.

    block_defs:    name -> {ifc_class, material, lines, arcs, circles, ellipses}
    block_order:   list of block names in insertion order
    block_inserts: name -> [(pos_2d, rot_deg, layer, gid, role, mirrored), ...]
    direct_entities: [{layer, role, gid, ifc_class, polylines, arcs, circles,
                   ellipses}, ...] -- world-space geometry for elements that
                   don't match a reusable type symbol, drawn straight onto
                   their IfcClass layer.
    flat_edges:    [(p0, p1, layer, role), ...]
    wall_polys_by_key: {(ifc_class, layer, material, role, z_top) ->
                   [(shapely Polygon, gid), ...]} -- `material` is None unless
                   the caller asked to fuse per material, in which case touching
                   walls of different materials stay separate groups.
    footprint_polys: [(gid, ifc_class, layer, exterior_pts, [hole_pts]), ...]
                   -- always drawn with the "view" role

    Every model-space entity that originates from IFC element(s) carries their
    identity as XDATA under appid IFC_DXF (see core/xdata.py) -- the DXF
    counterpart of Bonsai's SVG ifc:guid/class attributes. Fused wall
    outlines/hatches list every contributing GlobalId.
    annotations:   list of IfcAnnotation elements (optional, Bucket D)
    cam_inv_np:    4x4 numpy camera inverse matrix (needed for annotations)
    template_path: path to ifc_dxf_template.dxf (None -> minimal fallback)
    scale_factor:  drawing scale as a pure ratio (0.01 for 1:100, 0.02 for 1:50)
    unit_scale:    metres per drawing unit. The DXF is written in the IFC
                   project's length unit, which every coordinate above is
                   already in; sizes stated in metres here are divided by it
                   (see core/units.py).
    drawing_size:  (width, height) of the drawing's camera box in drawing
                   units, or None. With it, the template's smallest sheet
                   that holds the drawing at its scale is kept and the other
                   sheets are dropped (dxf_template._select_sheet).
    drawing_pset:  the drawing's EPset_Drawing (dimension text precision).
    """
    import ezdxf

    SNAP_TOL = 0.0005 / unit_scale  # 0.5 mm

    # Entities inside block definitions use BYBLOCK so that the INSERT entity
    # (on its layer) controls colour, linetype and lineweight.
    # color=0    -> BYBLOCK
    # linetype   -> "BYBLOCK"
    # lineweight -> -2 (BYBLOCK per DXF spec group-code 370)
    _BB = {"layer": "0", "color": 0, "linetype": "BYBLOCK", "lineweight": -2}

    imperial = is_imperial(dxf_insunits(unit_scale))
    if template_path and os.path.isfile(template_path):
        doc = ezdxf.readfile(template_path)
        msp = doc.modelspace()
        msp.delete_all_entities()
        _resolve_text_font(doc)
        _make_text_styles_annotative(doc)
        unit_factor = _apply_drawing_units(doc, unit_scale)
        if drawing_size is not None:
            # Camera box -> paper metres; paper space stays in template units.
            w_m, h_m = (d * unit_scale * scale_factor for d in drawing_size)
            sheet, fits = _select_sheet(doc, w_m, h_m, unit_factor * unit_scale)
            if sheet:
                print(f"  Sheet      : {sheet} (drawing {w_m * 1000:.0f} x "
                      f"{h_m * 1000:.0f} mm on paper"
                      f"{'' if fits else '; no sheet holds it, largest kept'})")
        doc.header["$LTSCALE"] = float(scale_factor)
        scale_handles, scale_name = _populate_scale_list(
            doc, scale_factor, drawing_scale, imperial)
        current_scale_handle = scale_handles.get(scale_name)
        _fill_cartiglio(doc, scale_factor,
                        scale_handle=current_scale_handle,
                        drawing_name=drawing_name,
                        drawing_identification=drawing_identification,
                        drawing_scale=drawing_scale,
                        unit_factor=unit_factor)
    else:
        doc = ezdxf.new("R2010")
        _apply_drawing_units(doc, unit_scale)
        msp = doc.modelspace()
        doc.header["$LTSCALE"] = float(scale_factor)
        scale_handles, scale_name = _populate_scale_list(
            doc, scale_factor, drawing_scale, imperial)
        current_scale_handle = scale_handles.get(scale_name)

    # IFC identity travels on every entity as XDATA; the appid must be
    # registered or the audit pass strips it.
    ensure_xdata_appid(doc)

    # block definitions + inserts
    for block_name in block_order:
        bd  = block_defs[block_name]
        blk = doc.blocks.new(name=block_name)
        # Store full IFC GlobalId in the block description (DXF group code 4).
        blk.block.dxf.description = bd.get("globalid", "")
        for p0, p1 in bd["lines"]:
            blk.add_line(p0, p1, dxfattribs=_BB)
        for cx, cy, r, a_s, a_e in bd["arcs"]:
            blk.add_arc((cx, cy), r, a_s, a_e, dxfattribs=_BB)
        for cx, cy, r in bd["circles"]:
            blk.add_circle((cx, cy), r, dxfattribs=_BB)
        for cx, cy, maj_x, maj_y, ratio, t1, t2 in bd.get("ellipses", []):
            blk.add_ellipse(
                center=(cx, cy, 0),
                major_axis=(maj_x, maj_y, 0),
                ratio=ratio,
                start_param=t1,
                end_param=t2,
                dxfattribs=_BB,
            )

        # A block reads its appearance from its layer only: the INSERT stays
        # BYLAYER (no explicit colour/linetype/lineweight) and the BYBLOCK
        # content follows it. A symbol whose role is not the plain view says so
        # by its layer instead -- see layers.insert_layer. The INSERT carries
        # the *instance* GlobalId as XDATA (the block description above holds
        # the shared type's GlobalId).
        for pos, rot, layer, gid, role, mirrored in block_inserts.get(block_name, []):
            layer = insert_layer(layer, role)
            ensure_layer(doc, layer, "overhead" if role == "overhead" else "class")
            attribs = {"rotation": rot, "layer": layer}
            if mirrored:
                # A flipped placement is a reflection, not a turn -- see
                # _compute_insert. yscale -1 is how a DXF INSERT says so.
                attribs["yscale"] = -1.0
            ins = msp.add_blockref(block_name, pos, dxfattribs=attribs)
            set_ifc_xdata(ins, bd.get("ifc_class"), gid)

    # Direct geometry (elements not matching a reusable type symbol): entities
    # drawn straight onto their IfcClass layer, styled by their role.
    for ent in (direct_entities or []):
        layer = ent["layer"]
        role  = ent.get("role", "view")
        gid   = ent.get("gid")
        cls   = ent.get("ifc_class")
        ensure_layer(doc, layer)
        for pts in ent.get("polylines", []):
            if len(pts) < 2:
                continue
            closed = (len(pts) >= 4
                      and abs(pts[0][0] - pts[-1][0]) < SNAP_TOL
                      and abs(pts[0][1] - pts[-1][1]) < SNAP_TOL)
            e = msp.add_lwpolyline(pts[:-1] if closed else pts,
                                   dxfattribs={"layer": layer, "closed": closed})
            apply_role(e, role)
            set_ifc_xdata(e, cls, gid)
        for cx, cy, r, a_s, a_e in ent.get("arcs", []):
            e = msp.add_arc((cx, cy), r, a_s, a_e, dxfattribs={"layer": layer})
            apply_role(e, role)
            set_ifc_xdata(e, cls, gid)
        for cx, cy, r in ent.get("circles", []):
            e = msp.add_circle((cx, cy), r, dxfattribs={"layer": layer})
            apply_role(e, role)
            set_ifc_xdata(e, cls, gid)
        for cx, cy, mx, my, ratio, t1, t2 in ent.get("ellipses", []):
            e = msp.add_ellipse(center=(cx, cy, 0), major_axis=(mx, my, 0),
                                ratio=ratio, start_param=t1, end_param=t2,
                                dxfattribs={"layer": layer})
            apply_role(e, role)
            set_ifc_xdata(e, cls, gid)

    # flat wall edges (wall_mode='flat')
    for p0, p1, layer, role in flat_edges:
        ensure_layer(doc, layer)
        e = msp.add_line(p0, p1, dxfattribs={"layer": layer})
        apply_role(e, role)

    # wall polygons (wall_mode='shapely')
    # Pre-process all wall groups into (outline_layer, hatch_layer, geoms_list).
    # Then write in two passes: hatches first (bottom of draw order), outlines on top.
    # Each geom is paired with the GlobalIds of the source polygons the union
    # fused into it (a merged run of walls legitimately lists several), so the
    # written outline/hatch entities can carry their IFC identity as XDATA.
    wall_geom_groups = []
    for (ifc_class, base_layer, _material, role, z_top), poly_gids in \
            wall_polys_by_key.items():
        if not poly_gids:
            continue
        polys = [p for p, _g in poly_gids]
        try:
            expanded = [p.buffer(SNAP_TOL, join_style=2) for p in polys]
            merged   = shapely.ops.unary_union(expanded).buffer(-SNAP_TOL, join_style=2)
        except Exception:
            merged = polys[0] if len(polys) == 1 else None
        if merged is None:
            continue
        outline_layer = layer_name(base_layer)
        hatch_layer   = layer_name(base_layer, "hatch")
        merged_polys = list(merged.geoms) if merged.geom_type == 'MultiPolygon' else [merged]
        geoms = []
        for g in merged_polys:
            gids, seen_gids = [], set()
            for p, gid in poly_gids:
                if not gid or gid in seen_gids:
                    continue
                try:
                    hit = p.intersects(g)
                except Exception:
                    hit = False
                if hit:
                    gids.append(gid)
                    seen_gids.add(gid)
            geoms.append((g, gids))
        decompose_key = (ifc_class, role, z_top)
        wall_geom_groups.append((outline_layer, hatch_layer, role, geoms, decompose_key))

    # Pinhole-void patching: HLR occasionally loses thin miter wedges at wall
    # joints, leaving small interior rings in the fused section polygons that
    # no element's output covers (unhatched slivers at corners). A hole is
    # filled only when ALL of: it is small (< 1 m2), the authored-geometry
    # union says the area is solid, and no other drawn group covers it.
    # Genuine voids (shafts, cavities between walls) fail one of the tests.
    if _SHAPELY_AVAILABLE and section_patch_union is not None and wall_geom_groups:
        # Only hatched (section) geometry counts as "covered": unhatched _View
        # outlines (e.g. a spatial zone boundary spanning the whole plan) must
        # not veto the patch.
        try:
            all_drawn = shapely.ops.unary_union(
                [g for _, _, grole, geoms, _ in wall_geom_groups
                 for g, _gids in geoms if grole == "section"])
        except Exception:
            all_drawn = None
        if all_drawn is not None:
            n_patched = 0
            for gi, (ol, hl, grole, geoms, dk) in enumerate(wall_geom_groups):
                if grole != "section":
                    continue
                new_geoms = []
                group_changed = False
                for poly, gids in geoms:
                    if poly.geom_type == 'Polygon' and poly.interiors:
                        keep = []
                        poly_changed = False
                        for ring in poly.interiors:
                            try:
                                hole = shapely.Polygon(ring)
                                if (hole.area < 1.0 / unit_scale ** 2
                                        and hole.difference(section_patch_union).area
                                        < 1e-3 / unit_scale ** 2
                                        and hole.difference(all_drawn).area > hole.area * 0.5):
                                    n_patched += 1
                                    poly_changed = True
                                    continue  # drop the ring -> fill the void
                            except Exception:
                                pass
                            keep.append(ring)
                        if poly_changed:
                            poly = shapely.Polygon(poly.exterior, keep)
                            group_changed = True
                    new_geoms.append((poly, gids))
                if group_changed:
                    wall_geom_groups[gi] = (ol, hl, grole, new_geoms, dk)
            if n_patched:
                print(f"  Hatch patch: filled {n_patched} pinhole void(s) "
                      f"confirmed solid by authored geometry")

    # Keys whose standard hatch was replaced by per-material-layer hatches (Pass 1b).
    # Elements without a material layer set (e.g. IfcColumn, or walls with no
    # IfcMaterialLayerSetUsage) are never decomposed and must keep their standard hatch.
    decomposed_keys = set()
    if wall_layer_polys:
        decomposed_keys = {
            (ifc_class, role, z_top)
            for (ifc_class, _base, _mat_name, role, z_top) in wall_layer_polys.keys()
        }

    def _write_hatch(msp, hatch_layer, ifc_class, geoms):
        """geoms: [(Polygon, gids-or-None), ...]; gids become IFC_DXF XDATA."""
        for poly, gids in geoms:
            if poly.geom_type != 'Polygon':
                continue
            exterior = _dedup_ring([(float(x), float(y)) for x, y in poly.exterior.coords[:-1]], SNAP_TOL)
            holes    = [_dedup_ring([(float(x), float(y)) for x, y in ring.coords[:-1]], SNAP_TOL)
                        for ring in poly.interiors]
            if len(exterior) < 3:
                continue
            ensure_layer(doc, hatch_layer, "hatch")
            hatch = msp.add_hatch(dxfattribs={"layer": hatch_layer, "color": 256})
            hatch.set_solid_fill(color=256)
            hatch.paths.add_polyline_path(exterior, is_closed=True, flags=1)
            for hole in holes:
                if len(hole) < 3:
                    continue
                hatch.paths.add_polyline_path(hole, is_closed=True, flags=16)
            set_ifc_xdata(hatch, ifc_class, gids)

    # Pass 1 -- hatches (drawn first -> below everything else)
    # Only groups actually decomposed into per-material-layer hatches (Pass 1b)
    # skip their standard hatch here; everything else (e.g. IfcColumn, or walls
    # without a material layer set) keeps its normal hatch.
    for outline_layer, hatch_layer, role, geoms, decompose_key in wall_geom_groups:
        if role != "section" or decompose_key in decomposed_keys:
            continue
        _write_hatch(msp, hatch_layer, decompose_key[0], geoms)

    # Pass 1b -- per-material-layer hatches (IfcWall_Hatches_Calcestruzzo, …)
    # Material names are arbitrary, so these layers are created on the fly and
    # coloured by material keyword (unless the template already declares one).
    if wall_layer_polys:
        for (ifc_class, base_layer, mat_name, role, _z_top), polys in \
                wall_layer_polys.items():
            if role != "section" or not polys:
                continue
            try:
                expanded = [p.buffer(SNAP_TOL, join_style=2) for p in polys]
                merged   = shapely.ops.unary_union(expanded).buffer(-SNAP_TOL, join_style=2)
            except Exception:
                merged = polys[0] if len(polys) == 1 else None
            if merged is None:
                continue
            hatch_layer = layer_name(base_layer, "hatch", material=mat_name)
            ensure_layer(doc, hatch_layer, "hatch", material=mat_name)
            # Material-layer strips carry no per-element gid (a strip may span
            # several fused walls) -- no XDATA on these.
            geoms = [(g, None) for g in
                     (merged.geoms if merged.geom_type == 'MultiPolygon' else [merged])]
            _write_hatch(msp, hatch_layer, ifc_class, geoms)

    # Pass 1c -- material-layer subdivision lines (fixed layer, styled by template)
    if wall_subdivision_lines:
        for line in wall_subdivision_lines:
            pts = [(float(x), float(y)) for x, y in line.coords]
            if len(pts) >= 2:
                msp.add_lwpolyline(pts, dxfattribs={"layer": "IfcWall_LayersSubdivision"})

    # Pass 2 -- outlines (drawn last -> on top of hatches)
    for outline_layer, hatch_layer, role, geoms, decompose_key in wall_geom_groups:
        ensure_layer(doc, outline_layer)
        for poly, gids in geoms:
            if poly.geom_type != 'Polygon':
                continue
            exterior = _dedup_ring([(float(x), float(y)) for x, y in poly.exterior.coords[:-1]], SNAP_TOL)
            holes    = [_dedup_ring([(float(x), float(y)) for x, y in ring.coords[:-1]], SNAP_TOL)
                        for ring in poly.interiors]
            if len(exterior) < 3:
                continue
            e = msp.add_lwpolyline(exterior,
                                   dxfattribs={"closed": True, "layer": outline_layer})
            apply_role(e, role)
            set_ifc_xdata(e, decompose_key[0], gids)
            for hole in holes:
                if len(hole) < 3:
                    continue
                e = msp.add_lwpolyline(hole,
                                       dxfattribs={"closed": True, "layer": outline_layer})
                apply_role(e, role)
                set_ifc_xdata(e, decompose_key[0], gids)

    # Footprint polygons: closed LWPOLYLINE entities grouped per element.
    # An element may contribute several entries (disjoint HLR loops), all
    # sharing its gid -- collect them into one GROUP per element.
    if footprint_polys:
        entities_by_gid = {}
        for gid, ifc_class, layer, exterior, holes in footprint_polys:
            entities = entities_by_gid.setdefault(gid, [])
            ensure_layer(doc, layer)
            e = msp.add_lwpolyline(exterior, dxfattribs={"closed": True, "layer": layer})
            apply_role(e, "view")
            set_ifc_xdata(e, ifc_class, gid)
            entities.append(e)
            for hole in holes:
                e = msp.add_lwpolyline(hole, dxfattribs={"closed": True, "layer": layer})
                apply_role(e, "view")
                set_ifc_xdata(e, ifc_class, gid)
                entities.append(e)
        # The full GlobalId: GUIDs minted together often share their first
        # characters, so a prefix is not a unique name.
        for gid, entities in entities_by_gid.items():
            doc.groups.new(f"fp_{gid}").extend(entities)

    # zoom extents
    xs, ys = [], []
    for _, _, _, geoms, _ in wall_geom_groups:
        for poly, _gids in geoms:
            if poly.geom_type == 'Polygon':
                xs.extend(x for x, y in poly.exterior.coords)
                ys.extend(y for x, y in poly.exterior.coords)
    for inserts in block_inserts.values():
        for pos, _rot, _layer, _gid, _role, _mirrored in inserts:
            xs.append(float(pos[0])); ys.append(float(pos[1]))
    for _gid, _cls, _layer, exterior, _holes in (footprint_polys or []):
        xs.extend(p[0] for p in exterior)
        ys.extend(p[1] for p in exterior)
    for ent in (direct_entities or []):
        for pts in ent.get("polylines", []):
            xs.extend(p[0] for p in pts); ys.extend(p[1] for p in pts)
        for cx, cy, r, _a_s, _a_e in ent.get("arcs", []):
            xs.extend((cx - r, cx + r)); ys.extend((cy - r, cy + r))
        for cx, cy, r in ent.get("circles", []):
            xs.extend((cx - r, cx + r)); ys.extend((cy - r, cy + r))
        for cx, cy, _mx, _my, _ratio, _t1, _t2 in ent.get("ellipses", []):
            xs.append(cx); ys.append(cy)
    if xs and ys:
        pad = max((max(xs) - min(xs)) * 0.05, (max(ys) - min(ys)) * 0.05,
                  0.5 / unit_scale)
        xmin, xmax = min(xs) - pad, max(xs) + pad
        ymin, ymax = min(ys) - pad, max(ys) + pad
        doc.header["$EXTMIN"] = (xmin, ymin, 0)
        doc.header["$EXTMAX"] = (xmax, ymax, 0)
        cx, cy = (xmin + xmax) / 2, (ymin + ymax) / 2
        doc.set_modelspace_vport(height=ymax - ymin, center=(cx, cy))

    # Bucket D: annotations
    if annotations and cam_inv_np is not None:
        _write_dimension_annotations(msp, doc, annotations, cam_inv_np, scale_factor,
                                     current_scale_handle, unit_scale, drawing_pset)
        _write_text_annotations(msp, doc, annotations, cam_inv_np, scale_factor,
                                current_scale_handle, unit_scale)

    # Layer styling, from the user's own table -- see core/layer_styles. After
    # every bucket, so per-material hatch layers (named only once their
    # geometry is in) are styled too.
    if layer_table:
        _apply_layer_styles(doc, msp, layer_table, layer_table_path)

    # Stray geometry past the drawing frame, and the blown-out saved view that
    # comes with it -- see _cull_outside_the_drawing.
    if clip_frame is not None:
        n_culled = _cull_outside_the_drawing(msp, clip_frame)
        if n_culled:
            print(f"  Clipped    : {n_culled} entities outside the drawing frame")
        _set_extents_from_modelspace(doc, msp, unit_scale)

    # Clearing the template modelspace (delete_all_entities) leaves the sample
    # entities' OBJECTS-section satellites -- AcDbContextDataManager /
    # ACDB_ANNOTATIONSCALES dicts, per-scale context data, the SUN object --
    # orphaned with dangling owner handles; later steps can orphan more. ezdxf's
    # Auditor purges these cleanly (BricsCAD's audit otherwise flags/repairs
    # them). Our own generated content is well-formed and survives the audit.
    doc.audit()

    # After the audit, not before: the template's cleared sample dimension
    # leaves its annotative context data behind, and that still names the
    # picture block, so the block looks referenced until the audit purges it.
    _purge_orphan_dimension_blocks(doc)

    doc.saveas(output_path)


# ---------------------------------------------------------------------------
# render_preview (optional)
# ---------------------------------------------------------------------------

def render_preview(dxf_path):
    """Render the DXF to a PNG using ezdxf + matplotlib (optional)."""
    try:
        import ezdxf
        from ezdxf.addons.drawing import RenderContext, Frontend
        from ezdxf.addons.drawing.matplotlib import MatplotlibBackend
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
    except ImportError as e:
        print(f"  (preview skipped -- {e})")
        return

    try:
        from ezdxf.addons.drawing.config import Configuration, BackgroundPolicy
        preview_path = dxf_path.replace(".dxf", "_preview.png")
        pdf_path     = dxf_path.replace(".dxf", ".pdf")
        doc = ezdxf.readfile(dxf_path)
        fig = plt.figure(figsize=(20, 16))
        ax  = fig.add_axes([0, 0, 1, 1])
        ax.set_facecolor("white")
        ctx = RenderContext(doc)
        out = MatplotlibBackend(ax)
        cfg = Configuration.defaults()
        cfg = cfg.with_changes(background_policy=BackgroundPolicy.WHITE)
        Frontend(ctx, out, config=cfg).draw_layout(doc.modelspace(), finalize=True)
        fig.savefig(preview_path, dpi=150, bbox_inches="tight",
                    facecolor="white")
        fig.savefig(pdf_path, bbox_inches="tight", facecolor="white")
        plt.close(fig)
        print(f"  Preview    : {preview_path}")
        print(f"  PDF        : {pdf_path}")
    except Exception as exc:
        print(f"  (preview failed: {exc})")
