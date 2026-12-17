"""FORGE manufacturing: sheet-metal parts (3-D + flat pattern DXF) and 2.5-D CNC toolpaths (G-code)."""
from __future__ import annotations

import json
import math
import re
import subprocess
import sys
from pathlib import Path

from .cad import CAD_DIR, _slug, cad_model

# ======================================================================= sheet metal
EDGES = {"east": 0, "north": 90, "west": 180, "south": 270}


def _dxf(entities: list[str]) -> str:
    """Minimal ASCII DXF (R12): LINE/CIRCLE entities on layers CUT and BEND (mm)."""
    head = ["0", "SECTION", "2", "HEADER", "9", "$INSUNITS", "70", "4", "0", "ENDSEC",
            "0", "SECTION", "2", "TABLES", "0", "TABLE", "2", "LAYER", "70", "2",
            "0", "LAYER", "2", "CUT", "70", "0", "62", "7", "6", "CONTINUOUS",
            "0", "LAYER", "2", "BEND", "70", "0", "62", "1", "6", "DASHED", "0", "ENDTAB", "0", "ENDSEC",
            "0", "SECTION", "2", "ENTITIES"]
    return "\n".join(head + entities + ["0", "ENDSEC", "0", "EOF"]) + "\n"


def _line(a, b, layer="CUT"):
    return ["0", "LINE", "8", layer, "10", f"{a[0]:.4f}", "20", f"{a[1]:.4f}", "11", f"{b[0]:.4f}", "21", f"{b[1]:.4f}"]


def _circle(c, r, layer="CUT"):
    return ["0", "CIRCLE", "8", layer, "10", f"{c[0]:.4f}", "20", f"{c[1]:.4f}", "40", f"{r:.4f}"]


def sheet_metal(name: str, thickness_mm: float, length_mm: float, width_mm: float, flanges: list[dict] | None = None,
                holes: list[dict] | None = None, material: str = "al_5052", bend_radius_mm: float | None = None,
                k_factor: float = 0.44) -> tuple[dict, dict | None]:
    """Sheet-metal part: base length x width (OUTSIDE dimensions), flanges on edges east/north/west/south
    ({edge, height_mm (outside), angle_deg (90 default, up)}), round holes in the base ({x_mm, y_mm, d_mm} from the
    centre). Builds the 3-D STEP via cad_model and writes the flat pattern DXF with bend lines + bend table."""
    T = float(thickness_mm)
    R = float(bend_radius_mm if bend_radius_mm is not None else T)        # common rule: inside radius = thickness
    flanges = flanges or []
    holes = holes or []
    fl = {}
    for f in flanges:
        e = f.get("edge", "").lower()
        if e not in EDGES:
            raise ValueError("flange edge must be east, north, west or south")
        ang = float(f.get("angle_deg", 90))
        if not 10 <= ang <= 135:
            raise ValueError("flange angle must be between 10 and 135 degrees")
        H = float(f["height_mm"])
        if H < R + T + 2 * T:
            raise ValueError(f"{e} flange is too short: minimum outside height ~ R + 3T = {R + 3 * T:.1f} mm")
        fl[e] = {"height": H, "angle": ang}
    L, W = float(length_mm), float(width_mm)
    sb = lambda e: math.tan(math.radians(fl[e]["angle"]) / 2) * (R + T) if e in fl else 0.0   # outside setback
    xw, xe, ys, yn = -L / 2 + sb("west"), L / 2 - sb("east"), -W / 2 + sb("south"), W / 2 - sb("north")
    if xe - xw < 2 * T or yn - ys < 2 * T:
        raise ValueError("base too small for these flanges and bend radius")
    # --- bend table + flat strips
    table, ext = [], {}
    for e, f in fl.items():
        th = math.radians(f["angle"])
        BA = th * (R + k_factor * T)
        leg = f["height"] - sb(e) if f["angle"] <= 90 else f["height"] - (R + T)
        ext[e] = BA + leg
        table.append({"edge": e, "angle_deg": f["angle"], "inside_radius_mm": R, "bend_allowance_mm": round(BA, 3),
                      "bend_deduction_mm": round(2 * sb(e) - BA, 3), "flat_leg_mm": round(leg, 3)})
    es, ee, en, ew = (ext.get(k, 0.0) for k in ("south", "east", "north", "west"))
    pts = [(xw, ys - es), (xe, ys - es), (xe, ys), (xe + ee, ys), (xe + ee, yn), (xe, yn), (xe, yn + en), (xw, yn + en),
           (xw, yn), (xw - ew, yn), (xw - ew, ys), (xw, ys)]
    poly = []
    for p in pts:
        if not poly or abs(p[0] - poly[-1][0]) > 1e-6 or abs(p[1] - poly[-1][1]) > 1e-6:
            poly.append(p)
    if abs(poly[0][0] - poly[-1][0]) < 1e-6 and abs(poly[0][1] - poly[-1][1]) < 1e-6:
        poly.pop()
    ents = []
    for i in range(len(poly)):
        ents += _line(poly[i], poly[(i + 1) % len(poly)])
    bends = []
    for e, f in fl.items():
        BA = next(t["bend_allowance_mm"] for t in table if t["edge"] == e)
        if e == "east":
            segs = [((xe, ys), (xe, yn)), ((xe + BA, ys), (xe + BA, yn))]
        elif e == "west":
            segs = [((xw, ys), (xw, yn)), ((xw - BA, ys), (xw - BA, yn))]
        elif e == "north":
            segs = [((xw, yn), (xe, yn)), ((xw, yn + BA), (xe, yn + BA))]
        else:
            segs = [((xw, ys), (xe, ys)), ((xw, ys - BA), (xe, ys - BA))]
        for a, b in segs:
            ents += _line(a, b, "BEND")
            bends.append([a, b])
    for h in holes:
        x, y, d = float(h["x_mm"]), float(h["y_mm"]), float(h["d_mm"])
        if not (xw + d / 2 + T <= x <= xe - d / 2 - T and ys + d / 2 + T <= y <= yn - d / 2 - T):
            raise ValueError(f"hole at ({x},{y}) is too close to a bend: keep it >= T + radius inside the flat base")
        ents += _circle((x, y), d / 2)
    slug = _slug(name)
    folder = CAD_DIR / slug
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"{slug}_flat.dxf").write_text(_dxf(ents), encoding="utf-8")
    # --- 3-D model as CadQuery code (so it gets STEP/STL, mass, FEA, Fusion like any part)
    code = [f"T, R = {T}, {R}", f"xw, xe, ys, yn = {xw:.4f}, {xe:.4f}, {ys:.4f}, {yn:.4f}",
            "base = cq.Workplane('XY').box(xe - xw, yn - ys, T, centered=False).translate((xw, ys, 0))",
            "part = base"]
    for e, f in fl.items():
        ang = f["angle"]
        H = f["height"]
        # canonical flange on the +X edge at x = edge, spanning width w along Y, then rotated into place
        edge, w, rot, yc = {"east": (xe, yn - ys, 0, (ys + yn) / 2), "west": (-xw, yn - ys, 180, -(ys + yn) / 2),
                            "north": (yn, xe - xw, 90, -(xw + xe) / 2), "south": (-ys, xe - xw, 270, (xw + xe) / 2)}[e]
        leg = next(t["flat_leg_mm"] for t in table if t["edge"] == e)
        code += [
            f"# {e} flange: {ang} deg, outside height {H} mm",
            f"cx, cz, a = {edge:.4f}, T + R, math.radians({ang})",
            f"bend = (cq.Workplane('XZ').moveTo(cx, cz - (R + T))"
            f".threePointArc((cx + (R + T) * math.sin(a / 2), cz - (R + T) * math.cos(a / 2)), (cx + (R + T) * math.sin(a), cz - (R + T) * math.cos(a)))"
            f".lineTo(cx + R * math.sin(a), cz - R * math.cos(a))"
            f".threePointArc((cx + R * math.sin(a / 2), cz - R * math.cos(a / 2)), (cx, cz - R)).close()"
            f".extrude({w / 2:.4f}, both=True))",
            f"leg = (cq.Workplane('XY').box(T, {w:.4f}, {leg:.4f}, centered=(False, True, False))"
            f".rotate((0, 0, 0), (0, 1, 0), {ang} - 90).translate((cx + R * math.sin(a), 0, cz - R * math.cos(a))))",
            f"fl = bend.union(leg).translate((0, {yc:.4f}, 0)).rotate((0, 0, 0), (0, 0, 1), {rot})",
            "part = part.union(fl)"]
    for h in holes:
        code.append(f"part = part.cut(cq.Workplane('XY').circle({float(h['d_mm']) / 2}).extrude(T * 3).translate(({float(h['x_mm'])}, {float(h['y_mm'])}, -T)))")
    code.append("result = part")
    mat_key = material if material != "al_5052" else "al_6061_t6"
    res3d, vis3d = cad_model(name, "\n".join(code), mat_key, f"sheet metal {T} mm, R{R}, K {k_factor}")
    flat_w = max(p[0] for p in poly) - min(p[0] for p in poly)
    flat_h = max(p[1] for p in poly) - min(p[1] for p in poly)
    res = {"name": name, "thickness_mm": T, "inside_bend_radius_mm": R, "k_factor": k_factor,
           "flat_pattern_mm": [round(flat_w, 3), round(flat_h, 3)], "bends": table,
           "files": {**res3d["files"], "flat_dxf": f"data/cad/{slug}/{slug}_flat.dxf"},
           "mass_g": res3d.get("mass_g"), "bbox_mm": res3d["bbox_mm"], "geometry_valid": res3d["geometry_valid"],
           "notes": ("Flat pattern from bend allowance BA = angle x (R + K*T). K 0.44 suits air bending of mild steel/aluminium "
                     "with R ~ T; check your shop's K-factor and minimum flange length (die width). Corner reliefs come from "
                     "the bend setbacks. DXF layers: CUT (laser outline + holes) and BEND (bend lines).")}
    vis = {"kind": "flat", "title": f"{name} · flat pattern", "outline": [list(map(lambda v: round(v, 3), p)) for p in poly],
           "bends": bends, "holes": [[float(h["x_mm"]), float(h["y_mm"]), float(h["d_mm"])] for h in holes],
           "dxf": f"/files/cad/{slug}/{slug}_flat.dxf", "step": vis3d["step"], "stl": vis3d["stl"],
           "stats": {"thickness mm": T, "bend R mm": R, "K": k_factor, "flat mm": f"{flat_w:.1f} × {flat_h:.1f}",
                     "bends": len(table), "mass g": res3d.get("mass_g", "n/a")}, "table": table}
    return res, vis


# ======================================================================= CNC 2.5-D toolpaths
CUT_DATA = {   # material class: (surface speed m/min carbide, chip load mm/tooth per mm of tool diameter, max depth/pass x D)
    "aluminium": (250, 0.010, 0.5), "steel": (90, 0.006, 0.25), "stainless": (60, 0.005, 0.2), "titanium": (45, 0.005, 0.15),
    "plastic": (300, 0.020, 1.0), "wood": (400, 0.025, 1.0), "composite": (150, 0.008, 0.5),
}

CNC_RUNNER = r'''
import json, sys, math
import cadquery as cq
step, tool_r, n_samples = sys.argv[1], float(sys.argv[2]), int(sys.argv[3])
wp = cq.importers.importStep(step)
shape = wp.val()
bb = shape.BoundingBox()
zmid = (bb.zmin + bb.zmax) / 2
sec = cq.Workplane("XY").add(shape).section(zmid - bb.zmin if False else zmid)
def pts_of(wire):
    out = []
    for e in wire.Edges():
        n = max(2, int(e.Length() / 0.5)) if e.geomType() != "LINE" else 2
        for i in range(n):
            p = e.positionAt(i / (n - 1)) if n > 1 else e.startPoint()
            out.append([round(p.x, 4), round(p.y, 4)])
    return out
faces = sec.faces().vals()
if not faces:
    print(json.dumps({"ok": False, "error": "no planar section found - is this a plate-like part (Z = thickness)?"})); sys.exit()
result = {"ok": True, "thickness": bb.zlen, "zmin": bb.zmin, "contours": []}
for f in faces:
    outer = f.outerWire()
    try:
        o = outer.offset2D(tool_r, "arc")[0]
    except Exception:
        o = outer
    result["contours"].append({"kind": "outer", "points": pts_of(o), "length": o.Length()})
    for iw in f.innerWires():
        bbw = iw.BoundingBox()
        try:
            off = iw.offset2D(-tool_r, "arc") if min(bbw.xlen, bbw.ylen) > 2 * tool_r * 1.05 else []
        except Exception:
            off = []
        if not off:
            c = iw.Center(); bb2 = iw.BoundingBox()
            result["contours"].append({"kind": "too_small", "center": [c.x, c.y], "size": [bb2.xlen, bb2.ylen]})
            continue
        result["contours"].append({"kind": "inner", "points": pts_of(off[0]), "length": off[0].Length(),
                                   "center": [iw.Center().x, iw.Center().y], "size": [iw.BoundingBox().xlen, iw.BoundingBox().ylen]})
print(json.dumps(result))
'''


def _material_class(material: str) -> str:
    m = material.lower()
    for key, cls in (("al", "aluminium"), ("alu", "aluminium"), ("stainless", "stainless"), ("304", "stainless"), ("ti", "titanium"),
                     ("steel", "steel"), ("pla", "plastic"), ("petg", "plastic"), ("abs", "plastic"), ("nylon", "plastic"),
                     ("pom", "plastic"), ("acetal", "plastic"), ("hdpe", "plastic"), ("wood", "wood"), ("ply", "wood"), ("mdf", "wood"),
                     ("cfrp", "composite"), ("gfrp", "composite"), ("g10", "composite"), ("fr4", "composite")):
        if m.startswith(key) or key in m:
            return cls
    return "aluminium"


def cnc_toolpath(part: str, material: str, tool_diameter_mm: float = 3.175, flutes: int = 2,
                 spindle_max_rpm: float = 24000, safe_z_mm: float = 5.0, tabs: int = 4, tab_height_mm: float | None = None,
                 stock_overcut_mm: float = 0.3) -> tuple[dict, dict | None]:
    """2.5-D CNC profile for a plate-like part (Z = thickness): inner cut-outs/holes first, then the outline with
    holding tabs, multiple step-downs, cutter compensation, feeds and speeds -> G-code (.nc) and preview."""
    slug = _slug(part)
    step = CAD_DIR / slug / f"{slug}.step"
    if not step.exists():
        raise ValueError(f"No STEP part named '{part}'.")
    D = float(tool_diameter_mm)
    runner = CAD_DIR / "_runner" / "forge_cnc_runner.py"
    runner.parent.mkdir(parents=True, exist_ok=True)
    runner.write_text(CNC_RUNNER, encoding="utf-8")
    p = subprocess.run([sys.executable, str(runner), str(step), str(D / 2), "200"], capture_output=True, text=True, timeout=180)
    try:
        geo = json.loads((p.stdout.strip().splitlines() or ["{}"])[-1])
    except json.JSONDecodeError:
        raise ValueError("could not slice the part: " + p.stderr[-300:])
    if not geo.get("ok"):
        raise ValueError(geo.get("error", "slice failed"))
    cls = _material_class(material)
    vc, fz_per_d, doc_x = CUT_DATA[cls]
    rpm = min(spindle_max_rpm, vc * 1000 / (math.pi * D))
    fz = fz_per_d * D
    feed = rpm * flutes * fz
    plunge = feed * 0.3
    t = geo["thickness"]
    depth = t + stock_overcut_mm
    doc = max(0.1, min(doc_x * D, depth))
    passes = math.ceil(depth / doc)
    th = tab_height_mm if tab_height_mm is not None else max(0.4, min(1.5, t * 0.3))
    warn = [f"{c['size'][0]:.1f} x {c['size'][1]:.1f} mm feature at ({c['center'][0]:.1f}, {c['center'][1]:.1f}) is smaller than the "
            f"{D} mm tool: drill it or use a smaller cutter" for c in geo["contours"] if c["kind"] == "too_small"]
    g = [f"( FORGE CNC · {part} · {material} [{cls}] · tool D{D} {flutes}F )", "G21 G90 G17 G94", "G54",
         f"( spindle {rpm:.0f} rpm · feed {feed:.0f} mm/min · plunge {plunge:.0f} mm/min · {passes} passes of {doc:.2f} mm )",
         f"M3 S{rpm:.0f}", f"G0 Z{safe_z_mm:.3f}"]
    z_top = geo["zmin"] + t
    path_len = 0.0
    preview = []
    order = [c for c in geo["contours"] if c["kind"] == "inner"] + [c for c in geo["contours"] if c["kind"] == "outer"]
    for c in order:
        pts = c["points"]
        if len(pts) < 2:
            continue
        g.append(f"( {c['kind']} contour, {c['length']:.1f} mm )")
        g.append(f"G0 X{pts[0][0]:.3f} Y{pts[0][1]:.3f}")
        tab_idx = set()
        if c["kind"] == "outer" and tabs:
            step_i = max(1, len(pts) // tabs)
            for k in range(tabs):
                tab_idx.update(range(k * step_i + step_i // 2 - 1, k * step_i + step_i // 2 + 2))
        for pss in range(1, passes + 1):
            z = z_top - min(depth, pss * doc)
            last = pss == passes
            g.append(f"G1 Z{z:.3f} F{plunge:.0f}")
            for i, (x, y) in enumerate(pts[1:] + [pts[0]], start=1):
                zz = max(z, z_top - t + th) if (last and c["kind"] == "outer" and i in tab_idx) else z
                g.append(f"G1 X{x:.3f} Y{y:.3f} Z{zz:.3f} F{feed:.0f}")
            path_len += c["length"]
        g.append(f"G0 Z{safe_z_mm:.3f}")
        preview.append({"kind": c["kind"], "points": pts})
    g += ["M5", "G0 Z{:.3f}".format(safe_z_mm + 10), "M30"]
    folder = CAD_DIR / slug
    nc = folder / f"{slug}_{cls}_D{D:g}.nc"
    nc.write_text("\n".join(g).replace("·", "-") + "\n", encoding="ascii", errors="replace")   # controllers want plain ASCII
    minutes = path_len / feed + passes * len(order) * 0.05
    res = {"part": part, "material_class": cls, "tool_diameter_mm": D, "flutes": flutes, "spindle_rpm": round(rpm),
           "feed_mm_min": round(feed), "plunge_mm_min": round(plunge), "chip_load_mm": round(fz, 4),
           "depth_per_pass_mm": round(doc, 3), "passes": passes, "stock_thickness_mm": round(t, 3),
           "tabs": tabs, "tab_height_mm": round(th, 2), "contours": len(order), "cut_length_mm": round(path_len),
           "estimated_cycle_min": round(minutes, 1), "gcode": f"data/cad/{slug}/{nc.name}", "warnings": warn,
           "notes": ("2.5-D profile: Z0 = stock top at the part's top face, work offset G54 at the part origin. Cutter "
                     "compensation is in the path (no G41/G42). Dry-run in a G-code simulator (e.g. CAMotics, NC Viewer) "
                     "before cutting; adjust feeds to your machine's rigidity.")}
    vis = {"kind": "toolpath", "title": f"{part} · CNC D{D:g}", "paths": preview, "gcode": f"/files/cad/{slug}/{nc.name}",
           "stats": {"rpm": round(rpm), "feed mm/min": round(feed), "passes": passes, "depth/pass": round(doc, 2),
                     "cut length mm": round(path_len), "time min": round(minutes, 1)}, "warnings": warn}
    return res, vis
