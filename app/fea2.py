"""FORGE extended FEA: vibration modes, transient heat, nonlinear (large deflection + plasticity).
All run on the same gmsh + CalculiX pipeline as fea.py."""
from __future__ import annotations

import json
import math
import os
import subprocess
from pathlib import Path

import numpy as np

from .fea import (CCX, JacobianError, _coords, _exterior_faces, _face_loads, _field_file, _material, _nodes_on,
                  _nset, _prepare, _run_ccx, _select_faces)

# typical elongation at break (fraction) for the plasticity model; None = brittle (no plastic range)
ELONG = {"al_6061_t6": 0.12, "al_7075_t6": 0.11, "al_2024_t3": 0.18, "ti_6al_4v": 0.14, "steel_4130": 0.25,
         "steel_s235": 0.26, "steel_304": 0.40, "pla": 0.06, "petg": 0.08, "abs": 0.10, "nylon_pa12": 0.20,
         "pa_cf": 0.04, "cfrp_quasi": None, "cfrp_ud": None, "gfrp": None, "balsa": None, "plywood_birch": None}


def _retry(fn):
    def wrapper(*args, **kw):
        try:
            return fn(*args, **kw)
        except JacobianError:              # curved quadratic elements inverted: remesh with straight edges
            return fn(*args, **kw, _linear=True)
    wrapper.__doc__ = fn.__doc__
    return wrapper


def read_frd_all(path: Path, block: str) -> list[tuple[float, dict[int, list[float]]]]:
    """Every result block of a type with its step value (time, load fraction or frequency)."""
    out, cur, on, val = [], None, False, 0.0
    for line in path.read_text(errors="replace").splitlines():
        if line.startswith("  100C"):
            try:
                val = float(line.split()[2])
            except (IndexError, ValueError):
                val = 0.0
            continue
        if line.startswith(" -4"):
            on = line.split()[1] == block
            if on:
                cur = {}
            continue
        if on:
            if line.startswith(" -3"):
                out.append((val, cur))
                on = False
            elif line.startswith(" -1"):
                cur[int(line[3:13])] = [float(line[13 + 12 * i: 25 + 12 * i]) for i in range((len(line) - 13) // 12)]
    return out


def _setup(part, material, mesh_size_mm, linear, per_side=35):
    mkey, m, th = _material(material)
    slug, folder, step, work, size, ids, idx, elems = _prepare(part, mesh_size_mm, linear, per_side)
    nodes = _coords(work)
    ext = _exterior_faces(elems)
    surf = np.array(sorted({n for f in ext for n in (*f[2], *f[3])}))
    return mkey, m, th, slug, folder, step, work, size, ids, idx, elems, nodes, ext, surf, max(0.02, size * 0.08)


def _cloads(loads, step, surf, nodes, ext, tol):
    out: dict[int, list[float]] = {}
    for ld in loads or []:
        ln = _nodes_on(_select_faces(step, [ld["faces"]]), surf, nodes.get, tol)
        if not ln:
            raise ValueError(f"No mesh nodes found on load faces '{ld['faces']}'.")
        F = np.array(ld.get("force_N", [0, 0, 0]), dtype=float)
        for comp in range(3):
            if F[comp]:
                for n, f in _face_loads(ext, ln, F[comp], nodes).items():
                    out.setdefault(n, [0.0, 0.0, 0.0])[comp] += f
    return out


# ------------------------------------------------------------------ vibration modes
@_retry
def fea_modal(part: str, material: str, fixed_faces: list[str] | None = None, modes: int = 6,
              excitation_hz: list[float] | None = None, mesh_size_mm: float | None = None,
              _linear: bool = False) -> tuple[dict, dict | None]:
    """Natural frequencies and mode shapes (CalculiX *FREQUENCY). Validated: cantilever f1 within 0.2 % of beam theory."""
    mkey, m, (k, cp, alpha, nu, tmax), slug, folder, step, work, size, ids, idx, elems, nodes, ext, surf, tol = \
        _setup(part, material, mesh_size_mm, _linear)
    fixed = _nodes_on(_select_faces(step, fixed_faces), surf, nodes.get, tol) if fixed_faces else set()
    modes = max(1, min(int(modes), 20))
    deck = ["*INCLUDE,INPUT=mesh.inp",
            f"*MATERIAL,NAME=M\n*ELASTIC\n{m['E'] * 1000:.6e},{nu:.4f}\n*DENSITY\n{m['density'] * 1e-12:.6e}",
            "*SOLID SECTION,ELSET=Volume1,MATERIAL=M"]
    if fixed:
        deck += [_nset("FIX", fixed), "*BOUNDARY\nFIX,1,3,0.0"]
    deck += ["*STEP", f"*FREQUENCY\n{modes + (0 if fixed else 6)}", "*NODE FILE\nU", "*END STEP"]
    frd = _run_ccx(work, "\n".join(deck) + "\n")
    blocks = read_frd_all(frd, "DISP")
    if not fixed:                                   # free-free: drop the 6 rigid-body modes (~0 Hz)
        blocks = [b for b in blocks if b[0] > 1.0]
    blocks = blocks[:modes]
    if not blocks:
        raise ValueError("no modes found")
    used = sorted({n for f in ext for n in f[2]})
    local = {n: i for i, n in enumerate(used)}
    data = {"positions": [round(float(c), 4) for n in used for c in nodes[n]],
            "indices": [local[n] for f in ext for n in f[2]], "unit": "rel.", "label": "mode shape (relative amplitude)",
            "modes": []}
    freqs = []
    for f_hz, disp in blocks:
        mag = {n: math.sqrt(sum(c * c for c in disp.get(n, [0, 0, 0])[:3])) for n in used}
        mx = max(mag.values()) or 1.0
        data["modes"].append({"freq_hz": round(f_hz, 3), "values": [round(mag[n] / mx, 4) for n in used],
                              "displacement": [round(c / mx, 5) for n in used for c in disp.get(n, [0, 0, 0])[:3]]})
        freqs.append(round(f_hz, 2))
    data["values"], data["displacement"] = data["modes"][0]["values"], data["modes"][0]["displacement"]
    data["min"], data["max"] = 0.0, 1.0
    (folder / "fea_modal.json").write_text(json.dumps(data), encoding="utf-8")
    warn = []
    for ex in excitation_hz or []:
        near = min(freqs, key=lambda f: abs(f - ex))
        if 0.8 < ex / near < 1.25:
            warn.append(f"RESONANCE RISK: excitation {ex} Hz is within 20% of the mode at {near} Hz")
    res = {"part": part, "material": m["name"], "boundary": "fixed" if fixed else "free-free", "nodes": len(ids),
           "natural_frequencies_hz": freqs, "resonance_warnings": warn,
           "notes": "Keep excitation (motor rpm/60, prop blade-pass, gait, engine order) 20-30% away from natural frequencies."}
    visual = {"kind": "fea", "title": f"{part} · vibration modes", "field": f"/files/cad/{folder.name}/fea_modal.json",
              "unit": "Hz", "label": "mode shapes", "status": "bad" if warn else "ok",
              "stats": {**{f"mode {i + 1} Hz": f for i, f in enumerate(freqs[:6])}, "material": m["name"]}}
    return res, visual


# ------------------------------------------------------------------ transient heat
@_retry
def fea_thermal_transient(part: str, material: str, duration_s: float, heat_inputs: list[dict] | None = None,
                          fixed_temperatures: list[dict] | None = None, convection_h_W_m2K: float = 10.0,
                          ambient_C: float = 25.0, initial_C: float | None = None, mesh_size_mm: float | None = None,
                          _linear: bool = False) -> tuple[dict, dict | None]:
    """Temperature over time (warm-up / cool-down) with convection; returns max/mean temperature history."""
    mkey, m, (k, cp, alpha, nu, tmax), slug, folder, step, work, size, ids, idx, elems, nodes, ext, surf, tol = \
        _setup(part, material, mesh_size_mm, _linear, per_side=15)   # 40 time steps: coarser default mesh
    T0 = ambient_C if initial_C is None else initial_C
    deck = ["*INCLUDE,INPUT=mesh.inp", _nset("NALL", list(nodes)),
            f"*MATERIAL,NAME=M\n*CONDUCTIVITY\n{k:.6e}\n*DENSITY\n{m['density'] * 1e-12:.6e}\n*SPECIFIC HEAT\n{cp * 1e6:.6e}",
            "*SOLID SECTION,ELSET=Volume1,MATERIAL=M", f"*INITIAL CONDITIONS,TYPE=TEMPERATURE\nNALL,{T0:.4f}"]
    dt = duration_s / 40
    body = ["*STEP,INC=5000", f"*HEAT TRANSFER,DIRECT\n{dt:.6e},{duration_s:.6e}"]
    fixed_all = set()
    for i, ft in enumerate(fixed_temperatures or []):
        ns = _nodes_on(_select_faces(step, [ft["faces"]]), surf, nodes.get, tol)
        fixed_all |= ns
        deck.append(_nset(f"T{i}", ns))
        body.append(f"*BOUNDARY\nT{i},11,11,{float(ft['temp_C']):.4f}")
    flux: dict[int, float] = {}
    total_p = 0.0
    for hi in heat_inputs or []:
        ns = _nodes_on(_select_faces(step, [hi["faces"]]), surf, nodes.get, tol)
        total_p += float(hi["power_W"])
        for n, q in _face_loads(ext, ns, float(hi["power_W"]) * 1000.0, nodes).items():
            flux[n] = flux.get(n, 0.0) + q
    if flux:
        body.append("*CFLUX")
        body += [f"{n},11,{q:.6e}" for n, q in flux.items()]
    body.append("*FILM")
    body += [f"{eid},F{fno},{ambient_C:.4f},{convection_h_W_m2K * 1e-3:.6e}" for eid, fno, c, _ in ext if not set(c) <= fixed_all]
    body += ["*NODE FILE\nNT", "*END STEP"]
    frd = _run_ccx(work, "\n".join(deck + body) + "\n")
    blocks = read_frd_all(frd, "NDTEMP")
    if not blocks:
        raise ValueError("CalculiX produced no temperature results")
    hist = [[round(t, 3), round(max(v[0] for v in b.values()), 3), round(sum(v[0] for v in b.values()) / len(b), 3)]
            for t, b in blocks]
    final = {n: v[0] for n, v in blocks[-1][1].items()}
    fname = _field_file(folder, "fea_thermal_transient", ids, idx, np.array([nodes[i] for i in ids]), ext, final, None,
                        "°C", f"temperature at t = {duration_s:g} s")
    hot = max(final, key=final.get)
    t_limit = next((h[0] for h in hist if h[1] > tmax), None)
    res = {"part": part, "material": m["name"], "duration_s": duration_s, "heat_input_W": total_p,
           "final_max_temp_C": round(final[hot], 2), "final_mean_temp_C": hist[-1][2],
           "hottest_point_mm": [round(v, 2) for v in nodes[hot]], "material_max_service_C": tmax,
           "time_to_exceed_limit_s": t_limit, "history_t_max_mean": hist[:: max(1, len(hist) // 20)]}
    visual = {"kind": "fea", "title": f"{part} · transient thermal", "field": f"/files/cad/{folder.name}/{fname}",
              "unit": "°C", "label": f"temperature at {duration_s:g} s", "status": "bad" if t_limit is not None else "ok",
              "history": {"x_label": "time s", "y_label": "°C", "series": [
                  {"name": "max", "points": [[h[0], h[1]] for h in hist]},
                  {"name": "mean", "points": [[h[0], h[2]] for h in hist]}]},
              "stats": {"t s": duration_s, "max °C": res["final_max_temp_C"], "mean °C": res["final_mean_temp_C"],
                        "limit °C": tmax, "exceeds at s": t_limit if t_limit is not None else "never"}}
    return res, visual


# ------------------------------------------------------------------ nonlinear static
@_retry
def fea_nonlinear(part: str, material: str, fixed_faces: list[str], loads: list[dict] | None = None,
                  gravity_g: float = 0.0, mesh_size_mm: float | None = None, _linear: bool = False) -> tuple[dict, dict | None]:
    """Large-deflection (NLGEOM) static analysis with bilinear plasticity: yielding, permanent set, collapse load."""
    mkey, m, (k, cp, alpha, nu, tmax), slug, folder, step, work, size, ids, idx, elems, nodes, ext, surf, tol = \
        _setup(part, material, mesh_size_mm, _linear)
    fixed = _nodes_on(_select_faces(step, fixed_faces), surf, nodes.get, tol)
    cl = _cloads(loads, step, surf, nodes, ext, tol)
    E = m["E"] * 1000.0
    elong = ELONG.get(mkey, 0.1)
    mat = f"*MATERIAL,NAME=M\n*ELASTIC\n{E:.6e},{nu:.4f}\n*DENSITY\n{m['density'] * 1e-12:.6e}"
    if elong:
        eps_p = max(elong - m["uts"] / E, 0.005)
        mat += f"\n*PLASTIC\n{m['yield']:.6e},0.0\n{m['uts']:.6e},{eps_p:.6e}"
    deck = ["*INCLUDE,INPUT=mesh.inp", _nset("FIX", fixed), mat, "*SOLID SECTION,ELSET=Volume1,MATERIAL=M",
            "*STEP,NLGEOM,INC=400", "*STATIC\n0.05,1.0,1e-7,0.1", "*BOUNDARY", "FIX,1,3,0.0"]
    if cl:
        deck.append("*CLOAD")
        deck += [f"{n},{c + 1},{F[c]:.6e}" for n, F in cl.items() for c in range(3) if F[c]]
    if gravity_g:
        deck.append(f"*DLOAD\nVolume1,GRAV,{9810.0 * gravity_g:.6e},0.,0.,-1.")
    deck += ["*NODE FILE\nU", "*EL FILE\nS,PEEQ", "*END STEP"]
    (work / "job.inp").write_text("\n".join(deck) + "\n", encoding="utf-8")
    for old in ("job.frd", "job.dat"):
        (work / old).unlink(missing_ok=True)
    env = dict(os.environ, OMP_NUM_THREADS=str(max(1, (os.cpu_count() or 4) - 2)))
    p = subprocess.run([CCX, "-i", "job"], cwd=str(work), capture_output=True, text=True, timeout=3600, env=env)
    if "jacobian" in p.stdout.lower() and not _linear:
        raise JacobianError("jacobian")
    frd = work / "job.frd"
    if not frd.exists():
        raise ValueError("CalculiX failed: " + p.stdout[-500:])
    disp_blocks, s_blocks = read_frd_all(frd, "DISP"), read_frd_all(frd, "STRESS")
    pe_blocks = read_frd_all(frd, "PE") or read_frd_all(frd, "PEEQ")
    if not disp_blocks or not s_blocks:
        raise ValueError("No converged load increment: the part collapses (or is not held) under the first 5% of the load.")
    load_frac, disp = disp_blocks[-1]
    vm = {n: math.sqrt(0.5 * ((s[0] - s[1]) ** 2 + (s[1] - s[2]) ** 2 + (s[2] - s[0]) ** 2) + 3 * (s[3] ** 2 + s[4] ** 2 + s[5] ** 2))
          for n, s in s_blocks[-1][1].items()}
    peeq = {n: v[0] for n, v in pe_blocks[-1][1].items()} if pe_blocks else {}
    dmag = {n: math.sqrt(sum(c * c for c in d[:3])) for n, d in disp.items()}
    pmax = max(peeq.values()) if peeq else 0.0
    converged = load_frac >= 0.999
    state = ("collapse" if not converged else
             "fracture risk" if elong and pmax >= 0.8 * elong else
             "yielded (permanent deformation)" if pmax > 1e-4 else "elastic")
    show_plastic = pmax > 1e-4
    fname = _field_file(folder, "fea_nonlinear", ids, idx, np.array([nodes[i] for i in ids]), ext,
                        peeq if show_plastic else vm, disp, "-" if show_plastic else "MPa",
                        "equivalent plastic strain" if show_plastic else "von Mises stress")
    res = {"part": part, "material": m["name"], "load_fraction_reached": round(load_frac, 4), "converged": converged,
           "state": state, "max_von_mises_MPa": round(max(vm.values()), 2), "yield_MPa": m["yield"], "uts_MPa": m["uts"],
           "max_equivalent_plastic_strain": round(pmax, 5), "elongation_at_break": elong,
           "max_displacement_mm": round(max(dmag.values()), 4),
           "notes": ("Large deflection + bilinear plasticity (yield -> UTS). 'collapse' means the solver could not carry the full "
                     "load (plastic collapse or buckling): load_fraction_reached x applied load = capacity estimate. Plastic strain "
                     "near elongation_at_break = likely fracture. Brittle materials (composites, wood) have no plastic range here.")}
    visual = {"kind": "fea", "title": f"{part} · nonlinear", "field": f"/files/cad/{folder.name}/{fname}",
              "unit": "-" if show_plastic else "MPa", "label": "plastic strain" if show_plastic else "von Mises stress",
              "status": "ok" if state == "elastic" else "bad",
              "stats": {"state": state, "load reached": f"{load_frac * 100:.0f} %", "max σvm MPa": res["max_von_mises_MPa"],
                        "max plastic ε": res["max_equivalent_plastic_strain"], "max δ mm": res["max_displacement_mm"]}}
    return res, visual
