"""FORGE engineering toolkit.

Real, deterministic calculations the model calls instead of doing math in its
head. Every tool returns (result_for_model, visual_for_ui_or_None).
"""
from __future__ import annotations

import ast
import json
import math
import operator
import re

from . import memory
from .cad import cad_model

G = 9.80665

# =============================================================== materials ====
# density kg/m3, E GPa, yield MPa, ultimate MPa, rough price class, notes
MATERIALS = {
    "al_6061_t6":   {"name": "Aluminium 6061-T6", "density": 2700, "E": 68.9, "yield": 276, "uts": 310, "cost": "low", "notes": "General purpose, machinable, weldable"},
    "al_7075_t6":   {"name": "Aluminium 7075-T6", "density": 2810, "E": 71.7, "yield": 503, "uts": 572, "cost": "medium", "notes": "Aerospace structural, poor weldability"},
    "al_2024_t3":   {"name": "Aluminium 2024-T3", "density": 2780, "E": 73.1, "yield": 345, "uts": 483, "cost": "medium", "notes": "Fatigue resistant aircraft skins"},
    "ti_6al_4v":    {"name": "Titanium Ti-6Al-4V", "density": 4430, "E": 113.8, "yield": 880, "uts": 950, "cost": "high", "notes": "High temp, high strength-to-weight, hot sections"},
    "steel_4130":   {"name": "Steel AISI 4130 (normalized)", "density": 7850, "E": 205, "yield": 435, "uts": 670, "cost": "low", "notes": "Chromoly tubing, weldable"},
    "steel_s235":   {"name": "Structural steel S235", "density": 7850, "E": 210, "yield": 235, "uts": 360, "cost": "very low", "notes": "Frames, brackets"},
    "steel_304":    {"name": "Stainless 304", "density": 8000, "E": 193, "yield": 215, "uts": 505, "cost": "medium", "notes": "Corrosion resistant"},
    "cfrp_quasi":   {"name": "CFRP quasi-isotropic laminate", "density": 1600, "E": 55, "yield": 600, "uts": 600, "cost": "high", "notes": "Treat 'yield' as design allowable; brittle"},
    "cfrp_ud":      {"name": "CFRP unidirectional (fibre dir.)", "density": 1600, "E": 135, "yield": 1500, "uts": 1500, "cost": "high", "notes": "Spar caps; very anisotropic"},
    "gfrp":         {"name": "GFRP (E-glass/epoxy)", "density": 1900, "E": 25, "yield": 300, "uts": 300, "cost": "low", "notes": "Cheap composite"},
    "pla":          {"name": "PLA (3D print, 100% infill)", "density": 1240, "E": 3.5, "yield": 50, "uts": 60, "cost": "very low", "notes": "Creeps above ~50 C; print orientation cuts strength 30-50%"},
    "petg":         {"name": "PETG (3D print)", "density": 1270, "E": 2.1, "yield": 45, "uts": 50, "cost": "very low", "notes": "Tougher than PLA"},
    "abs":          {"name": "ABS (3D print)", "density": 1050, "E": 2.2, "yield": 40, "uts": 44, "cost": "very low", "notes": "Warps when printing"},
    "nylon_pa12":   {"name": "Nylon PA12", "density": 1010, "E": 1.7, "yield": 48, "uts": 50, "cost": "low", "notes": "SLS printing, tough, gears"},
    "pa_cf":        {"name": "Nylon-CF (3D print)", "density": 1150, "E": 7.5, "yield": 85, "uts": 100, "cost": "low", "notes": "Stiff printed structural parts"},
    "balsa":        {"name": "Balsa (medium)", "density": 160, "E": 3.7, "yield": 12, "uts": 14, "cost": "very low", "notes": "RC aircraft"},
    "plywood_birch":{"name": "Birch aircraft plywood", "density": 680, "E": 12, "yield": 40, "uts": 50, "cost": "low", "notes": "RC formers, ribs"},
}


def _mat(key: str) -> dict:
    k = key.lower().replace("-", "_").replace(" ", "_")
    if k in MATERIALS:
        return MATERIALS[k]
    for mk, m in MATERIALS.items():
        if k in mk or k in m["name"].lower():
            return m
    raise ValueError(f"Unknown material '{key}'. Options: {', '.join(MATERIALS)}")


def material_lookup(query: str = "") -> tuple[dict, dict | None]:
    q = query.lower().strip()
    rows = []
    for k, m in MATERIALS.items():
        if q and q not in k and q not in m["name"].lower() and q not in m["notes"].lower():
            continue
        rows.append({"key": k, **m,
                     "specific_strength_kNm_kg": round(m["yield"] * 1e3 / m["density"], 1),
                     "specific_stiffness_MNm_kg": round(m["E"] * 1e3 / m["density"], 1)})
    if not rows:
        rows = [{"key": k, **m} for k, m in MATERIALS.items()]
    visual = {"kind": "table", "title": "MATERIAL DATABASE",
              "columns": ["Material", "ρ kg/m³", "E GPa", "σy MPa", "σy/ρ", "Cost"],
              "rows": [[r["name"], r["density"], r["E"], r["yield"],
                        r.get("specific_strength_kNm_kg", ""), r["cost"]] for r in rows]}
    return {"materials": rows}, visual


# ============================================================ atmosphere ======
def _isa(alt_m: float) -> dict:
    alt = max(-500.0, min(alt_m, 32000.0))
    if alt <= 11000:
        T = 288.15 - 0.0065 * alt
        p = 101325 * (T / 288.15) ** 5.25588
    elif alt <= 20000:
        T = 216.65
        p = 22632.1 * math.exp(-G * (alt - 11000) / (287.053 * T))
    else:
        T = 216.65 + 0.001 * (alt - 20000)
        p = 5474.89 * (T / 216.65) ** (-G / (287.053 * 0.001))
    rho = p / (287.053 * T)
    a = math.sqrt(1.4 * 287.053 * T)
    mu = 1.458e-6 * T ** 1.5 / (T + 110.4)
    return {"altitude_m": alt, "temperature_K": T, "temperature_C": T - 273.15,
            "pressure_Pa": p, "density_kg_m3": rho, "speed_of_sound_m_s": a,
            "dynamic_viscosity_Pa_s": mu, "kinematic_viscosity_m2_s": mu / rho}


def atmosphere(altitude_m: float, airspeed_m_s: float | None = None,
               reference_length_m: float | None = None) -> tuple[dict, dict | None]:
    r = _isa(altitude_m)
    if airspeed_m_s is not None:
        r["mach"] = airspeed_m_s / r["speed_of_sound_m_s"]
        r["dynamic_pressure_Pa"] = 0.5 * r["density_kg_m3"] * airspeed_m_s ** 2
        if reference_length_m:
            r["reynolds"] = airspeed_m_s * reference_length_m / r["kinematic_viscosity_m2_s"]
    r = {k: _round(v) for k, v in r.items()}
    visual = {"kind": "kv", "title": f"ISA ATMOSPHERE @ {altitude_m:,.0f} m", "items": r}
    return r, visual


# =============================================================== airfoil ======
def airfoil_naca4(code: str, chord_m: float = 1.0, points: int = 80,
                  alpha_deg: float | None = None) -> tuple[dict, dict | None]:
    code = code.strip().upper().replace("NACA", "").strip()
    if len(code) != 4 or not code.isdigit():
        raise ValueError("Use a NACA 4-digit code like '2412' or '0012'")
    m = int(code[0]) / 100
    p = int(code[1]) / 10
    t = int(code[2:]) / 100
    n = max(20, min(int(points), 200))

    def camber(x):
        if m == 0 or p == 0:
            return 0.0, 0.0
        if x < p:
            return m / p**2 * (2*p*x - x*x), 2*m / p**2 * (p - x)
        return m / (1-p)**2 * ((1-2*p) + 2*p*x - x*x), 2*m / (1-p)**2 * (p - x)

    upper, lower = [], []
    for i in range(n + 1):
        beta = math.pi * i / n
        x = 0.5 * (1 - math.cos(beta))
        yt = 5*t*(0.2969*math.sqrt(x) - 0.1260*x - 0.3516*x**2 + 0.2843*x**3 - 0.1036*x**4)
        yc, dyc = camber(x)
        th = math.atan(dyc)
        upper.append((x - yt*math.sin(th), yc + yt*math.cos(th)))
        lower.append((x + yt*math.sin(th), yc - yt*math.cos(th)))

    # Thin airfoil theory: alpha_L0 and Cm_c/4 by numerical integration
    N = 2000
    a0 = A1 = A2 = 0.0
    for i in range(N):
        th = math.pi * (i + 0.5) / N
        x = 0.5 * (1 - math.cos(th))
        _, dyc = camber(x)
        dth = math.pi / N
        a0 += dyc * (math.cos(th) - 1) * dth
        A1 += dyc * math.cos(th) * dth
        A2 += dyc * math.cos(2*th) * dth
    alpha_L0 = -a0 / math.pi  # rad   (alpha_L0 = -(1/pi) * int dz/dx (cos th - 1) dth)
    A1 *= 2/math.pi
    A2 *= 2/math.pi
    cm_c4 = math.pi/4 * (A2 - A1)

    # Area (for structure/fuel volume): shoelace on closed loop
    loop = upper[::-1] + lower[1:]
    area = 0.5 * abs(sum(x1*y2 - x2*y1 for (x1, y1), (x2, y2) in zip(loop, loop[1:] + loop[:1])))

    res = {
        "airfoil": f"NACA {code}",
        "max_camber_pct_c": m*100, "max_camber_pos_pct_c": p*100, "max_thickness_pct_c": t*100,
        "thickness_m": t*chord_m,
        "zero_lift_alpha_deg": round(math.degrees(alpha_L0), 3),
        "cl_alpha_per_rad_2D": round(2*math.pi, 4),
        "cm_quarter_chord": round(cm_c4, 4),
        "section_area_m2": round(area * chord_m**2, 6),
        "clmax_estimate": round(1.0 + 0.06*t*100*0.5 + m*100*0.08, 2) if t > 0.06 else 0.9,
        "note": "Thin-airfoil theory: valid for attached flow, small alpha. clmax is a rough Re~1e6 estimate; verify with XFOIL.",
    }
    if alpha_deg is not None:
        res["cl_at_alpha"] = round(2*math.pi*(math.radians(alpha_deg) - alpha_L0), 4)
    step = max(1, n // 60)
    sample_u = upper[::step] + [upper[-1]]
    sample_l = lower[::step] + [lower[-1]]
    res["coordinates_note"] = f"{2*n+1} points generated (cosine spacing); plotted in visualization bay"
    visual = {"kind": "airfoil", "title": f"NACA {code} PROFILE",
              "upper": [[round(x, 5), round(y, 5)] for x, y in upper],
              "lower": [[round(x, 5), round(y, 5)] for x, y in lower],
              "stats": {k: res[k] for k in ("max_thickness_pct_c", "max_camber_pct_c",
                                            "zero_lift_alpha_deg", "cm_quarter_chord", "clmax_estimate")}}
    res["sample_upper"] = [[round(x, 4), round(y, 4)] for x, y in sample_u[::3]]
    res["sample_lower"] = [[round(x, 4), round(y, 4)] for x, y in sample_l[::3]]
    return res, visual


# ================================================================== wing ======
def wing_analysis(span_m: float, root_chord_m: float, tip_chord_m: float,
                  sweep_le_deg: float, mass_kg: float, cruise_speed_m_s: float,
                  altitude_m: float = 0.0, cl_max: float = 1.4, cd0: float = 0.025,
                  airfoil_cl_alpha: float = 2*math.pi, thrust_available_N: float | None = None,
                  dihedral_deg: float = 0.0) -> tuple[dict, dict | None]:
    b, cr, ct = span_m, root_chord_m, tip_chord_m
    lam = ct / cr
    S = b * (cr + ct) / 2
    AR = b**2 / S
    mac = 2/3 * cr * (1 + lam + lam**2) / (1 + lam)
    y_mac = b/6 * (1 + 2*lam) / (1 + lam)
    tan_le = math.tan(math.radians(sweep_le_deg))
    x_mac_le = y_mac * tan_le

    def sweep_at(frac):
        return math.atan(tan_le - 4/AR * frac * (1 - lam)/(1 + lam))
    sweep_c4 = sweep_at(0.25)
    sweep_c2 = sweep_at(0.5)

    atm = _isa(altitude_m)
    rho, a = atm["density_kg_m3"], atm["speed_of_sound_m_s"]
    V = cruise_speed_m_s
    M = V / a
    beta = math.sqrt(max(1 - M**2, 0.05))
    kappa = airfoil_cl_alpha / (2*math.pi)
    CLa = 2*math.pi*AR / (2 + math.sqrt(AR**2 * beta**2 / kappa**2 * (1 + math.tan(sweep_c2)**2 / beta**2) + 4))

    if sweep_le_deg > 30:
        e = 4.61*(1 - 0.045*AR**0.68)*math.cos(math.radians(sweep_le_deg))**0.15 - 3.1
    else:
        e = 1.78*(1 - 0.045*AR**0.68) - 0.64
    e = max(0.3, min(e, 0.95))
    k = 1/(math.pi*AR*e)

    W = mass_kg * G
    q = 0.5*rho*V**2
    CL = W/(q*S)
    CD = cd0 + k*CL**2
    D = q*S*CD
    LD = CL/CD
    LD_max = 0.5/math.sqrt(cd0*k)
    V_stall = math.sqrt(2*W/(rho*S*cl_max*0.9))  # 0.9: 3D/2D clmax knock-down
    V_md = math.sqrt(2*W/(rho*S)) * (k/cd0)**0.25
    res = {
        "wing_area_m2": S, "aspect_ratio": AR, "taper_ratio": lam,
        "mac_m": mac, "mac_spanwise_y_m": y_mac, "mac_le_x_m": x_mac_le,
        "aero_center_x_from_root_le_m": x_mac_le + 0.25*mac,
        "sweep_le_deg": sweep_le_deg, "sweep_c4_deg": math.degrees(sweep_c4), "sweep_c2_deg": math.degrees(sweep_c2),
        "mach": M, "dynamic_pressure_Pa": q, "air_density": rho,
        "CL_alpha_per_rad_3D": CLa, "CL_alpha_per_deg_3D": CLa*math.pi/180,
        "oswald_e": e, "induced_drag_factor_k": k,
        "wing_loading_N_m2": W/S, "wing_loading_kg_m2": mass_kg/S,
        "CL_cruise": CL, "alpha_cruise_deg_approx": math.degrees(CL/CLa),
        "CD_cruise": CD, "drag_cruise_N": D, "L_over_D_cruise": LD, "L_over_D_max": LD_max,
        "speed_best_LD_m_s": V_md, "stall_speed_m_s": V_stall,
        "power_required_cruise_kW": D*V/1000,
    }
    warnings = []
    if CL > cl_max*0.8:
        warnings.append("Cruise CL is close to stall CL - increase wing area or speed")
    if M > 0.7 and sweep_le_deg < 25:
        warnings.append("Transonic Mach with little sweep - expect strong wave drag; sweep or thinner airfoil needed")
    if M > 1.0:
        warnings.append("Supersonic: subsonic DATCOM lift slope and drag polar are NOT valid; use supersonic theory (CLa ≈ 4/sqrt(M²-1)) and wave drag estimates")
        res["CL_alpha_supersonic_approx"] = 4/math.sqrt(M**2 - 1)
    if thrust_available_N:
        res["thrust_to_weight"] = thrust_available_N / W
        res["excess_thrust_N"] = thrust_available_N - D
    res["warnings"] = warnings
    res = {k2: _round(v) for k2, v in res.items()}
    # planform outline (right half + mirror) for drawing
    half = b/2
    xt = half*tan_le
    outline = [[0, 0], [half, xt], [half, xt+ct], [0, cr], [-half, xt+ct], [-half, xt], [0, 0]]
    visual = {"kind": "planform", "title": "WING PLANFORM",
              "outline": [[round(x, 4), round(y, 4)] for x, y in outline],
              "mac": {"y": y_mac, "x_le": x_mac_le, "c": mac},
              "stats": {"S m²": res["wing_area_m2"], "AR": res["aspect_ratio"], "λ": res["taper_ratio"],
                        "MAC m": res["mac_m"], "Mach": res["mach"], "L/D": res["L_over_D_cruise"],
                        "Vstall m/s": res["stall_speed_m_s"]}}
    return res, visual


# ================================================================== beam ======
def beam_check(length_m: float, load_N: float, material: str, section: str,
               width_m: float, height_m: float, wall_m: float = 0.0,
               support: str = "cantilever_end_load", safety_factor_target: float = 2.0
               ) -> tuple[dict, dict | None]:
    mat = _mat(material)
    E = mat["E"]*1e9
    sy = mat["yield"]*1e6
    sec = section.lower()
    if sec == "rect":
        A = width_m*height_m; I = width_m*height_m**3/12; c = height_m/2
    elif sec == "rect_tube":
        wi, hi = width_m-2*wall_m, height_m-2*wall_m
        if wi <= 0 or hi <= 0: raise ValueError("wall too thick")
        A = width_m*height_m - wi*hi; I = (width_m*height_m**3 - wi*hi**3)/12; c = height_m/2
    elif sec == "round":
        d = width_m; A = math.pi*d**2/4; I = math.pi*d**4/64; c = d/2
    elif sec == "round_tube":
        d = width_m; di = d-2*wall_m
        if di <= 0: raise ValueError("wall too thick")
        A = math.pi*(d**2-di**2)/4; I = math.pi*(d**4-di**4)/64; c = d/2
    else:
        raise ValueError("section must be rect, rect_tube, round, round_tube")
    L, P = length_m, load_N
    sup = support.lower()
    if sup == "cantilever_end_load":
        Mmax = P*L; defl = P*L**3/(3*E*I)
    elif sup == "cantilever_uniform":       # load_N = total distributed load
        Mmax = P*L/2; defl = P*L**3/(8*E*I)
    elif sup == "simply_supported_center":
        Mmax = P*L/4; defl = P*L**3/(48*E*I)
    elif sup == "simply_supported_uniform":
        Mmax = P*L/8; defl = 5*P*L**3/(384*E*I)
    else:
        raise ValueError("support: cantilever_end_load, cantilever_uniform, simply_supported_center, simply_supported_uniform")
    sigma = Mmax*c/I
    sf = sy/sigma if sigma > 0 else float("inf")
    res = {"material": mat["name"], "section": sec, "area_mm2": A*1e6, "I_mm4": I*1e12,
           "max_moment_Nm": Mmax, "max_bending_stress_MPa": sigma/1e6, "yield_MPa": mat["yield"],
           "safety_factor": sf, "passes": sf >= safety_factor_target,
           "tip_or_center_deflection_mm": defl*1e3, "deflection_ratio_L_over": L/defl if defl else None,
           "mass_kg": A*L*mat["density"]}
    res = {k: _round(v) for k, v in res.items()}
    visual = {"kind": "kv", "title": f"BEAM CHECK — {'PASS' if res['passes'] else 'FAIL'}", "items": res,
              "status": "ok" if res["passes"] else "bad"}
    return res, visual


# ============================================================= robot arm ======
# name, rated/holding torque Nm (usable), mass kg, max useful speed rad/s at motor shaft, type, approx price USD
MOTORS = [
    ("SG90 micro servo",            0.18, 0.009, 10.0, "servo", 3),
    ("MG996R servo",                0.94, 0.055, 6.0,  "servo", 8),
    ("DS3218 20kg servo",           1.80, 0.060, 6.5,  "servo", 15),
    ("DS5160 60kg servo",           5.50, 0.160, 5.5,  "servo", 40),
    ("NEMA17 40mm stepper",         0.40, 0.28, 30.0, "stepper", 12),
    ("NEMA17 48mm stepper",         0.55, 0.36, 30.0, "stepper", 15),
    ("NEMA23 56mm stepper",         1.26, 0.70, 25.0, "stepper", 25),
    ("NEMA23 76mm stepper",         1.89, 1.00, 25.0, "stepper", 32),
    ("NEMA23 112mm stepper",        3.00, 1.40, 20.0, "stepper", 45),
    ("NEMA34 86mm stepper",         4.50, 2.30, 18.0, "stepper", 60),
    ("NEMA34 118mm stepper",        8.50, 3.80, 15.0, "stepper", 90),
    ("GIM6010 BLDC (8:1 builtin)",  11.0, 0.40, 40.0, "bldc_actuator", 120),
    ("MIT-mini style 5010 BLDC",    0.9,  0.20, 200.0, "bldc", 50),
    ("RMD-X8 actuator (6:1)",       9.0,  0.71, 20.0, "bldc_actuator", 350),
]
GEARBOXES = [  # ratio, efficiency, added mass kg, type, price
    (1, 1.00, 0.0, "direct", 0),
    (5, 0.85, 0.25, "planetary", 25),
    (10, 0.85, 0.30, "planetary", 30),
    (20, 0.80, 0.35, "planetary", 35),
    (27, 0.78, 0.40, "planetary", 40),
    (50, 0.72, 0.45, "planetary/harmonic", 60),
    (100, 0.70, 0.50, "harmonic/cycloidal", 150),
]


def robot_arm_sizing(links: list[dict], payload_kg: float, max_joint_accel_rad_s2: float = 3.0,
                     max_joint_speed_rad_s: float = 1.5, safety_factor: float = 1.8,
                     allowed_motor_types: list[str] | None = None, base_rotation: bool = True
                     ) -> tuple[dict, dict | None]:
    """Planar worst case: arm fully extended horizontally. links ordered base->tip.
    Each link: {length_m, mass_kg}. Joint i drives link i (joint 0 = shoulder pitch)."""
    if not links:
        raise ValueError("Provide at least one link")
    allowed = set(t.lower() for t in (allowed_motor_types or ["servo", "stepper", "bldc_actuator"]))
    Ls = [float(l["length_m"]) for l in links]
    ms = [float(l["mass_kg"]) for l in links]
    n = len(links)
    chosen: list[dict | None] = [None]*n
    motor_mass_at_joint = [0.0]*n  # mass of drive unit sitting at joint i (start of link i)

    for i in range(n-1, -1, -1):
        # masses distal to joint i, measured from joint i
        static = 0.0
        inertia = 0.0
        x = 0.0
        for j in range(i, n):
            cm = x + Ls[j]/2
            static += ms[j]*cm
            inertia += ms[j]*(Ls[j]**2/12 + cm**2)
            if j > i:
                static += motor_mass_at_joint[j]*x
                inertia += motor_mass_at_joint[j]*x**2
            x += Ls[j]
        static += payload_kg*x
        inertia += payload_kg*x**2
        t_static = static*G
        t_dyn = inertia*max_joint_accel_rad_s2
        t_req = (t_static + t_dyn)*safety_factor

        best = None
        for (mname, mt, mm, mspd, mtype, mprice) in MOTORS:
            if mtype not in allowed:
                continue
            derate = 0.5 if mtype == "stepper" else (0.8 if mtype == "servo" else 0.9)
            for (ratio, eff, gm, gtype, gprice) in GEARBOXES:
                if mtype in ("servo", "bldc_actuator") and ratio != 1:
                    continue
                t_out = mt*derate*ratio*eff
                spd_out = mspd/ratio
                if t_out < t_req or spd_out < max_joint_speed_rad_s:
                    continue
                total_mass = mm + gm
                score = total_mass + (mprice+gprice)/400
                if best is None or score < best["_score"]:
                    best = {"_score": score, "motor": mname, "motor_type": mtype, "gear_ratio": ratio,
                            "gearbox": gtype, "output_torque_Nm": round(t_out, 3),
                            "output_speed_rad_s": round(spd_out, 2), "drive_mass_kg": round(total_mass, 3),
                            "approx_price_usd": mprice+gprice}
        joint = {"joint": i, "name": f"J{i+1} ({'shoulder' if i == 0 else 'elbow' if i == 1 else 'wrist' if i == 2 else 'joint'} pitch)",
                 "static_torque_Nm": round(t_static, 3), "dynamic_torque_Nm": round(t_dyn, 3),
                 "required_torque_with_SF_Nm": round(t_req, 3), "inertia_kgm2": round(inertia, 4)}
        if best:
            best.pop("_score")
            joint.update(best)
            joint["torque_margin_pct"] = round((best["output_torque_Nm"]/t_req - 1)*100, 1)
            motor_mass_at_joint[i] = best["drive_mass_kg"]
        else:
            joint["motor"] = "NONE FOUND - reduce link mass/length/payload or allow bigger actuators"
            motor_mass_at_joint[i] = 2.0
        chosen[i] = joint

    reach = sum(Ls)
    total_mass = sum(ms) + sum(motor_mass_at_joint) + payload_kg
    base = None
    if base_rotation:
        I_yaw = sum(ms[j]*((sum(Ls[:j]) + Ls[j]/2)**2) for j in range(n)) + payload_kg*reach**2 \
            + sum(motor_mass_at_joint[j]*sum(Ls[:j])**2 for j in range(1, n))
        t_base = I_yaw*max_joint_accel_rad_s2*safety_factor + 0.2  # + friction allowance
        base = {"joint": "J0 base yaw", "inertia_kgm2": round(I_yaw, 4),
                "required_torque_with_SF_Nm": round(t_base, 3),
                "note": "Base yaw carries no gravity torque but needs a thrust/axial bearing (e.g. lazy-susan or crossed-roller) for the overturning moment",
                "overturning_moment_Nm": round(chosen[0]["static_torque_Nm"], 3)}
    res = {"reach_m": reach, "joints": chosen, "base": base,
           "total_moving_mass_kg": round(total_mass, 3), "payload_kg": payload_kg,
           "assumptions": "Worst-case horizontal extension, rigid links, CoM at link midpoint, stepper torque derated 50% for speed, servo 80%."}
    geo = []
    x = 0.0
    for j in range(n):
        geo.append({"x0": x, "x1": x+Ls[j], "label": chosen[j]["name"], "torque": chosen[j]["required_torque_with_SF_Nm"],
                    "motor": chosen[j].get("motor", "")})
        x += Ls[j]
    visual = {"kind": "arm", "title": f"{n}-DOF ARM SIZING  ·  REACH {reach:.2f} m",
              "links": geo, "payload_kg": payload_kg, "base": base}
    return res, visual


# ========================================================= power budget =======
def power_budget(components: list[dict], battery_voltage_v: float, battery_capacity_mah: float,
                 battery_type: str = "LiPo") -> tuple[dict, dict | None]:
    rails: dict[float, dict] = {}
    rows = []
    for c in components:
        v = float(c["voltage_v"]); i = float(c["current_a"])
        qty = int(c.get("qty", 1)); duty = float(c.get("duty", 1.0))
        avg = i*qty*duty
        peak = i*qty
        rail = rails.setdefault(v, {"avg_a": 0.0, "peak_a": 0.0})
        rail["avg_a"] += avg; rail["peak_a"] += peak
        rows.append([c.get("name", "?"), qty, v, i, duty, round(avg*v, 2)])
    rail_out = []
    total_avg_w = 0.0
    total_peak_w = 0.0
    for v, r in sorted(rails.items()):
        p_avg = v*r["avg_a"]; p_peak = v*r["peak_a"]
        if abs(v - battery_voltage_v) < 0.3:
            reg, eff = "direct from battery", 1.0
        elif v < battery_voltage_v:
            drop = battery_voltage_v - v
            ldo_loss = drop*r["peak_a"]
            if ldo_loss < 0.5 and r["peak_a"] < 0.5:
                reg, eff = f"LDO OK (dissipates {ldo_loss:.2f} W peak)", v/battery_voltage_v
            else:
                reg, eff = f"BUCK converter, rated >= {r['peak_a']*1.5:.1f} A (LDO would burn {ldo_loss:.1f} W)", 0.9
        else:
            reg, eff = f"BOOST converter, rated >= {r['peak_a']*1.5:.1f} A", 0.85
        total_avg_w += p_avg/eff; total_peak_w += p_peak/eff
        rail_out.append({"rail_v": v, "avg_current_a": round(r["avg_a"], 3), "peak_current_a": round(r["peak_a"], 3),
                         "avg_power_w": round(p_avg, 2), "regulator": reg})
    wh = battery_voltage_v*battery_capacity_mah/1000
    usable = wh*(0.8 if battery_type.lower() in ("lipo", "li-ion", "liion") else 0.5)
    i_batt_peak = total_peak_w/battery_voltage_v
    res = {"rails": rail_out, "battery_energy_Wh": round(wh, 2), "usable_energy_Wh": round(usable, 2),
           "total_avg_power_w": round(total_avg_w, 2), "total_peak_power_w": round(total_peak_w, 2),
           "runtime_hours": round(usable/total_avg_w, 2) if total_avg_w else None,
           "battery_peak_current_a": round(i_batt_peak, 2),
           "min_battery_C_rating": round(i_batt_peak/(battery_capacity_mah/1000)*1.25, 1),
           "fuse_suggestion_a": math.ceil(i_batt_peak*1.25),
           "wire_gauge_suggestion": _awg(i_batt_peak)}
    visual = {"kind": "table", "title": f"POWER BUDGET · {res['runtime_hours']} h RUNTIME",
              "columns": ["Component", "Qty", "V", "A", "Duty", "Avg W"], "rows": rows,
              "footer": f"Avg {res['total_avg_power_w']} W · Peak {res['total_peak_power_w']} W · Battery {wh:.1f} Wh · min {res['min_battery_C_rating']}C · fuse {res['fuse_suggestion_a']} A"}
    return res, visual


def _awg(a: float) -> str:
    for awg, amps in [(26, 1.0), (24, 2.0), (22, 3.0), (20, 5.0), (18, 7.0), (16, 10), (14, 15), (12, 20), (10, 30), (8, 50)]:
        if a <= amps:
            return f"{awg} AWG (silicone)"
    return "6 AWG or heavier"


# ============================================================= calculator =====
_OPS = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv,
        ast.Pow: operator.pow, ast.Mod: operator.mod, ast.USub: operator.neg, ast.UAdd: operator.pos,
        ast.FloorDiv: operator.floordiv}
_FUNCS = {k: getattr(math, k) for k in ("sqrt", "sin", "cos", "tan", "asin", "acos", "atan", "atan2",
                                         "log", "log10", "exp", "radians", "degrees", "hypot", "floor", "ceil", "pi", "e")}
_FUNCS.update({"abs": abs, "min": min, "max": max, "round": round, "g": G})


def calculate(expression: str, variables: dict | None = None) -> tuple[dict, dict | None]:
    env = dict(_FUNCS)
    for k, v in (variables or {}).items():
        env[str(k)] = float(v)

    def ev(node):
        if isinstance(node, ast.Expression): return ev(node.body)
        if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)): return node.value
        if isinstance(node, ast.Name) and node.id in env: return env[node.id]
        if isinstance(node, ast.BinOp) and type(node.op) in _OPS:
            l, r = ev(node.left), ev(node.right)
            if isinstance(node.op, ast.Pow) and abs(r) > 1000: raise ValueError("exponent too large")
            return _OPS[type(node.op)](l, r)
        if isinstance(node, ast.UnaryOp) and type(node.op) in _OPS: return _OPS[type(node.op)](ev(node.operand))
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and callable(env.get(node.func.id)):
            return env[node.func.id](*[ev(a) for a in node.args])
        raise ValueError(f"Unsupported expression element: {ast.dump(node)[:60]}")
    expression = re.sub(r"^\s*[A-Za-z_]\w*\s*=(?!=)", "", expression).strip()  # "x = a*b" -> "a*b"
    expression = expression.replace("^", "**")  # models write x^2 for powers; bitwise xor never makes sense here
    val = ev(ast.parse(expression, mode="eval"))
    return {"expression": expression, "result": val}, None


# ========================================================= display tools ======
def show_bom(title: str, items: list[dict], currency: str = "EUR") -> tuple[dict, dict | None]:
    total = 0.0
    rows = []
    for it in items:
        qty = float(it.get("qty", 1)); price = float(it.get("unit_price", 0) or 0)
        total += qty*price
        rows.append([it.get("part", ""), _round(qty), it.get("spec", ""), f"{price:.2f}",
                     f"{qty*price:.2f}", it.get("supplier", ""), it.get("url", "")])
    visual = {"kind": "bom", "title": title.upper(), "currency": currency,
              "columns": ["Part", "Qty", "Spec", "Unit", "Total", "Supplier", "Link"],
              "rows": rows, "total": round(total, 2)}
    return {"displayed": True, "line_items": len(rows), "total": round(total, 2), "currency": currency}, visual


def show_wiring(title: str, controller: str, connections: list[dict], notes: list[str] | None = None
                ) -> tuple[dict, dict | None]:
    visual = {"kind": "wiring", "title": title.upper(), "controller": controller,
              "connections": [{"from": c.get("from", ""), "to": c.get("to", ""),
                               "signal": c.get("signal", ""), "notes": c.get("notes", "")} for c in connections],
              "notes": notes or []}
    return {"displayed": True, "connections": len(connections)}, visual


def show_chart(title: str, x_label: str, y_label: str, series: list[dict]) -> tuple[dict, dict | None]:
    clean = []
    for s in series[:6]:
        pts = [[float(p[0]), float(p[1])] for p in s.get("points", [])][:500]
        clean.append({"name": s.get("name", ""), "points": pts})
    visual = {"kind": "chart", "title": title.upper(), "x_label": x_label, "y_label": y_label, "series": clean}
    return {"displayed": True}, visual


def show_spec_sheet(title: str, sections: list[dict]) -> tuple[dict, dict | None]:
    visual = {"kind": "spec", "title": title.upper(),
              "sections": [{"heading": s.get("heading", ""), "items": s.get("items", {})} for s in sections]}
    return {"displayed": True}, visual


# ========================================================== memory tools ======
def remember(content: str, category: str = "lesson", tags: list[str] | None = None,
             importance: int = 3) -> tuple[dict, dict | None]:
    e = memory.remember(content, category, tags, importance)
    return {"stored": True, "id": e["id"]}, {"kind": "memory", "title": "MEMORY WRITE", "entry": e}


def recall(query: str, limit: int = 8) -> tuple[dict, dict | None]:
    hits = memory.recall(query, limit)
    return {"matches": hits, "count": len(hits)}, None


# ================================================================ helpers =====
def _round(v):
    if isinstance(v, float):
        if v == 0 or math.isinf(v) or math.isnan(v):
            return v
        mag = abs(v)
        return round(v, 6 if mag < 0.01 else 4 if mag < 10 else 2 if mag < 1e4 else 0)
    return v


# ============================================================== registry ======
def _schema(props: dict, required: list[str]) -> dict:
    return {"type": "object", "properties": props, "required": required}


NUM = {"type": "number"}
STR = {"type": "string"}

TOOLS: dict[str, dict] = {
    "robot_arm_sizing": {
        "fn": robot_arm_sizing,
        "description": "Size every joint of a serial robot arm: computes static + dynamic torque per joint (worst case horizontal), then selects the lightest suitable motor + gearbox from a catalogue of servos, steppers and BLDC actuators, feeding each chosen motor's mass back into the joints upstream. Use for any robot arm design.",
        "schema": _schema({
            "links": {"type": "array", "description": "Links ordered base to tip", "items": _schema({"length_m": NUM, "mass_kg": NUM}, ["length_m", "mass_kg"])},
            "payload_kg": NUM,
            "max_joint_accel_rad_s2": {**NUM, "description": "default 3"},
            "max_joint_speed_rad_s": {**NUM, "description": "default 1.5"},
            "safety_factor": {**NUM, "description": "default 1.8"},
            "allowed_motor_types": {"type": "array", "description": "default servo, stepper, bldc_actuator (bare bldc needs a FOC driver like ODrive/SimpleFOC)", "items": {"type": "string", "enum": ["servo", "stepper", "bldc", "bldc_actuator"]}},
            "base_rotation": {"type": "boolean"},
        }, ["links", "payload_kg"]),
    },
    "airfoil_naca4": {
        "fn": airfoil_naca4,
        "description": "Generate a NACA 4-digit airfoil (coordinates plotted in the UI) and its thin-airfoil-theory aerodynamics: zero-lift angle, Cm c/4, cl at alpha, section area.",
        "schema": _schema({"code": {**STR, "description": "e.g. '2412', '0009', '64A010 not supported'"},
                           "chord_m": NUM, "points": {"type": "integer"}, "alpha_deg": NUM}, ["code"]),
    },
    "wing_analysis": {
        "fn": wing_analysis,
        "description": "Analyse a trapezoidal wing/aircraft at cruise: area, AR, MAC, sweep angles, DATCOM 3D lift slope with compressibility, Oswald e, CL/CD/drag, L/D, stall speed, power required, T/W. Draws the planform. Works from RC planes to jet fighters (warns outside validity).",
        "schema": _schema({"span_m": NUM, "root_chord_m": NUM, "tip_chord_m": NUM, "sweep_le_deg": NUM,
                           "mass_kg": NUM, "cruise_speed_m_s": NUM, "altitude_m": NUM, "cl_max": NUM,
                           "cd0": NUM, "airfoil_cl_alpha": NUM, "thrust_available_N": NUM, "dihedral_deg": NUM},
                          ["span_m", "root_chord_m", "tip_chord_m", "sweep_le_deg", "mass_kg", "cruise_speed_m_s"]),
    },
    "atmosphere": {
        "fn": atmosphere,
        "description": "International Standard Atmosphere at altitude (0-32 km): T, p, rho, speed of sound, viscosity; optionally Mach, dynamic pressure and Reynolds number.",
        "schema": _schema({"altitude_m": NUM, "airspeed_m_s": NUM, "reference_length_m": NUM}, ["altitude_m"]),
    },
    "beam_check": {
        "fn": beam_check,
        "description": "Bending stress, deflection, safety factor and mass of a beam / arm link / spar. Sections: rect, rect_tube, round (width=diameter), round_tube.",
        "schema": _schema({"length_m": NUM, "load_N": NUM, "material": {**STR, "description": "key from material_lookup e.g. al_6061_t6, pla, cfrp_quasi"},
                           "section": {"type": "string", "enum": ["rect", "rect_tube", "round", "round_tube"]},
                           "width_m": NUM, "height_m": NUM, "wall_m": NUM,
                           "support": {"type": "string", "enum": ["cantilever_end_load", "cantilever_uniform", "simply_supported_center", "simply_supported_uniform"]},
                           "safety_factor_target": NUM},
                          ["length_m", "load_N", "material", "section", "width_m", "height_m"]),
    },
    "material_lookup": {
        "fn": material_lookup,
        "description": "Search the material database (metals, composites, 3D-print plastics, wood) for density, stiffness, yield, cost, specific strength.",
        "schema": _schema({"query": {**STR, "description": "empty for all"}}, []),
    },
    "power_budget": {
        "fn": power_budget,
        "description": "Electrical power budget: per-rail current/power, regulator choice (LDO vs buck/boost), battery runtime, C-rating, fuse, wire gauge.",
        "schema": _schema({"components": {"type": "array", "items": _schema(
            {"name": STR, "voltage_v": NUM, "current_a": NUM, "qty": {"type": "integer"}, "duty": {**NUM, "description": "0-1 fraction of time active"}},
            ["name", "voltage_v", "current_a"])},
            "battery_voltage_v": NUM, "battery_capacity_mah": NUM, "battery_type": STR},
            ["components", "battery_voltage_v", "battery_capacity_mah"]),
    },
    "calculate": {
        "fn": calculate,
        "description": "Exact arithmetic. Supports + - * / ** %, sqrt, sin/cos/tan (radians), log, exp, radians(), degrees(), pi, e, g. Use for every number you don't get from another tool.",
        "schema": _schema({"expression": STR, "variables": {"type": "object", "additionalProperties": {"type": "number"}}}, ["expression"]),
    },
    "show_bom": {
        "fn": show_bom,
        "description": "Display a bill of materials in the visualization bay. Use at the end of every buildable design: real part names, specs, quantities, realistic prices, supplier (AliExpress, Amazon, Mouser, DigiKey, StepperOnline, McMaster, RS, Misumi, local metal supplier...) and URL when you found one.",
        "schema": _schema({"title": STR, "currency": STR, "items": {"type": "array", "items": _schema(
            {"part": STR, "qty": NUM, "spec": STR, "unit_price": NUM, "supplier": STR, "url": STR}, ["part", "qty"])}},
            ["title", "items"]),
    },
    "show_wiring": {
        "fn": show_wiring,
        "description": "Display a wiring / pin-map diagram (microcontroller such as ESP32, Arduino, STM32, Raspberry Pi Pico to drivers, sensors, power). Each connection: from (e.g. 'ESP32 GPIO25'), to (e.g. 'TMC2209 #1 STEP'), signal type (PWM, STEP, DIR, I2C SDA, UART TX, 5V, GND, 24V...), notes.",
        "schema": _schema({"title": STR, "controller": STR, "notes": {"type": "array", "items": STR},
                           "connections": {"type": "array", "items": _schema({"from": STR, "to": STR, "signal": STR, "notes": STR}, ["from", "to"])}},
                          ["title", "controller", "connections"]),
    },
    "show_chart": {
        "fn": show_chart,
        "description": "Plot line chart(s) in the visualization bay: drag polars, torque-speed curves, thrust vs altitude, trade studies.",
        "schema": _schema({"title": STR, "x_label": STR, "y_label": STR, "series": {"type": "array", "items": _schema(
            {"name": STR, "points": {"type": "array", "items": {"type": "array", "items": NUM}}}, ["name", "points"])}},
            ["title", "x_label", "y_label", "series"]),
    },
    "show_spec_sheet": {
        "fn": show_spec_sheet,
        "description": "Display the final design dossier: sections with key/value specs (geometry, performance, materials, electronics, manufacturing). Use to summarise a finished design.",
        "schema": _schema({"title": STR, "sections": {"type": "array", "items": _schema(
            {"heading": STR, "items": {"type": "object", "additionalProperties": {"type": "string"}}}, ["heading", "items"])}},
            ["title", "sections"]),
    },
    "cad_model": {
        "fn": cad_model,
        "description": ("Build a real 3D CAD part or assembly with CadQuery (Python) and export STEP + STL (opens in Fusion, FreeCAD, SolidWorks, slicers). "
                        "Units are millimetres. `import cadquery as cq` and `math` are the only allowed imports. Assign the final model to `result` "
                        "(a cq.Workplane, cq.Shape or cq.Assembly). Put all dimensions as named variables at the top so the part is parametric. "
                        "Returns bounding box, volume, mass (if material given), centre of mass and validity; on failure returns the traceback, so fix and retry. "
                        "The 3D model appears in the artifacts panel."),
        "schema": _schema({"name": {**STR, "description": "part name, e.g. 'shoulder bracket'"},
                           "code": {**STR, "description": "CadQuery Python code that assigns `result`"},
                           "material": {**STR, "description": "optional material key for mass, e.g. al_6061_t6, pla, petg"},
                           "description": STR}, ["name", "code"]),
    },
    "remember": {
        "fn": remember,
        "description": "Store something in long-term memory so you get better over time: user preferences (tools they own, budget, printer, units), lessons from mistakes or user corrections, validated design decisions, good suppliers/parts. Write it so it is useful in a future, unrelated conversation.",
        "schema": _schema({"content": STR, "category": {"type": "string", "enum": memory.CATEGORIES},
                           "tags": {"type": "array", "items": STR}, "importance": {"type": "integer", "description": "1-5"}},
                          ["content"]),
    },
    "recall": {
        "fn": recall,
        "description": "Search long-term memory by keywords (e.g. 'robot arm stepper', 'user printer', 'airfoil') before starting a design to reuse what you learned.",
        "schema": _schema({"query": STR, "limit": {"type": "integer"}}, ["query"]),
    },
}

_PY_TYPES = {"number": (int, float), "integer": (int,), "string": (str,), "array": (list,),
             "object": (dict,), "boolean": (bool,)}


def validate(name: str, args) -> str | None:
    """Light schema check (eager input streaming means the server does not validate)."""
    if name not in TOOLS:
        return f"unknown tool {name}"
    if not isinstance(args, dict):
        return "input must be an object"
    schema = TOOLS[name]["schema"]
    for req in schema.get("required", []):
        if req not in args:
            return f"missing required field '{req}'"
    for k, v in args.items():
        spec = schema["properties"].get(k)
        if not spec or "type" not in spec:
            continue
        types = _PY_TYPES.get(spec["type"])
        if types and (not isinstance(v, types) or (spec["type"] == "number" and isinstance(v, bool))):
            return f"field '{k}' should be {spec['type']}"
    return None


def api_tool_defs() -> list[dict]:
    return [{"name": n, "description": t["description"], "input_schema": t["schema"],
             "eager_input_streaming": True} for n, t in TOOLS.items()]


def summarize(content: str, limit: int = 8) -> list[str]:
    """A few 'key = value' leaves from a tool result, for the reasoning tree."""
    try:
        data = json.loads(content)
    except json.JSONDecodeError:
        return []
    out = []
    if isinstance(data, dict):
        for k, v in data.items():
            if isinstance(v, bool) or isinstance(v, (int, float)) or (isinstance(v, str) and len(v) < 40):
                out.append(f"{k} = {_round(v) if isinstance(v, float) else v}")
            elif isinstance(v, list) and v and isinstance(v[0], dict):
                for item in v[:4]:
                    label = item.get("name") or item.get("motor") or item.get("content") or item.get("key")
                    if label:
                        out.append(str(label)[:48])
            if len(out) >= limit:
                break
    return out[:limit]


def run(name: str, args: dict) -> tuple[str, dict | None, bool]:
    err = validate(name, args)
    if err:
        return json.dumps({"INVALID_INPUT": err}), None, True
    try:
        result, visual = TOOLS[name]["fn"](**args)
        return json.dumps(result, default=str), visual, False
    except TypeError as e:
        return json.dumps({"error": f"bad arguments: {e}"}), None, True
    except (ValueError, ZeroDivisionError, OverflowError) as e:
        return json.dumps({"error": str(e)}), None, True
    except Exception as e:  # any other tool bug goes back to the model as an error it can fix, not a dead turn
        return json.dumps({"error": f"{type(e).__name__}: {e}"}), None, True


# ======================================================= simulation tools ======
from . import fea as _fea, physics as _phys  # noqa: E402

_SEL = {"type": "string", "description": "CadQuery face selector on the part, e.g. '<Z' (bottom), '>X', '%CYLINDER' (round faces), '>Z[-2]'"}

TOOLS.update({
    "fea_static": {
        "fn": _fea.fea_static,
        "description": ("REAL finite-element stress analysis (gmsh + CalculiX) of a part previously built with cad_model. "
                        "Fix faces, apply forces on faces (N, vector in part coordinates, mm/N units), optional gravity. "
                        "Returns max and p99 von Mises stress, safety factor vs yield, max displacement and locations; draws a stress map. "
                        "Validated against beam theory. Use it to check every load-bearing custom part; if SF is too low, change the CAD and re-run."),
        "schema": _schema({"part": {**STR, "description": "name used in cad_model"}, "material": STR,
                           "fixed_faces": {"type": "array", "items": _SEL},
                           "loads": {"type": "array", "items": _schema({"faces": _SEL, "force_N": {"type": "array", "items": NUM}}, ["faces", "force_N"])},
                           "gravity_g": {**NUM, "description": "e.g. 1 for self-weight, 5 for a 5 g shock"},
                           "mesh_size_mm": {**NUM, "description": "optional; smaller = more accurate and slower"},
                           "safety_factor_target": NUM},
                          ["part", "material", "fixed_faces"]),
    },
    "fea_thermal": {
        "fn": _fea.fea_thermal,
        "description": ("REAL steady-state thermal FEA (CalculiX) of a cad_model part: heat input on faces (W), fixed-temperature faces, "
                        "convection to ambient on all free surfaces. Returns temperature field, hottest point, material limit check; draws a heat map. "
                        "Use for heatsinks, motor mounts, battery and electronics enclosures."),
        "schema": _schema({"part": STR, "material": STR,
                           "heat_inputs": {"type": "array", "items": _schema({"faces": _SEL, "power_W": NUM}, ["faces", "power_W"])},
                           "fixed_temperatures": {"type": "array", "items": _schema({"faces": _SEL, "temp_C": NUM}, ["faces", "temp_C"])},
                           "convection_h_W_m2K": {**NUM, "description": "5-10 still air, 25-100 fan, 500+ liquid"},
                           "ambient_C": NUM, "mesh_size_mm": NUM},
                          ["part", "material"]),
    },
    "thermal_calc": {
        "fn": _phys.thermal_calc,
        "description": "Quick heat-dissipation check without CAD: surface temperature from power, area, convection and radiation; temperature drops through conduction layers (pads, plates); warm-up time constant.",
        "schema": _schema({"power_W": NUM, "surface_area_cm2": NUM, "ambient_C": NUM, "h_W_m2K": NUM, "emissivity": NUM,
                           "conduction_layers": {"type": "array", "items": _schema({"name": STR, "material": STR, "k_W_mK": NUM, "thickness_mm": NUM, "area_cm2": NUM}, ["thickness_mm"])},
                           "mass_kg": NUM, "material": STR}, ["power_W", "surface_area_cm2"]),
    },
    "thermal_expansion": {
        "fn": _phys.thermal_expansion,
        "description": "Thermal expansion of a part (length change, strain) and the stress if it is constrained, with safety factor.",
        "schema": _schema({"material": STR, "length_mm": NUM, "delta_T_K": NUM, "constrained": {"type": "boolean"}}, ["material", "length_mm", "delta_T_K"]),
    },
    "impact_check": {
        "fn": _phys.impact_check,
        "description": ("Protective armour / guard plate check: kinetic energy of an impactor vs. shear-plug perforation work of one or more "
                        "plate layers; ballistic-limit estimate, residual velocity. For combat-robot armour, machine guards, enclosures, drop protection."),
        "schema": _schema({"projectile_mass_g": NUM, "velocity_m_s": NUM, "contact_diameter_mm": NUM, "plate_material": STR,
                           "plate_thickness_mm": NUM,
                           "layers": {"type": "array", "items": _schema({"material": STR, "thickness_mm": NUM}, ["material", "thickness_mm"])}},
                          ["projectile_mass_g", "velocity_m_s", "contact_diameter_mm", "plate_material", "plate_thickness_mm"]),
    },
    "trajectory_sim": {
        "fn": _phys.trajectory_sim,
        "description": "2-D flight simulation with gravity, quadratic air drag, wind and optional thrust phase (drops, thrown/launched objects, hobby rockets, payload release). Returns range, apex, flight time, impact speed/energy and plots the path.",
        "schema": _schema({"mass_kg": NUM, "launch_speed_m_s": NUM, "launch_angle_deg": NUM, "drag_coefficient": NUM,
                           "frontal_area_cm2": NUM, "launch_height_m": NUM, "air_density": NUM, "wind_m_s": NUM,
                           "thrust_N": NUM, "burn_time_s": NUM}, ["mass_kg", "launch_speed_m_s", "launch_angle_deg"]),
    },
    "vibration_fatigue": {
        "fn": _phys.vibration_fatigue,
        "description": "First natural frequency of a beam/arm/boom (cantilever or simply supported, optional tip mass), resonance check against an excitation frequency, and Goodman fatigue safety factor from mean/alternating stress.",
        "schema": _schema({"material": STR, "length_mm": NUM, "section": {"type": "string", "enum": ["rect", "rect_tube", "round", "round_tube"]},
                           "width_mm": NUM, "height_mm": NUM, "wall_mm": NUM, "support": {"type": "string", "enum": ["cantilever", "simply_supported"]},
                           "tip_mass_g": NUM, "excitation_hz": NUM, "mean_stress_MPa": NUM, "alternating_stress_MPa": NUM, "surface_factor": NUM},
                          ["material", "length_mm", "section", "width_mm", "height_mm"]),
    },
})


# ======================================================= firmware ==============
from .firmware import firmware_project as _firmware_project  # noqa: E402

TOOLS["firmware_project"] = {
    "fn": _firmware_project,
    "description": ("Write a complete embedded firmware project and COMPILE it with PlatformIO (ESP32, ESP32-S3, ESP8266, "
                    "Arduino Uno/Nano/Mega, Raspberry Pi Pico, STM32 Blue Pill, Teensy). Give the PlatformIO board id "
                    "(esp32dev, esp32-s3-devkitc-1, uno, nanoatmega328, pico, bluepill_f103c8...), the source files "
                    "(src/main.cpp etc.) and library dependencies (PlatformIO lib_deps, e.g. 'madhephaestus/ESP32Servo', "
                    "'teemuatlut/TMCStepper', 'adafruit/Adafruit BME280 Library'). Returns build success, compiler errors "
                    "with file:line, and RAM/flash usage. If it fails, fix the code and call again with the full files. "
                    "Pin numbers must match the wiring you show with show_wiring."),
    "schema": _schema({"name": STR, "board": STR, "framework": {**STR, "description": "arduino (default), espidf, ..."},
                       "files": {"type": "array", "items": _schema({"path": STR, "content": STR}, ["path", "content"])},
                       "libraries": {"type": "array", "items": STR},
                       "extra_ini": {**STR, "description": "optional extra platformio.ini lines, e.g. build_flags = -DCORE_DEBUG_LEVEL=3"},
                       "build": {"type": "boolean"}, "description": STR},
                      ["name", "board", "files"]),
}


# ======================================================= PCB ===================
from . import pcb as _pcb  # noqa: E402

TOOLS["kicad_lookup"] = {
    "fn": _pcb.kicad_lookup,
    "description": ("Search the installed KiCad libraries. action=search: find symbols and footprints by keywords "
                    "(e.g. 'ESP32 WROOM', 'AMS1117', 'R 0805', 'PinHeader 1x03'). action=symbol with 'Lib:Name': pin numbers, "
                    "pin names and types plus the default footprint. action=footprint with 'Lib:Name': its pad numbers. "
                    "Always look up pin numbers before designing a PCB - never guess them."),
    "schema": _schema({"action": {"type": "string", "enum": ["search", "symbol", "footprint"]}, "query": STR}, ["action", "query"]),
}
TOOLS["pcb_design"] = {
    "fn": _pcb.pcb_design,
    "description": ("Design a REAL printed circuit board in KiCad: give every component (ref like U1/R1/C1/J1, value, KiCad footprint "
                    "'Lib:Name', and pins as {pad_number: net_name} or {pad_number: {net, name}}), plus board size. Optional x_mm/y_mm/"
                    "rotation per component for your own placement (origin top-left, y down); otherwise auto-placed. FORGE validates "
                    "every footprint/pad, builds the .kicad_pcb, autoroutes it (Freerouting), adds a ground pour, runs KiCad DRC, "
                    "renders the board in 3D and exports STEP + a Gerber zip ready for JLCPCB/PCBWay, plus an editable KiCad schematic (.kicad_sch, ERC-checked, netlist verified against the PCB) and PDF. "
                    "Include decoupling caps, pull-ups, a power input connector and connectors for every off-board part. "
                    "If DRC errors or unrouted nets remain, enlarge the board or improve placement and call again."),
    "schema": _schema({"name": STR, "description": STR,
                       "components": {"type": "array", "items": _schema({
                           "ref": STR, "value": STR, "footprint": STR,
                           "pins": {"type": "object", "description": "pad number -> net name (or {net, name})"},
                           "x_mm": NUM, "y_mm": NUM, "rotation": NUM, "side": {"type": "string", "enum": ["top", "bottom"]},
                           "symbol": {**STR, "description": "optional KiCad symbol 'Lib:Name' (from kicad_lookup) for pin names in the schematic"}},
                           ["ref", "footprint", "pins"])},
                       "board": _schema({"width_mm": NUM, "height_mm": NUM, "layers": {"type": "integer"},
                                         "mounting_holes": {"type": "boolean"}}, ["width_mm", "height_mm"]),
                       "autoroute": {"type": "boolean"}, "ground_net": STR},
                      ["name", "components", "board"]),
}


# ======================================================= Autodesk Fusion =======
from .fusion import fusion as _fusion  # noqa: E402

TOOLS["fusion"] = {
    "fn": _fusion,
    "description": ("Drive Autodesk Fusion (must be open, ForgeBridge add-in). Actions: status; import_part (open a cad_model part "
                    "or pcb_design board STEP in a new Fusion design and screenshot it); info (bodies, mass, user parameters of the "
                    "active design); screenshot (view iso/top/front/right); export (step/stl/f3d of the active design); run_script "
                    "(run Fusion API Python in the active design: variables app, design, root (rootComponent), adsk, math are "
                    "available; only adsk/math imports; set `result` to return data). Use run_script for native, parametric Fusion "
                    "features: user parameters, sketches with dimensions, extrudes, fillets, joints, appearances."),
    "schema": _schema({"action": {"type": "string", "enum": ["status", "import_part", "export_to_forge", "info", "screenshot", "export", "run_script"]},
                       "part": STR, "code": STR, "format": {"type": "string", "enum": ["step", "stl", "f3d"]},
                       "view": {"type": "string", "enum": ["iso", "top", "front", "right"]}, "new_document": {"type": "boolean"}},
                      ["action"]),
}


# ======================================================= imported models =======
from .cad_import import inspect_part as _inspect_part  # noqa: E402

TOOLS["cad_inspect"] = {
    "fn": _inspect_part,
    "description": ("Inspect a STEP part (the user's imported model or one built earlier): exact size and position, volume, "
                    "mass for a material, centre of mass, and a face map (largest faces, round/hole faces, extreme faces) "
                    "with ready-to-use selectors like '@12.5,0,30' for fea_static / fea_thermal. Use it first on every model "
                    "the user imports. To modify an imported model, use cad_model with code starting `base = load_part('<name>')`."),
    "schema": _schema({"part": STR, "material": {**STR, "description": "optional, for mass"}}, ["part"]),
}


# ======================================================= extended FEA ==========
from . import fea2 as _fea2  # noqa: E402

TOOLS.update({
    "fea_modal": {
        "fn": _fea2.fea_modal,
        "description": ("REAL vibration analysis (CalculiX): natural frequencies and mode shapes of a cad_model part, fixed at "
                        "given faces (or free-free if none). Give excitation_hz (motor rpm/60, prop blade-pass, gait, engine "
                        "orders) to get resonance warnings. Validated: cantilever f1 within 0.2% of beam theory."),
        "schema": _schema({"part": STR, "material": STR, "fixed_faces": {"type": "array", "items": _SEL},
                           "modes": {"type": "integer"}, "excitation_hz": {"type": "array", "items": NUM},
                           "mesh_size_mm": NUM}, ["part", "material"]),
    },
    "fea_thermal_transient": {
        "fn": _fea2.fea_thermal_transient,
        "description": ("REAL transient heat FEA: temperature over time (warm-up, duty cycles, cool-down from initial_C) with "
                        "convection; returns max/mean temperature history and when the material limit is exceeded. "
                        "Validated against lumped-capacity theory (within 1%)."),
        "schema": _schema({"part": STR, "material": STR, "duration_s": NUM,
                           "heat_inputs": {"type": "array", "items": _schema({"faces": _SEL, "power_W": NUM}, ["faces", "power_W"])},
                           "fixed_temperatures": {"type": "array", "items": _schema({"faces": _SEL, "temp_C": NUM}, ["faces", "temp_C"])},
                           "convection_h_W_m2K": NUM, "ambient_C": NUM, "initial_C": NUM, "mesh_size_mm": NUM},
                          ["part", "material", "duration_s"]),
    },
    "fea_nonlinear": {
        "fn": _fea2.fea_nonlinear,
        "description": ("REAL nonlinear stress FEA: large deflection + plasticity (yield to UTS). Use when fea_static shows "
                        "stress near/above yield, big deflections, crash/overload cases, or to find the collapse load. Reports "
                        "state (elastic / yielded / fracture risk / collapse), plastic strain, permanent deformation."),
        "schema": _schema({"part": STR, "material": STR, "fixed_faces": {"type": "array", "items": _SEL},
                           "loads": {"type": "array", "items": _schema({"faces": _SEL, "force_N": {"type": "array", "items": NUM}}, ["faces", "force_N"])},
                           "gravity_g": NUM, "mesh_size_mm": NUM}, ["part", "material", "fixed_faces"]),
    },
})


# ======================================================= aerodynamics ==========
from . import aero as _aero  # noqa: E402

TOOLS.update({
    "xfoil_polar": {
        "fn": _aero.xfoil_polar,
        "description": ("REAL viscous airfoil analysis with XFOIL (panel method + boundary layer: transition, separation onset). "
                        "Gives CL/CD/CM vs alpha, cl_max and stall angle, best L/D, minimum drag for a NACA 4/5-digit airfoil "
                        "(e.g. '2412', '4415', '23012') or custom coordinates [[x,y],...] (TE->upper->LE->lower->TE). "
                        "Use instead of airfoil_naca4's thin-airfoil numbers whenever drag, stall or Reynolds effects matter."),
        "schema": _schema({"airfoil": STR, "reynolds": NUM, "mach": NUM, "alpha_start": NUM, "alpha_end": NUM, "alpha_step": NUM,
                           "ncrit": {**NUM, "description": "9 default; 5-7 turbulent/rough, 11-12 very clean"},
                           "coordinates": {"type": "array", "items": {"type": "array", "items": NUM}}}, ["airfoil"]),
    },
    "wing_vlm": {
        "fn": _aero.wing_vlm,
        "description": ("3-D vortex-lattice analysis of a real wing (taper, sweep, dihedral, washout): CL, lift slope, induced "
                        "drag, Oswald e, spanwise cl distribution (which section stalls first), neutral point for stability, "
                        "angle for level flight (give mass_kg). Give an airfoil to add XFOIL profile drag -> total wing L/D."),
        "schema": _schema({"span_m": NUM, "root_chord_m": NUM, "tip_chord_m": NUM, "sweep_le_deg": NUM, "dihedral_deg": NUM,
                           "washout_deg": NUM, "alpha_deg": NUM, "airspeed_m_s": NUM, "air_density": NUM, "mass_kg": NUM,
                           "airfoil": STR, "spanwise_panels": {"type": "integer"}, "chordwise_panels": {"type": "integer"}},
                          ["span_m", "root_chord_m", "tip_chord_m"]),
    },
})


# ======================================================= manufacturing ==========
from . import fab as _fab  # noqa: E402

TOOLS.update({
    "sheet_metal": {
        "fn": _fab.sheet_metal,
        "description": ("Design a SHEET-METAL part: base plate (OUTSIDE length x width), flanges on edges east(+X)/north(+Y)/west/south "
                        "with outside height and bend angle, round holes in the base (x,y from centre). Builds the 3-D STEP (usable in "
                        "fea_static, fusion) AND the laser-ready FLAT PATTERN DXF with bend lines, using bend allowance (K-factor) and "
                        "inside radius (default = thickness). Returns flat size and a bend table for the press brake."),
        "schema": _schema({"name": STR, "thickness_mm": NUM, "length_mm": NUM, "width_mm": NUM,
                           "flanges": {"type": "array", "items": _schema({"edge": {"type": "string", "enum": ["east", "north", "west", "south"]},
                                                                           "height_mm": NUM, "angle_deg": NUM}, ["edge", "height_mm"])},
                           "holes": {"type": "array", "items": _schema({"x_mm": NUM, "y_mm": NUM, "d_mm": NUM}, ["x_mm", "y_mm", "d_mm"])},
                           "material": STR, "bend_radius_mm": NUM, "k_factor": NUM},
                          ["name", "thickness_mm", "length_mm", "width_mm"]),
    },
    "cnc_toolpath": {
        "fn": _fab.cnc_toolpath,
        "description": ("Generate 2.5-D CNC G-code for a plate-like part (Z = thickness) from cad_model, an import or sheet_metal base: "
                        "contours sliced from the real 3-D model, cutter compensation, inner cut-outs first, outline last with "
                        "holding tabs, step-downs, spindle speed and feed from material + tool. Warns about features smaller than "
                        "the tool. Output .nc file + toolpath preview + cycle time."),
        "schema": _schema({"part": STR, "material": STR, "tool_diameter_mm": NUM, "flutes": {"type": "integer"},
                           "spindle_max_rpm": NUM, "safe_z_mm": NUM, "tabs": {"type": "integer"}, "tab_height_mm": NUM,
                           "stock_overcut_mm": NUM}, ["part", "material"]),
    },
})


TOOLS["armor_study"] = {
    "fn": _phys.armor_study,
    "description": ("Protective armour / guard design study (combat robots, machine guards, enclosures, shields): compare several "
                    "layer stacks (strike face first; metals, polycarbonate, UHMW, ceramics alumina/SiC/B4C, aramid/UHMWPE/glass "
                    "composites) against one impactor. Per stack: ballistic limit, stop or not, residual velocity, areal density "
                    "and mass for the protected area; recommends the lightest stack with the required margin."),
    "schema": _schema({"projectile_mass_g": NUM, "velocity_m_s": NUM, "projectile_diameter_mm": NUM,
                       "nose": {"type": "string", "enum": ["blunt", "round", "pointed"]},
                       "stacks": {"type": "array", "items": {"type": "array", "items": _schema({"material": STR, "thickness_mm": NUM}, ["material", "thickness_mm"])}},
                       "protected_area_m2": NUM, "required_margin": NUM},
                      ["projectile_mass_g", "velocity_m_s", "projectile_diameter_mm", "stacks"]),
}
