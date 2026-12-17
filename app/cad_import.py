"""Import the user's own models (STEP / STL) into FORGE as parts, and inspect parts for FEA/edits."""
from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path

import numpy as np

from .cad import CAD_DIR, _slug

INSPECT_RUNNER = r'''
import json, sys
import cadquery as cq
step, out_stl = sys.argv[1], sys.argv[2]
def r(v): return round(v, 3)
try:
    wp = cq.importers.importStep(step)
    vals = [v for v in wp.vals() if isinstance(v, cq.Shape)]
    shape = vals[0] if len(vals) == 1 else cq.Compound.makeCompound(vals)
    cq.exporters.export(cq.Workplane().add(shape), out_stl, tolerance=0.08, angularTolerance=0.15)
    bb = shape.BoundingBox()
    faces = []
    for f in shape.Faces():
        c = f.Center()
        info = {"type": f.geomType(), "area_mm2": r(f.Area()), "center_mm": [r(c.x), r(c.y), r(c.z)],
                "select": "@%s,%s,%s" % (r(c.x), r(c.y), r(c.z))}
        if f.geomType() == "PLANE":
            n = f.normalAt(c)
            info["normal"] = [r(n.x), r(n.y), r(n.z)]
        faces.append(info)
    faces.sort(key=lambda f: -f["area_mm2"])
    extremes = {}
    for sel in (">X", "<X", ">Y", "<Y", ">Z", "<Z"):
        try:
            fs = wp.faces(sel).vals()
            if fs:
                c = fs[0].Center()
                extremes[sel] = {"faces": len(fs), "center_mm": [r(c.x), r(c.y), r(c.z)], "area_mm2": r(sum(f.Area() for f in fs))}
        except Exception:
            pass
    try:
        com = cq.Shape.centerOfMass(shape)
        com = [r(com.x), r(com.y), r(com.z)]
    except Exception:
        com = None
    print(json.dumps({"ok": True, "volume_mm3": shape.Volume(), "area_mm2": shape.Area(),
                      "bbox_mm": [bb.xlen, bb.ylen, bb.zlen], "bbox_min_mm": [r(bb.xmin), r(bb.ymin), r(bb.zmin)],
                      "bbox_max_mm": [r(bb.xmax), r(bb.ymax), r(bb.zmax)], "solids": len(shape.Solids()),
                      "faces_total": len(faces), "valid": shape.isValid(), "center_of_mass_mm": com,
                      "extreme_faces": extremes, "largest_faces": faces[:20],
                      "cylindrical_faces": [f for f in faces if f["type"] == "CYLINDER"][:20]}))
except Exception as e:
    print(json.dumps({"ok": False, "error": "%s: %s" % (type(e).__name__, e)}))
'''


def stl_stats(path: Path) -> dict:
    """Volume / area / bbox / watertightness of a binary or ASCII STL (numpy only)."""
    data = path.read_bytes()
    tris = None
    if len(data) >= 84:
        n = int.from_bytes(data[80:84], "little")
        if 84 + n * 50 == len(data):
            rec = np.frombuffer(data[84:], dtype=np.dtype([("n", "<3f4"), ("v", "<9f4"), ("a", "<u2")]), count=n)
            tris = rec["v"].reshape(-1, 3, 3).astype(float)
    if tris is None:
        nums = re.findall(rb"vertex\s+(\S+)\s+(\S+)\s+(\S+)", data)
        if not nums:
            raise ValueError("could not read the STL file")
        tris = np.array([[float(x) for x in t] for t in nums]).reshape(-1, 3, 3)
    a, b, c = tris[:, 0], tris[:, 1], tris[:, 2]
    vol = float(np.einsum("ij,ij->i", a, np.cross(b, c)).sum() / 6.0)
    area = float(0.5 * np.linalg.norm(np.cross(b - a, c - a), axis=1).sum())
    pts = tris.reshape(-1, 3)
    lo, hi = pts.min(axis=0), pts.max(axis=0)
    _, inv = np.unique(np.round(pts, 4), axis=0, return_inverse=True)
    idx = inv.reshape(-1, 3)
    edges = np.sort(np.concatenate([idx[:, [0, 1]], idx[:, [1, 2]], idx[:, [2, 0]]]), axis=1)
    _, counts = np.unique(edges, axis=0, return_counts=True)
    return {"triangles": int(len(tris)), "volume_mm3": abs(vol), "area_mm2": area, "bbox_mm": (hi - lo).tolist(),
            "bbox_min_mm": lo.round(3).tolist(), "watertight": bool((counts == 2).all())}


def _mass(volume_mm3: float, material: str) -> tuple[str, float]:
    from .tools import _mat
    m = _mat(material)
    return m["name"], round(volume_mm3 * 1e-9 * m["density"] * 1000, 1)


def inspect_part(part: str, material: str = "") -> tuple[dict, dict]:
    """Measure a STEP part and list its faces with ready-to-use selectors (for FEA and edits)."""
    slug = _slug(part)
    folder = CAD_DIR / slug
    step = folder / f"{slug}.step"
    if not step.exists():
        raise ValueError(f"No STEP part named '{part}'. Import one or build it with cad_model.")
    runner_dir = CAD_DIR / "_runner"
    runner_dir.mkdir(parents=True, exist_ok=True)
    runner = runner_dir / "forge_inspect_runner.py"
    runner.write_text(INSPECT_RUNNER, encoding="utf-8")
    p = subprocess.run([sys.executable, str(runner), str(step), str(folder / f"{slug}.stl")],
                       capture_output=True, text=True, timeout=240)
    try:
        info = json.loads((p.stdout.strip().splitlines() or [""])[-1])
    except json.JSONDecodeError:
        raise ValueError(f"could not read the STEP file: {p.stderr[-400:]}")
    if not info.get("ok"):
        raise ValueError(info["error"])
    res = {"name": part, "files": {"step": f"data/cad/{slug}/{slug}.step", "stl": f"data/cad/{slug}/{slug}.stl"},
           "bbox_mm": [round(v, 2) for v in info["bbox_mm"]], "bbox_min_mm": info["bbox_min_mm"],
           "bbox_max_mm": info["bbox_max_mm"], "volume_cm3": round(info["volume_mm3"] / 1000, 3),
           "surface_area_cm2": round(info["area_mm2"] / 100, 2), "solids": info["solids"],
           "faces_total": info["faces_total"], "geometry_valid": info["valid"],
           "center_of_mass_mm": info["center_of_mass_mm"], "extreme_faces": info["extreme_faces"],
           "largest_faces": info["largest_faces"], "cylindrical_faces": info["cylindrical_faces"],
           "selector_help": ("Face selectors for fea_static/fea_thermal: an extreme_faces key ('>Z', '<X', ...) or any "
                             "'select' value like '@12.5,0,30' (the face nearest that point). To modify this part, "
                             f"start cad_model code with: base = load_part('{part}')")}
    stats = {"size mm": " × ".join(f"{v:g}" for v in res["bbox_mm"]), "volume cm³": res["volume_cm3"],
             "solids": res["solids"], "faces": res["faces_total"]}
    if material:
        res["material"], res["mass_g"] = _mass(info["volume_mm3"], material)
        stats["mass g"], stats["material"] = res["mass_g"], res["material"]
    visual = {"kind": "cad", "title": part, "description": "", "stl": f"/files/cad/{slug}/{slug}.stl",
              "step": f"/files/cad/{slug}/{slug}.step", "source": "", "bbox": res["bbox_mm"], "stats": stats,
              "valid": info["valid"]}
    return res, visual


def import_model(src: Path, name: str, material: str = "") -> tuple[dict, dict]:
    """Bring a STEP/STL file into FORGE as a part in data/cad/<slug>/."""
    ext = src.suffix.lower()
    slug = _slug(name)
    folder = CAD_DIR / slug
    folder.mkdir(parents=True, exist_ok=True)
    if ext in (".step", ".stp"):
        dst = folder / f"{slug}.step"
        if src.resolve() != dst.resolve():
            dst.write_bytes(src.read_bytes())
        res, visual = inspect_part(name, material)
        res["imported_as"] = "STEP: full solid model (measure, FEA, edit with load_part, send to Fusion)"
        visual["description"] = f"Imported model · {src.name}"
        return res, visual
    if ext == ".stl":
        dst = folder / f"{slug}.stl"
        if src.resolve() != dst.resolve():
            dst.write_bytes(src.read_bytes())
        st = stl_stats(dst)
        res = {"name": name, "imported_as": "STL mesh: view and measure only. For FEA or CAD edits, import a STEP.",
               "triangles": st["triangles"], "bbox_mm": [round(v, 2) for v in st["bbox_mm"]],
               "volume_cm3": round(st["volume_mm3"] / 1000, 3), "surface_area_cm2": round(st["area_mm2"] / 100, 2),
               "watertight": st["watertight"]}
        stats = {"size mm": " × ".join(f"{v:.4g}" for v in res["bbox_mm"]), "volume cm³": res["volume_cm3"],
                 "triangles": st["triangles"], "watertight": "yes" if st["watertight"] else "NO"}
        if material:
            res["material"], res["mass_g"] = _mass(st["volume_mm3"], material)
            stats["mass g"] = res["mass_g"]
        visual = {"kind": "cad", "title": name, "description": f"Imported mesh · {src.name}",
                  "stl": f"/files/cad/{slug}/{slug}.stl", "step": "", "source": "", "bbox": res["bbox_mm"],
                  "stats": stats, "valid": st["watertight"]}
        return res, visual
    raise ValueError("Import supports .step, .stp and .stl. From Fusion: File > Export > STEP, or use fusion export_to_forge.")
