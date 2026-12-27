# SPDX-License-Identifier: LGPL-2.1-or-later
"""What each Partdown function takes, in words for the forms.

A field is (slot, label, kind, start value, must be given). A slot is the place of an argument or its key.
Kinds: len ang num int bool sketch sketches face faces edges plane point points text features frame expr, or a
tuple of choices.
"""
from partdown.i18n import tr

FEATURES = {
    "extrude": (tr("Extrude"), "extrude", [
        (0, tr("Sketch"), "sketch", "", True), (1, tr("Height"), "len", "10 mm", False),
        ("down", tr("Inward"), "bool", "", False), ("both", tr("Half on each side"), "bool", "", False),
        ("to", tr("Up to the face"), "faces", "", False), ("from", tr("Start offset by"), "len", "", False),
        ("draft", tr("Draft"), "ang", "", False), ("upright", tr("Sides without draft"), "expr", "", False),
        ("wrap", tr("Wrap around"), "faces", "", False)]),
    "cut": (tr("Cut"), "cut", [
        (0, tr("Sketch"), "sketch", "", False), ("depth", tr("Depth (empty: through all)"), "len", "", False),
        ("both", tr("Half on each side"), "bool", "", False), ("from", tr("Start offset by"), "len", "", False),
        ("outside", tr("Keep only the inside"), "bool", "", False), ("draft", tr("Draft"), "ang", "", False),
        ("to", tr("Up to the face"), "faces", "", False), ("axis", tr("Revolve around"), ("x", "y"), "", False),
        ("angle", tr("Angle of revolution"), "ang", "", False), ("wrap", tr("Wrap around"), "faces", "", False),
        ("above", tr("Everything above"), "plane", "", False), ("below", tr("Everything below"), "plane", "", False)]),
    "revolve": (tr("Revolve"), "revolve", [
        (0, tr("Sketch"), "sketch", "", True), ("axis", tr("Axis of the sketch"), ("x", "y"), "y", True),
        ("at", tr("Axis offset by"), "len", "", False), ("angle", tr("Angle (empty: full turn)"), "ang", "", False)]),
    "hole": (tr("Hole"), "hole", [
        (0, "Face", "face", "", True), ("at", tr("Position(s) on the face"), "points", "[0, 0]", True),
        ("d", tr("Diameter"), "len", "5 mm", False), ("thread", tr("or thread"), "thread", "", False),
        ("depth", tr("Depth (empty: through)"), "len", "", False),
        ("counterbore_d", tr("Counterbore: diameter"), "len", "", False),
        ("counterbore_depth", tr("Counterbore: depth"), "len", "", False),
        ("countersink_d", tr("Countersink: diameter"), "len", "", False),
        ("countersink_angle", tr("Countersink: angle"), "ang", "", False), ("point", tr("Drill point"), "ang", "", False),
        ("draft", tr("Draft"), "ang", "", False)]),
    "fillet": (tr("Fillet"), "fillet", [
        (0, tr("Edges"), "edges", "", False), (1, tr("Radius"), "len", "2 mm", False),
        ("between", tr("or between two faces"), "expr", "", False), ("r", tr("Radius between faces"), "len", "", False),
        ("full", tr("Full round of"), "face", "", False)]),
    "chamfer": (tr("Chamfer"), "chamfer", [
        (0, tr("Edges"), "edges", "", True), (1, tr("Size"), "len", "1 mm", True), ("angle", tr("Angle"), "ang", "", False),
        ("along", tr("Measured along"), "faces", "", False)]),
    "shell": (tr("Shell"), "shell", [
        ("open", tr("Open faces"), "faces", "", False), ("wall", tr("Thickness"), "len", "2 mm", True),
        ("inside", tr("Inner corners"), ("round",), "", False), ("except", tr("Particular thicknesses"), "expr", "", False)]),
    "draft": (tr("Draft"), "draft", [
        (0, tr("Faces"), "faces", "", True), ("angle", tr("Angle"), "ang", "2 deg", True),
        ("from", tr("Neutral plane"), "plane", "xy", True), ("both", tr("On both sides"), "bool", "", False)]),
    "rib": (tr("Rib"), "rib", [
        (0, tr("Points of the line"), "points", "[[0, 0], [20 mm, 20 mm]]", True), ("on", tr("Plane"), "plane", "xz", True),
        ("thickness", tr("Thickness"), "len", "3 mm", True), ("toward", tr("Direction"), "expr", "", False)]),
    "thread": (tr("Real thread"), "thread", [
        (0, tr("Cylindrical face"), "faces", "", True), ("pitch", tr("Pitch"), "len", "1 mm", True),
        ("length", tr("Length"), "len", "", False), ("from", tr("Starting from the face"), "face", "", False),
        ("depth", tr("Thread depth"), "len", "", False), ("hand", tr("Hand"), ("left",), "", False)]),
    "repeat": (tr("Linear pattern"), "repeat", [
        (0, tr("Feature(s)"), "features", "", True), ("count", tr("Number, original included"), "int", "3", False),
        ("by", tr("Pitch"), "expr", "[10 mm, 0, 0]", False), ("at", tr("or at the points"), "expr", "", False)]),
    "spin": (tr("Circular pattern"), "spin", [
        (0, tr("Feature(s)"), "features", "", True), ("count", tr("Number, original included"), "int", "6", True),
        ("about", tr("Axis"), ("x", "y", "z"), "z", False), ("step", tr("Angle between copies"), "ang", "", False)]),
    "mirror": (tr("Mirror"), "mirror", [
        (0, tr("Feature(s)"), "features", "", True), ("across", tr("Plane"), "plane", "yz", True)]),
    "loft": (tr("Loft"), "loft", [
        (0, tr("Sketches, in order"), "sketches", "", True), ("guides", tr("Guides"), "expr", "", False),
        ("wall", tr("Wall"), "len", "", False)]),
    "sweep": (tr("Sweep"), "sweep", [
        (0, tr("Sketch"), "sketch", "", True), ("along", tr("Path (points)"), "expr", "[[0, 0, 0], [0, 0, 40 mm], [40 mm, 0, 40 mm]]",
                                              True),
        ("bend", tr("Bend radius"), "len", "5 mm", False), ("to", tr("To the sketch"), "sketch", "", False),
        ("wall", tr("Wall"), "len", "", False)]),
    "tube": (tr("Tube"), "tube", [
        ("along", tr("Path (points)"), "expr", "[[0, 0, 0], [0, 0, 40 mm], [40 mm, 0, 40 mm]]", True),
        ("d", tr("Diameter"), "len", "10 mm", True), ("wall", tr("Wall (empty: solid)"), "len", "", False),
        ("bend", tr("Bend radius"), "len", "15 mm", False)]),
    "offset": (tr("Offset faces"), "offset", [
        (0, tr("Faces"), "faces", "", True), ("by", tr("Distance"), "len", "1 mm", True),
        ("within", tr("Within the sketch"), "sketch", "", False)]),
    "move": (tr("Move faces"), "move", [
        (0, tr("Faces"), "faces", "", True), ("by", tr("Movement"), "expr", "[0, 0, 1 mm]", True)]),
    "delete": (tr("Delete faces"), "delete", [(0, tr("Faces"), "faces", "", True)]),
    "thicken": (tr("Thicken"), "thicken", [
        (0, tr("Faces"), "faces", "", True), (1, tr("Thickness"), "len", "2 mm", True),
        ("side", tr("Side"), ("outside", "inside", "both"), "outside", False)]),
    "fill": (tr("Dome"), "fill", [(0, tr("Faces to replace"), "faces", "", True)]),
    "split": (tr("Split in two"), "split", [
        ("by", tr("Cutting plane"), "plane", "xy", True), ("half", tr("Half to keep (0 below, 1 above)"), "int", "0", True)]),
    "lip": (tr("Lip or groove"), "lip", [
        (0, "Face", "face", "", True), ("along", tr("Along"), "faces", "", True), ("width", tr("Width"), "len", "1 mm", True),
        ("height", tr("Height (negative: groove)"), "len", "1.5 mm", True)]),
    "flange": (tr("Sheet metal bend"), "flange", [
        (0, tr("Edge face of the sheet"), "face", "", True), (1, tr("Overall length"), "len", "20 mm", False), ("angle", tr("Angle"), "ang", "90 deg", False), ("radius", tr("Inner radius"), "len", "2 mm", False),
        ("flat", tr("or flat length"), "len", "", False), ("width", tr("Width"), "len", "", False),
        ("at", tr("Position"), "expr", "", False)]),
    "import": (tr("Import a solid"), "import", [
        (0, tr("STEP file of the project"), "file", "", True), ("origin", tr("Origin"), "expr", "", False),
        ("scale", tr("Scale"), "num", "", False), ("solid", tr("Number of the solid"), "int", "", False)]),
}

SHAPES = {
    "rect": (tr("Rectangle"), "rect", [
        (0, tr("Width"), "len", "20 mm", True), (1, tr("Height"), "len", "10 mm", True), ("center", tr("Center"), "point", "", False),
        ("corner", tr("Corner radius"), "len", "", False), ("turn", tr("Rotation"), "ang", "", False)]),
    "circle": (tr("Circle"), "circle", [
        ("d", tr("Diameter"), "len", "10 mm", False), ("r", tr("or radius"), "len", "", False), ("center", tr("Center"), "point", "", False)]),
    "slot": (tr("Slot"), "slot", [
        ("from", tr("Start"), "point", "[0, 0]", True), ("to", tr("End "), "point", "[20 mm, 0]", True),
        ("width", tr("Width"), "len", "8 mm", True), ("end_width", tr("Width at the end"), "len", "", False)]),
    "polygon": (tr("Polygon"), "polygon", [
        (0, tr("Vertices"), "points", "[[0, 0], [20 mm, 0], [0, 20 mm]]", True), ("corner", tr("Corner radius"), "len", "", False)]),
    "ngon": (tr("Regular polygon"), "ngon", [
        (0, tr("Sides"), "int", "6", True), ("across", tr("Across flats"), "len", "13 mm", True), ("center", tr("Center"), "point", "", False),
        ("turn", tr("Rotation"), "ang", "", False), ("corner", tr("Corner radius"), "len", "", False)]),
    "ellipse": (tr("Ellipse"), "ellipse", [
        (0, tr("Width"), "len", "20 mm", True), (1, tr("Height"), "len", "10 mm", True), ("center", tr("Center"), "point", "", False),
        ("turn", tr("Rotation"), "ang", "", False)]),
    "spline": (tr("Closed curve"), "spline", [(0, tr("Points"), "points", "", True)]),
    "stroke": (tr("Thick stroke"), "stroke", [(0, tr("Points"), "points", "", True), ("width", tr("Width"), "len", "2 mm", True)]),
    "gear": (tr("Gear"), "gear", [
        (0, tr("Teeth"), "int", "20", True), ("module", tr("Module"), "len", "2 mm", True), ("center", tr("Center"), "point", "", False),
        ("turn", tr("Rotation"), "ang", "", False), ("shift", tr("Profile shift"), "num", "", False), ("backlash", tr("Backlash"), "len", "", False),
        ("pressure_angle", tr("Pressure angle"), "ang", "", False), ("arcs", tr("Thin flanks (machining)"), "bool", "", False),
        ("inside", tr("Internal teeth"), "bool", "", False)]),
    "text": ("Text", "text", [
        (0, "Text", "text", tr("\"TEXT\""), True), ("height", tr("Height"), "len", "6 mm", True),
        ("font", tr("Font"), ("sans", "bold", "serif", "mono"), "sans", False), ("at", tr("Position"), "point", "", False),
        ("align", tr("Alignment"), ("center", "left", "right"), "", False), ("italic", tr("Italic"), "bool", "", False)]),
    "import": (tr("SVG or DXF drawing"), "drawing", [
        (0, tr("File of the project"), "file", "", True), ("width", tr("Width"), "len", "", False), ("height", tr("Height"), "len", "", False),
        ("at", tr("Position"), "point", "", False), ("layer", tr("Layer"), "text", "", False)]),
    "path": (tr("Outline"), "path", []),
    "outline": (tr("Outline of the face"), "outline", []),
}

_AXIS = [(0, tr("First frame"), "frame", "", True), (1, tr("Second frame"), "frame", "", True),
         ("same_way", tr("Same way (otherwise face to face)"), "bool", "", False)]
_FOLLOW = [("follows", tr("Follows the joint"), "joint", "", False), ("ratio", tr("Ratio"), "expr", "", False),
           ("per_turn", tr("Advance per turn"), "len", "", False)]
_OFF = [("offset_a", tr("Offset"), "expr", "", False), ("free", tr("Free (closed loop)"), "bool", "", False)]
JOINTS = {
    "fixed": (tr("Fixed"), "fixed", _AXIS + _OFF[:1]),
    "revolute": (tr("Revolute"), "revolute", _AXIS + [("limit", tr("Limits"), "range:deg", "", False), ("at", tr("Position"), "ang", "", False)]
                 + _FOLLOW + _OFF),
    "prismatic": (tr("Prismatic"), "prismatic", _AXIS + [("limit", tr("Limits"), "range:mm", "", False),
                                                     ("at", tr("Position"), "len", "", False)] + _FOLLOW + _OFF),
    "cylindrical": (tr("Cylindrical or screw"), "cylindrical", _AXIS + [
        ("limit", tr("Rotation limits"), "range:deg", "", False), ("limit_z", tr("Sliding limits"), "range:mm", "", False),
        ("at", tr("Angle"), "ang", "", False), ("at_z", tr("Sliding"), "len", "", False), ("pitch", tr("Screw pitch"), "len", "", False)]
        + _OFF),
    "ball": (tr("Ball"), "ball", _AXIS + [("limit", tr("Limit angle"), "ang", "", False)] + _OFF),
    "pin_slot": (tr("Pin in a slot"), "pin_slot", _AXIS + [
        ("limit_x", tr("Sliding limits"), "range:mm", "", False), ("at", tr("Angle"), "ang", "", False),
        ("at_x", tr("Sliding"), "len", "", False)] + _OFF),
    "planar": (tr("Planar"), "planar", _AXIS + [
        ("limit_x", tr("Limits along x"), "range:mm", "", False), ("limit_y", tr("Limits along y"), "range:mm", "", False),
        ("at_x", "x", "len", "", False), ("at_y", "y", "len", "", False), ("at", tr("Angle"), "ang", "", False)] + _OFF),
}

FRAMES = {
    "place": (tr("Frame"), "frame", [
        (0, tr("On the face"), "face", "", False), ("at", tr("Point of the face"), "point", "", False),
        ("origin", tr("or origin"), "expr", "", False), ("z", tr("Direction z"), "expr", "", False), ("x", tr("Direction x"), "expr", "", False)]),
    "axis": (tr("Axis frame"), "frame", [
        (0, tr("Axis of (hole, cylinder)"), "features", "", True), ("at", tr("At the face"), "face", "", True), ("x", tr("Direction x"), "expr", "", False)]),
}

KIND_NAMES = {
    "param": tr("Parameter"), "let": tr("Value"), "sketch": tr("Sketch"), "material": tr("Material"), "color": tr("Color"), "mass": tr("Mass"),
    "com": tr("Center of mass"), "bought": tr("Bought part"), "designation": tr("Designation"), "made": tr("Making"),
    "or_made": tr("Other way of making"), "frame": tr("Frame"), "use": tr("Part"), "joint": tr("Joint"), "close": tr("Loop closure"),
    "pose": tr("Position"), "fit": tr("Fit"), "physics": tr("Dynamics"), "arm": tr("Robot"), "check": tr("Requirement"), "bad": tr("Line to fix"),
    "off": tr("Suspended"), "datum": tr("Datum"), "tolerance": tr("Tolerance"), "feature": tr("Feature"),
}

def spec_of(call_name, kind="feature"):
    table = {"feature": FEATURES, "shape": SHAPES, "joint": JOINTS, "close": JOINTS, "frame": FRAMES}[kind]
    return table.get(call_name)


def title_of(stmt):
    """'Extrusion' for a feature's statement."""
    if stmt.kind in ("feature", "joint", "close", "frame"):
        c = stmt.expr
        s = spec_of(getattr(c, "name", ""), stmt.kind)
        if s:
            return s[0]
        if stmt.kind == "feature":
            return getattr(c, "name", "") or tr("Feature")
    return KIND_NAMES.get(stmt.kind, stmt.kind)


def icon_of(stmt):
    if stmt.kind == "feature":
        s = FEATURES.get(getattr(stmt.expr, "name", ""))
        return s[1] if s else "feature"
    return {"joint": "joint", "close": "joint", "use": "part", "sketch": "sketch", "param": "param", "let": "param",
            "frame": "frame", "bad": "error", "off": "off", "check": "check", "material": "material", "color": "material",
            "pose": "pose", "fit": "thread"}.get(stmt.kind, "note")
