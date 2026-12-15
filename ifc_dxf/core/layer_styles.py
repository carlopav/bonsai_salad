"""The layer table: which layer an element lands on, and how that layer looks.

One editable CSV answers two questions, keyed on the IFC class and its
PredefinedType:

* **which layer** — ``IfcWall`` + ``MOVABLE`` can go to ``A-WALL-TEMP`` while a
  plain ``IfcWall`` goes to ``A-WALL``, so an office's own layer convention
  (AIA/NCS or otherwise) replaces the bare class names;
* **how it looks** — colour, linetype and lineweight for that layer.

Resolution is most specific first: an exact (class, PredefinedType) row, then
the class's row with no type, then the class name itself as the layer with
whatever the template already gave it.

What the layer owns, and what it does not
-----------------------------------------
Entities are written with their colour BYLAYER, so **an object shows its
layer's colour**. Lineweight and linetype stay on the entity for the drawing
role -- cut heavy, view light, overhead dashed (``layers.ROLE_STYLES``) -- since
all three roles share one layer and a plan is unreadable without a heavy cut
line. The table's linetype and lineweight therefore set the layer's own
defaults, which is what block symbols, hatches and annotations draw with,
because those are BYLAYER already.

Derived layers (``<layer>_Hatches``, ``<layer>_Overhead``) follow the mapped
name but keep their own styling: hatch colour still comes from the material.
Give one a row of its own to override that.
"""

from __future__ import annotations

import csv
import re
from pathlib import Path

#: DXF's "take this from the layer" / "from the block" colours.
BYLAYER = 256
BYBLOCK = 0

#: Lineweights DXF allows, in 1/100 mm. A value is snapped to the nearest.
#: (dxf_template._snap_lw does the same for the template's own weights; this
#: module stays stdlib-only so the CSV can be generated without ezdxf.)
_VALID_LINEWEIGHTS = (0, 5, 9, 13, 15, 18, 20, 25, 30, 35, 40, 50, 53, 60,
                      70, 80, 90, 100, 106, 120, 140, 158, 200, 211)

# (ifc_class, predefined_type, layer, ACI, linetype, lineweight mm, note)
#
# Sorted by IFC class, with each class's typed rows directly under its default
# row. Colours are distinct per layer and are a legible starting point, not a
# standard -- overwrite them. The PredefinedType rows are examples of the
# mechanism using AIA/NCS-style names; keep, change or delete them.
SEED_LAYERS: list[tuple[str, str, str, int, str, float, str]] = [
    ("IfcAnnotation_Dimension", "", "IfcAnnotation_Dimension", 3,  "Continuous", 0.13, "dimensions"),
    ("IfcAnnotation_Text",     "", "IfcAnnotation_Text",     7,   "Continuous", 0.13, "text + tags"),
    ("IfcBeam",                "", "IfcBeam",                40,  "Continuous", 0.25, ""),
    ("IfcBuildingElementPart", "", "IfcBuildingElementPart", 250, "Continuous", 0.13, ""),
    ("IfcBuildingElementProxy", "", "IfcBuildingElementProxy", 253, "Continuous", 0.18, "anything unclassified"),
    ("IfcCableCarrierSegment", "", "IfcCableCarrierSegment", 66,  "Continuous", 0.18, ""),
    ("IfcChimney",             "", "IfcChimney",             34,  "Continuous", 0.18, ""),
    ("IfcColumn",              "", "IfcColumn",              20,  "Continuous", 0.35, ""),
    ("IfcColumn",              "COLUMN", "S-COLS",           21,  "Continuous", 0.35, "example: structural columns"),
    ("IfcCovering",            "", "IfcCovering",            6,   "Continuous", 0.13, ""),
    ("IfcCovering",            "CEILING", "A-CLNG",          252, "Continuous", 0.13, "example: ceilings"),
    ("IfcCurtainWall",         "", "IfcCurtainWall",         140, "Continuous", 0.25, ""),
    ("IfcDistributionElement", "", "IfcDistributionElement", 60,  "Continuous", 0.18, ""),
    ("IfcDoor",                "", "IfcDoor",                4,   "Continuous", 0.18, ""),
    ("IfcDuctSegment",         "", "IfcDuctSegment",         62,  "Continuous", 0.18, ""),
    ("IfcElementAssembly",     "", "IfcElementAssembly",     180, "Continuous", 0.25, ""),
    ("IfcFlowController",      "", "IfcFlowController",      58,  "Continuous", 0.18, ""),
    ("IfcFlowFitting",         "", "IfcFlowFitting",         56,  "Continuous", 0.18, ""),
    ("IfcFlowSegment",         "", "IfcFlowSegment",         54,  "Continuous", 0.18, ""),
    ("IfcFlowTerminal",        "", "IfcFlowTerminal",        51,  "Continuous", 0.18, ""),
    ("IfcFooting",             "", "IfcFooting",             18,  "Dashed",     0.25, "below grade"),
    ("IfcFurniture",           "", "IfcFurniture",           210, "Continuous", 0.13, ""),
    ("IfcGeographicElement",   "", "IfcGeographicElement",   96,  "Continuous", 0.13, ""),
    ("IfcLightFixture",        "", "IfcLightFixture",        2,   "Continuous", 0.18, ""),
    ("IfcMember",              "", "IfcMember",              50,  "Continuous", 0.25, ""),
    ("IfcPile",                "", "IfcPile",                16,  "Dashed",     0.25, "below grade"),
    ("IfcPipeSegment",         "", "IfcPipeSegment",         64,  "Continuous", 0.18, ""),
    ("IfcPlate",               "", "IfcPlate",               150, "Continuous", 0.18, ""),
    ("IfcRailing",             "", "IfcRailing",             90,  "Continuous", 0.13, ""),
    ("IfcRamp",                "", "IfcRamp",                110, "Continuous", 0.18, ""),
    ("IfcRampFlight",          "", "IfcRampFlight",          112, "Continuous", 0.18, ""),
    ("IfcRoof",                "", "IfcRoof",                230, "Continuous", 0.25, ""),
    ("IfcSanitaryTerminal",    "", "IfcSanitaryTerminal",    191, "Continuous", 0.13, ""),
    ("IfcShadingDevice",       "", "IfcShadingDevice",       170, "Continuous", 0.13, ""),
    ("IfcSite",                "", "IfcSite",                94,  "Continuous", 0.13, ""),
    ("IfcSlab",                "", "IfcSlab",                8,   "Continuous", 0.25, ""),
    ("IfcSlab",                "FLOOR", "A-FLOR-SLAB",       9,   "Continuous", 0.25, "example: floor slabs"),
    ("IfcSlab",                "ROOF",  "A-ROOF",            231, "Continuous", 0.25, "example: roof slabs"),
    ("IfcSpace",               "", "IfcSpace",               130, "Continuous", 0.13, "not plotted"),
    ("IfcSpatialZone",         "", "IfcSpatialZone",         134, "Continuous", 0.13, "not plotted"),
    ("IfcStair",               "", "IfcStair",               100, "Continuous", 0.18, ""),
    ("IfcStairFlight",         "", "IfcStairFlight",         102, "Continuous", 0.18, ""),
    ("IfcSystemFurnitureElement", "", "IfcSystemFurnitureElement", 212, "Continuous", 0.13, ""),
    ("IfcTransportElement",    "", "IfcTransportElement",    220, "Continuous", 0.18, ""),
    ("IfcWall",                "", "IfcWall",                30,  "Continuous", 0.25, ""),
    ("IfcWall",                "MOVABLE",      "A-WALL-TEMP", 32, "Dashed",     0.18, "example: demountable partitions"),
    ("IfcWall",                "PARTITIONING", "A-WALL-PRHT", 33, "Continuous", 0.18, "example: partial-height partitions"),
    ("IfcWallStandardCase",    "", "IfcWallStandardCase",    31,  "Continuous", 0.25, "legacy class, same fabric as IfcWall"),
    ("IfcWindow",              "", "IfcWindow",              5,   "Continuous", 0.18, ""),
]

_HEADER = "ifc_class,predefined_type,layer,color,linetype,lineweight,notes"

class LayerRule:
    """One row of the table."""

    __slots__ = ("ifc_class", "predefined_type", "layer",
                 "color", "linetype", "lineweight")

    def __init__(self, ifc_class, predefined_type, layer,
                 color=None, linetype=None, lineweight=None):
        self.ifc_class = ifc_class
        self.predefined_type = (predefined_type or "").strip().upper()
        self.layer = layer
        self.color = color
        self.linetype = linetype
        self.lineweight = lineweight

    def __repr__(self):  # pragma: no cover - debugging aid
        return (f"LayerRule({self.ifc_class!r}, {self.predefined_type!r}, "
                f"{self.layer!r}, {self.color!r})")


_HEX_RE = re.compile(r"^#?([0-9a-fA-F]{6})$")


def parse_color(text):
    """An ACI int, an (r, g, b) tuple, or None if `text` is unusable.

    Unusable means unusable *on a layer*: 0 is BYBLOCK and 256 BYLAYER, so both
    are rejected along with the nonsense.
    """
    if text is None:
        return None
    text = str(text).strip()
    if not text:
        return None
    hex_match = _HEX_RE.match(text)
    if hex_match and (text.startswith("#") or not text.isdigit()):
        value = hex_match.group(1)
        return (int(value[0:2], 16), int(value[2:4], 16), int(value[4:6], 16))
    try:
        aci = int(text, 10)
    except ValueError:
        return None
    return aci if 1 <= aci <= 255 else None


def parse_lineweight(text):
    """Millimetres -> the nearest DXF lineweight in 1/100 mm, or None.

    Written in mm because that is how a drafter says it; DXF stores hundredths.
    """
    if text is None:
        return None
    text = str(text).strip()
    if not text:
        return None
    try:
        mm = float(text)
    except ValueError:
        return None
    if mm < 0:
        return None
    return min(_VALID_LINEWEIGHTS, key=lambda valid: abs(valid - mm * 100.0))


class LayerTable:
    """The rows, with the two lookups the exporter needs."""

    def __init__(self, rules=None):
        self.rules = list(rules or [])
        self._by_class = {}
        self._by_layer = {}
        for rule in self.rules:
            self._by_class.setdefault(rule.ifc_class.lower(), {})[
                rule.predefined_type] = rule
            # First row wins, so an earlier row is not silently overwritten by
            # a later one that happens to name the same layer.
            self._by_layer.setdefault(rule.layer.lower(), rule)

    def __len__(self):
        return len(self.rules)

    def __bool__(self):
        return bool(self.rules)

    def layer_for(self, ifc_class, predefined_type=None) -> str:
        """The layer for this class and type; the class name if no row matches.

        Most specific first: the exact type, then the class's blank-type row.
        """
        by_type = self._by_class.get((ifc_class or "").lower())
        if by_type:
            wanted = (predefined_type or "").strip().upper()
            rule = by_type.get(wanted) if wanted else None
            if rule is None:
                rule = by_type.get("")
            if rule is not None:
                return rule.layer
        return ifc_class

    def style_for(self, layer_name):
        """(color, linetype, lineweight) for a layer, or None if it has no row."""
        rule = self._by_layer.get((layer_name or "").lower())
        if rule is None:
            return None
        return rule.color, rule.linetype, rule.lineweight


def bundled_path() -> str | None:
    """The layer table shipped with the add-on, or None if it is missing.

    Lives here rather than in the package __init__, which cannot be imported
    without bpy: the command line and the test harness both reach this module
    directly.
    """
    candidate = Path(__file__).resolve().parent.parent / "templates" / "layer_styles.csv"
    return str(candidate) if candidate.is_file() else None


def load_table(path) -> LayerTable:
    """Read the CSV at `path`. Unusable rows are skipped, not fatal.

    A layer table is a convenience, and one bad row should not cost a drawing
    its export. A row needs at least a class and a layer to mean anything.
    """
    rules: list[LayerRule] = []
    with Path(path).open("r", encoding="utf-8-sig", newline="") as handle:
        for row in csv.reader(handle):
            if not row:
                continue
            first = row[0].strip()
            if not first or first.startswith("#") or first.lower() == "ifc_class":
                continue
            cells = [c.strip() for c in row[:7]] + [""] * (7 - len(row[:7]))
            ifc_class, predefined_type, layer, color, linetype, lineweight, _note = cells
            if not layer:
                # The convention: a blank layer means "named after the class".
                # Most rows only exist to style the class's own layer, and
                # repeating the name in every one of them just invites typos.
                layer = ifc_class
            if not ifc_class:
                continue
            rules.append(LayerRule(
                ifc_class, predefined_type, layer,
                parse_color(color), linetype or None, parse_lineweight(lineweight)))
    return LayerTable(rules)


def set_entities_bylayer(layout) -> int:
    """Hand *colour* back to the layer for every entity in `layout`.

    ``layers.apply_role`` writes an explicit colour per drawing role. When a
    layer table is in play the layer owns the colour instead, so those are
    cleared here, in one place, rather than threaded as a flag through every
    writer that styles an entity. The role's lineweight and linetype, which
    apply_role also set, are deliberately left alone -- see this module's
    docstring.

    BYBLOCK entities are skipped: inside a block, colour belongs to the INSERT.
    Returns how many entities changed.
    """
    changed = 0
    for entity in layout:
        try:
            if not entity.dxf.hasattr("color"):
                continue
            if entity.dxf.color in (BYLAYER, BYBLOCK):
                continue
            entity.dxf.color = BYLAYER
        except Exception:
            continue
        changed += 1
    return changed


def apply_to_document(doc, table, ensure_linetype=None) -> int:
    """Style every layer in `doc` the table names. Returns how many changed.

    Run once, after the drawing is written, so it also catches layers created
    along the way -- per-material hatch layers above all, whose names are not
    known until the geometry is in.

    This *does* restyle layers the template already declared, unlike
    ``layers.ensure_layer``, and deliberately: the table is the user's own
    statement of what they want. The plot flag is left as the template set it.
    """
    if not table:
        return 0
    changed = 0
    for layer in doc.layers:
        style = table.style_for(layer.dxf.name)
        if style is None:
            continue
        color, linetype, lineweight = style
        if color is not None:
            if isinstance(color, tuple):
                layer.rgb = color
            else:
                # The `color` property preserves a layer's off state, which is
                # stored as a negative value in the `color` DXF attribute.
                layer.color = color
        if linetype:
            if ensure_linetype is not None:
                ensure_linetype(doc, linetype)
            if linetype in doc.linetypes:
                layer.dxf.linetype = linetype
        if lineweight is not None:
            layer.dxf.lineweight = lineweight
        changed += 1
    return changed


def seed_rows():
    """The seeded table as CSV cells, sorted the way the file is written."""
    return [(ifc_class, predefined_type, layer, str(color), linetype,
             f"{lineweight:.2f}" if lineweight is not None else "", note)
            for ifc_class, predefined_type, layer, color, linetype, lineweight, note
            in SEED_LAYERS]


def write_table_template(path, rows=None, comment: str | None = None) -> Path:
    """Write a starter layer table at `path`, sorted by IFC class.

    Plain CSV: a header row and the rows, nothing else. What the columns mean
    is in templates/readme.md, not in the file, so the file stays something a
    spreadsheet opens cleanly and a diff reads. `comment` can still prepend
    commented lines, which load_table skips.
    """
    path = Path(path)
    rows = list(rows) if rows is not None else seed_rows()
    rows.sort(key=lambda r: (r[0].lower(), r[1]))
    with path.open("w", encoding="utf-8", newline="") as handle:
        if comment:
            handle.write(comment)
        handle.write(_HEADER + "\n")
        writer = csv.writer(handle)
        for ifc_class, predefined_type, layer, color, linetype, lineweight, note in rows:
            # The layer is left blank when it would only repeat the class --
            # see load_table.
            writer.writerow([ifc_class, predefined_type,
                             "" if layer == ifc_class else layer,
                             color, linetype, lineweight, note])
    return path
