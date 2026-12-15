# ifc_dxf templates

What an export starts from. Two kinds of file live here:

| file | what it is |
|---|---|
| `ifc_dxf_template_metric.dxf` | the DXF an export is cloned from, in metres |
| `ifc_dxf_template_imperial.dxf` | the same in feet, with imperial sheets and dimensions |
| `layer_styles.csv` | which layer each element lands on, and how that layer looks |
| `build_imperial_template.py` | regenerates the imperial template from the metric one |

Both are starting points meant to be replaced by your own. Nothing here is a
standard.

---

## `layer_styles.csv` — the layer table

Plain CSV, no comments, sorted by IFC class with each class's typed rows under
its default row. Columns:

| column | meaning |
|---|---|
| `ifc_class` | the IFC class, e.g. `IfcWall`. Required. |
| `predefined_type` | that class's PredefinedType, e.g. `MOVABLE`. Blank is the class's default row. A row with a type is used only by elements of that type, and beats the blank row. |
| `layer` | the DXF layer the element is drawn on. **Blank means the layer is named after the IFC class** — which is why most rows have nothing here. |
| `color` | an AutoCAD Colour Index 1–255, or a hex RGB such as `#4C9BE8`. `0` (BYBLOCK) and `256` (BYLAYER) are rejected: a layer cannot carry either. |
| `linetype` | `Continuous`, `Dashed`, or any linetype your template defines. |
| `lineweight` | in **millimetres**, e.g. `0.25`. Snapped to the nearest weight DXF allows. Blank leaves the layer's existing weight alone. |
| `notes` | ignored; yours to annotate. |

```csv
ifc_class,predefined_type,layer,color,linetype,lineweight,notes
IfcWall,,,30,Continuous,0.25,
IfcWall,MOVABLE,A-WALL-TEMP,32,Dashed,0.18,example: demountable partitions
IfcSlab,ROOF,A-ROOF,231,Continuous,0.25,example: roof slabs
```

A plain `IfcWall` draws on `IfcWall`; a movable one on `A-WALL-TEMP`, dashed.
Use your office's convention in the `layer` column — AIA/NCS or anything else.

Lines beginning with `#` are skipped, so you can comment your own copy. A row
that cannot be read is skipped rather than failing the export.

### Which PredefinedType counts

The occurrence's own value wins when it says something; otherwise the type's.
Note this is *not* plain `ifcopenshell.util.element.get_predefined_type`, which
considers the type element first — that would layer a wall explicitly marked
`MOVABLE` under a `SOLIDWALL` type as `SOLIDWALL`.

### What the layer owns, and what it does not

Entities are written with their colour **BYLAYER**, so an object shows its
layer's colour.

Lineweight and linetype stay *on the entity* for the drawing role — cut heavy,
viewed light, overhead dashed — because all three roles share one layer and a
plan is unreadable without a heavy cut line. So the `linetype` and `lineweight`
columns set the layer's own defaults: what block symbols, hatches and
annotations draw with, those being BYLAYER already.

Derived layers follow the mapped name — a movable wall's hatch lands on
`A-WALL-TEMP_Hatches` — but keep their own styling, so hatch colour still comes
from the material. Give one a row of its own to override that.

### Using a different one

Pick a file in the DXF Export panel, or pass `--layer-table FILE`. Untick
**Use Layer Table** (or pass `--no-layer-table`) to fall back to bare IFC class
layers and per-role entity colours.

The bundled file is generated from `layer_styles.SEED_LAYERS`; tests fail if
the two drift, if the sort order breaks, or if a row repeats the class name in
the `layer` column.

---

## The DXF templates

An export clones a template and draws into it, so everything the template
already defines — layers, text styles, dimension styles, paper layouts, the
title block — comes through without the exporter having to build it.

Both carry the same 33 layers (30 `Ifc*`), the same eight text styles
(`title`, `header`, `large`, `regular`, `small`, `DIMENSION`, `GRID`,
`Standard`), and are written as DXF R2010.

| | metric | imperial |
|---|---|---|
| units | metres (`$INSUNITS` 6) | feet (`$INSUNITS` 2) |
| sheets | `A1` | `ANSI B 11x17`, `ARCH C 18x24`, `ARCH D 24x36`, `ARCH E1 30x42`, `ARCH E 36x48` |
| dimension style | `dimensions_metric_m` | adds `dimensions_imperial`, in feet and inches |

Which one is used follows the IFC project's own length unit, so a project in
feet gets the imperial template without being asked.

**Sheets.** A template may hold several paper layouts. The export keeps the
smallest whose drawing viewport fits the drawing and deletes the rest; with
none big enough it keeps the largest. A template with no paper layout at all is
fine — the export is then model space only.

**Your own template.** Point the panel or `--template` at it. Keep the layer
names you want styled, and the text and dimension style names the exporter
looks for, or it will create what it needs with plain defaults. A layer the
layer table names is restyled; one it does not name keeps whatever colour,
linetype and lineweight you gave it.

`build_imperial_template.py` regenerates the imperial template from the metric
one — run it from the repository root if you change the metric template and
want both in step.

---

For how all this fits into the export, see [`../README.md`](../README.md).
