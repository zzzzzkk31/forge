"""FORGE CAD: the model writes CadQuery code, we build a real B-rep solid and export STEP + STL.

The generated code runs in a separate Python process with a timeout, after an
AST check that only allows `cadquery` and `math` and blocks file/system access.
"""
from __future__ import annotations

import ast
import json
import re
import subprocess
import sys
from pathlib import Path

from .memory import DATA_DIR

CAD_DIR = DATA_DIR / "cad"
TIMEOUT_S = 90

ALLOWED_IMPORTS = {"cadquery", "math"}
BLOCKED_NAMES = {"open", "exec", "eval", "compile", "__import__", "globals", "locals", "vars", "input",
                 "breakpoint", "getattr", "setattr", "delattr", "help", "exit", "quit", "memoryview"}
BLOCKED_MODULE_ATTRS = {"os", "sys", "subprocess", "shutil", "socket", "pathlib", "importlib", "builtins"}

RUNNER = r'''
import json, math, sys, traceback
import cadquery as cq
src, out_base = sys.argv[1], sys.argv[2]
code = open(src, encoding="utf-8").read()
import os, re as _re
CAD_ROOT = sys.argv[3] if len(sys.argv) > 3 else ""
def load_part(name):
    """Load an existing FORGE part (imported or built earlier) as a cq.Workplane, to modify it."""
    slug = (_re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_") or "part")[:48]
    path = os.path.join(CAD_ROOT, slug, slug + ".step")
    if not os.path.isfile(path):
        raise ValueError("no part named %r (import it or build it first)" % name)
    return cq.importers.importStep(path)
ns = {"cq": cq, "cadquery": cq, "math": math, "load_part": load_part}
try:
    exec(compile(code, "part.py", "exec"), ns)
    result = ns.get("result")
    if result is None:
        raise ValueError("The code must assign the final model to a variable named `result`.")
    parts = []
    if isinstance(result, cq.Assembly):
        try:
            result.export(out_base + ".step")
        except AttributeError:
            result.save(out_base + ".step")
        shape = result.toCompound()
        parts = [c.name for c in result.children] or [result.name]
    else:
        shape = result.val() if isinstance(result, cq.Workplane) else result
        if isinstance(result, cq.Workplane) and len(result.vals()) > 1:
            shape = cq.Compound.makeCompound([v for v in result.vals() if isinstance(v, cq.Shape)])
        cq.exporters.export(cq.Workplane().add(shape), out_base + ".step")
    cq.exporters.export(cq.Workplane().add(shape), out_base + ".stl", tolerance=0.08, angularTolerance=0.15)
    bb = shape.BoundingBox()
    try:
        com = cq.Shape.centerOfMass(shape)
        com = [round(com.x, 3), round(com.y, 3), round(com.z, 3)]
    except Exception:
        com = None
    solids = len(shape.Solids())
    print(json.dumps({"ok": True, "volume_mm3": shape.Volume(), "area_mm2": shape.Area(),
                      "bbox_mm": [bb.xlen, bb.ylen, bb.zlen], "center_of_mass_mm": com,
                      "solids": solids, "faces": len(shape.Faces()), "valid": shape.isValid(), "parts": parts}))
except Exception as e:
    # point at the line of the user's code, not at cadquery internals
    frames = [f for f in traceback.extract_tb(e.__traceback__) if f.filename == "part.py"]
    where = ""
    if frames:
        ln = frames[-1].lineno
        src_lines = code.splitlines()
        where = f" (at line {ln}: `{src_lines[ln - 1].strip() if 0 < ln <= len(src_lines) else ''}`)"
    print(json.dumps({"ok": False, "error": f"{type(e).__name__}: {e}{where}", "traceback": []}))
'''


def _repair(code: str) -> str:
    """Fix the most common model mistake: a method chain continued on new lines
    without parentheses (`x = cq.Workplane()` newline `    .box(...)`)."""
    import textwrap
    out: list[str] = []
    depth = 0
    for line in textwrap.dedent(code).expandtabs(4).splitlines():
        stripped = line.lstrip()
        if stripped.startswith(".") and out and depth == 0 and out[-1].strip() and not out[-1].lstrip().startswith("#"):
            prev = out[-1].split("#")[0].rstrip() if "#" in out[-1] and out[-1].count('"') % 2 == 0 else out[-1].rstrip()
            out[-1] = prev + stripped.split("  #")[0].rstrip()
        else:
            out.append(line)
        body = stripped.split("#")[0]
        depth = max(0, depth + body.count("(") + body.count("[") + body.count("{")
                    - body.count(")") - body.count("]") - body.count("}"))
    return "\n".join(out)


def _check(code: str) -> str | None:
    try:
        tree = ast.parse(code)
    except SyntaxError as e:
        bad = (e.text or "").rstrip()
        return f"SyntaxError line {e.lineno}: {e.msg}: `{bad}`. Wrap multi-line method chains in parentheses."
    for node in ast.walk(tree):
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            mods = [a.name.split(".")[0] for a in node.names] if isinstance(node, ast.Import) else [(node.module or "").split(".")[0]]
            bad = [m for m in mods if m not in ALLOWED_IMPORTS]
            if bad:
                return f"import of {bad} not allowed (only cadquery and math)"
        if isinstance(node, ast.Name) and node.id in BLOCKED_NAMES | BLOCKED_MODULE_ATTRS:
            return f"use of '{node.id}' is not allowed in CAD code"
        if isinstance(node, ast.Attribute) and node.attr.startswith("__"):
            return "dunder attribute access is not allowed in CAD code"
    return None


def _slug(name: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_")
    return (s or "part")[:48]


def cad_model(name: str, code: str, material: str = "", description: str = "") -> tuple[dict, dict | None]:
    code = _repair(code)
    err = _check(code)
    if err:
        raise ValueError(err)
    slug = _slug(name)
    folder = CAD_DIR / slug
    folder.mkdir(parents=True, exist_ok=True)
    src = folder / f"{slug}.py"
    src.write_text(f"# {name}\n# {description}\n{code}\n" if description else code, encoding="utf-8")
    runner_dir = CAD_DIR / "_runner"          # own folder: nothing on its import path can shadow cadquery/math
    runner_dir.mkdir(parents=True, exist_ok=True)
    runner = runner_dir / "forge_cad_runner.py"
    runner.write_text(RUNNER, encoding="utf-8")
    try:
        proc = subprocess.run([sys.executable, str(runner), str(src), str(folder / slug), str(CAD_DIR)],
                              capture_output=True, text=True, timeout=TIMEOUT_S, cwd=str(folder))
    except subprocess.TimeoutExpired:
        raise ValueError(f"CAD build timed out after {TIMEOUT_S}s - simplify the geometry (fewer fillets/booleans)")
    line = (proc.stdout.strip().splitlines() or [""])[-1]
    try:
        info = json.loads(line)
    except json.JSONDecodeError:
        raise ValueError(f"CAD process failed: {proc.stderr.strip()[-600:] or 'no output'}")
    if not info.get("ok"):
        raise ValueError(f"{info['error']}\n" + "\n".join(info.get("traceback", [])))

    res = {"name": name, "files": {"step": f"data/cad/{slug}/{slug}.step", "stl": f"data/cad/{slug}/{slug}.stl",
                                   "source": f"data/cad/{slug}/{slug}.py"},
           "bbox_mm": [round(v, 2) for v in info["bbox_mm"]], "volume_cm3": round(info["volume_mm3"] / 1000, 3),
           "surface_area_cm2": round(info["area_mm2"] / 100, 2), "center_of_mass_mm": info["center_of_mass_mm"],
           "solids": info["solids"], "faces": info["faces"], "geometry_valid": info["valid"]}
    if info.get("parts"):
        res["assembly_parts"] = info["parts"]
    warnings = []
    if info["solids"] > 1 and not info.get("parts"):
        warnings.append(f"The part consists of {info['solids']} separate, unconnected bodies. Features probably do not "
                        "overlap: check your translate() offsets (box/cylinder are centred on the origin), and use "
                        "cut() for holes and pockets, not union().")
    if not info["valid"]:
        warnings.append("Geometry is not a valid solid - simplify booleans/fillets.")
    if warnings:
        res["warnings"] = warnings
    if material:
        from .tools import _mat
        m = _mat(material)
        res["material"] = m["name"]
        res["mass_g"] = round(info["volume_mm3"] * 1e-9 * m["density"] * 1000, 1)
    stats = {"size mm": " × ".join(f"{v:g}" for v in res["bbox_mm"]), "volume cm³": res["volume_cm3"],
             "solids": res["solids"], "faces": res["faces"]}
    if "mass_g" in res:
        stats["mass g"] = res["mass_g"]
        stats["material"] = res["material"]
    visual = {"kind": "cad", "title": name, "description": description,
              "stl": f"/files/cad/{slug}/{slug}.stl", "step": f"/files/cad/{slug}/{slug}.step",
              "source": f"/files/cad/{slug}/{slug}.py", "bbox": res["bbox_mm"], "stats": stats,
              "valid": info["valid"]}
    return res, visual
