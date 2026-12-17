"""FORGE physics calculators: heat, thermal expansion, impact/armor, trajectories, vibration & fatigue.
Pure Python/numpy (no scipy). Every function returns (result, visual)."""
from __future__ import annotations

import math

G = 9.80665
SIGMA = 5.670374e-8  # Stefan-Boltzmann


def _mat(key):
    from .tools import _mat as m
    return m(key)


def _thermal(key):
    from .fea import THERMAL, _material
    _, m, th = _material(key)
    return m, th


def _r(v):
    from .tools import _round
    return _round(v)


def _section(section: str, w: float, h: float, wall: float = 0.0) -> tuple[float, float, float]:
    """Area m2, second moment m4, extreme fibre m (bending about the 'h' axis)."""
    s = section.lower()
    if s == "rect":
        return w * h, w * h ** 3 / 12, h / 2
    if s == "rect_tube":
        wi, hi = w - 2 * wall, h - 2 * wall
        return w * h - wi * hi, (w * h ** 3 - wi * hi ** 3) / 12, h / 2
    if s == "round":
        return math.pi * w ** 2 / 4, math.pi * w ** 4 / 64, w / 2
    if s == "round_tube":
        di = w - 2 * wall
        return math.pi * (w ** 2 - di ** 2) / 4, math.pi * (w ** 4 - di ** 4) / 64, w / 2
    raise ValueError("section must be rect, rect_tube, round, round_tube")


# ------------------------------------------------------------------ heat
def thermal_calc(power_W: float, surface_area_cm2: float, ambient_C: float = 25.0, h_W_m2K: float = 10.0,
                 emissivity: float = 0.85, conduction_layers: list[dict] | None = None,
                 mass_kg: float | None = None, material: str | None = None) -> tuple[dict, dict | None]:
    """Surface temperature of a part dissipating power by convection + radiation, temperature drop through
    conduction layers (e.g. thermal pad, aluminium plate), and warm-up time constant."""
    A = surface_area_cm2 / 1e4
    Ta = ambient_C + 273.15
    f = lambda T: h_W_m2K * A * (T - Ta) + emissivity * SIGMA * A * (T ** 4 - Ta ** 4) - power_W
    lo, hi = Ta, Ta + 2000
    for _ in range(100):
        mid = (lo + hi) / 2
        lo, hi = (mid, hi) if f(mid) < 0 else (lo, mid)
    Ts = (lo + hi) / 2
    q_conv = h_W_m2K * A * (Ts - Ta)
    res = {"surface_temp_C": Ts - 273.15, "temp_rise_K": Ts - Ta, "convection_W": q_conv,
           "radiation_W": power_W - q_conv, "convection_only_temp_C": ambient_C + power_W / (h_W_m2K * A)}
    layers_out, T = [], Ts - 273.15
    for L in reversed(conduction_layers or []):
        k = L.get("k_W_mK") or _thermal(L["material"])[1][0]
        area = (L.get("area_cm2") or surface_area_cm2) / 1e4
        dT = power_W * (L["thickness_mm"] / 1000) / (k * area)
        T += dT
        layers_out.insert(0, {"layer": L.get("name", L.get("material", "layer")), "delta_T_K": dT, "temp_hot_side_C": T})
    if layers_out:
        res["layers"] = layers_out
        res["source_temp_C"] = T
    if mass_kg and material:
        cp = _thermal(material)[1][1]
        Geff = (power_W / max(Ts - Ta, 1e-6))  # W/K effective conductance at steady state
        tau = mass_kg * cp / Geff
        res["time_constant_s"] = tau
        res["time_to_95pct_min"] = 3 * tau / 60
    res = {k: (_r(v) if not isinstance(v, list) else [{kk: _r(vv) for kk, vv in d.items()} for d in v]) for k, v in res.items()}
    items = {k: v for k, v in res.items() if k != "layers"}
    return res, {"kind": "kv", "title": f"THERMAL · {power_W} W", "items": items}


def thermal_expansion(material: str, length_mm: float, delta_T_K: float, constrained: bool = False) -> tuple[dict, dict | None]:
    m, (k, cp, alpha, nu, tmax) = _thermal(material)
    dL = length_mm * alpha * 1e-6 * delta_T_K
    res = {"material": m["name"], "alpha_per_K": alpha * 1e-6, "length_change_mm": dL, "strain": alpha * 1e-6 * delta_T_K}
    if constrained:
        sig = m["E"] * 1e3 * alpha * 1e-6 * abs(delta_T_K)
        res.update({"thermal_stress_MPa": sig, "yield_MPa": m["yield"], "safety_factor": m["yield"] / sig if sig else float("inf")})
    res = {kk: _r(v) for kk, v in res.items()}
    return res, {"kind": "kv", "title": f"THERMAL EXPANSION · ΔT {delta_T_K} K", "items": res}


# ------------------------------------------------------------------ impact / armor
def impact_check(projectile_mass_g: float, velocity_m_s: float, contact_diameter_mm: float,
                 plate_material: str, plate_thickness_mm: float, layers: list[dict] | None = None) -> tuple[dict, dict | None]:
    """Protective-plate check (robot armour, guards, enclosures): kinetic energy vs. shear-plug perforation
    work of each plate layer, ballistic-limit estimate and residual velocity (Recht-Ipson)."""
    m = projectile_mass_g / 1000
    v = velocity_m_s
    d = contact_diameter_mm / 1000
    KE = 0.5 * m * v ** 2
    stack = [{"material": plate_material, "thickness_mm": plate_thickness_mm}] + (layers or [])
    W_total, rows, brittle = 0.0, [], False
    for L in stack:
        mat = _mat(L["material"])
        t = L["thickness_mm"] / 1000
        tau = 0.6 * mat["uts"] * 1e6
        W = math.pi * d * t ** 2 * tau / 2           # shear-plug work: integral of tau*pi*d*(t-x) dx
        W_total += W
        rows.append({"layer": mat["name"], "thickness_mm": L["thickness_mm"], "plug_work_J": round(W, 2)})
        if any(s in mat["name"].lower() for s in ("cfrp", "gfrp", "pla", "abs", "petg", "balsa", "plywood")):
            brittle = True
    v_bl = math.sqrt(2 * W_total / m)
    plug_mass = sum(math.pi * d ** 2 / 4 * L["thickness_mm"] / 1000 * _mat(L["material"])["density"] for L in stack)
    perforates = KE > W_total
    v_res = (m / (m + plug_mass)) * math.sqrt(max(v ** 2 - v_bl ** 2, 0)) if perforates else 0.0
    res = {"kinetic_energy_J": KE, "momentum_Ns": m * v, "energy_density_J_mm2": KE / (math.pi * contact_diameter_mm ** 2 / 4),
           "plate_perforation_work_J": W_total, "ballistic_limit_m_s": v_bl, "perforates": perforates,
           "energy_margin": W_total / KE if KE else float("inf"), "residual_velocity_m_s": v_res, "layers": rows,
           "notes": ("Shear-plugging model for ductile metal plates hit by a blunt impactor; typical accuracy ±30-50%. "
                     "Ignores dishing, petalling and strain-rate hardening (real limits are often higher). ")
                    + ("Brittle/composite/plastic layer present: model is NOT valid for it, test physically." if brittle else
                       "Use a safety factor of 2+ on energy and verify by test for anything protecting people.")}
    out = {k: (_r(v_) if not isinstance(v_, (list, str)) else v_) for k, v_ in res.items()}
    items = {k: v_ for k, v_ in out.items() if k not in ("layers",)}
    return out, {"kind": "kv", "title": f"IMPACT · {'PERFORATES' if perforates else 'STOPPED'}", "items": items,
                 "status": "bad" if perforates else "ok"}


# ------------------------------------------------------------------ trajectory
def trajectory_sim(mass_kg: float, launch_speed_m_s: float, launch_angle_deg: float, drag_coefficient: float = 0.47,
                   frontal_area_cm2: float = 10.0, launch_height_m: float = 0.0, air_density: float = 1.225,
                   wind_m_s: float = 0.0, thrust_N: float = 0.0, burn_time_s: float = 0.0) -> tuple[dict, dict | None]:
    """2-D point-mass flight with gravity, quadratic drag, headwind and optional constant thrust
    (drops, thrown objects, hobby rockets, parachuted payloads). RK4 integration."""
    A = frontal_area_cm2 / 1e4
    k = 0.5 * air_density * drag_coefficient * A
    th = math.radians(launch_angle_deg)
    s = [0.0, launch_height_m, launch_speed_m_s * math.cos(th), launch_speed_m_s * math.sin(th)]

    def deriv(t, s):
        x, y, vx, vy = s
        rvx, rvy = vx - wind_m_s, vy
        sp = math.hypot(rvx, rvy) or 1e-9
        ax, ay = -k * sp * rvx / mass_kg, -G - k * sp * rvy / mass_kg
        if t < burn_time_s and thrust_N:
            vs = math.hypot(vx, vy) or 1.0
            ax += thrust_N / mass_kg * (vx / vs if vs > 1e-6 else math.cos(th))
            ay += thrust_N / mass_kg * (vy / vs if vs > 1e-6 else math.sin(th))
        return [vx, vy, ax, ay]

    dt, t, pts, apex, vmax = 0.002, 0.0, [], s[1], launch_speed_m_s
    for i in range(2_000_000):
        if i % 25 == 0:
            pts.append([round(s[0], 3), round(s[1], 3)])
        k1 = deriv(t, s)
        k2 = deriv(t + dt / 2, [a + dt / 2 * b for a, b in zip(s, k1)])
        k3 = deriv(t + dt / 2, [a + dt / 2 * b for a, b in zip(s, k2)])
        k4 = deriv(t + dt, [a + dt * b for a, b in zip(s, k3)])
        new = [a + dt / 6 * (b + 2 * c + 2 * d_ + e) for a, b, c, d_, e in zip(s, k1, k2, k3, k4)]
        t += dt
        if new[1] < 0 and t > dt:
            f = s[1] / (s[1] - new[1])
            s = [a + f * (b - a) for a, b in zip(s, new)]
            break
        s = new
        apex = max(apex, s[1]); vmax = max(vmax, math.hypot(s[2], s[3]))
        if t > 600:
            break
    pts.append([round(s[0], 3), round(max(s[1], 0), 3)])
    v_imp = math.hypot(s[2], s[3])
    term = math.sqrt(mass_kg * G / k) if k else float("inf")
    res = {"range_m": s[0], "apex_m": apex, "flight_time_s": t, "impact_speed_m_s": v_imp,
           "impact_energy_J": 0.5 * mass_kg * v_imp ** 2, "max_speed_m_s": vmax, "terminal_velocity_m_s": term,
           "drag_free_range_m": (launch_speed_m_s ** 2 * math.sin(2 * th) / G) if not launch_height_m and not thrust_N else None}
    res = {kk: _r(v) for kk, v in res.items() if v is not None}
    step = max(1, len(pts) // 300)
    visual = {"kind": "chart", "title": "TRAJECTORY", "x_label": "distance m", "y_label": "height m",
              "series": [{"name": f"Cd {drag_coefficient}, {mass_kg} kg", "points": pts[::step]}]}
    return res, visual


# ------------------------------------------------------------------ vibration & fatigue
def vibration_fatigue(material: str, length_mm: float, section: str, width_mm: float, height_mm: float,
                      wall_mm: float = 0.0, support: str = "cantilever", tip_mass_g: float = 0.0,
                      excitation_hz: float | None = None, mean_stress_MPa: float | None = None,
                      alternating_stress_MPa: float | None = None, surface_factor: float = 0.8) -> tuple[dict, dict | None]:
    """First natural frequency of a beam/arm/boom (with optional tip mass), resonance check against an
    excitation frequency (motor, prop, gait), and Goodman fatigue safety factor."""
    mat = _mat(material)
    A, I, c = _section(section, width_mm / 1000, height_mm / 1000, wall_mm / 1000)
    E, rho, L = mat["E"] * 1e9, mat["density"], length_mm / 1000
    mL = rho * A                       # kg/m
    if support == "cantilever":
        f_beam = (1.875 ** 2 / (2 * math.pi)) * math.sqrt(E * I / (mL * L ** 4))
        k_tip = 3 * E * I / L ** 3
        m_eff = 0.2357 * mL * L + tip_mass_g / 1000
    else:  # simply supported, centre mass
        f_beam = (math.pi / (2 * L ** 2)) * math.sqrt(E * I / mL)
        k_tip = 48 * E * I / L ** 3
        m_eff = 0.4857 * mL * L + tip_mass_g / 1000
    f_n = (1 / (2 * math.pi)) * math.sqrt(k_tip / m_eff) if tip_mass_g else f_beam
    res = {"material": mat["name"], "first_natural_frequency_Hz": f_n, "beam_only_frequency_Hz": f_beam,
           "beam_mass_g": mL * L * 1000}
    if excitation_hz:
        ratio = excitation_hz / f_n
        res["frequency_ratio"] = ratio
        res["resonance_risk"] = "HIGH" if 0.7 < ratio < 1.4 else ("moderate" if 0.5 < ratio < 2.0 else "low")
    if alternating_stress_MPa is not None:
        uts = mat["uts"]
        name = mat["name"].lower()
        se_frac = 0.5 if "steel" in name or "titanium" in name else (0.35 if "alumin" in name else 0.25)
        Se = min(se_frac * uts, 700) * surface_factor
        sm = mean_stress_MPa or 0.0
        sf = 1 / (alternating_stress_MPa / Se + max(sm, 0) / uts)
        res.update({"endurance_limit_MPa": Se, "goodman_safety_factor": sf, "infinite_life": sf >= 1.0,
                    "fatigue_note": "Aluminium has no true endurance limit: value is strength at ~5e8 cycles. Plastics/composites: rough estimate only."})
    res = {k: _r(v) for k, v in res.items()}
    bad = res.get("resonance_risk") == "HIGH" or res.get("infinite_life") is False
    return res, {"kind": "kv", "title": "VIBRATION / FATIGUE", "items": res, "status": "bad" if bad else "ok"}


# ------------------------------------------------------------------ armour study (protective design)
# extra protective materials: density kg/m3, yield MPa, UTS MPa, failure strain, class
ARMOR_MATS = {
    "armor_steel_500hb": (7850, 1300, 1600, 0.08, "metal"), "al_5083": (2660, 228, 317, 0.16, "metal"),
    "polycarbonate": (1200, 62, 70, 1.0, "metal"), "uhmw_sheet": (940, 21, 40, 3.0, "metal"),
    "alumina_995": (3900, 0, 300, 0.0, "ceramic"), "silicon_carbide": (3100, 0, 400, 0.0, "ceramic"),
    "boron_carbide": (2500, 0, 350, 0.0, "ceramic"),
    "aramid_composite": (1380, 0, 1000, 0.03, "fabric"), "uhmwpe_composite": (970, 0, 1000, 0.035, "fabric"),
    "eglass_composite": (1900, 0, 500, 0.025, "fabric"),
}


def _armor_mat(key):
    k = key.lower().replace(" ", "_").replace("-", "_")
    if k in ARMOR_MATS:
        rho, sy, su, ef, cls = ARMOR_MATS[k]
        return {"name": k, "density": rho, "yield": sy, "uts": su, "elong": ef, "cls": cls}
    m = _mat(key)
    from .fea2 import ELONG
    from .tools import MATERIALS
    mk = next((kk for kk, vv in MATERIALS.items() if vv is m), "")
    el = ELONG.get(mk, 0.1)
    return {"name": m["name"], "density": m["density"], "yield": m["yield"], "uts": m["uts"], "elong": el or 0.02,
            "cls": "metal" if el else "fabric"}


def _stack_limit(stack, m_p, r_p, nose):
    """Ballistic-limit velocity (m/s) of a layer stack, and the model used."""
    mats = [(_armor_mat(L["material"]), L["thickness_mm"] / 1000) for L in stack]
    if mats and mats[0][0]["cls"] == "ceramic" and len(mats) >= 2:          # Florence: ceramic face + backing
        (cer, hc), rest = mats[0], mats[1:]
        hb = sum(t for _, t in rest)
        rho_b = sum(mm["density"] * t for mm, t in rest) / hb
        sb = min(mm["uts"] for mm, _ in rest) * 1e6
        eb = min(mm["elong"] for mm, _ in rest) or 0.03
        a = r_p + 2 * hc
        f = m_p / ((m_p + (hc * cer["density"] + hb * rho_b) * math.pi * a * a) * math.pi * a * a)
        return math.sqrt(eb * sb * hb / (0.91 * m_p * f)), "Florence (ceramic face + backing)"   # V50 = sqrt(eps*S/(0.91*M*f(a)))
    W = 0.0
    for mm, t in mats:                                                        # ductile layers: work-based
        if mm["cls"] == "ceramic":
            W += 0.5 * math.pi * r_p * r_p * t * mm["uts"] * 1e6 * 3            # unbacked ceramic helps little
            continue
        tau = 0.6 * mm["uts"] * 1e6
        plug = math.pi * 2 * r_p * t * t * tau / 2                            # shear plugging (blunt)
        dish = 0.5 * math.pi * r_p * r_p * t * mm["yield"] * 1e6 * max(1.0, min(4.0, 1 + 10 * mm["elong"]))   # membrane / dishing (capped)
        petal = math.pi * r_p * r_p * t * mm["yield"] * 1e6 * (math.pi / 2)    # Thomson petalling (pointed)
        W += {"blunt": max(plug, 0.6 * dish), "round": 0.5 * (plug + dish), "pointed": max(petal, 0.4 * plug)}[nose]
    return math.sqrt(2 * W / m_p), {"blunt": "shear plugging", "round": "plugging + dishing", "pointed": "Thomson petalling"}[nose]


def armor_study(projectile_mass_g, velocity_m_s, projectile_diameter_mm, stacks, nose="blunt",
                protected_area_m2=0.01, required_margin=1.2):
    """Compare candidate armour/guard layer stacks against one impact threat: ballistic limit (V50 estimate), stop or
    not, residual velocity, areal density and mass for the protected area; recommends the lightest stack that stops the
    threat with the required velocity margin. stacks = [[{material, thickness_mm}, ...], ...] (strike face first)."""
    m_p, v, r_p = projectile_mass_g / 1000, float(velocity_m_s), projectile_diameter_mm / 2000
    nose = nose if nose in ("blunt", "round", "pointed") else "blunt"
    rows, best = [], None
    for stack in stacks:
        if isinstance(stack, dict):
            stack = stack.get("layers", [])
        vbl, model = _stack_limit(stack, m_p, r_p, nose)
        ad = sum(_armor_mat(L["material"])["density"] * L["thickness_mm"] / 1000 for L in stack)
        plug_m = sum(_armor_mat(L["material"])["density"] * math.pi * r_p * r_p * L["thickness_mm"] / 1000 for L in stack)
        stops = vbl >= v
        vres = 0.0 if stops else (m_p / (m_p + plug_m)) * math.sqrt(v * v - vbl * vbl)
        row = {"stack": " + ".join(f"{L['thickness_mm']} mm {L['material']}" for L in stack), "model": model,
               "ballistic_limit_m_s": round(vbl, 1), "velocity_margin": round(vbl / v, 2), "stops": stops,
               "residual_velocity_m_s": round(vres, 1), "areal_density_kg_m2": round(ad, 2),
               "mass_for_area_kg": round(ad * protected_area_m2, 3)}
        rows.append(row)
        if vbl / v >= required_margin and (best is None or ad < best["areal_density_kg_m2"]):
            best = row
    ke = 0.5 * m_p * v * v
    res = {"threat_energy_J": round(ke, 1), "threat_momentum_Ns": round(m_p * v, 3), "nose": nose, "results": rows,
           "recommended": best or "none of the stacks stops this threat with the required margin: add thickness or a ceramic face",
           "notes": ("Analytical engineering models (accuracy typically +/-20-40%): shear plugging / dishing / Thomson petalling "
                     "for ductile plates, Florence for ceramic-faced armour, Recht-Ipson residual velocity. Use them to compare "
                     "and size options, then confirm by physical testing; anything protecting people needs certified test data.")}
    visual = {"kind": "table", "title": f"ARMOUR STUDY · {projectile_mass_g:g} g @ {v:g} m/s · {ke:.0f} J",
              "columns": ["Stack", "V50 m/s", "Margin", "Stops", "Residual m/s", "kg/m²", "kg for area"],
              "rows": [[r["stack"], r["ballistic_limit_m_s"], r["velocity_margin"], "YES" if r["stops"] else "NO",
                        r["residual_velocity_m_s"], r["areal_density_kg_m2"], r["mass_for_area_kg"]] for r in rows],
              "footer": "recommended: " + (best["stack"] if best else "none, increase protection")}
    return res, visual
