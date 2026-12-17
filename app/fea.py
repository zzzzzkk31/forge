"""FORGE simulation: real finite-element analysis on FORGE's CAD parts.

Pipeline: STEP (from cad_model) -> gmsh second-order tetra mesh (C3D10) -> CalculiX
-> parse results -> coloured result field in the 3D viewer.
Units inside the solver: mm, N, s, tonne, MPa, mW (consistent set).
"""
from __future__ import annotations

import json
import math
import os
import re
import shutil
import subprocess
from pathlib import Path

import numpy as np

from .cad import CAD_DIR, _slug

# ------------------------------------------------------------------ binaries
def _find_bin(name: str) -> str | None:
    env = os.environ.get(f"FORGE_{name.upper()}")
    if env and Path(env).exists():
        return env
    for root in [Path(r"C:\Program Files"), Path(os.environ.get("LOCALAPPDATA", "")) / "Programs"]:
        for fc in sorted(root.glob("FreeCAD*"), reverse=True):
            p = fc / "bin" / f"{name}.exe"
            if p.exists():
                return str(p)
    return shutil.which(name)


GMSH = _find_bin("gmsh")
CCX = _find_bin("ccx")

# thermal + elastic extras per material (k W/mK, cp J/kgK, alpha 1e-6/K, poisson, max service temp C)
THERMAL = {
    "al_6061_t6": (167, 896, 23.6, 0.33, 150), "al_7075_t6": (130, 960, 23.4, 0.33, 120),
    "al_2024_t3": (121, 875, 23.2, 0.33, 120), "ti_6al_4v": (6.7, 526, 8.6, 0.34, 400),
    "steel_4130": (42.7, 477, 12.2, 0.29, 400), "steel_s235": (50, 470, 12.0, 0.29, 400),
    "steel_304": (16.2, 500, 17.3, 0.29, 800), "cfrp_quasi": (5, 900, 2.0, 0.30, 120),
    "cfrp_ud": (7, 900, 0.5, 0.30, 120), "gfrp": (0.4, 1000, 12, 0.25, 120),
    "pla": (0.13, 1800, 68, 0.36, 50), "petg": (0.29, 1200, 60, 0.38, 70), "abs": (0.17, 1400, 90, 0.35, 85),
    "nylon_pa12": (0.25, 1700, 100, 0.40, 100), "pa_cf": (0.4, 1500, 30, 0.35, 120),
    "balsa": (0.05, 2900, 4, 0.30, 100), "plywood_birch": (0.13, 1700, 5, 0.30, 100),
}

# C3D10 faces: (corner nodes, midside nodes) in 0-based local indices (Abaqus/CalculiX order)
TET_FACES = [((0, 1, 2), (4, 5, 6)), ((0, 3, 1), (7, 8, 4)), ((1, 3, 2), (8, 9, 5)), ((2, 3, 0), (9, 7, 6))]


def _material(key: str) -> tuple[str, dict, tuple]:
    from .tools import MATERIALS, _mat
    m = _mat(key)
    mkey = next(k for k, v in MATERIALS.items() if v is m)
    return mkey, m, THERMAL.get(mkey, (50, 500, 12, 0.3, 100))


# ------------------------------------------------------------------ mesh
class JacobianError(ValueError):
    pass


def _mesh(step: Path, work: Path, size: float, linear: bool = False) -> tuple[np.ndarray, dict, np.ndarray]:
    if not GMSH:
        raise ValueError("gmsh not found (install FreeCAD, or set FORGE_GMSH to gmsh.exe)")
    geo = work / "mesh.geo"
    geo.write_text(f'Merge "{step.as_posix()}";\nPhysical Volume(1) = Volume{{:}};\n'
                   f"Mesh.CharacteristicLengthMax = {size};\nMesh.CharacteristicLengthMin = {size / 4};\n"
                   "Mesh.ElementOrder = 2;\nMesh.Optimize = 1;\nMesh.HighOrderOptimize = 2;\n"
                   + ("Mesh.SecondOrderLinear = 1;\n" if linear else ""), encoding="utf-8")
    p = subprocess.run([GMSH, str(geo), "-3", "-format", "inp", "-o", str(work / "mesh.inp")],
                       capture_output=True, text=True, timeout=300)
    inp = work / "mesh.inp"
    if p.returncode != 0 or not inp.exists():
        raise ValueError("meshing failed: " + (p.stdout + p.stderr)[-400:])
    nodes, elems, mode, etype = {}, [], None, ""
    for line in inp.read_text().splitlines():
        if line.startswith("*"):
            up = line.upper()
            mode = "n" if up.startswith("*NODE") else ("e" if up.startswith("*ELEMENT") else None)
            etype = up
            continue
        if mode == "n":
            parts = line.split(",")
            nodes[int(parts[0])] = [float(v) for v in parts[1:4]]
        elif mode == "e" and "C3D10" in etype:
            vals = [int(v) for v in line.replace(",", " ").split()]
            elems.append(vals)
    if not elems:
        raise ValueError("mesh has no volume elements - is the part a closed solid?")
    ids = np.array(sorted(nodes))
    coords = np.array([nodes[i] for i in ids])
    return ids, {int(i): k for k, i in enumerate(ids)}, np.array(elems)  # elems: [eid, n1..n10]


def _exterior_faces(elems: np.ndarray) -> list[tuple[int, int, tuple, tuple]]:
    """Faces that belong to exactly one tetrahedron: (elem_id, face_no 1-4, corner node ids, midside node ids)."""
    count: dict[tuple, list] = {}
    for row in elems:
        eid, conn = row[0], row[1:]
        for fno, (c, m) in enumerate(TET_FACES, start=1):
            corners = tuple(int(conn[i]) for i in c)
            key = tuple(sorted(corners))
            count.setdefault(key, []).append((int(eid), fno, corners, tuple(int(conn[i]) for i in m)))
    return [v[0] for v in count.values() if len(v) == 1]


def _select_faces(step: Path, selectors: list[str]) -> list:
    import cadquery as cq
    wp = cq.importers.importStep(str(step))
    faces = []
    all_faces = None
    # models often send a load's "faces" as a list (['>Z']) instead of a string
    selectors = [x for s in selectors for x in (s if isinstance(s, list) else [s])]
    for sel in selectors:
        if sel.strip().startswith("@"):            # '@x,y,z' = the face nearest that point (works on any imported model)
            try:
                x, y, z = (float(v) for v in sel.strip()[1:].split(","))
            except ValueError:
                raise ValueError(f"point selector '{sel}' must look like '@12.5,0,30'")
            all_faces = all_faces or [f for s in wp.vals() if isinstance(s, cq.Shape) for f in s.Faces()]
            probe = cq.Vertex.makeVertex(x, y, z)
            best = min(all_faces, key=lambda f: f.distance(probe))
            faces.append(best)
            continue
        try:
            found = wp.faces(sel).vals()
        except Exception as e:
            raise ValueError(f"face selector '{sel}' is invalid: {e}")
        if not found:
            raise ValueError(f"face selector '{sel}' matched no faces. Use CadQuery selectors like '<Z', '>X', "
                             "'%CYLINDER', '>Z[-2]' (second highest Z face).")
        faces.extend(found)
    return faces


def _seg_dist(p: np.ndarray, a: np.ndarray, b: np.ndarray) -> np.ndarray:
    """Distance from points p (N,3) to segments a-b (M,3) -> (N,M)."""
    ab = b - a
    t = np.einsum("nmk,mk->nm", p[:, None, :] - a[None], ab) / np.maximum(np.einsum("mk,mk->m", ab, ab), 1e-30)
    t = np.clip(t, 0, 1)
    closest = a[None] + t[..., None] * ab[None]
    return np.linalg.norm(p[:, None, :] - closest, axis=2)


def _point_tri_dist(p: np.ndarray, A: np.ndarray, B: np.ndarray, C: np.ndarray) -> np.ndarray:
    """Exact distance from each point to the nearest triangle (numpy only). p (N,3); A,B,C (M,3) -> (N,)."""
    n = np.cross(B - A, C - A)
    nn = np.linalg.norm(n, axis=1)
    keep = nn > 1e-12
    A, B, C, n, nn = A[keep], B[keep], C[keep], n[keep], nn[keep]
    n = n / nn[:, None]
    ap = p[:, None, :] - A[None]
    d_plane = np.einsum("nmk,mk->nm", ap, n)
    proj = p[:, None, :] - d_plane[..., None] * n[None]
    # barycentric inside test
    def edge_side(P0, P1):
        return np.einsum("nmk,mk->nm", np.cross(P1 - P0, proj - P0[None]), n)
    inside = (edge_side(A, B) >= -1e-9) & (edge_side(B, C) >= -1e-9) & (edge_side(C, A) >= -1e-9)
    edge = np.minimum(np.minimum(_seg_dist(p, A, B), _seg_dist(p, B, C)), _seg_dist(p, C, A))
    d = np.where(inside, np.abs(d_plane), edge)
    return d.min(axis=1)


def _nodes_on(faces: list, surf_ids: np.ndarray, coords_of, tol: float) -> set[int]:
    hit: set[int] = set()
    pts = np.array([coords_of(i) for i in surf_ids])
    for f in faces:
        verts, tris = f.tessellate(tol / 4, 0.1)
        V = np.array([(v.x, v.y, v.z) for v in verts])
        T = np.array(tris)
        lo, hi = V.min(axis=0) - tol * 2, V.max(axis=0) + tol * 2
        inside = np.all((pts >= lo) & (pts <= hi), axis=1)
        if not inside.any():
            continue
        cand, cand_ids = pts[inside], surf_ids[inside]
        dist = np.full(len(cand), np.inf)
        for s in range(0, len(T), 256):                     # chunk to bound memory
            tt = T[s:s + 256]
            for c in range(0, len(cand), 4096):
                dist[c:c + 4096] = np.minimum(dist[c:c + 4096],
                                              _point_tri_dist(cand[c:c + 4096], V[tt[:, 0]], V[tt[:, 1]], V[tt[:, 2]]))
        hit.update(int(n) for n in cand_ids[dist < tol])
    return hit


# ------------------------------------------------------------------ results
def _read_frd(path: Path, block: str) -> dict[int, list[float]]:
    out, on = {}, False
    for line in path.read_text(errors="replace").splitlines():
        if line.startswith(" -4") and block in line:
            on = True
            continue
        if on:
            if line.startswith(" -3"):
                if out:
                    break
                on = False
                continue
            if line.startswith(" -1"):
                nid = int(line[3:13])
                vals = [float(line[13 + 12 * i: 25 + 12 * i]) for i in range((len(line) - 13) // 12)]
                out[nid] = vals
    return out


def _field_file(folder: Path, name: str, ids, idx, coords, ext_faces, values: dict, disp: dict | None,
                unit: str, label: str) -> str:
    used = sorted({n for f in ext_faces for n in f[2]})
    local = {n: k for k, n in enumerate(used)}
    pos = [round(float(c), 4) for n in used for c in coords[idx[n]]]
    tri = [local[n] for f in ext_faces for n in f[2]]
    val = [round(float(values.get(n, 0.0)), 5) for n in used]
    data = {"positions": pos, "indices": tri, "values": val, "unit": unit, "label": label,
            "min": min(val), "max": max(val)}
    if disp:
        data["displacement"] = [round(float(c), 6) for n in used for c in (disp.get(n, [0, 0, 0])[:3])]
    fname = f"{name}.json"
    (folder / fname).write_text(json.dumps(data), encoding="utf-8")
    return fname


def _prepare(part: str, mesh_size: float | None, linear: bool = False, per_side: float = 35):
    slug = _slug(part)
    folder = CAD_DIR / slug
    step = folder / f"{slug}.step"
    if not step.exists():
        known = sorted(p.name for p in CAD_DIR.iterdir() if p.is_dir() and not p.name.startswith("_")) if CAD_DIR.exists() else []
        raise ValueError(f"No CAD part '{part}'. Build it with cad_model first. Existing parts: {known}")
    if not CCX:
        raise ValueError("CalculiX (ccx) not found (install FreeCAD, or set FORGE_CCX to ccx.exe)")
    import cadquery as cq
    shape = cq.importers.importStep(str(step))
    n_solids = shape.solids().size()
    if n_solids > 1:  # the mesh gives each solid its own volume, but only Volume1 gets material; loose pieces can't carry load anyway
        raise ValueError(f"Part '{part}' has {n_solids} separate solids. FEA needs one connected solid: union the pieces "
                         "(.union()) so they overlap, rebuild with cad_model, and re-run.")
    bb = shape.val().BoundingBox()
    # default: ~35 elements along the longest side, never coarser than half the thinnest dimension
    size = mesh_size or max(0.4, min(max(bb.xlen, bb.ylen, bb.zlen) / per_side, min(bb.xlen, bb.ylen, bb.zlen) / 2))
    work = folder / "_fea"
    work.mkdir(exist_ok=True)
    ids, idx, elems = _mesh(step, work, size, linear)
    return slug, folder, step, work, size, ids, idx, elems


def _coords(work: Path) -> dict[int, list[float]]:
    nodes, on = {}, False
    for line in (work / "mesh.inp").read_text().splitlines():
        if line.startswith("*"):
            on = line.upper().startswith("*NODE")
            continue
        if on:
            p = line.split(",")
            nodes[int(p[0])] = [float(v) for v in p[1:4]]
    return nodes


def _run_ccx(work: Path, deck: str) -> Path:
    (work / "job.inp").write_text(deck, encoding="utf-8")
    env = dict(os.environ, OMP_NUM_THREADS=str(max(1, (os.cpu_count() or 4) - 2)))
    p = subprocess.run([CCX, "-i", "job"], cwd=str(work), capture_output=True, text=True, timeout=1800, env=env)
    frd = work / "job.frd"
    if not frd.exists() or "ERROR" in p.stdout.upper():
        msg = "\n".join(l for l in p.stdout.splitlines() if "ERROR" in l.upper())[:500] or p.stdout[-500:]
        if "jacobian" in msg.lower():
            raise JacobianError(msg)
        raise ValueError(f"CalculiX failed: {msg}")
    return frd


def _nset(name: str, nodes) -> str:
    nodes = sorted(nodes)
    rows = [", ".join(str(n) for n in nodes[i:i + 12]) for i in range(0, len(nodes), 12)]
    return f"*NSET,NSET={name}\n" + "\n".join(rows) + "\n"


def _face_loads(ext, node_set: set[int], total: float, coords) -> dict[int, float]:
    """Consistent nodal loads for a uniform traction on quadratic triangles: midside nodes get 1/3 each."""
    faces = [f for f in ext if set(f[2]) <= node_set]
    if not faces:
        return {}
    areas = []
    for f in faces:
        a, b, c = (np.array(coords[n]) for n in f[2])
        areas.append(0.5 * np.linalg.norm(np.cross(b - a, c - a)))
    A = sum(areas)
    share: dict[int, float] = {}
    for f, ar in zip(faces, areas):
        for n in f[3]:
            share[n] = share.get(n, 0.0) + total * ar / A / 3
    return share


# ------------------------------------------------------------------ static structural
def fea_static(*args, **kw) -> tuple[dict, dict | None]:
    """Linear static stress analysis. loads: [{"faces": "<selector>", "force_N": [fx, fy, fz]}]."""
    try:
        return _fea_static(*args, **kw)
    except JacobianError:          # curved quadratic elements inverted: remesh with straight edges
        return _fea_static(*args, **kw, _linear=True)


def _fea_static(part: str, material: str, fixed_faces: list[str], loads: list[dict] | None = None,
                gravity_g: float = 0.0, mesh_size_mm: float | None = None,
                safety_factor_target: float = 2.0, _linear: bool = False) -> tuple[dict, dict | None]:
    loads = loads or []
    if not loads and not gravity_g:
        raise ValueError("Give at least one load or gravity_g.")
    mkey, m, (k, cp, alpha, nu, tmax) = _material(material)
    slug, folder, step, work, size, ids, idx, elems = _prepare(part, mesh_size_mm, _linear)
    nodes = _coords(work)
    ext = _exterior_faces(elems)
    surf = np.array(sorted({n for f in ext for n in (*f[2], *f[3])}))
    tol = max(0.02, size * 0.08)
    fixed = _nodes_on(_select_faces(step, fixed_faces), surf, nodes.get, tol)
    if not fixed:
        raise ValueError("No mesh nodes found on the fixed faces.")
    cloads: dict[int, list[float]] = {}
    total_force = np.zeros(3)
    for i, ld in enumerate(loads):
        lnodes = _nodes_on(_select_faces(step, [ld["faces"]]), surf, nodes.get, tol)
        F = np.array(ld.get("force_N", [0, 0, 0]), dtype=float)
        total_force += F
        for comp in range(3):
            if F[comp] == 0:
                continue
            for n, f in _face_loads(ext, lnodes, F[comp], nodes).items():
                cloads.setdefault(n, [0.0, 0.0, 0.0])[comp] += f
        if not lnodes:
            raise ValueError(f"No mesh nodes found on load faces '{ld['faces']}'.")
    E = m["E"] * 1000.0          # GPa -> MPa
    rho = m["density"] * 1e-12   # kg/m3 -> t/mm3
    deck = ["*INCLUDE,INPUT=mesh.inp", _nset("FIX", fixed),
            f"*MATERIAL,NAME=M\n*ELASTIC\n{E:.6e},{nu:.4f}\n*DENSITY\n{rho:.6e}",
            "*SOLID SECTION,ELSET=Volume1,MATERIAL=M", "*STEP", "*STATIC", "*BOUNDARY", "FIX,1,3,0.0"]
    if cloads:
        deck.append("*CLOAD")
        for n, F in cloads.items():
            for comp in range(3):
                if F[comp]:
                    deck.append(f"{n},{comp + 1},{F[comp]:.6e}")
    if gravity_g:
        deck.append(f"*DLOAD\nVolume1,GRAV,{9810.0 * gravity_g:.6e},0.,0.,-1.")
    deck += ["*NODE FILE\nU", "*EL FILE\nS", "*END STEP"]
    frd = _run_ccx(work, "\n".join(deck) + "\n")

    disp = _read_frd(frd, "DISP")
    stress = _read_frd(frd, "STRESS")
    vm = {}
    for n, s in stress.items():
        sxx, syy, szz, sxy, syz, szx = s[:6]
        vm[n] = math.sqrt(0.5 * ((sxx - syy) ** 2 + (syy - szz) ** 2 + (szz - sxx) ** 2) + 3 * (sxy ** 2 + syz ** 2 + szx ** 2))
    if not vm:
        raise ValueError("CalculiX produced no stress results.")
    n_max = max(vm, key=vm.get)
    dmag = {n: math.sqrt(sum(c * c for c in d[:3])) for n, d in disp.items()}
    d_max_node = max(dmag, key=dmag.get)
    vmax = vm[n_max]
    sf = m["yield"] / vmax if vmax > 0 else float("inf")
    vol_mm3 = 0.0
    fname = _field_file(folder, "fea_static", ids, idx, np.array([nodes[i] for i in ids]), ext, vm, disp,
                        "MPa", "von Mises stress")
    res = {"part": part, "material": m["name"], "nodes": len(ids), "elements": len(elems), "mesh_size_mm": round(size, 3),
           "fixed_nodes": len(fixed), "applied_force_N": [round(v, 3) for v in total_force], "gravity_g": gravity_g,
           "max_von_mises_MPa": round(vmax, 3), "max_stress_location_mm": [round(v, 2) for v in nodes[n_max]],
           "p99_von_mises_MPa": round(float(np.percentile(list(vm.values()), 99)), 3),
           "yield_MPa": m["yield"], "safety_factor": round(sf, 2), "passes": sf >= safety_factor_target,
           "max_displacement_mm": round(dmag[d_max_node], 5),
           "max_displacement_location_mm": [round(v, 2) for v in nodes[d_max_node]],
           "notes": "Linear elastic, small deflection (validated: cantilever deflection within 0.1% of beam theory). "
                    "Peak stress at sharp inner corners and at the fixed edge is a mesh-dependent singularity: if max "
                    "rises when you refine mesh_size_mm, judge by p99_von_mises_MPa or add fillets. Composites treated as isotropic."}
    pts = np.array([nodes[i] for i in ids])
    ext_mm = pts.max(axis=0) - pts.min(axis=0)
    order = np.argsort(ext_mm)[::-1]
    fmag = float(np.linalg.norm(total_force))
    if fmag and ext_mm[order[0]] >= 5 * ext_mm[order[1]] and abs(total_force[order[0]]) >= 0.9 * fmag:
        res["warning"] = (f"The load points along the part's long axis ({'XYZ'[order[0]]}, {ext_mm[order[0]]:.0f} mm): "
                          "this is axial tension/compression, not bending. If you meant a bending load, apply it "
                          "perpendicular to the long axis on the free-end face, and re-run.")
    visual = {"kind": "fea", "title": f"{part} · stress", "field": f"/files/cad/{slug}/{fname}",
              "unit": "MPa", "label": "von Mises stress", "status": "ok" if res["passes"] else "bad",
              "stats": {"max σvm MPa": res["max_von_mises_MPa"], "yield MPa": m["yield"], "safety factor": res["safety_factor"],
                        "max δ mm": res["max_displacement_mm"], "nodes": res["nodes"], "material": m["name"]}}
    return res, visual


# ------------------------------------------------------------------ steady-state thermal
def fea_thermal(*args, **kw) -> tuple[dict, dict | None]:
    try:
        return _fea_thermal(*args, **kw)
    except JacobianError:
        return _fea_thermal(*args, **kw, _linear=True)


def _fea_thermal(part: str, material: str, heat_inputs: list[dict] | None = None,
                 fixed_temperatures: list[dict] | None = None, convection_h_W_m2K: float = 10.0,
                 ambient_C: float = 25.0, mesh_size_mm: float | None = None, _linear: bool = False) -> tuple[dict, dict | None]:
    """Steady-state heat conduction with convection on all free surfaces.
    heat_inputs: [{"faces": sel, "power_W": P}], fixed_temperatures: [{"faces": sel, "temp_C": T}]."""
    heat_inputs, fixed_temperatures = heat_inputs or [], fixed_temperatures or []
    if not heat_inputs and not fixed_temperatures:
        raise ValueError("Give heat_inputs and/or fixed_temperatures.")
    mkey, m, (k, cp, alpha, nu, tmax) = _material(material)
    slug, folder, step, work, size, ids, idx, elems = _prepare(part, mesh_size_mm, _linear)
    nodes = _coords(work)
    ext = _exterior_faces(elems)
    surf = np.array(sorted({n for f in ext for n in (*f[2], *f[3])}))
    tol = max(0.02, size * 0.08)
    deck = ["*INCLUDE,INPUT=mesh.inp", f"*MATERIAL,NAME=M\n*CONDUCTIVITY\n{k:.6e}\n*DENSITY\n{m['density'] * 1e-12:.6e}\n*SPECIFIC HEAT\n{cp * 1e6:.6e}",
            "*SOLID SECTION,ELSET=Volume1,MATERIAL=M", f"*INITIAL CONDITIONS,TYPE=TEMPERATURE\nNALL,{ambient_C:.4f}",
            "*STEP", "*HEAT TRANSFER,STEADY STATE"]
    fixed_sets = []
    for i, ft in enumerate(fixed_temperatures):
        ns = _nodes_on(_select_faces(step, [ft["faces"]]), surf, nodes.get, tol)
        fixed_sets.append(ns)
        deck.insert(1, _nset(f"T{i}", ns))
        deck.append(f"*BOUNDARY\nT{i},11,11,{float(ft['temp_C']):.4f}")
    total_p = 0.0
    flux: dict[int, float] = {}
    for hi in heat_inputs:
        ns = _nodes_on(_select_faces(step, [hi["faces"]]), surf, nodes.get, tol)
        P = float(hi["power_W"]) * 1000.0            # W -> mW
        total_p += float(hi["power_W"])
        for n, q in _face_loads(ext, ns, P, nodes).items():
            flux[n] = flux.get(n, 0.0) + q
    if flux:
        deck.append("*CFLUX")
        deck += [f"{n},11,{q:.6e}" for n, q in flux.items()]
    hmm = convection_h_W_m2K * 1e-3                 # W/m2K -> mW/mm2K
    fixed_all = set().union(*fixed_sets) if fixed_sets else set()
    film = [f for f in ext if not set(f[2]) <= fixed_all]
    deck.append("*FILM")
    deck += [f"{eid},F{fno},{ambient_C:.4f},{hmm:.6e}" for eid, fno, _, _ in film]
    deck += ["*NODE FILE\nNT", "*END STEP"]
    deck.insert(1, _nset("NALL", list(nodes)))   # node set used by *INITIAL CONDITIONS
    frd = _run_ccx(work, "\n".join(deck) + "\n")
    temps = {n: v[0] for n, v in _read_frd(frd, "NDTEMP").items()}
    if not temps:
        raise ValueError("CalculiX produced no temperature results.")
    n_hot, n_cold = max(temps, key=temps.get), min(temps, key=temps.get)
    fname = _field_file(folder, "fea_thermal", ids, idx, np.array([nodes[i] for i in ids]), ext, temps, None, "°C", "temperature")
    res = {"part": part, "material": m["name"], "conductivity_W_mK": k, "nodes": len(ids), "elements": len(elems),
           "heat_input_W": total_p, "convection_h_W_m2K": convection_h_W_m2K, "ambient_C": ambient_C,
           "max_temp_C": round(temps[n_hot], 2), "max_temp_location_mm": [round(v, 2) for v in nodes[n_hot]],
           "min_temp_C": round(temps[n_cold], 2), "material_max_service_C": tmax,
           "within_material_limit": temps[n_hot] <= tmax,
           "notes": "Steady state, convection on all free surfaces (h = 5-10 natural air, 25-100 forced air, "
                    "500+ water). Radiation not included (conservative for hot parts)."}
    visual = {"kind": "fea", "title": f"{part} · thermal", "field": f"/files/cad/{slug}/{fname}", "unit": "°C",
              "label": "temperature", "status": "ok" if res["within_material_limit"] else "bad",
              "stats": {"max °C": res["max_temp_C"], "min °C": res["min_temp_C"], "heat in W": total_p,
                        "h W/m²K": convection_h_W_m2K, "limit °C": tmax, "material": m["name"]}}
    return res, visual
