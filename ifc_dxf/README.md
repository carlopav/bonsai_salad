# ifc_dxf: DXF Generation

Export an IFC drawing view to DXF with maximum structural and geometric fidelity.

[NOTES.md](NOTES.md) collects what was not obvious about projection, IFC
annotations and the serializer — symptom first. Add to it in the same commit
that fixes the thing.

**Upstream-merge principle:** this work is aimed at being merged upstream into
Bonsai. Therefore ifc_dxf must not reimplement what Bonsai already provides:
whenever `bonsai.tool` is importable, its functions are reused directly (e.g.
`tool.Drawing.get_drawing_elements` for element selection); pure-ifcopenshell
reimplementations exist only as *standalone shims* (headless use without bpy)
and are throwaway code at merge time. Before writing new logic, check whether
`tool.Drawing` / `ifcopenshell.util` already has it.
Two independent extraction pipelines (`ifc_dxf/core/approximate/`, `ifc_dxf/core/accurate/`)
share the same DXF writer, template handling, materials classification and
annotation writer (`ifc_dxf/core/dxf_writer.py`, `dxf_template.py`, `materials.py`,
`annotations.py`). No OCC Python bindings are required for either pipeline —
Accurate uses ifcopenshell's own native HLR serializer.

| Pipeline | Status | Approach |
|----------|--------|----------|
| **A — Approximate** | ✓ implemented | IFC-native traversal: 2D reprs as BLOCK/INSERT, sections via Shapely profile extraction |
| **B — Accurate** | ✓ v2 (HLR oracle) | One global OCC/HLR scene pass (`ifcopenshell.geom.serializers.svg`, Bonsai's exact config) — global occlusion + visibility oracle |

**Convergence plan (decided lug 2026):** the two-pipeline split is temporary.
Accurate keeps being developed until it reaches feature parity with Approximate
(overhead fills, slab/covering/roof footprints, material-layer decomposition —
see roadmap items 9/11/12). Then the pipelines merge into a single one where
the section-cut extractor is a strategy — HLR (default, Bonsai's own engine) or
Shapely profile projection — and Approximate stops existing as a separate
pipeline: its extractor survives as the fallback strategy (it already powers
below-cut view walls, which HLR structurally cannot produce, and remains the
second opinion when HLR misbehaves on a model). `wall_mode="flat"` will be
dropped in the merge.

### Command line

The core has no Blender dependency, so drawings can be exported headless. Run
from the repository root (needs `ifcopenshell`, `ezdxf`, `shapely`, `numpy`):

```
python -m ifc_dxf model.ifc --list                      # drawings in the file
python -m ifc_dxf model.ifc                             # every drawing -> <ifc dir>/drawings/
python -m ifc_dxf model.ifc -d "MY STOREY PLAN" -o plan.dxf
python -m ifc_dxf model.ifc --pipeline approximate --audit
```

`-d` takes a drawing's Name or GlobalId and can be repeated; `-h` lists every
option. Outside Blender, element selection takes the pure-ifcopenshell fallback
path (see *Element selection according to the view limits*), so the result can
differ slightly from the in-Blender export.

---

## Shared Reference

### IFC Compatibility

- Works with all IFC versions supported by IfcOpenShell.
- Available `RepresentationContext` values are retrieved at runtime; no version hardcoding.

### RepresentationIdentifier (IFC4)

Each `IfcShapeRepresentation` has a `RepresentationIdentifier` field:

| Identifier | Type | Pipeline A handling |
|---|---|---|
| `Body` | 3D solid / swept solid / BRep | Bucket B (Shapely profile) or Bucket C |
| `FootPrint` | 2D plan projection | **Bucket A** |
| `Axis` | Axis or centre line | **Bucket A** (beams, columns) |
| `Profile` | 3D cross-section | Bucket B (if extrusion ‖ camera) |
| `Annotation` | 2D annotations | **Bucket D** |
| `Reference` / `Surface` / `Box` / `CoG` / `Clearance` / `Lighting` | — | Ignored / Bucket C |

**Selection priority for plan view** (descending):
1. `Plan / Body / PLAN_VIEW` → Bucket A
2. `Plan / Body / MODEL_VIEW` → Bucket A
3. `Model / Body / PLAN_VIEW` → Bucket A
4. `Model / Body / MODEL_VIEW` → Bucket A
5. `FootPrint / PLAN_VIEW` → Bucket A
6. No 2D representation → Bucket B or C

### Sub-context: TargetView

```
IfcGeometricRepresentationContext   (ContextType = "Model" | "Plan")
  └─ IfcGeometricRepresentationSubContext
         ├─ ContextIdentifier  →  "Body", "FootPrint", "Axis", …
         └─ TargetView         →  IfcGeometricProjectionEnum
```

| TargetView | Description |
|---|---|
| `PLAN_VIEW` | Plan view (from above) |
| `REFLECTED_PLAN_VIEW` | Reflected ceiling plan |
| `SECTION_VIEW` | Vertical section |
| `ELEVATION_VIEW` | External elevation |
| `MODEL_VIEW` | Generic 3D / axonometric |
| `GRAPH_VIEW` | Schematic / axis |

### DXF Coordinate System

- Real size 1:1 **in the IFC project's own length unit** (`core/units.py`):
  `$INSUNITS` follows it (6 metres, 4 millimetres, 2 feet, 1 inches, ...) and
  `$MEASUREMENT` is 0 for imperial units, 1 otherwise. Every coordinate read
  from IFC data is already in that unit; what ifcopenshell's geometry engine
  returns (HLR output, tessellated fallbacks, opening and camera bodies) is in
  metres and is divided by the unit scale where it meets them, as are the
  sizes the code states in metres (paper heights, snap tolerances). The
  template's model-space sizes -- text-style paper heights, dimension-style
  lengths, the viewport's view height -- are converted from its own
  `$INSUNITS`; paper space is left untouched. Before this (set 2026) a FOOT
  project exported its placements, symbols and annotations in feet but its HLR
  cuts and camera box in metres, under a metre header. Locked by
  `TestProjectUnits`.
- Camera centre → drawing origin (0, 0). Y increases upward.
- `$LTSCALE`: numeric scale factor (e.g. 0.01 for 1:100). Read from `EPset_Drawing.Scale` (format `"1/100"`).

### DXF Template

`ifc_dxf_template_metric.dxf` (maintained in BricsCAD):
- 33 layers: one per IFC class an authoring tool creates today, plus the six
  fixed ones (`0`, `Defpoints`, `Annotation_noplot`, `IfcAnnotation_Dimension`,
  `IfcAnnotation_Text`, `IfcWall_LayersSubdivision`). Deprecated classes
  (`IfcWallStandardCase`, `IfcFurnishingElement` — still declared in IFC4X3,
  superseded in practice) are left to runtime creation, so a legacy IFC2X3 file
  still exports correctly. Hatch layers are **not** declared: they are created
  when a hatch is actually written, so a drawing that cuts nothing carries no
  empty fill layers.
- `layers.ensure_layer` creates only what is missing and never restyles a
  declared layer: a template — ours or a customised one — always wins.
- Annotative text styles (paper heights — see below), dimstyle `dimensions_metric_m`.
- A1 layout with 1:100 viewport and title block (cartiglio): `{{Identification}}`, `{{Name}}`, `{{scale}}`, `{{date}}`.
- Annotation scale in viewport via XREC `ASDK_XREC_ANNOTATION_SCALE_INFO`.

At export: `ezdxf.readfile()` + `msp.delete_all_entities()`. `_fill_cartiglio()` updates title block fields, viewport height/centre, and annotation scale XREC.

Current annotation scale written to `AcDbVariableDictionary → DictionaryVariables("CANNOSCALE", "1:100")`, not to `$CANNOSCALE` (ignored by BricsCAD/AutoCAD).

The scale list (`ACAD_SCALELIST`) uses `SCALE`/`AcDbScale` entities (group codes 300/140/141/290) not natively supported by ezdxf; workaround via `new_entity("SCALE")` + manual subclass setup.

The current annotation scale is always the drawing's own, named by its
`HumanScale` (`1:100`, `3/8"=1'-0"`); an entry is added when the list lacks
it. Before (set 2026) the list held only fixed metric ratios, so a 1:32
drawing set CANNOSCALE to a scale the list did not have and no text or
dimension got its annotative scale data. Imperial drawings also get the US
architectural and engineering scales.

### Imperial template and sheet selection

`ifc_dxf_template_imperial.dxf` is generated from the metric template by
`templates/build_imperial_template.py` (re-running it overwrites hand edits):
the same layers, blocks and text styles converted to feet, a
`dimensions_imperial` style (architectural units, "." decimal point,
architectural ticks) that the export prefers over `dimensions_metric_m`, and
one layout per US sheet -- 11x17, 18x24, 24x36, 30x42, 36x48 in -- each with a
drawing viewport and a title block carrying the same placeholders. Its paper
space is in feet, plotted at 12 in per unit (the metric one: metres, 1000 mm).

With no template given, the export takes the bundled one for the project's
unit system (`dxf_template.default_template`; in Blender, an empty template
path or the pre-filled metric default counts as "none given"). Any template
may hold several sheets: the export keeps the smallest whose drawing viewport
holds the drawing at its scale -- Bonsai's paper size, the camera box times
the scale -- drops the others, and sizes the viewport from the scale
(`view_height = viewport height / scale`), so templates need no fixed
baseline scale (`dxf_template._select_sheet`). A drawing no sheet holds gets
the largest, with a note in the log.

Feet and inch projects get their dimension text written out, formatted as
Bonsai's SVG writes it (a port of the imperial branch of Bonsai's
`helper.format_distance`: `3' - 0`, `3' - 7 1/2"`, precision from
`EPset_Drawing.ImperialPrecision`, `BBIM_Dimension` `SuppressZeroInches` and
`CustomUnit`), because ezdxf bakes the dimension picture itself and cannot
format architectural units. Metric projects keep `<>`, formatted by the
template's dimension style.

### Layer Naming and drawing roles

Two orthogonal dimensions (`core/layers.py`), deliberately kept apart:

- **the layer says what an entity is** — one layer per IFC class, so freezing a
  layer hides a class;
- **the entity style says how it prints** — the drawing *role*, written
  explicitly on the entity (colour, linetype, lineweight), not BYLAYER.

| role | colour | linetype | lineweight | what lands there |
|---|---|---|---|---|
| `section` | 7 | Continuous | 0.30 | cut loops (HLR or authored profile) |
| `view` | 1 | Continuous | 0.09 | viewed linework, footprints |
| `overhead` | 2 | Dashed | 0.09 | elements above the cut plane |

#### The layer table (`templates/layer_styles.csv`)

One editable CSV answers two questions, keyed on the IFC class and its
PredefinedType: **which layer** an element lands on, and **how that layer
looks**. See [`core/layer_styles.py`](core/layer_styles.py).

```csv
ifc_class,predefined_type,layer,color,linetype,lineweight,notes
IfcWall,,,30,Continuous,0.25,
IfcWall,MOVABLE,A-WALL-TEMP,32,Dashed,0.18,demountable partitions
IfcSlab,ROOF,A-ROOF,231,Continuous,0.25,
```

- `ifc_class` — required. `predefined_type` blank is the class's default row;
  a row with a type is used only by elements of that type and beats the blank
  row. A class with no row keeps the bare class name as its layer.
- `layer` — your office's convention: `A-WALL-TEMP`, `S-COLS`, anything.
  **Leave it blank and the layer is named after the IFC class**, which is why
  most rows in the bundled file have nothing in this column — they exist only
  to style the class's own layer, and repeating the name invites typos.
- `color` — ACI 1–255, or hex RGB such as `#4C9BE8`. `0` (BYBLOCK) and `256`
  (BYLAYER) are rejected: a layer cannot carry either.
- `linetype` — `Continuous`, `Dashed`, or any linetype the template defines.
- `lineweight` — **millimetres**, snapped to the nearest weight DXF allows.
  Blank leaves the layer's existing weight alone.

Rows are sorted by IFC class, each class's typed rows under its default row.
The bundled file seeds 49 layers with distinct colours and is meant to be
overwritten — a legible starting point, not a standard. It is generated from
`layer_styles.SEED_LAYERS`, and tests fail if the two drift or if the sort
order breaks.

The file itself is plain CSV with no commentary;
[`templates/readme.md`](templates/readme.md) documents both it and the DXF
templates.

**What the layer owns, and what it does not.** Entities are written with their
colour BYLAYER, so an object shows its layer's colour. Lineweight and linetype
stay *on the entity* for the drawing role — cut heavy, viewed light, overhead
dashed — because all three roles share one layer and a plan is unreadable
without a heavy cut line. So the table's linetype and lineweight are the
layer's own defaults: what block symbols, hatches and annotations draw with,
those being BYLAYER already.

**Derived layers follow the mapped name** — a movable wall draws on
`A-WALL-TEMP` and its hatch on `A-WALL-TEMP_Hatches` — but keep their own
styling, so hatch colour still comes from the material. Give one a row of its
own to override that.

**Which PredefinedType counts.** The occurrence's own value wins when it says
something; otherwise the type's, via `ifcopenshell.util.element.get_predefined_type`.
That helper alone considers the *type* first, which would layer a wall
explicitly marked MOVABLE under a SOLIDWALL type as SOLIDWALL — see
`ifc_query.predefined_type_for`.

Pick a different file in the DXF Export panel, or pass `--layer-table FILE`.
Untick **Use Layer Table** (or pass `--no-layer-table`) to go back to bare
class layers and the per-role entity colours above.

**BLOCKs are the exception: they are always BYLAYER.** A symbol placed as an
INSERT carries *no* explicit colour, linetype or lineweight — its content stays
BYBLOCK and the INSERT reads everything from its layer. A symbol whose role is
not the plain view therefore says so through its layer instead
(`layers.insert_layer`): an overhead filling goes to `<Class>_Overhead`,
created at runtime with the overhead style. Locked by `test_blocks_are_bylayer`.

| Type | Layer | Example |
|---|---|---|
| Any element geometry | IFC class name | `IfcDoor`, `IfcWall` |
| Overhead symbol (INSERT) | `<Class>_Overhead` | `IfcWindow_Overhead` |
| Hatch fill | `<Class>_Hatches` | `IfcWall_Hatches` |
| Per-material hatch | `<Class>_Hatches_<Material>` | `IfcWall_Hatches_Calcestruzzo` |
| Material-layer boundaries | fixed | `IfcWall_LayersSubdivision` |
| Geometry inside BLOCKs | `"0"` with BYBLOCK | inherits the INSERT's layer |

Encoding both dimensions in the layer name (the old `IfcWall_Section` /
`IfcWall_View` scheme) required the cartesian product of classes × roles in the
template; every combination the template missed produced entities on an
undeclared layer, drawn with CAD defaults — no error anywhere, just no style.
Locked by `test_every_used_layer_is_declared`.

Trade-off accepted: freezing a layer now switches off a **class**, not a role.
"Every cut line" is a QSELECT by colour, or a filter on the IFC XDATA below.

### IFC identity as XDATA (appid `IFC_DXF`)

Every model-space entity that originates from IFC element(s) carries their
identity as XDATA — the DXF counterpart of Bonsai's SVG semantic attributes
(`ifc:guid` + class on every `<g>`). Selecting any entity in CAD recovers the
originating element(s); enables round-tripping, hyperlinks, external tools.

```
1001  IFC_DXF
1000  <IfcClass>      e.g. "IfcWall"
1000  <GlobalId>      one per contributing element -- fused wall
1000  <GlobalId>      outlines/hatches legitimately list several
```

Coverage (`core/xdata.py`, applied in `dxf_writer.py` + `annotations.py`):
INSERTs carry the *instance* GlobalId (the shared type's GlobalId stays in the
BLOCK description, group code 4); direct-drawn geometry, footprint LWPOLYLINEs
and fused wall outlines/HATCHes carry their element GUID(s) — for fused groups
each merged polygon lists every source element whose polygon intersects it;
DIMENSION/TEXT/tag-INSERT entities carry the `IfcAnnotation`'s GlobalId (the
tag's assigned product stays recoverable in IFC via `IfcRelAssignsToProduct`).
Per-material-layer hatches carry none (a strip may span several fused walls).
The appid is registered in the APPID table at export (ezdxf's Auditor strips
XDATA under unregistered appids). Locked by
`test_entities_carry_ifc_xdata`.

---

## Pipeline A — Approximate

No OCC / HLR. Geometry quality depends on what the IFC file provides.
Ifc semantics is taken into account to decide how to process elements.

---

### View specific rules for IfcElements

#### Plan View

The active drawing is an `IfcAnnotation` with `EPset_Drawing`. Its camera defines an orthographic frustum looking down at a horizontal cut plane at height `cut_z`. All geometry is projected to the drawing's 2D space via the camera inverse matrix.

Custom Section or viewed: IfcWall IfcWallStandardCase, IfcColumn
Only 2D representation: IfcWindow, IfcFurniture, IfcSanitaryTerminal.

#### Sections
To be implemented

#### Elevations
To be implemented

#### Details
To be implemented

#### Schedules
To be implemented

---

### Element selection according to the view limits

**Primary path (inside Blender):** `get_elements` delegates to Bonsai's own `tool.Drawing.get_drawing_elements(drawing)` whenever Bonsai is importable, its loaded file is the *same object* passed to the exporter, and the drawing has a Blender camera object. This reuses Bonsai's exact selection semantics: full Blender `bound_box` AABB vs camera box culling (`is_in_camera_view`), `Include`/`Exclude` handling including the `filter_structure` JSON form (via `tool.Search`), and aggregate re-addition — so DXF and SVG exports agree on what is in view. Bonsai re-adds the drawing's own annotations to the set (its SVG pipeline draws them inline); we strip them since annotations are handled separately as Bucket D.

**Fallback path (standalone, no bpy/Bonsai):** pure-ifcopenshell reproduction of the same pipeline. `Include`/`Exclude` go through `ifcopenshell.util.selector.filter_elements` exactly as in Bonsai, which needs ifcopenshell 0.8.1+: earlier builds start a filter group without a class (`"EPset_Status"."Status" = "OTHER"`) empty instead of from every product, so such a group silently matches nothing and those elements stay in the export. The export prints a warning when the selector behaves that way (`_selector_starts_classless_groups`, set 2026). A world-space bounding box `(x_min, x_max, y_min, y_max, z_min, z_max)` is derived from the camera body geometry (`IfcCsgSolid` / `IfcExtrudedAreaSolid`) transformed by the camera's `ObjectPlacement`. Each element's `ObjectPlacement` origin is tested against this box. Elements outside are excluded.

**Two-pass culling (fallback path):** pass 1 is the cheap `ObjectPlacement`-origin test (`element_in_frustum`); elements whose origin falls outside are not discarded but re-tested in pass 2 with a real world-AABB overlap check from tessellated body geometry (`filter_elements_in_frustum` → `_aabb_overlap_pass`, one batched multicore `ifcopenshell.geom.iterator` run over only the failed candidates). This keeps long walls/slabs/beams whose placement origin lies outside the view but whose body extends into it. Elements the iterator yields no shape for stay excluded. The export log reports how many elements the AABB pass rescued.

**Overhead fill re-addition:** windows/doors that fill openings entirely above `cut_z` are excluded by frustum culling (`z_max = cut_z` for the camera box) but must appear as overhead elements. In `export_drawing`, before `classify_elements` is called, walls/columns are inspected for openings with `z_min_opening > cut_z`; any filling elements not already in the element list are re-added.

---

### Geometry extraction (buckets)

Each element is routed to the highest applicable bucket:

```
element
  ├─ has 2D plan representation? ──────────────────── Bucket A
  ├─ is a section class (IfcWall, …)? ─────────────── Bucket B
  └─ neither ──────────────────────────────────────── Bucket C
```

Annotations (`IfcAnnotation` children of the drawing group) are processed separately as Bucket D.

#### Bucket A — Native 2D Representation

**Condition:** a plan repr (`Plan/Body/PLAN_VIEW` or equivalent) exists on the element or its IFC type (see priority table in Shared Reference).

**Geometry extraction:** direct IFC tree traversal (`IfcMappedItem`, `IfcCompositeCurve`, `IfcTrimmedCurve`, `IfcIndexedPolyCurve`, …). Fallback to `ifcopenshell.geom.create_shape` with `use-world-coords=False` when direct traversal yields nothing.

**Exact curve mapping** (not tessellated):

| IFC curve | DXF entity |
|---|---|
| `IfcPolyline`, `IfcIndexedPolyCurve` (LineIndex) | `LINE` |
| `IfcIndexedPolyCurve` (ArcIndex) | `ARC` |
| `IfcTrimmedCurve` (IfcCircle) | `ARC` or `CIRCLE` |
| `IfcTrimmedCurve` (IfcEllipse, equal axes) | `ARC` |
| `IfcTrimmedCurve` (IfcEllipse, unequal axes) | `ELLIPSE` |
| `IfcCircle` | `CIRCLE` |

**Tessellated meshes (`IfcPolygonalFaceSet`):** only *crease edges* retained — naked edges (1 adjacent face) and shared edges with dihedral angle > `MESH_CREASE_ANGLE_DEG` (15°). Prevents triangle flooding for terrain (`IfcGeographicElement[TERRAIN]`).

**Bonsai bug note:** door arcs exported as `IfcEllipse` instead of `IfcCircle`. Workaround in `_trimmed_ellipse_spec`. Upstream PR pending.

#### Bucket B — Section from 3D

**Condition:** element class is in `_SECTION_CLASSES` (`IfcWall`, `IfcWallStandardCase`, `IfcColumn`; future: `IfcStairFlight`).

> `IfcSlab`/`IfcCovering`/`IfcRoof` use a footprint path in Bucket A, not Bucket B.

**Algorithm:**
1. Extract 2D profile from `IfcExtrudedAreaSolid` (`IfcArbitraryClosedProfileDef`, `IfcRectangleProfileDef`).
2. Project to drawing space.
3. Subtract `IfcOpeningElement` footprints.
4. Group polygons by `(ifc_class, material)`.
5. Shapely union with 0.5 mm snap tolerance.

**Boolean clipping:** `IfcBooleanClippingResult` chains are fully walked. Each clipping operand is applied as a 2D Shapely difference after projecting to camera space:
- `IfcPolygonalBoundedHalfSpace` → boundary polygon projected and subtracted.
- `IfcHalfSpaceSolid` → half-plane rectangle constructed from plane origin + normal.

Only clipping planes whose normal is perpendicular to the view axis (`|normal_cam.z| ≤ 0.1`) are processed; tilted planes are skipped (2D approximation is only valid for vertical planes).

**Limitation:** vertical extrusion only. Does not handle BRep or non-vertical elements.

#### Bucket C — No geometry

Elements with no usable representation. Counted in the export log, not drawn.

Future: wireframe fallback from projected 3D Body.

---

### Visibility rules in exported drawing

**Slab occlusion:** before assigning a Bucket A element, check whether it is hidden under a floor slab. For each `IfcSlab` / `IfcCovering(FLOOR)` with `Z_top ≤ cut_z`: if the element's XY origin falls inside the slab footprint and `z_element < z_top`, the element is sent to Bucket C.

**Section vs View (Bucket B):** a section-class element whose Z range straddles `cut_z` is *cut* → `section` role (thick line + hatch). An element entirely below `cut_z` is *viewed* → `view` role (thin line, no hatch). Both draw on the element's class layer.

**Overhead fill (Bucket A):** windows/doors re-added after culling (see Element selection) take the `overhead` role (dashed), to indicate they are above the cut plane.

---

### DXF export rules

#### Bucket A output — three paths

**1. Shared BLOCK + INSERT** — geometry comes from the IFC type:
- `from_type=True` (repr found in type's `RepresentationMaps`), or
- `is_mapped_repr=True` (element's own repr consists entirely of `IfcMappedItem` delegating to the type).

Multiple instances of the same type share one BLOCK named `{TypeName}_{TypeGlobalId[:8]}`.

**2. Footprint LWPOLYLINE + GROUP** — `IfcSlab`, `IfcCovering`, `IfcRoof` with instance-specific geometry. Profile extracted from `IfcExtrudedAreaSolid` (through `IfcBooleanResult` chain), projected to drawing space, written as closed `LWPOLYLINE`. Each element gets a GROUP `fp_{GlobalId}` (the full GlobalId: GUIDs minted together share prefixes, and an 8-character one collided on a real model); interior rings produce additional LWPOLYLINEs in the same GROUP. Scoped to these classes to avoid capturing the Body solid of doors/windows that also contain `IfcExtrudedAreaSolid`.

**3. Unique BLOCK + INSERT** — all other elements with instance-specific geometry: one BLOCK per instance, named `{IfcClass}_{GlobalId[:8]}`. Preserves exact arcs and circles from the 2D plan symbol.

**Key rule:** `GlobalId` as block identifier, never `Name` (non-unique).

#### BLOCK geometry rules

Entities on layer `"0"`, `color=0` (BYBLOCK), `linetype="BYBLOCK"`, `lineweight=-2` (BYBLOCK). The INSERT entity controls all appearance properties.

#### INSERT placement

- **Position:** world-space origin of `ObjectPlacement` projected via `cam_inv_np`.
- **Rotation:** angle (degrees CCW) of the element's local X axis in world XY — computed in world space, not camera space. The BLOCK geometry already has `R_cam` baked in; reapplying it in camera space would double-rotate.

#### Bucket B output

Closed `LWPOLYLINE` on `<Class>`, in the `section` or `view` role. Solid `HATCH` → `<Class>_Hatches` (sectioned elements only).

#### Annotations (Bucket D)

**Discovery:** match the drawing's `GlobalId` in `RelatedObjects` of every `IfcRelAssignsToGroup` whose group has `ObjectType='DRAWING'`. The drawing `IfcAnnotation` is itself a member of its group. Match by GUID — group `Name` may differ from drawing `Name`.

```python
drawing_guid = drawing.GlobalId
for rel in ifc.by_type("IfcRelAssignsToGroup"):
    group = rel.RelatingGroup
    if not (group.is_a("IfcGroup") and getattr(group, "ObjectType", None) == "DRAWING"):
        continue
    if not any(getattr(obj, "GlobalId", None) == drawing_guid for obj in rel.RelatedObjects):
        continue
    for obj in rel.RelatedObjects:
        if obj.is_a("IfcAnnotation") and obj.id() != drawing.id():
            annotations.append(obj)
```

**D1 — DIMENSION:** `IfcGeometricCurveSet → IfcIndexedPolyCurve → IfcCartesianPointList2D`. Endpoints projected → DXF `DIMENSION` with `distance=0`. Dimstyle `dimensions_metric_m`; parameters in paper-space metres (`paper_mm * 0.001`); `dimscale = 1 / scale_factor`. Each entity receives `AcadAnnotative` XDATA for BricsCAD/AutoCAD annotative scaling.

**D2 — TEXT:**

| CSS Style | Paper (mm) | Model-space at 1:100 |
|---|---|---|
| `title` | 7.0 | 0.70 m |
| `header` | 5.0 | 0.50 m |
| `large` | 3.5 | 0.35 m |
| `regular` | 2.5 | 0.25 m |
| `small` | 1.8 | 0.18 m |

`txt_height = paper_mm * 0.001 / scale_factor / unit_scale` (drawing units), written on the entity as the
model height, the way BricsCAD itself writes annotative text.

**A fixed-height text style must be annotative.** The template's styles carry the
*paper* height (`regular` = 0.0025 m = 2.5 mm), which the CAD multiplies by the
annotation scale only for an annotative style. A plain style's fixed height is
taken literally: it overrides the entity's height and makes `DIMTXT` ignored, so
every text and dimension collapsed to 1/100 of its size (paper height read as
model metres) the moment it was edited in BricsCAD. Annotative is not a `STYLE`
group code but an `XRECORD` named `AcadAnnotative` in the style's extension
dictionary, carrying the same `AnnotativeData` payload as the per-entity XDATA;
`_make_text_styles_annotative` adds it at export to every fixed-height style, so
a customised template gets it too.

Corollary: `DIMTXT` never applies while `dimtxsty` points at a fixed-height style
— dimension text is 1.8 mm (style `DIMENSION`), not the dimstyle's 2.0 mm.

Two sub-cases, both `ObjectType == "TEXT"`, distinguished by whether the annotation
has an `IfcTypeProduct` (`IsTypedBy` → `IfcRelDefinesByType`):

- **Plain/untyped** (free-standing notes): each `IfcTextLiteralWithExtent` in the
  element's own `Representation` becomes one DXF `TEXT` entity, positioned at the
  literal's own local `Placement` (not just the annotation origin — needed once
  an annotation carries more than one literal). Gets a single annotative-scale
  representation via `_make_text_annotative()`.

  The `ACDB_TEXTOBJECTCONTEXTDATA_CLASS` object — not the `TEXT` entity — is what
  BricsCAD actually draws, so its insertion point (10), alignment point (11) and
  rotation (**50, in degrees**, like every other angle in a DXF file) must repeat
  the entity's own. Written in radians, a text turned 90° came out at 1.57° in
  BricsCAD while the entity said 90.

- **Typed tags** (space tags, and any other Bonsai "tag" built from a library
  type — door tags, level tags, ...): Bonsai shares the tag's text-literal
  layout from the type's `RepresentationMaps` (same mechanism as door/window
  plan symbols sharing a type's Body geometry), and the *stored* `Literal`
  string keeps Bonsai's unresolved template syntax forever — `{{Name}}`,
  `` `` `round({{Qto_SpaceBaseQuantities.NetFloorArea}}, 0.01)` `` `` — resolving
  it live against the tag's assigned product every time Bonsai renders an SVG
  (`tool.Drawing.replace_text_literal_variables`, never baked back into the IFC).
  Mapped onto DXF as a **shared BLOCK with one ATTDEF per text literal** (default
  text = the raw template, position/`halign`/`valign` from the literal's own
  `Placement`/`BoxAlignment`) plus **one INSERT+ATTRIB per instance**, with each
  ATTRIB holding that instance's resolved value. One BLOCK per `IfcTypeProduct`,
  reused across every tagged instance (`get_type_block_name`, same helper Bucket A
  plan symbols use). The instance → product link (e.g. which `IfcSpace` a tag
  belongs to) comes from `IfcRelAssignsToProduct` (`HasAssignments`), matching
  Bonsai's `bpy.ops.bim.edit_assigned_product` — not geometric proximity or naming.
  Template resolution reuses `ifcopenshell.util.selector.get_element_value()` /
  `.format()`, the same standard (non-Bonsai-specific) functions Bonsai itself calls.

**D3 — Other (future):** symbols, hatches, Bonsai SVG markers.

---

## Pipeline B — Accurate (OCC/HLR)

Hybrid: a true HLR section cut only for classes that need one (`IfcWall`,
`IfcWallStandardCase`, `IfcColumn` — same set as Pipeline A's `_SECTION_CLASSES`);
everything else (doors, windows, furniture, sanitary fixtures, ...) reuses
Pipeline A's Bucket A logic verbatim — native 2D plan representation, shared
BLOCK per `IfcTypeObject` — via the shared `plan_symbols.place_plan_symbol()`.

**Why hybrid (v1), and the disproven "projection bug":** v1 believed the HLR
serializer's `class="projection"` group placed paths at wrong coordinates and
that below-cut elements produced nothing. **Both findings were artifacts of our
serializer configuration** (empirically disproven lug 2026 on a real model):
with our manual `addDrawing(pos, view_dir, ref_dir)` call, below-cut elements
indeed produce nothing — but with **Bonsai's own configuration** the projection
group is emitted at exactly the right coordinates (verified to the cm against
camera-space element origins). Bonsai's config differs in that it never calls
`addDrawing`: it sets `setElevationRefGuid(drawing.GlobalId)` and **writes the
camera annotation element itself into the serializer**, letting it derive the
drawing plane from IFC; plus `setSubtractionSettings(ALWAYS)`,
`setUsePrefiltering(True)`, `setUnifyInputs(True)`, `setSegmentProjection(True)`,
`setProfileThreshold(10000)` (see `setup_serialiser` in Bonsai's
`drawing/operator.py`). Output classes with this config: section geometry in
`<g class="{IfcClass}">`, below-cut visible geometry in
`<g class="projection {IfcClass}">`, both per-guid.

**Global HLR occlusion (verified):** when the occluding slabs/coverings are
written into the same serializer scene, `finalize()` runs hidden-line removal
globally — ground-floor elements under a first-floor slab produce **zero
output** (verified: wall + furniture fully suppressed with 32 occluders in the
scene; identical elements produce correct projection paths without them). This
is exactly where Bonsai's SVG plan "hides" the storey below: not selection
(Blender AABB culling includes everything in the camera box), not a slab
heuristic — pure HLR. The Blender viewport hides those elements the same way
any opaque render does (z-buffer), also not via selection.

**v2 — HLR as visibility oracle (IMPLEMENTED lug 2026):** the *whole* drawing
element set + camera element is written in one serializer run with Bonsai's
config (`_setup_serialiser` mirrors Bonsai's method 1:1); per-guid output is
consumed as: (a) elements with **no output** are hidden → skipped entirely
(replaces the `_is_occluded_by_slab` heuristic, with exact void/double-height
handling); (b) **priority 1 — authored 2D representation** (`_has_2d_plan_repr`:
Plan context, or FootPrint/Axis — the Model/Body/MODEL_VIEW fallback rows
deliberately do *not* qualify, they match any 3D body): shared BLOCK/INSERT
plan symbol, gated by the oracle (any output → INSERT the full block, CAD
convention for partially visible symbols); (c) **priority 2 — output-driven,
no class whitelist**: whatever HLR reports per element — section loops → the
`section` role, fused + hatched (walls, columns, but equally cut slabs,
beams, stairs, coverings, building-element parts, proxies), closed projection
loops minus the section area → `view` polygons, open segments → chained
polylines, also `view` — correct partial occlusion for free; (d) **view
profile** (styling only, `_VIEW_PROFILE`): in plan-family views the *viewed*
closed loops of slabs/coverings/roofs become footprint LWPOLYLINE GROUPs
(roadmap item 12); elements outside the hatchable set (spatial elements,
furnishing) are never hatched — their cut loops draw as unhatched outlines.
The paper-frame →
camera affine is *computed* from the camera body's local extents
(`camera.camera_body_local_extents`), not calibrated; with
`f = 1000·scale·unit_scale` svg units per project unit:
`x_cam = x_svg/f + x_min_local`,
`y_cam = y_max_local − y_svg/f`.

**Wall fusion grouping (ago 2026):** section polygons are fused per
`(class, material, role, z_top)` and `material` is **None by default** — every
touching wall fuses with every other wall, every slab with every slab, whatever
they are made of, which is how a plan reads. `z_top` still separates viewed
outlines so polygons from different storeys never weld together. The
`fuse_by_material` option (UI: *Fuse by Material*) restores per-material groups,
and then keys on the element's **whole material assignment**
(`get_material_key`: the layer/profile *set*, a single material by name) — not
its first material. Keying by the first material silently fused unrelated wall
types that happened to start with the same lining: verified on a real model,
WAL390-Divisorio Garage and WAL330-Muri esterni garage both start with
'Controparete in cartongesso' and merged, while the same type mirrored would
not have. Locked by `TestMaterialFusionKey`.

**Spaces and zones never take part in the visibility pass (ago 2026):**
`IfcSpace` / `IfcSpatialZone` are analytical volumes, not fabric. Written into
the HLR scene they behave as opaque solids and hide everything they contain —
verified on a real plan (2T-Fontane, drawing `0GBxUdA8nE5BbFy9k81SHQ`): eight
zones hid **59 of 84 furniture and all 13 sanitary terminals**, and removing
them from the pass took the elements with visible output from 255 to 333. They
are therefore excluded from the serializer entirely (`_is_space_volume`),
neither occluding nor occluded, and drawn straight from their authored
footprint as a plain boundary polyline on a **no-plot** layer — mesh silhouette
(`_projected_mesh_outline`) when the footprint cannot be read (BReps,
`IfcPolygonalFaceSet`). `IfcSite` stays in the pass: its solid is real terrain.
Bonsai's own `get_drawing_elements` drops `IfcSpace` but not `IfcSpatialZone`.

**Hatch conventions (decided lug 2026, extended ago 2026):** section hatch is
gated by the IFC schema's fabric-vs-contents taxonomy (`_is_hatchable`:
`IfcBuildingElement` / IFC4X3 `IfcBuiltElement`) — furniture, sanitary
terminals, appliances, transport and spatial elements can never hatch, cut or
not. Three classes sit outside that branch and are listed explicitly, because
here the drafting convention decides and not the schema:
`IfcBuildingElementPart` (so cut wall layers hatch individually),
`IfcGeographicElement` and `IfcSite` (a cut through terrain *is* hatched). On
top of that the plan profile's `no_hatch` set (stairs, stair flights, ramps,
ramp flights, railings) draws conventionally-unhatched fabric as linework in
plans; future SECTION/ELEVATION profiles will hatch them normally.

Caveat on terrain: the writer only emits **solid** fills
(`set_solid_fill`), so a cut through the ground comes out as a flat tint in the
hatch layer's colour, not a soil pattern. Pattern support is a separate change.

**Linework cleaning (decided lug 2026 — conservative by policy):** polygonal
HLR stays (segmented arcs accepted, incl. elevations); the quality issue is
dense mesh tessellation. Four passes:
1. **Edge classification, serializer-side** (the only linework filter since ago 2026,
   IfcOpenShell PR #8608 / issue #3668 — roadmap item 15): `_setup_serialiser`
   sets the six `svg-*` keys on the geometry settings *before* constructing the
   serializer (the constructor reads them), in Bonsai's own order. **The values
   are per drawing, not ours to choose:** exactly like Bonsai's
   `setup_serialiser`, `_edge_classification_settings` reads them from the
   drawing's `EPset_Drawing` (`UseEdgeClassification`, `RenderCreases`,
   `ValleyAngleMinDegrees`, `RenderSharp`, `RidgeAngleMinDegrees`,
   `RenderFlush`) and falls back to Bonsai's property defaults (off, creases
   and sharp on, valley 12°, ridge 45°, flush not emitted) when a key is
   absent — so the same drawing exports to DXF and to SVG with identical
   linework, and toggling the camera's *Use Edge Classification* moves both.
   The serializer then classifies each projection edge **pre-HLR, on the solid
   with real faces**, into `boundary`/`outline`/`sharp`/`crease`/`flush`, and
   emits the classes the drawing asked for (`flush` omitted by default). The
   pipeline draws that output as it comes: **whatever the serializer emits is
   what the drawing wants**, so a drawing that turns `RenderFlush` on gets its
   flush edges, tessellation included. The class is written on the individual `<path>` (not on the
   `<g>`, so Bonsai's `merge_linework_and_add_metadata` cannot clobber it);
   `_parse_hlr_svg` reads it per path — one `d` can hold several subpaths, all
   inheriting their path's class — and carries it through `rec["lines"]` as
   `(pts, edge_class)` down to the writer's `direct_entities["edge_class"]`.
   Segments are chained per class, never across classes. Only the projection
   linework is classified; cut-plane edges are unaffected.
   *Next step (not done):* map edge class → lineweight (outline/boundary
   thicker, sharp/crease thinner). That is a fourth axis on top of the three
   drawing roles, so it needs its own decision about how the two combine —
   today every edge class draws in the plain `view` role.
   When classification is off — the drawing opts out, or the ifcopenshell build
   predates #3668 and the `gs.set` calls raise — the HLR linework arrives
   unclassified and unfiltered, and is drawn as such. The export log says which
   of the two happened, with the per-class segment counts.
   *Removed (ago 2026):* the Python-side **crease mask**
   (`_build_keep_edge_masks` + `_filter_lines_by_mask`), a second multicore
   geometry pass that rebuilt 3D face adjacency to drop smooth-tessellation
   segments the serializer had no dihedral filter for. It was a workaround for
   a missing upstream feature, and a second source of truth about the drawing's
   linework next to the IFC — deleted outright rather than kept as a fallback:
   filtering belongs to the serializer, configured by the drawing's own pset.
2. **Buried-in-the-cut removal** (ago 2026): a wall crossing the cut plane
   reports a section loop *and* a projection of the same prism, so both
   describe one rectangle — the section is drawn fused and hatched, the
   projection would double it unfused. Everything the hatched cut area covers
   is dropped: an element's own duplicate first
   (`_drop_lines_covered_by_section`), then, once every cut is known, whatever
   sits under *another* element's cut — HLR segments (`from_hlr` only, so
   authored symbols keep every stroke: a door leaf legitimately runs inside its
   wall), viewed polygons, footprint outlines and footprint *hole* rings (a
   hole punched by a cut is already outlined by that cut; a stairwell void
   keeps its ring). The tolerance matches the writer's 0.5 mm fusion snap —
   0.005 mm on paper at 1:100. On a real 1:100 plan: 932 pieces dropped,
   `IfcWall` entities 260 → 144, `IfcColumn` 42 → 15, model space 844 → 673.
   Locked by `test_view_linework_is_not_buried_under_a_hatched_cut`.
3. Same-layer exact segment **dedup** (`seen_segments` in `_chain_lines`):
   HLR emits a shared edge once per element showing it (BricsCAD OVERKILL
   flagged those); cross-layer duplicates are kept deliberately.
4. **Paper-scale culling/simplify** in `_chain_lines`: whole polylines
   smaller than 0.15 mm on paper are culled; Douglas-Peucker removes vertices
   within 0.05 mm paper. Both below plot resolution, so no renderable
   geometry can be lost — when in doubt, keep everything.

**Footprint recomposition (lug 2026) — "HLR decides visibility, authored
geometry decides shape":** coplanar horizontal surfaces z-fight inside HLR (a
flooring covering flush with its slab suppresses BOTH elements' boundary
edges — verified: a slab kept 7 of 31 boundary segments purely because of the
coincident covering), and what survives is fragmented segments. For
slabs/coverings/roofs in plan views the visibility problem is really 2.5D, so
`_recompose_plan_footprints` solves it exactly instead: each oracle-visible
element's authored footprint (`_slab_footprint_world`) minus every footprint
above it (painter's algorithm, z_top descending, finish-over-structure on
coplanar ties via `_FOOTPRINT_PRIORITY`) minus the section-hatch areas. One
clean closed outline per element (GROUP-mapped), no duplicate fragments — on a
real 1:100 plan this replaced ~500 fragmented HLR segments with 37 closed
footprints (−25% total polylines). Elements without an extractable authored
footprint (BReps) keep their HLR output.

**Pinhole-void hatch patching (lug 2026):** HLR occasionally loses thin miter
wedges at wall joints (coincident boolean clip planes between connected
walls), leaving small interior rings in the fused section hatch that *no*
element's output covers — an unhatched sliver at the corner (verified on a
real model: the wedge belonged to a wall per its authored profile+clips, but
appeared in no HLR section loop; Bonsai's SVG, same engine, shows the same
pinhole). Fix in `_write_dxf(section_patch_union=...)`: the accurate pipeline
passes the union of authored section profiles (`
_extract_wall_polygon_with_openings`, the approximate pipeline's machinery) as
a correctness oracle, and the writer fills fused-group holes only when ALL of:
hole < 1 m², authored union says the area is solid, and no other *hatched*
group covers it. Genuine voids (shafts, cavities) fail a test and are kept.

**Serializer output kinds (hard-won detail):** the serializer emits *closed
loops* (section outlines, full silhouettes) **and *open 2-point segments*** —
`setSegmentProjection(True)` splits all viewed-geometry linework into
individual segments, and objects above `setProfileThreshold` are emitted as
wireframe. A parser that keeps only closed loops silently discards every
viewed element (v2.0 shipped with exactly this bug: no viewed walls, no
terrain, no below-cut stairs in the DXF, all misclassified as "hidden" by the
oracle). Open segments are re-chained by shared endpoints
(`plan_symbols._chain_segments`) into polylines — a viewed wall's four edges
merge back into one closed outline.

**Known issue -- non-deterministic scene (set 2026):** identical runs of the
HLR scene do not always agree. On a real plan (Restaurant_E_Washington, 1046
elements written) the result was either 525 elements with visible output
(~400 s) or 462 (~80 s), the short run hiding 41 furniture, 6 doors and 5
columns that are plainly in view. It happened single-threaded as well as with
Bonsai's multicore iterator, so thread count is not the cause; the cause is not
found yet. Bonsai's SVG export uses the same serializer configuration and is
presumably exposed too. Until fixed, check the export log's "with visible
output" count when a plan looks thin. Every short run so far was on
ifcopenshell 0.8.0 (about 5 of 9 runs); after upgrading to 0.8.5, five
consecutive runs all came out complete and identical -- suggestive, not yet
proof that the upgrade fixed it.

### HLR section cut (Wall / WallStandardCase / Column, cut by the plane)

Elements are first split into **cut** (Z range straddles `cut_z`, real HLR
section) vs **view** (entirely below `cut_z`, see next section) using the same
`_wall_z_range` test as Pipeline A's `classify_elements`.

For cut elements: calls `ifcopenshell.geom.serializers.svg`, the native C++
serializer built on OpenCASCADE's HLRBRep engine — the same engine Bonsai's own
SVG export uses. No separate OCC Python bindings needed, it ships in the
standard ifcopenshell wheel.

**Camera setup:** `SvgSerializer.addDrawing(pos, view_dir, ref_dir, name, True)`.
`ref_dir` must be the drawing placement's local **+X** axis, not +Y — empirically
verified: passing local Y rotates the HLR output 90° relative to the rest of the
pipeline (Pipeline A's camera-space projection). With local X, HLR path
coordinates match Pipeline A's to float precision, no further transform needed.
`pos`/`view_dir`/`ref_dir` are plain `(x, y, z)` tuples — the SWIG binding accepts
them directly in place of `gp_Pnt`/`gp_Dir`. See `camera.camera_pos_dir_ref()`.

**Pipeline:** `addDrawing` → iterate elements via `ifcopenshell.geom.iterator` →
`serialiser.write(elem)` per element → `finalize()` → `buf.get_value()` returns
an SVG XML string directly (no file I/O). Parsed with `xml.etree.ElementTree`.

**Output structure:** one `<g class="section" ifc:plane="...">` wrapping the
whole drawing. Inside it, `<g id="product-{guid}-body" class="{IfcClass}"
ifc:guid="...">` gives a clean per-element HLR outline. Each `<path d="...">`
may contain several `M`-delimited closed loops; each loop is built directly
into a Shapely `Polygon` (HLR closes loops back to their start point, so no
extra work is needed) and grouped into the same `wall_polys_by_key` structure
Pipeline A uses, keyed by `(ifc_class, material, "section", None)`.
`_write_dxf` then Shapely-unions (fuses adjacent/overlapping wall outlines at
corners and T-junctions) and hatches them exactly like Pipeline A — no
Accurate-specific fusion/hatch code was needed, only feeding HLR polygons
through the existing shared machinery.

The `class="projection"` catch-all (see above) is counted and dropped, not drawn.

### View walls/columns (below the cut plane, not sliced)

HLR's single `addDrawing` pass only returns geometry actually sliced by the
cut plane (empirically verified: an isolated below-cut element produces
nothing at all). Rather than build a second HLR configuration for this, view
elements reuse Pipeline A's `_extract_wall_polygon_with_openings` Shapely
profile projection directly (from the shared `core/geometry.py`) —
for a simple vertical wall/column prism this gives the exact same silhouette a
true top-down HLR projection would, so it's not a loss of accuracy for the
common case. Grouped into `wall_polys_by_key` under the `view` role,
keyed additionally by `z_max` (rounded) like Pipeline A, so polygons from
different floor levels never fuse together.

### Native 2D plan symbol (everything else)

Same code as Pipeline A's Bucket A, factored out into `plan_symbols.place_plan_symbol()`
(shared module, used by both pipelines): `find_plan_repr` looks up the
element's or its type's Plan/Body representation, `curves._extract_local_curves`
extracts exact arcs/circles/ellipses (factored into `curves.py` for this
reuse), one BLOCK is shared across instances of the
same `IfcTypeObject`.

**v1 limitations (by design, to revisit):**
- No material-layer hatch decomposition (`IfcMaterialLayerSet` strips) for HLR/
  view walls yet — Pipeline A's `export_material_layers` option isn't wired up
  here; HLR/view walls currently only get the standard single-material hatch.
- No overhead-fill re-addition (Pipeline A re-adds windows/doors whose opening
  is entirely above the cut plane, marked `_Overhead`); Pipeline B's shared
  `get_elements()` call doesn't perform this step yet, so such elements are
  currently missing from the accurate export.
- ~~`IfcSlab`/`IfcCovering`/`IfcRoof` footprint extraction isn't ported to
  Pipeline B~~ — FATTO (lug 2026, v2): these classes now draw their HLR loops
  as footprint LWPOLYLINE groups (occlusion-correct, unlike Pipeline A's
  profile extraction).
- ~~Root cause of the `class="projection"` mispositioning is still undiagnosed~~
  — disproven lug 2026: it was our serializer configuration (manual `addDrawing`
  instead of Bonsai's `setElevationRefGuid` + camera-element write). See "Why
  hybrid (v1)" above; v1 code still drops the projection group until the v2
  oracle work lands.

---

## TODO / Roadmap

**Pipeline A:**
1. Add `IfcStairFlight` to Bucket B section path.
2. Report elements with deep boolean chains (> threshold) during export.
3. ~~Frustum culling AABB fallback: test full geometry bounding box when origin
   test fails~~ — FATTO (lug 2026), two ways: inside Blender, Bonsai's own
   `tool.Drawing.get_drawing_elements` (Blender bound_box AABB culling) is
   reused; standalone, `filter_elements_in_frustum` adds a batched
   geometry-AABB second pass for origin-outside elements.
4. Material-agnostic wall fusion option (`unary_union` regardless of material).
5. Bucket D — D3: symbols, markers, hatches.
6. More IFC test fixtures (rotated walls, overhead elements, text annotations, sections, different scales).

**Pipeline B:**
7. ~~Hatches + fusion for section-cut walls/columns (feed HLR polygons through
   Pipeline A's wall_polys_by_key -> shared Shapely union + hatch)~~ — FATTO (lug 2026)
8. ~~Below-cut "view" geometry (elements not crossing the cut plane)~~ — FATTO (lug 2026),
   via Pipeline A's Shapely profile projection, not a second HLR pass
9. Material-layer hatch decomposition (`IfcMaterialLayerSet` strips) for HLR/view walls.
10. ~~Diagnose the `class="projection"` mispositioning~~ — FATTO (lug 2026):
    no serializer bug; our `addDrawing` config was the cause. ~~HLR visibility
    oracle~~ — FATTO (lug 2026): implemented as Pipeline B v2, see the
    "v2 — HLR as visibility oracle" section above.
11. Overhead-fill re-addition, matching Pipeline A.
12. ~~`IfcSlab`/`IfcCovering`/`IfcRoof` footprint extraction, matching
    Pipeline A~~ — FATTO (lug 2026, v2): via HLR loops → footprint LWPOLYLINE
    groups.
13. ~~Naming convention for dxf blocks: ClassNameSenzaIfc_TypeNameSenzaIfc_GuidLast8Chars
    for example: FurnitureType_Bigtablewithchairs_851asdas~~ — FATTO (lug 2026),
    via `make_block_name` in `core/ifc_query.py` (type-based and per-instance blocks)
14. Template-based space tag: se il template DXF contiene già un blocco con nome corrispondente al tipo esportato da Bonsai e attributi coincidenti con i {{}}, usare quello invece di generarlo — si parte aggiungendo il blocco al template


**Upstream:**
13. PR ezdxf: native `SCALE`/`AcDbScale` entity type (group codes 300/140/141/290).
14. PR Bonsai: fix door arc exported as `IfcEllipse` instead of `IfcCircle`.
15. ~~PR IfcOpenShell: expose a crease/dihedral angle on the SVG serializer
    (OCC's `HLRBRep_PolyAlgo` has the parameter internally; no setter in the
    SWIG API — verified lug 2026)~~ — FATTO upstream (ago 2026) by IfcOpenShell
    PR #8608 (issue #3668, Stephen Boddy), and better than asked: not a single
    dihedral angle but a 5-class `boundary/outline/sharp/crease/flush` scheme
    computed pre-HLR on real face topology, with `flush` dropped at the source.
    Adopted as the only linework filter (see "Linework cleaning"), with the
    settings read from the drawing's `EPset_Drawing` exactly as Bonsai does;
    `_build_keep_edge_masks` and `_filter_lines_by_mask` were deleted, not kept
    as a fallback. Still open: mapping the class to per-class lineweights,
    which needs new fixed layers in the DXF template.

**Upstream-merge principle — remaining reimplementations to convert to Bonsai
reuse (guarded import, own code demoted to standalone shim), same pattern as
`_get_elements_via_bonsai`:**
- `_get_drawing_annotations` (`ifc_query.py`) → `tool.Drawing.get_drawing_group`
  + `get_group_elements`. Bonsai's version also reads `drawing.HasAssignments`
  directly instead of scanning every `IfcRelAssignsToGroup` in the file.
- `get_assigned_product` (`ifc_query.py`) → `tool.Drawing.get_assigned_product`.
  Bonsai's version additionally resolves `IfcGrid` axis assignments
  (`rel.Name` vs `AxisTag`), which ours misses.
- `_parse_scale_factor` (`dxf_template.py`) → check `tool.Drawing` /
  `ifcopenshell.util.unit` scale helpers before keeping our parser.
- Any *new* logic: check `tool.Drawing` / `ifcopenshell.util` first (see
  Upstream-merge principle at the top).

**Convergence (after Pipeline B reaches parity — items 9/11/12):**
15. Merge A and B into a single pipeline: shared orchestration (selection,
    classification, symbols, annotations, writer), section-cut extractor as a
    strategy ("hlr" default / "profile" fallback). Drop `wall_mode="flat"`.

**Future pipelines:**
16. Section view / Elevation: non-zenithal camera logic.
17. Reflected Ceiling Plan, Axonometric.

---

## Implementation Notes

### Camera Projection

Orthographic. Camera inverse matrix transforms world points → camera-local.

- `R_cam` (rotation only) → for BLOCK geometry in local coordinates.
- `cam_inv_np` (rotation + translation) → for INSERT origins and annotation points.

### INSERT Rotation

Computed as `atan2(local_x_world.y, local_x_world.x)` in world XY, not in camera space. The BLOCK geometry already has `R_cam` baked in; applying it again in camera space would double-rotate.

### IFC Model Quality Requirements (Pipeline A)

B-Approximate and the footprint/occlusion filters require:
- Correct Z coordinates in `ObjectPlacement`.
- `IfcExtrudedAreaSolid` profiles with vertical extrusion axis.
- `IfcSlab` / `IfcCovering(FLOOR)` with correct Z for occlusion filtering.

Without OCC, an imprecise model produces incorrect results without explicit errors.
