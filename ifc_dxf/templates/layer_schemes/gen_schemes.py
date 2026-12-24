"""Generate ncs.csv, iso.csv, ifc.csv for ifc_dxf layer schemes (draft)."""
import csv, sys
import ifcopenshell

AEC_CSV, TEMPLATE_DXF, OUT_DIR = sys.argv[1], sys.argv[2], sys.argv[3]  # aec_r6_layers.csv, metric template, this folder
S = ifcopenshell.ifcopenshell_wrapper.schema_by_name("IFC4X3_ADD2")

HEADER = ["ifc_class", "predefined_type", "system", "is_external", "view", "kind", "role",
          "layer", "color", "linetype", "lineweight", "plot", "description"]

# ---- IFC classes drawn by the exporter ------------------------------------
SKIP = {  # spatial containers and voids: never drawn as linework
    "IfcBuilding", "IfcBuildingStorey", "IfcBridge", "IfcBridgePart", "IfcFacility",
    "IfcFacilityPartCommon", "IfcMarineFacility", "IfcMarinePart", "IfcRailway",
    "IfcRailwayPart", "IfcRoad", "IfcRoadPart", "IfcOpeningElement",
    "IfcVoidingFeature", "IfcEarthworksCut",
}


def subs(e):
    for c in e.subtypes():
        yield c
        yield from subs(c)


CLASSES = sorted({
    c.name() for root in ("IfcElement", "IfcSpatialElement", "IfcAnnotation")
    for c in [S.declaration_by_name(root)] + list(subs(S.declaration_by_name(root)))
    if not c.is_abstract() and c.name() not in SKIP
})


def enum_values(cls):
    decl = S.declaration_by_name(cls)
    for a in decl.all_attributes():
        if a.name() == "PredefinedType":
            t = a.type_of_attribute()
            while hasattr(t, "declared_type"):
                t = t.declared_type()
            return set(t.enumeration_items())
    return set()


def check_ptype(cls, ptype):
    if ptype and ptype not in enum_values(cls):
        raise SystemExit(f"{cls}.{ptype} is not a PredefinedType in IFC4X3")


# ---- discipline of each class (NCS designator, reused for ISO agent) -------
DISC = {}
ARCH = """IfcBuildingElementPart IfcBuildingElementProxy IfcBuiltElement IfcChimney
IfcCovering IfcCurtainWall IfcDiscreteAccessory IfcDoor IfcElementAssembly IfcElement
IfcImpactProtectionDevice IfcPlate IfcProjectionElement IfcRailing IfcRamp
IfcRampFlight IfcRoof IfcSanitaryTerminal IfcShadingDevice IfcSign IfcSpace
IfcSpatialZone IfcExternalSpatialElement IfcStair IfcStairFlight IfcSurfaceFeature
IfcTransportElement IfcWall IfcWallStandardCase IfcWindow""".split()
STRUCT = """IfcBeam IfcBearing IfcCaissonFoundation IfcColumn IfcDeepFoundation IfcFastener
IfcFooting IfcMechanicalFastener IfcMember IfcPile IfcReinforcingBar IfcReinforcingMesh
IfcSlab IfcTendon IfcTendonAnchor IfcTendonConduit""".split()
CIVIL = """IfcBorehole IfcCivilElement IfcCourse IfcEarthworksElement IfcEarthworksFill
IfcGeomodel IfcGeoslice IfcGeotechnicalStratum IfcKerb IfcMooringDevice
IfcNavigationElement IfcPavement IfcRail IfcReinforcedSoil IfcSignal IfcSite
IfcTrackElement IfcVehicle""".split()
INTERIOR = "IfcFurnishingElement IfcFurniture IfcSystemFurnitureElement".split()
PLUMB = """IfcDistributionChamberElement IfcFlowMeter IfcInterceptor IfcLiquidTerminal
IfcMedicalDevice IfcPipeFitting IfcPipeSegment IfcPump IfcTank IfcValve
IfcWasteTerminal""".split()
FIRE = "IfcFireSuppressionTerminal".split()
ELEC = """IfcActuator IfcAlarm IfcAudioVisualAppliance IfcCableCarrierFitting
IfcCableCarrierSegment IfcCableFitting IfcCableSegment IfcController
IfcDistributionBoard IfcElectricAppliance IfcElectricDistributionBoard
IfcElectricFlowStorageDevice IfcElectricFlowTreatmentDevice IfcElectricGenerator
IfcElectricMotor IfcElectricTimeControl IfcFlowInstrument IfcJunctionBox IfcLamp
IfcLightFixture IfcMotorConnection IfcOutlet IfcProtectiveDevice
IfcProtectiveDeviceTrippingUnit IfcSensor IfcSwitchingDevice IfcTransformer""".split()
TELE = "IfcCommunicationsAppliance IfcMobileTelecommunicationsAppliance".split()
LAND = "IfcGeographicElement".split()
GEN = "IfcAnnotation IfcVirtualElement".split()
for disc, names in (("A", ARCH), ("S", STRUCT), ("C", CIVIL), ("I", INTERIOR),
                    ("P", PLUMB), ("F", FIRE), ("E", ELEC), ("T", TELE),
                    ("L", LAND), ("G", GEN)):
    for n in names:
        DISC[n] = disc
for n in CLASSES:  # everything else is HVAC / generic distribution
    DISC.setdefault(n, "M")

# ---- NCS: layers from the A/E/C CAD Standard R6 ----------------------------
AEC = {}
for name, width, rgb in csv.reader(open(AEC_CSV, encoding="utf-8")):
    AEC[name] = (width, rgb)


def ncs_style(layer):
    if layer.endswith("-UNSR"):
        return "7", "Continuous", "0.25"
    width, rgb = AEC[layer]  # KeyError = a layer A/E/C does not define
    r, g, b = (int(v) for v in rgb.split(","))
    color = "7" if (r, g, b) == (255, 255, 255) else f"#{r:02X}{g:02X}{b:02X}"
    return color, "Continuous", width


SYSTEM = "no distribution system assigned"
NCS = {  # class -> layer for element linework, no role
    "IfcAnnotation": "G-ANNO-SYMB", "IfcVirtualElement": "G-ANNO-NPLT",
    "IfcBeam": "S-BEAM-PRIM", "IfcBearing": "S-BRDG-BEAR", "IfcColumn": "S-COLS-PRIM",
    "IfcFooting": "S-FNDN-FTNG", "IfcPile": "S-FNDN-PILE", "IfcDeepFoundation": "S-FNDN-PILE",
    "IfcCaissonFoundation": "S-FNDN-PIER", "IfcSlab": "S-SLAB-EDGE",
    "IfcFastener": "S-FSTN-MISC", "IfcMechanicalFastener": "S-FSTN-MISC",
    "IfcCovering": "A-FLOR-PATT", "IfcCurtainWall": "A-WALL-CURT",
    "IfcDoor": "A-DOOR-FULL", "IfcWindow": "A-GLAZ-FULL", "IfcRailing": "A-FLOR-HRAL",
    "IfcRamp": "A-FLOR-LEVL", "IfcRampFlight": "A-FLOR-LEVL", "IfcRoof": "A-ROOF-OTLN",
    "IfcSanitaryTerminal": "A-FLOR-FIXT", "IfcShadingDevice": "A-WALL-OPNG-LVRS",
    "IfcSign": "A-FLOR-SIGN", "IfcStair": "A-FLOR-STRS", "IfcStairFlight": "A-FLOR-STRS",
    "IfcTransportElement": "A-FLOR-EVTR", "IfcWall": "A-WALL-FULL-INTR",
    "IfcWallStandardCase": "A-WALL-FULL-INTR",
    "IfcSpace": "A-AREA-LINE", "IfcSpatialZone": "A-AREA-LINE",
    "IfcExternalSpatialElement": "A-AREA-LINE",
    "IfcFurnishingElement": "I-FURN-FREE", "IfcFurniture": "I-FURN-FREE",
    "IfcSystemFurnitureElement": "I-FURN-FREE",
    "IfcSite": "C-PROP-LINE", "IfcKerb": "C-ROAD-CURB", "IfcPavement": "C-ROAD-ASPH",
    "IfcRail": "C-RAIL-TRAK", "IfcTrackElement": "C-RAIL-TRAK", "IfcSignal": "C-RAIL-EQPM",
    "IfcMooringDevice": "C-CHAN-DOCK", "IfcNavigationElement": "C-CHAN-NAID",
    "IfcBorehole": "C-TOPO-BORE", "IfcGeographicElement": "L-PLNT-TREE",
    "IfcAirTerminal": "M-HVAC-CDFF", "IfcAirTerminalBox": "M-HVAC-EQPM",
    "IfcDamper": "M-HVAC-DMPR", "IfcFan": "M-HVAC-EQPM", "IfcDuctSilencer": "M-HVAC-EQPM",
    "IfcFilter": "M-HVAC-EQPM", "IfcCoil": "M-HVAC-EQPM", "IfcCooledBeam": "M-HVAC-EQPM",
    "IfcEvaporativeCooler": "M-HVAC-EQPM", "IfcEvaporator": "M-HVAC-EQPM",
    "IfcHeatExchanger": "M-HVAC-EQPM", "IfcHumidifier": "M-HVAC-EQPM",
    "IfcUnitaryEquipment": "M-HVAC-EQPM", "IfcAirToAirHeatRecovery": "M-RCOV-EQPM",
    "IfcBoiler": "M-HWTR-EQPM", "IfcSpaceHeater": "M-HWTR-EQPM",
    "IfcChiller": "M-CWTR-EQPM", "IfcCoolingTower": "M-CNDW-EQPM",
    "IfcCondenser": "M-CNDW-EQPM", "IfcCompressor": "M-REFG-EQPM",
    "IfcUnitaryControlElement": "M-CONT-THER",
    "IfcInterceptor": "P-SSWR-EQPM", "IfcWasteTerminal": "P-SSWR-DRNS",
    "IfcMedicalDevice": "P-MDGS-EQPM",
    "IfcFireSuppressionTerminal": "F-SPKL-OTHD",
    "IfcAlarm": "E-ALRM-EQPM", "IfcAudioVisualAppliance": "E-SOUN-EQPM",
    "IfcCableCarrierSegment": "E-CABL-TRAY", "IfcCableCarrierFitting": "E-CABL-TRAY",
    "IfcCableSegment": "E-CABL-MULT", "IfcCableFitting": "E-CABL-MULT",
    "IfcJunctionBox": "E-POWR-JBOX", "IfcDistributionBoard": "E-POWR-PANL",
    "IfcElectricDistributionBoard": "E-POWR-PANL", "IfcSwitchingDevice": "E-POWR-WALL",
    "IfcOutlet": "E-POWR-WALL", "IfcLightFixture": "E-LITE-CLNG", "IfcLamp": "E-LITE-CLNG",
    "IfcElectricAppliance": "E-POWR-MOTR", "IfcElectricMotor": "E-POWR-MOTR",
    "IfcMotorConnection": "E-POWR-MOTR", "IfcElectricGenerator": "E-POWR-GENR",
    "IfcTransformer": "E-POWR-SBST", "IfcProtectiveDevice": "E-POWR-SWCH",
    "IfcProtectiveDeviceTrippingUnit": "E-POWR-SWCH", "IfcSensor": "E-SERT-CLNG",
    "IfcCommunicationsAppliance": "T-COMM-EQPM",
    "IfcMobileTelecommunicationsAppliance": "T-EQPM-OTHR",
}
NCS_NOTE = {c: SYSTEM for c in (
    "IfcPipeSegment", "IfcPipeFitting", "IfcValve", "IfcPump", "IfcTank",
    "IfcFlowMeter", "IfcDistributionChamberElement",
    "IfcDuctSegment", "IfcDuctFitting")}
# (class, predefined_type) -> layer
NCS_PTYPE = {
    ("IfcCovering", "CEILING"): "A-CLNG-GRID", ("IfcCovering", "ROOFING"): "A-ROOF-PATT",
    ("IfcSlab", "ROOF"): "A-ROOF-OTLN", ("IfcMember", "MULLION"): "A-WALL-CURT",
    ("IfcMember", "BRACE"): "S-BRCG-DIA~", ("IfcPlate", "CURTAIN_PANEL"): "A-WALL-CURT",
    ("IfcGeographicElement", "TERRAIN"): "C-TOPO-MAJR",
    ("IfcGeographicElement", "SOIL_BORING_POINT"): "C-TOPO-BORE",
    ("IfcFireSuppressionTerminal", "SPRINKLER"): "F-SPKL-CLHD",
    ("IfcFireSuppressionTerminal", "FIREHYDRANT"): "F-WATR-HYDT",
    ("IfcFireSuppressionTerminal", "HOSEREEL"): "F-PROT-HOSE",
    ("IfcSensor", "SMOKESENSOR"): "F-PROT-SMOK", ("IfcSensor", "HEATSENSOR"): "F-PROT-SMOK",
}


SYSTEMS = set(S.declaration_by_name("IfcDistributionSystemEnum").enumeration_items())
PIPES = ("IfcPipeSegment", "IfcPipeFitting", "IfcValve", "IfcFlowMeter")
PIPE_EQPM = ("IfcPump", "IfcTank", "IfcDistributionChamberElement")
DUCTS = ("IfcDuctSegment", "IfcDuctFitting")
CABLES = ("IfcCableSegment", "IfcCableFitting")
# IfcDistributionSystem.PredefinedType -> (pipe layer, equipment layer). Supply
# and return share one system type in IFC, so piping goes on the supply layer.
NCS_PIPE_SYSTEM = {
    "DOMESTICCOLDWATER": ("P-DOMW-CPIP", "P-DOMW-EQPM"),
    "WATERSUPPLY": ("P-DOMW-CPIP", "P-DOMW-EQPM"),
    "DOMESTICHOTWATER": ("P-DOMW-HPIP", "P-DOMW-EQPM"),
    "SEWAGE": ("P-SSWR-PIPE", "P-SSWR-EQPM"), "WASTEWATER": ("P-SSWR-PIPE", "P-SSWR-EQPM"),
    "DRAINAGE": ("P-SSWR-PIPE", "P-SSWR-EQPM"), "DISPOSAL": ("P-SSWR-PIPE", "P-SSWR-EQPM"),
    "VENT": ("P-SSWR-VENT", "P-SSWR-EQPM"),
    "RAINWATER": ("P-STRM-PIPE", "P-SSWR-EQPM"), "STORMWATER": ("P-STRM-PIPE", "P-SSWR-EQPM"),
    "HEATING": ("M-HWTR-SPLY-PIPE", "M-HWTR-EQPM"),
    "CHILLEDWATER": ("M-CWTR-SPLY-PIPE", "M-CWTR-EQPM"),
    "CONDENSERWATER": ("M-CNDW-SPLY-PIPE", "M-CNDW-EQPM"),
    "REFRIGERATION": ("M-REFG-SPLY-PIPE", "M-REFG-EQPM"),
    "GAS": ("M-NGAS-PIPE", "M-NGAS-EQPM"),
    "FUEL": ("M-FUEL-OGEP-SPLY", "M-FUEL-EQPM"), "OIL": ("M-FUEL-OGEP-SPLY", "M-FUEL-EQPM"),
    "COMPRESSEDAIR": ("M-CMPA-PIPE", "M-CMPA-EQPM"),
    "VACUUM": ("P-MDGS-VACU", "P-MDGS-EQPM"),
    "CHEMICAL": ("M-CHEM-SPLY-PIPE", "M-CHEM-EQPM"),
    "HAZARDOUS": ("M-CHEM-SPLY-PIPE", "M-CHEM-EQPM"),
    "FIREPROTECTION": ("F-WATR-PIPE", "F-WATR-PUMP"),
}
NCS_DUCT_SYSTEM = {  # system -> (duct layer, air terminal layer)
    "VENTILATION": ("M-HVAC-SPLY", "M-HVAC-CDFF"),
    "AIRCONDITIONING": ("M-HVAC-SPLY", "M-HVAC-CDFF"),
    "EXHAUST": ("M-EXHS-DUCT", "M-EXHS-GRIL"),
}
NCS_CABLE_SYSTEM = {
    "ELECTRICAL": "E-POWR-CIRC", "POWERGENERATION": "E-POWR-CIRC",
    "LIGHTING": "E-LITE-CIRC", "EARTHING": "E-GRND-CIRC",
    "LIGHTNINGPROTECTION": "E-LTNG-COND",
    "COMMUNICATION": "T-COMM-CIRC", "DATA": "T-COMM-CIRC", "TELEPHONE": "T-COMM-CIRC",
    "MOBILENETWORK": "T-COMM-CIRC", "FIXEDTRANSMISSIONNETWORK": "T-COMM-CIRC",
    "TV": "T-CABL-COAX", "AUDIOVISUAL": "E-COMM-CIRC", "ELECTROACOUSTIC": "E-COMM-CIRC",
    "SECURITY": "E-COMM-CIRC",
    "CONTROL": "M-CONT-WIRE", "MONITORINGSYSTEM": "M-CONT-WIRE", "SIGNAL": "M-CONT-WIRE",
}


def ncs_rows():
    rows = []

    def add(cls, ptype, ext, view, kind, role, layer, desc="", plot="1", system=""):
        check_ptype(cls, ptype) if cls != "*" else None
        if system and system not in SYSTEMS:
            raise SystemExit(f"{system} is not an IfcDistributionSystemEnum value")
        color, lt, lw = ncs_style(layer)
        if role == "overhead":
            lt = "Dashed"
        rows.append([cls, ptype, ext, view, kind, role, layer, color, lt, lw, plot, desc, system])

    for system, (pipe, eqpm) in NCS_PIPE_SYSTEM.items():
        for cls in PIPES:
            add(cls, "", "", "", "element", "", pipe, system=system)
        for cls in PIPE_EQPM:
            add(cls, "", "", "", "element", "", eqpm, system=system)
    for system, (duct, terminal) in NCS_DUCT_SYSTEM.items():
        for cls in DUCTS:
            add(cls, "", "", "", "element", "", duct, system=system)
        add("IfcAirTerminal", "", "", "", "element", "", terminal, system=system)
    for system, layer in NCS_CABLE_SYSTEM.items():
        for cls in CABLES:
            add(cls, "", "", "", "element", "", layer, system=system)

    for cls in CLASSES:
        if cls in NCS:
            plot = "0" if NCS[cls] in ("A-AREA-LINE", "G-ANNO-NPLT") else "1"
            add(cls, "", "", "", "element", "", NCS[cls], "", plot)
        else:
            note = NCS_NOTE.get(cls, "no A/E/C layer for this class")
            add(cls, "", "", "", "element", "", f"{DISC[cls]}-UNSR", f"Unsorted: {note}")
    for (cls, ptype), layer in NCS_PTYPE.items():
        add(cls, ptype, "", "", "element", "", layer)
    # plan roles: FULL = cut, PRHT = seen below the cut plane
    add("IfcWall", "", "TRUE", "PLAN_VIEW", "element", "cut", "A-WALL-FULL-EXTR")
    add("IfcWall", "", "FALSE", "PLAN_VIEW", "element", "cut", "A-WALL-FULL-INTR")
    add("IfcWall", "", "", "PLAN_VIEW", "element", "view", "A-WALL-PRHT")
    add("IfcWall", "MOVABLE", "", "PLAN_VIEW", "element", "cut", "A-WALL-MOVE")
    add("IfcDoor", "", "", "PLAN_VIEW", "element", "cut", "A-DOOR-FULL")
    add("IfcDoor", "", "", "PLAN_VIEW", "element", "view", "A-DOOR-PRHT")
    add("IfcWindow", "", "", "PLAN_VIEW", "element", "cut", "A-GLAZ-FULL")
    add("IfcWindow", "", "", "PLAN_VIEW", "element", "view", "A-GLAZ-PRHT")
    add("IfcWall", "", "", "", "hatch", "", "A-WALL-PATT")
    add("IfcWall", "", "", "", "subdivision", "", "A-WALL-CAVI")
    add("IfcAnnotation", "", "", "", "dimension", "", "G-ANNO-DIMS")
    add("IfcAnnotation", "", "", "", "text", "", "G-ANNO-TEXT")
    add("IfcAnnotation", "", "", "", "noplot", "", "G-ANNO-NPLT", plot="0")
    # drawing context beats the element (A/E/C sections and elevations);
    # MEP has its own section/elevation layers
    add("*", "", "", "SECTION_VIEW", "element", "cut", "A-SECT-MCUT")
    add("*", "", "", "SECTION_VIEW", "element", "view", "A-SECT-MBND")
    add("*", "", "", "SECTION_VIEW", "hatch", "", "A-SECT-PATT")
    add("*", "", "", "ELEVATION_VIEW", "element", "", "A-ELEV-OTLN")
    add("*", "", "", "ELEVATION_VIEW", "hatch", "", "A-ELEV-PATT")
    add("IfcDistributionElement", "", "", "SECTION_VIEW", "element", "cut", "M-SECT-MCUT")
    add("IfcDistributionElement", "", "", "SECTION_VIEW", "element", "view", "M-SECT-MBND")
    add("IfcDistributionElement", "", "", "SECTION_VIEW", "hatch", "", "M-SECT-PATT")
    add("IfcDistributionElement", "", "", "ELEVATION_VIEW", "element", "", "M-ELEV-OTLN")
    # overhead = building fabric above the cut plane; MEP above the cut plane
    # stays on its system layer, the role then lives on the entity
    add("IfcBuiltElement", "", "", "PLAN_VIEW", "element", "overhead", "A-FLOR-OVHD")
    add("*", "", "", "", "hatch", "", "G-ANNO-PATT")
    return rows


# ---- ISO 13567: agent + CI/SfB element code + presentation + description ---
CISFB = {  # class -> (code, description); codes to verify against CI/SfB table 1
    "IfcFooting": ("16", "Foundation"), "IfcPile": ("17", "Pile"),
    "IfcDeepFoundation": ("17", "Pile"), "IfcCaissonFoundation": ("17", "Pile"),
    "IfcCurtainWall": ("21", "ExternalWall"), "IfcSlab": ("23", "Floor"),
    "IfcWall": ("22", "InternalWall"), "IfcDoor": ("32", "InternalOpening"),
    "IfcStair": ("24", "Stair"), "IfcStairFlight": ("24", "Stair"),
    "IfcRamp": ("24", "Stair"), "IfcRampFlight": ("24", "Stair"),
    "IfcRoof": ("27", "Roof"), "IfcBeam": ("28", "Frame"), "IfcColumn": ("28", "Frame"),
    "IfcMember": ("28", "Frame"), "IfcWindow": ("31", "ExternalOpening"),
    "IfcRailing": ("34", "Balustrade"), "IfcCovering": ("43", "FloorFinish"),
    "IfcWasteTerminal": ("52", "Drainage"), "IfcInterceptor": ("52", "Drainage"),
    "IfcLiquidTerminal": ("53", "LiquidSupply"),
    "IfcBoiler": ("56", "SpaceHeating"), "IfcSpaceHeater": ("56", "SpaceHeating"),
    "IfcAirTerminal": ("57", "AirConditioning"), "IfcAirTerminalBox": ("57", "AirConditioning"),
    "IfcDamper": ("57", "AirConditioning"), "IfcFan": ("57", "AirConditioning"),

    "IfcDuctSilencer": ("57", "AirConditioning"), "IfcFilter": ("57", "AirConditioning"),
    "IfcUnitaryEquipment": ("57", "AirConditioning"), "IfcChiller": ("57", "AirConditioning"),
    "IfcCoolingTower": ("57", "AirConditioning"),
    "IfcAirToAirHeatRecovery": ("57", "AirConditioning"),
    "IfcCableSegment": ("61", "ElectricalSupply"), "IfcCableFitting": ("61", "ElectricalSupply"),
    "IfcCableCarrierSegment": ("61", "ElectricalSupply"),
    "IfcCableCarrierFitting": ("61", "ElectricalSupply"),
    "IfcDistributionBoard": ("61", "ElectricalSupply"),
    "IfcElectricDistributionBoard": ("61", "ElectricalSupply"),
    "IfcTransformer": ("61", "ElectricalSupply"), "IfcElectricGenerator": ("61", "ElectricalSupply"),
    "IfcJunctionBox": ("61", "ElectricalSupply"), "IfcProtectiveDevice": ("61", "ElectricalSupply"),
    "IfcOutlet": ("62", "Power"), "IfcSwitchingDevice": ("62", "Power"),
    "IfcElectricAppliance": ("62", "Power"), "IfcElectricMotor": ("62", "Power"),
    "IfcLightFixture": ("63", "Lighting"), "IfcLamp": ("63", "Lighting"),
    "IfcCommunicationsAppliance": ("64", "Communications"),
    "IfcAudioVisualAppliance": ("64", "Communications"),
    "IfcMobileTelecommunicationsAppliance": ("64", "Communications"),
    "IfcTransportElement": ("66", "Transport"),
    "IfcFireSuppressionTerminal": ("68", "Protection"), "IfcAlarm": ("68", "Protection"),
    "IfcSanitaryTerminal": ("74", "Sanitary"), "IfcFurniture": ("82", "Furniture"),
    "IfcFurnishingElement": ("82", "Furniture"), "IfcSystemFurnitureElement": ("82", "Furniture"),
    "IfcSite": ("90", "ExternalWorks"), "IfcGeographicElement": ("90", "ExternalWorks"),
    "IfcPavement": ("90", "ExternalWorks"), "IfcKerb": ("90", "ExternalWorks"),
}
ISO_COLOR = {"A": "7", "S": "40", "C": "94", "L": "96", "I": "210", "M": "150",
             "P": "130", "F": "1", "E": "10", "T": "30", "G": "8"}


def iso_layer(disc, code, pres, name):
    return f"{disc}-{code:-<6}{pres}-_{name}"


# IfcDistributionSystem.PredefinedType -> (agent, CI/SfB code, description).
# Systems sharing a code are told apart by the free description field.
ISO_PIPE_SYSTEM = {
    "SEWAGE": ("P", "52", "Sewage"), "WASTEWATER": ("P", "52", "Sewage"),
    "DISPOSAL": ("P", "52", "Sewage"), "DRAINAGE": ("P", "52", "Drainage"),
    "VENT": ("P", "52", "Vent"), "RAINWATER": ("P", "52", "Rainwater"),
    "STORMWATER": ("P", "52", "Rainwater"),
    "DOMESTICCOLDWATER": ("P", "53", "ColdWater"), "WATERSUPPLY": ("P", "53", "ColdWater"),
    "DOMESTICHOTWATER": ("P", "53", "HotWater"),
    "FUEL": ("M", "53", "Fuel"), "OIL": ("M", "53", "Fuel"),
    "CHEMICAL": ("M", "53", "Chemical"), "HAZARDOUS": ("M", "53", "Chemical"),
    "GAS": ("M", "54", "Gas"), "COMPRESSEDAIR": ("M", "54", "CompressedAir"),
    "VACUUM": ("P", "54", "Vacuum"),
    "REFRIGERATION": ("M", "55", "Refrigeration"),
    "CHILLEDWATER": ("M", "55", "ChilledWater"),
    "CONDENSERWATER": ("M", "55", "CondenserWater"),
    "HEATING": ("M", "56", "Heating"),
    "FIREPROTECTION": ("F", "68", "FireWater"),
}
ISO_DUCT_SYSTEM = {
    "VENTILATION": ("M", "57", "Ventilation"),
    "AIRCONDITIONING": ("M", "57", "AirConditioning"),
    "EXHAUST": ("M", "57", "Exhaust"),
}
ISO_CABLE_SYSTEM = {
    "POWERGENERATION": ("E", "61", "ElectricalSupply"), "EARTHING": ("E", "61", "Earthing"),
    "ELECTRICAL": ("E", "62", "Power"), "LIGHTING": ("E", "63", "Lighting"),
    "COMMUNICATION": ("T", "64", "Data"), "DATA": ("T", "64", "Data"),
    "MOBILENETWORK": ("T", "64", "Data"), "FIXEDTRANSMISSIONNETWORK": ("T", "64", "Data"),
    "TELEPHONE": ("T", "64", "Telephone"), "TV": ("T", "64", "TV"),
    "AUDIOVISUAL": ("T", "64", "AudioVisual"), "ELECTROACOUSTIC": ("T", "64", "AudioVisual"),
    "SECURITY": ("E", "68", "Security"), "LIGHTNINGPROTECTION": ("E", "68", "LightningProtection"),
    "CONTROL": ("E", "68", "Control"), "MONITORINGSYSTEM": ("E", "68", "Control"),
    "SIGNAL": ("E", "68", "Control"),
}


def iso_rows():
    rows = []

    def add(cls, ptype, ext, view, kind, role, layer, disc, desc="", plot="1",
            lt="Continuous", lw="0.18", system=""):
        check_ptype(cls, ptype) if cls != "*" else None
        if system and system not in SYSTEMS:
            raise SystemExit(f"{system} is not an IfcDistributionSystemEnum value")
        rows.append([cls, ptype, ext, view, kind, role, layer, ISO_COLOR[disc], lt, lw,
                     plot, desc, system])

    for system, (d, code, name) in ISO_PIPE_SYSTEM.items():
        for cls in PIPES:
            add(cls, "", "", "", "element", "", iso_layer(d, code, "E", name), d,
                f"CI/SfB {code}", system=system)
        for cls in PIPE_EQPM:
            add(cls, "", "", "", "element", "", iso_layer(d, code, "E", name + "Equipment"), d,
                f"CI/SfB {code}", system=system)
    for system, (d, code, name) in ISO_DUCT_SYSTEM.items():
        for cls in DUCTS:
            add(cls, "", "", "", "element", "", iso_layer(d, code, "E", name), d,
                f"CI/SfB {code}", system=system)
        add("IfcAirTerminal", "", "", "", "element", "", iso_layer(d, code, "E", name + "Terminals"),
            d, f"CI/SfB {code}", system=system)
    for system, (d, code, name) in ISO_CABLE_SYSTEM.items():
        for cls in CABLES:
            add(cls, "", "", "", "element", "", iso_layer(d, code, "E", name), d,
                f"CI/SfB {code}", system=system)

    for cls in CLASSES:
        d = DISC[cls]
        if cls in CISFB:
            code, name = CISFB[cls]
            add(cls, "", "", "", "element", "", iso_layer(d, code, "E", name), d,
                f"CI/SfB {code}")
        elif cls in ("IfcSpace", "IfcSpatialZone", "IfcExternalSpatialElement"):
            add(cls, "", "", "", "element", "", iso_layer("A", "", "A", "Space"), "A",
                "No element code", plot="0")
        elif cls in ("IfcAnnotation", "IfcVirtualElement"):
            name, plot = ("Annotation", "1") if cls == "IfcAnnotation" else ("NoPlot", "0")
            add(cls, "", "", "", "element", "", iso_layer("A", "", "A", name), "G",
                "No element code", plot=plot)
        else:
            add(cls, "", "", "", "element", "", iso_layer(d, "", "E", "Unsorted"), d,
                "Unsorted: no CI/SfB code assigned")
    add("IfcWall", "", "TRUE", "", "element", "", iso_layer("A", "21", "E", "ExternalWall"),
        "A", "CI/SfB 21")
    add("IfcWall", "", "FALSE", "", "element", "", iso_layer("A", "22", "E", "InternalWall"),
        "A", "CI/SfB 22")
    add("IfcWall", "", "TRUE", "", "hatch", "", iso_layer("A", "21", "H", "ExternalWall"),
        "A", "CI/SfB 21 hatch", lw="0.09")
    add("IfcWall", "", "FALSE", "", "hatch", "", iso_layer("A", "22", "H", "InternalWall"),
        "A", "CI/SfB 22 hatch", lw="0.09")
    add("IfcWall", "", "", "", "subdivision", "", iso_layer("A", "", "E", "LayerLines"),
        "A", "Lines between material layers", lw="0.05")
    add("IfcDoor", "", "TRUE", "", "element", "", iso_layer("A", "31", "E", "ExternalOpening"),
        "A", "CI/SfB 31")
    add("IfcDoor", "", "FALSE", "", "element", "", iso_layer("A", "32", "E", "InternalOpening"),
        "A", "CI/SfB 32")
    add("IfcCovering", "CEILING", "", "", "element", "", iso_layer("A", "45", "E", "Ceiling"),
        "A", "CI/SfB 45")
    add("IfcCovering", "ROOFING", "", "", "element", "", iso_layer("A", "47", "E", "RoofFinish"),
        "A", "CI/SfB 47")
    add("IfcSlab", "ROOF", "", "", "element", "", iso_layer("S", "27", "E", "Roof"),
        "S", "CI/SfB 27")
    add("IfcAnnotation", "", "", "", "dimension", "", iso_layer("A", "", "D", "Dimensions"), "G")
    add("IfcAnnotation", "", "", "", "text", "", iso_layer("A", "", "T", "Text"), "G")
    add("IfcAnnotation", "", "", "", "noplot", "", iso_layer("A", "", "A", "NoPlot"), "G",
        plot="0")
    add("IfcBuiltElement", "", "", "PLAN_VIEW", "element", "overhead", iso_layer("A", "", "E", "Overhead"), "G",
        lt="Dashed", lw="0.09")
    add("*", "", "", "", "hatch", "", iso_layer("A", "", "H", "Hatch"), "G", lw="0.09")
    return rows


# ---- IFC: the class is the layer; styles from today's template -------------
def _is_distribution(cls):
    p = S.declaration_by_name(cls)
    while p is not None:
        if p.name() == "IfcDistributionElement":
            return True
        p = p.supertype()
    return False


def ifc_rows():
    import ezdxf
    tpl = {l.dxf.name: l for l in ezdxf.readfile(TEMPLATE_DXF).layers}
    rows = []

    def style(name):
        l = tpl.get(name)
        if l is None:
            return "7", "Continuous", "0.09", "1"
        lw = l.dxf.lineweight
        return (str(l.dxf.color), l.dxf.linetype, f"{max(lw, 0) / 100:.2f}" if lw > 0 else "0.09",
                str(l.dxf.get("plot", 1)))

    for cls in CLASSES:
        color, lt, lw, plot = style(cls)
        if cls in ("IfcSpace", "IfcSpatialZone", "IfcExternalSpatialElement", "IfcVirtualElement"):
            plot = "0"
        rows.append([cls, "", "", "", "element", "", "{class}", color, lt, lw, plot, ""])
        # one layer per system: an exact-class row, since class outranks system
        if _is_distribution(cls):
            rows.append([cls, "", "", "", "element", "", "{class}_{system}", color, lt, lw, plot,
                         "Per distribution system", "*"])
    for kind, layer in (("dimension", "IfcAnnotation_Dimension"), ("text", "IfcAnnotation_Text"),
                        ("noplot", "Annotation_noplot")):
        color, lt, lw, plot = style(layer)
        rows.append(["IfcAnnotation", "", "", "", kind, "", layer, color, lt, lw, plot, ""])
    color, lt, lw, plot = style("IfcWall_LayersSubdivision")
    rows.append(["IfcWall", "", "", "", "subdivision", "", "IfcWall_LayersSubdivision",
                 color, lt, lw, plot, "Lines between material layers"])
    rows.append(["IfcBuiltElement", "", "", "", "element", "overhead", "{class}_Overhead", "2",
                 "Dashed", "0.09", "1", "Building fabric above the cut plane"])
    rows.append(["*", "", "", "", "hatch", "", "{class}_Hatches", "254", "Continuous", "0.09",
                 "1", "Per material: {class}_Hatches_{material}"])
    return rows


def inherit(rows):
    """An unmapped subclass copies its nearest mapped ancestor's rows.

    Otherwise its own 'Unsorted' row, being the exact class, would beat the
    ancestor's rows (e.g. IfcWallStandardCase vs the IfcWall is_external rows).
    """
    by_cls = {}
    for r in rows:
        by_cls.setdefault(r[0], []).append(r)

    def default(cls):  # the plain element row: no type, system, side, view or role
        return next((r for r in by_cls.get(cls, []) if r[4] == "element"
                     and not any(r[i] for i in (1, 2, 3, 5))
                     and not (r[12] if len(r) > 12 else "")), None)

    def unsorted(cls):
        d = default(cls)
        return d is None or d[11].startswith("Unsorted")

    def own_only_unsorted(cls):
        rs = by_cls.get(cls, [])
        return len(rs) == 1 and rs[0][11].startswith("Unsorted")

    out = [r for r in rows if r[0] == "*"]
    for cls in sorted(c for c in by_cls if c != "*"):
        if own_only_unsorted(cls):
            p = S.declaration_by_name(cls).supertype()
            while p is not None and unsorted(p.name()):
                p = p.supertype()
            if p is not None:
                out += [[cls] + r[1:11] + [f"As {p.name()}" + (f": {r[11]}" if r[11] else "")]
                        + r[12:] for r in by_cls[p.name()]]
                continue
        out += by_cls[cls]
    return out


def write(name, rows):
    rows = [r + [""] * (13 - len(r)) for r in inherit(rows)]
    star = [r for r in rows if r[0] == "*"]
    rest = sorted((r for r in rows if r[0] != "*"),
                  key=lambda r: (r[0], r[1], r[12], r[4], r[2], r[3], r[5]))
    styles = {}
    for r in rest + star:  # one style per layer, or the table is ambiguous
        s = tuple(r[7:11])
        layer = r[6].replace("{class}", r[0])
        if "{" not in layer and styles.setdefault(layer, s) != s:
            raise SystemExit(f"{name}: layer {layer} has two styles {styles[layer]} / {s}")
    with open(f"{OUT_DIR}/{name}", "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f, lineterminator="\n")
        w.writerow(HEADER)
        w.writerows([r[0], r[1], r[12]] + r[2:12] for r in rest + star)
    layers = {r[6] for r in rows}
    print(f"{name}: {len(rows)} rows, {len(layers)} layers, "
          f"{sum(1 for r in rows if 'Unsorted' in r[11])} unsorted classes")


print(len(CLASSES), "classes")
write("ncs.csv", ncs_rows())
write("iso.csv", iso_rows())
write("ifc.csv", ifc_rows())
