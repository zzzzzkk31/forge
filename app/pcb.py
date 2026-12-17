"""FORGE PCB: circuit description -> real KiCad board, autorouted, DRC-checked, rendered, manufacturable.

Pipeline: validate footprints/pads against the KiCad libraries -> build .kicad_pcb with KiCad's own Python
(pcbnew) -> autoroute with Freerouting (Specctra DSN/SES) -> ground pour -> kicad-cli DRC -> 3D renders,
STEP and Gerber+drill zip -> net-label schematic sheet (SVG).
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import zipfile
from functools import lru_cache
from pathlib import Path

from .cad import _slug
from .memory import DATA_DIR

PCB_DIR = DATA_DIR / "pcb"


# ------------------------------------------------------------------ installation
@lru_cache(maxsize=1)
def kicad() -> dict:
    roots = sorted(Path(os.environ.get("LOCALAPPDATA", "")).glob("Programs/KiCad/*"), reverse=True) + \
            sorted(Path(r"C:\Program Files\KiCad").glob("*"), reverse=True)
    for r in roots:
        cli, py = r / "bin" / "kicad-cli.exe", r / "bin" / "python.exe"
        if cli.exists() and py.exists():
            share = r / "share" / "kicad"
            return {"cli": str(cli), "python": str(py), "footprints": share / "footprints",
                    "symbols": share / "symbols", "models": share / "3dmodels", "version": r.name}
    raise ValueError("KiCad not found. Install KiCad (winget install KiCad.KiCad).")


def _freerouting() -> str | None:
    for p in [os.environ.get("FORGE_FREEROUTING", ""), str(Path(os.environ.get("LOCALAPPDATA", "")) / "Programs/freerouting/freerouting.jar")]:
        if p and Path(p).exists():
            return p
    return None


def _env() -> dict:
    k = kicad()
    major = k["version"].split(".")[0]
    env = dict(os.environ)
    for v in (major, "9", "8"):
        env[f"KICAD{v}_3DMODEL_DIR"] = str(k["models"])
        env[f"KICAD{v}_FOOTPRINT_DIR"] = str(k["footprints"])
        env[f"KICAD{v}_SYMBOL_DIR"] = str(k["symbols"])
    return env


# ------------------------------------------------------------------ library parsing
def _split(ref: str) -> tuple[str, str]:
    if ":" not in ref:
        raise ValueError(f"'{ref}' must be 'Library:Name', e.g. 'Resistor_SMD:R_0805_2012Metric'")
    return tuple(ref.split(":", 1))


@lru_cache(maxsize=512)
def footprint_pads(fp: str) -> list[str]:
    lib, name = _split(fp)
    path = kicad()["footprints"] / f"{lib}.pretty" / f"{name}.kicad_mod"
    if not path.exists():
        raise ValueError(f"footprint '{fp}' not found in the KiCad library. Use kicad_lookup to search.")
    pads = re.findall(r'\(pad\s+"([^"]*)"', path.read_text(encoding="utf-8", errors="replace"))
    return sorted({p for p in pads if p}, key=lambda s: (len(s), s))


def _sexp(text: str):
    """Tiny S-expression parser for KiCad files."""
    tokens = re.findall(r'\(|\)|"(?:\\.|[^"\\])*"|[^\s()"]+', text)
    stack, cur = [], []
    for t in tokens:
        if t == "(":
            stack.append(cur); cur = []
        elif t == ")":
            done = cur; cur = stack.pop(); cur.append(done)
        else:
            cur.append(t[1:-1].replace('\\"', '"') if t.startswith('"') else t)
    return cur


@lru_cache(maxsize=64)
def _symbol_lib(lib: str) -> dict:
    path = kicad()["symbols"] / f"{lib}.kicad_sym"
    if not path.exists():
        raise ValueError(f"symbol library '{lib}' not found")
    root = _sexp(path.read_text(encoding="utf-8", errors="replace"))[0]
    return {n[1]: n for n in root if isinstance(n, list) and n and n[0] == "symbol"}


def symbol_info(sym: str) -> dict:
    lib, name = _split(sym)
    syms = _symbol_lib(lib)
    if name not in syms:
        close = [s for s in syms if name.lower() in s.lower()][:15]
        raise ValueError(f"symbol '{sym}' not found. Similar: {close}")
    node = syms[name]
    props = {p[1]: p[2] for p in node if isinstance(p, list) and p and p[0] == "property" and len(p) > 2}
    base = next((p[1] for p in node if isinstance(p, list) and p and p[0] == "extends"), None)
    pins_src = syms[base] if base and base in syms else node
    pins = []

    def walk(n):
        for c in n:
            if isinstance(c, list) and c:
                if c[0] == "pin":
                    nm = next((x[1] for x in c if isinstance(x, list) and x and x[0] == "name"), "")
                    num = next((x[1] for x in c if isinstance(x, list) and x and x[0] == "number"), "")
                    pins.append({"number": num, "name": nm, "type": c[1] if len(c) > 1 else ""})
                elif c[0] == "symbol":
                    walk(c)
    walk(pins_src)
    if base and base in syms:
        bprops = {p[1]: p[2] for p in syms[base] if isinstance(p, list) and p and p[0] == "property" and len(p) > 2}
        props = {**bprops, **props}
    seen, uniq = set(), []
    for p in sorted(pins, key=lambda p: (len(p["number"]), p["number"])):
        if p["number"] not in seen:
            seen.add(p["number"]); uniq.append(p)
    return {"symbol": sym, "description": props.get("Description", ""), "default_footprint": props.get("Footprint", ""),
            "datasheet": props.get("Datasheet", ""), "pins": uniq}


@lru_cache(maxsize=1)
def _symbol_index() -> list[tuple[str, str]]:
    idx = []
    for f in kicad()["symbols"].glob("*.kicad_sym"):
        txt = f.read_text(encoding="utf-8", errors="replace")
        for m in re.finditer(r'^\t\(symbol "([^"]+)"', txt, re.M):
            idx.append((f.stem, m.group(1)))
    return idx


def kicad_lookup(action: str, query: str) -> tuple[dict, dict | None]:
    """search: find symbols and footprints by keyword. symbol: pins + default footprint. footprint: pad numbers."""
    if action == "symbol":
        info = symbol_info(query)
        return info, None
    if action == "footprint":
        pads = footprint_pads(query)
        return {"footprint": query, "pads": pads, "pad_count": len(pads)}, None
    words = [w.lower() for w in query.split() if w]
    syms = [f"{lib}:{n}" for lib, n in _symbol_index() if all(w in f"{lib}:{n}".lower() for w in words)][:30]
    fps = []
    for d in kicad()["footprints"].glob("*.pretty"):
        for f in d.glob("*.kicad_mod"):
            s = f"{d.stem}:{f.stem}"
            if all(w in s.lower() for w in words):
                fps.append(s)
                if len(fps) >= 30:
                    break
    return {"symbols": syms, "footprints": fps,
            "hint": "Call kicad_lookup action=symbol for pin numbers/names, action=footprint for pad numbers."}, None


# ------------------------------------------------------------------ KiCad build scripts (run with KiCad's python)
BUILD_SCRIPT = r'''
import json, sys, pcbnew
spec = json.load(open(sys.argv[1], encoding="utf-8"))
MM = pcbnew.FromMM
board = pcbnew.BOARD()
board.SetCopperLayerCount(int(spec["board"].get("layers", 2)))
ds = board.GetDesignSettings()
MMd = pcbnew.FromMM
try:
    ds.m_MinThroughDrill = MMd(0.2)     # standard fab capability (JLCPCB/PCBWay); module footprints use 0.2 mm vias
except Exception:
    pass
W, H = spec["board"]["width_mm"], spec["board"]["height_mm"]
def seg(x1, y1, x2, y2):
    s = pcbnew.PCB_SHAPE(board); s.SetShape(pcbnew.SHAPE_T_SEGMENT)
    s.SetStart(pcbnew.VECTOR2I(MM(x1), MM(y1))); s.SetEnd(pcbnew.VECTOR2I(MM(x2), MM(y2)))
    s.SetLayer(pcbnew.Edge_Cuts); s.SetWidth(MM(0.1)); board.Add(s)
seg(0, 0, W, 0); seg(W, 0, W, H); seg(W, H, 0, H); seg(0, H, 0, 0)
nets = {}
def net(name):
    if name not in nets:
        n = pcbnew.NETINFO_ITEM(board, name); board.Add(n); nets[name] = n
    return nets[name]
placed, report = [], {"placed": [], "warnings": []}
holes = []
if spec["board"].get("mounting_holes", True) and min(W, H) >= 20:
    for i, (x, y) in enumerate([(3.5, 3.5), (W - 3.5, 3.5), (W - 3.5, H - 3.5), (3.5, H - 3.5)]):
        fp = pcbnew.FootprintLoad(spec["fp_root"] + "/MountingHole.pretty", "MountingHole_3.2mm_M3")
        fp.SetReference(f"H{i+1}"); fp.SetPosition(pcbnew.VECTOR2I(MM(x), MM(y))); board.Add(fp); holes.append((x, y))
margin = 7.0 if holes else 2.0
TO = pcbnew.ToMM

def merged(items):
    bb = None
    for ib in items:
        if bb is None:
            bb = ib
        else:
            bb.Merge(ib)
    return bb

def boxes(fp):
    """(body box, courtyard box): body = F.Fab outline + pads (physical part); courtyard = keep-clear area."""
    pads = [p.GetBoundingBox() for p in fp.Pads()]
    fab = [i.GetBoundingBox() for i in fp.GraphicalItems()
           if i.GetLayer() in (pcbnew.F_Fab, pcbnew.B_Fab) and i.GetClass() != "PCB_TEXT"]
    body = merged(fab + pads) or fp.GetBoundingBox(False)
    crt = [i.GetBoundingBox() for i in fp.GraphicalItems() if i.GetLayer() in (pcbnew.F_CrtYd, pcbnew.B_CrtYd)]
    court = merged(crt + [p.GetBoundingBox() for p in fp.Pads()]) if crt else body
    return body, court

# pass 1: load every footprint
loaded = []
for c in sorted(spec["components"], key=lambda c: -(c.get("_area", 0))):
    lib, name = c["footprint"].split(":", 1)
    fp = pcbnew.FootprintLoad(spec["fp_root"] + f"/{lib}.pretty", name)
    if fp is None:
        report["warnings"].append(f"could not load {c['footprint']}"); continue
    fp.SetReference(c["ref"]); fp.SetValue(c.get("value", ""))
    if c.get("rotation"):
        fp.SetOrientationDegrees(float(c["rotation"]))
    if c.get("side") == "bottom":
        fp.Flip(fp.GetPosition(), False)
    board.Add(fp)
    keepout = any(z.GetIsRuleArea() for z in fp.Zones()) if hasattr(fp, "Zones") else False
    loaded.append((c, fp, keepout))

def place(fp, x, y):
    fp.SetPosition(pcbnew.VECTOR2I(MM(x), MM(y)))

# pass 2a: modules with an antenna keep-out go on the top edge, keep-out hanging outside the board
ex, row_top = 9.0, margin
for c, fp, keepout in loaded:
    if "x_mm" in c and "y_mm" in c:
        place(fp, float(c["x_mm"]), float(c["y_mm"])); continue
    if not keepout:
        continue
    body, _ = boxes(fp)
    pos = fp.GetPosition()
    place(fp, ex + TO(pos.x - body.GetX()), 0.0 + TO(pos.y - body.GetY()))
    ex += TO(body.GetWidth()) + 3.0
    row_top = max(row_top, TO(body.GetHeight()) + 1.5)
    report["warnings"].append(f"{c['ref']}: RF module placed on the top edge so its antenna keep-out lies outside the board")

# pass 2b: everything else shelf-packed by courtyard so nothing overlaps
cx, cy, row_h = (ex if ex > 9.0 else margin), margin, 0.0
x_start = cx
for c, fp, keepout in loaded:
    if keepout or ("x_mm" in c and "y_mm" in c):
        continue
    _, court = boxes(fp)
    w, h = TO(court.GetWidth()) + 0.8, TO(court.GetHeight()) + 0.8
    if cx + w > W - margin + 0.01:
        cx, cy, row_h = x_start, cy + row_h, 0.0
        if cy > row_top and x_start > margin:   # below the edge modules: use the full width again
            x_start = cx = margin
    pos = fp.GetPosition()
    place(fp, cx + TO(pos.x - court.GetX()) + 0.4, cy + TO(pos.y - court.GetY()) + 0.4)
    cx += w; row_h = max(row_h, h)
    if cy + h > H - (margin - 4.0 if holes else margin) + 0.01:
        report["warnings"].append(f"{c['ref']} does not fit on a {W}x{H} mm board: enlarge the board or give x_mm/y_mm")

# drop mounting holes that collide with a part's courtyard or keep-out zone
for hfp in [f for f in board.Footprints() if f.GetReference().startswith("H") and f.GetFPID().GetLibItemName() == "MountingHole_3.2mm_M3"]:
    hp = hfp.GetPosition()
    for c, fp, keepout in loaded:
        areas = [boxes(fp)[1]] + [z.GetBoundingBox() for z in fp.Zones()] if hasattr(fp, "Zones") else [boxes(fp)[1]]
        if any(a.GetX() - MM(3.5) < hp.x < a.GetRight() + MM(3.5) and a.GetY() - MM(3.5) < hp.y < a.GetBottom() + MM(3.5) for a in areas):
            report["warnings"].append(f"mounting hole {hfp.GetReference()} removed: it collided with {c['ref']}")
            board.Remove(hfp)
            break

# nets + report
for c, fp, keepout in loaded:
    pinmap = c.get("pins", {})
    for pad in fp.Pads():
        if pad.GetNumber() in pinmap:
            pad.SetNet(net(pinmap[pad.GetNumber()]))
    p = fp.GetPosition()
    report["placed"].append({"ref": c["ref"], "x_mm": round(TO(p.x), 2), "y_mm": round(TO(p.y), 2)})
board.BuildConnectivity()
pcbnew.SaveBoard(spec["out"], board)
if spec.get("dsn"):
    ok = pcbnew.ExportSpecctraDSN(board, spec["dsn"])
    report["dsn"] = bool(ok)
print("FORGE_REPORT " + json.dumps(report))
'''

FINISH_SCRIPT = r'''
import json, sys, pcbnew
spec = json.load(open(sys.argv[1], encoding="utf-8"))
board = pcbnew.LoadBoard(spec["out"])
rep = {}
if spec.get("ses"):
    rep["ses_imported"] = bool(pcbnew.ImportSpecctraSES(board, spec["ses"]))
gnd = spec.get("ground_net")
if gnd and board.FindNet(gnd):
    MM = pcbnew.FromMM
    W, H = spec["board"]["width_mm"], spec["board"]["height_mm"]
    layers = [pcbnew.F_Cu, pcbnew.B_Cu]
    for layer in layers:
        z = pcbnew.ZONE(board)
        z.SetLayer(layer); z.SetNet(board.FindNet(gnd))
        z.SetLocalClearance(MM(0.3)); z.SetMinThickness(MM(0.25))
        ol = z.Outline(); ol.NewOutline()
        for x, y in [(0.5, 0.5), (W - 0.5, 0.5), (W - 0.5, H - 0.5), (0.5, H - 0.5)]:
            ol.Append(MM(x), MM(y))
        z.SetPadConnection(pcbnew.ZONE_CONNECTION_THERMAL)
        board.Add(z)
    pcbnew.ZONE_FILLER(board).Fill(board.Zones())
    rep["ground_pour"] = gnd
tracks = [t for t in board.GetTracks()]
rep["tracks"] = sum(1 for t in tracks if t.GetClass() == "PCB_TRACK")
rep["vias"] = sum(1 for t in tracks if t.GetClass() == "PCB_VIA")
board.BuildConnectivity()
rep["unrouted"] = board.GetConnectivity().GetUnconnectedCount(False)
pcbnew.SaveBoard(spec["out"], board)
print("FORGE_REPORT " + json.dumps(rep))
'''


def _run_kicad_py(script: str, spec: dict, work: Path, name: str) -> dict:
    sp = work / f"_{name}.py"
    sp.write_text(script, encoding="utf-8")
    js = work / f"_{name}.json"
    js.write_text(json.dumps(spec), encoding="utf-8")
    p = subprocess.run([kicad()["python"], str(sp), str(js)], capture_output=True, text=True, timeout=600,
                       env=_env(), encoding="utf-8", errors="replace")
    m = re.search(r"FORGE_REPORT (.*)", p.stdout)
    if not m:
        raise ValueError(f"KiCad script failed: {(p.stderr or p.stdout)[-800:]}")
    return json.loads(m.group(1))


# ------------------------------------------------------------------ schematic sheet (net-label style SVG)
def _schematic_svg(name: str, comps: list[dict], pin_names: dict) -> str:
    def esc(s):
        return str(s).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    blocks, x, y, row_h, W = [], 30, 70, 0, 1180
    for c in comps:
        pins = list(c["pins"].items())
        half = (len(pins) + 1) // 2
        h = max(60, half * 18 + 34)
        w = 200
        if x + w + 220 > W:
            x, y, row_h = 30, y + row_h + 40, 0
        blocks.append((c, pins, half, x + 110, y, w, h))
        x += w + 280
        row_h = max(row_h, h)
    H = y + row_h + 40
    s = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W} {H}" font-family="IBM Plex Mono, monospace">',
         f'<rect width="{W}" height="{H}" fill="#f8f6f0"/><rect x="8" y="8" width="{W-16}" height="{H-16}" fill="none" stroke="#151515"/>',
         f'<text x="24" y="40" font-size="18" font-weight="600" fill="#151515">{esc(name)} — schematic (net labels)</text>']
    for c, pins, half, bx, by, w, h in blocks:
        s.append(f'<rect x="{bx}" y="{by}" width="{w}" height="{h}" fill="#fff" stroke="#151515" stroke-width="1.4"/>')
        s.append(f'<text x="{bx + w/2}" y="{by - 8}" font-size="12" text-anchor="middle" font-weight="600" fill="#151515">{esc(c["ref"])}</text>')
        s.append(f'<text x="{bx + w/2}" y="{by + h + 14}" font-size="10" text-anchor="middle" fill="#5b574f">{esc(c.get("value", ""))}</text>')
        for i, (num, netn) in enumerate(pins):
            left = i < half
            py = by + 22 + (i if left else i - half) * 18
            px = bx if left else bx + w
            sx = px - 26 if left else px + 26
            nm = pin_names.get(c["ref"], {}).get(num, "")
            color = "#d6402a" if re.search(r"(^\+|V\d|VCC|VBAT|VIN|3V3|5V|12V)", netn, re.I) else ("#8e897e" if "GND" in netn.upper() else "#151515")
            s.append(f'<line x1="{px}" y1="{py}" x2="{sx}" y2="{py}" stroke="#151515"/>')
            s.append(f'<text x="{px + (6 if left else -6)}" y="{py + 3.5}" font-size="9.5" text-anchor="{"start" if left else "end"}" fill="#151515">{esc(nm or num)}</text>')
            s.append(f'<text x="{px + (-3 if left else 3)}" y="{py - 3}" font-size="7.5" text-anchor="{"end" if left else "start"}" fill="#8e897e">{esc(num)}</text>')
            lw = 8 + 6.4 * len(netn)
            lx = sx - lw if left else sx
            s.append(f'<path d="M{sx} {py} l{-6 if left else 6} -7 h{-(lw-6) if left else lw-6} v14 h{(lw-6) if left else -(lw-6)} z" fill="none" stroke="{color}"/>')
            s.append(f'<text x="{(sx - lw/2 - 3) if left else (sx + lw/2 + 3)}" y="{py + 3.5}" font-size="9.5" text-anchor="middle" fill="{color}">{esc(netn)}</text>')
    s.append("</svg>")
    return "\n".join(s)


# ------------------------------------------------------------------ main tool
def pcb_design(name: str, components: list[dict], board: dict, autoroute: bool = True,
               ground_net: str = "GND", description: str = "") -> tuple[dict, dict | None]:
    k = kicad()
    slug = _slug(name)
    work = PCB_DIR / slug
    errors, warnings, pin_names = [], [], {}
    refs = [c.get("ref", "") for c in components]
    if len(set(refs)) != len(refs):
        errors.append("duplicate component references")
    netpins: dict[str, list[str]] = {}
    clean = []
    for c in components:
        pins_in = c.get("pins", {}) or {}
        pinmap, names = {}, {}
        for num, v in pins_in.items():
            netn = v.get("net") if isinstance(v, dict) else v
            if isinstance(v, dict) and v.get("name"):
                names[str(num)] = v["name"]
            if netn:
                pinmap[str(num)] = str(netn)
        try:
            pads = footprint_pads(c["footprint"])
        except ValueError as e:
            errors.append(f"{c.get('ref')}: {e}")
            continue
        bad = [p for p in pinmap if p not in pads]
        if bad:
            errors.append(f"{c['ref']} ({c['footprint']}): pads {bad} do not exist. Valid pads: {pads[:60]}")
        for p, n in pinmap.items():
            netpins.setdefault(n, []).append(f"{c['ref']}.{p}")
        pin_names[c["ref"]] = names
        clean.append({**c, "pins": pinmap, "_area": len(pads)})
    if errors:
        raise ValueError("Circuit errors:\n- " + "\n- ".join(errors))
    # only now replace the previous version of this board (a failed validation keeps the last good board)
    if work.exists():
        shutil.rmtree(work)
    work.mkdir(parents=True)
    for n, pins in netpins.items():
        if len(pins) == 1:
            warnings.append(f"net '{n}' has only one connection ({pins[0]}) - missing wire?")
    bw, bh = float(board.get("width_mm", 50)), float(board.get("height_mm", 40))
    spec = {"components": clean, "board": {"width_mm": bw, "height_mm": bh, "layers": int(board.get("layers", 2)),
                                           "mounting_holes": board.get("mounting_holes", True)},
            "fp_root": str(k["footprints"]).replace("\\", "/"), "out": str(work / f"{slug}.kicad_pcb")}
    # project file with realistic fab rules (JLCPCB/PCBWay standard); KiCad reads board constraints from here
    (work / f"{slug}.kicad_pro").write_text(json.dumps({
        "board": {"design_settings": {"rules": {
            "min_through_hole_diameter": 0.2, "min_via_diameter": 0.45, "min_via_annular_width": 0.1,
            "min_hole_to_hole": 0.25, "min_copper_edge_clearance": 0.3, "min_clearance": 0.15,
            "min_track_width": 0.15, "min_hole_clearance": 0.25, "min_silk_clearance": 0.0}}},
        "meta": {"filename": f"{slug}.kicad_pro", "version": 1}}, indent=1), encoding="utf-8")
    fr = _freerouting() if autoroute else None
    if fr:
        spec["dsn"] = str(work / f"{slug}.dsn")
    rep = _run_kicad_py(BUILD_SCRIPT, spec, work, "build")
    warnings += rep.get("warnings", [])
    route = {"autorouted": False}
    if autoroute and not fr:
        warnings.append("Freerouting not installed: board is placed but not routed")
    if fr and rep.get("dsn"):
        ses = work / f"{slug}.ses"
        try:
            subprocess.run(["java", "-jar", fr, "-de", spec["dsn"], "-do", str(ses), "-mp", "30", "--gui.enabled=false"],
                           capture_output=True, text=True, timeout=900, cwd=str(work))
        except subprocess.TimeoutExpired:
            warnings.append("autorouter timed out")
        if ses.exists():
            spec["ses"] = str(ses)
            route["autorouted"] = True
        else:
            warnings.append("autorouter produced no result (placement too dense?)")
    spec["ground_net"] = ground_net if ground_net in netpins else None
    fin = _run_kicad_py(FINISH_SCRIPT, spec, work, "finish")
    route.update(fin)

    pcb_file = spec["out"]
    cli, env = k["cli"], _env()
    drc_json = work / "drc.json"
    subprocess.run([cli, "pcb", "drc", "--format", "json", "--severity-error", "-o", str(drc_json), pcb_file],
                   capture_output=True, text=True, timeout=300, env=env)
    drc = {"errors": None}
    if drc_json.exists():
        d = json.loads(drc_json.read_text(encoding="utf-8"))
        viol = d.get("violations", [])
        kinds: dict[str, int] = {}
        for v in viol:
            kinds[v.get("type", "?")] = kinds.get(v.get("type", "?"), 0) + 1
        drc = {"errors": len(viol), "by_type": kinds, "unconnected_items": len(d.get("unconnected_items", []))}
    renders = {}
    for view, extra in [("top", ["--side", "top"]), ("iso", ["--rotate", "-45,0,45", "--perspective", "--zoom", "0.9"])]:
        png = work / f"render_{view}.png"
        subprocess.run([cli, "pcb", "render", "-o", str(png), "-w", "1400", "-h", "900", "--quality", "high", *extra, pcb_file],
                       capture_output=True, text=True, timeout=300, env=env)
        if png.exists():
            renders[view] = f"/files/pcb/{slug}/render_{view}.png"
    step = work / f"{slug}.step"
    subprocess.run([cli, "pcb", "export", "step", "--subst-models", "-f", "-o", str(step), pcb_file],
                   capture_output=True, text=True, timeout=600, env=env)
    gdir = work / "gerbers"
    gdir.mkdir(exist_ok=True)
    subprocess.run([cli, "pcb", "export", "gerbers", "-o", str(gdir), pcb_file], capture_output=True, text=True, timeout=300, env=env)
    subprocess.run([cli, "pcb", "export", "drill", "-o", str(gdir) + os.sep, pcb_file], capture_output=True, text=True, timeout=300, env=env)
    gzip = work / f"{slug}_gerbers.zip"
    with zipfile.ZipFile(gzip, "w", zipfile.ZIP_DEFLATED) as z:
        for f in gdir.iterdir():
            z.write(f, f.name)
    (work / "schematic.svg").write_text(_schematic_svg(name, clean, pin_names), encoding="utf-8")   # fallback drawing
    # real, editable KiCad schematic (ERC + netlist round-trip against this PCB)
    sch_info = {}
    try:
        from . import sch as _sch
        names_all = {}
        sch_comps = []
        for c in clean:
            nm = dict(pin_names.get(c["ref"], {}))
            if c.get("symbol"):
                try:
                    nm = {**{p["number"]: p["name"] for p in symbol_info(c["symbol"])["pins"]}, **nm}
                except ValueError:
                    pass
            names_all[c["ref"]] = nm
            pins_full = {p: c["pins"].get(p) for p in footprint_pads(c["footprint"])}
            sch_comps.append({**c, "pins": pins_full})
        w = _sch.write_schematic(name, sch_comps, names_all, work, k)
        chk = _sch.check_schematic(w["file"], netpins, k, env)
        sch_info = {"kicad_sch": f"data/pcb/{slug}/{w['file'].name}", "erc_errors": chk.get("erc_errors"),
                    "erc_by_type": chk.get("erc_by_type"), "netlist_matches_pcb": chk.get("netlist_matches_pcb")}
        if chk.get("netlist_mismatch"):
            sch_info["netlist_mismatch"] = chk["netlist_mismatch"]
        if chk.get("svg"):
            shutil.copy(chk["svg"], work / "schematic.svg")
        if chk.get("pdf"):
            sch_info["pdf"] = f"data/pcb/{slug}/{chk['pdf'].name}"
    except Exception as e:                               # never lose the PCB because of the schematic
        sch_info = {"error": f"schematic not generated: {e}"}
    netlist = {n: p for n, p in sorted(netpins.items())}
    (work / "netlist.json").write_text(json.dumps(netlist, indent=1), encoding="utf-8")

    res = {"board": name, "size_mm": [bw, bh], "layers": spec["board"]["layers"], "components": len(clean),
           "nets": len(netpins), "placement": rep.get("placed", []), "routing": route, "drc": drc,
           "schematic": sch_info,
           "warnings": warnings,
           "files": {"kicad_pcb": f"data/pcb/{slug}/{slug}.kicad_pcb", "gerbers_zip": f"data/pcb/{slug}/{slug}_gerbers.zip",
                     "step": f"data/pcb/{slug}/{slug}.step" if step.exists() else None, "schematic_svg": f"data/pcb/{slug}/schematic.svg"},
           "notes": "Open the .kicad_pcb in KiCad to review/adjust. Check power trace widths (default 0.25 mm "
                    "carries ~0.5-1 A) and widen motor/supply traces before ordering. Gerber zip is ready for JLCPCB/PCBWay."}
    unrouted = route.get("unrouted")
    ok = drc.get("errors") == 0 and unrouted == 0
    visual = {"kind": "pcb", "title": name, "description": description, "renders": renders,
              "schematic": f"/files/pcb/{slug}/schematic.svg", "status": "ok" if ok else "bad",
              "downloads": {"KiCad PCB": f"/files/pcb/{slug}/{slug}.kicad_pcb",
                            **({"KiCad schematic": f"/files/pcb/{slug}/{slug}.kicad_sch"} if sch_info.get("kicad_sch") else {}),
                            **({"Schematic PDF": f"/files/pcb/{slug}/{slug}.pdf"} if sch_info.get("pdf") else {}),
                            "Gerbers .zip": f"/files/pcb/{slug}/{slug}_gerbers.zip",
                            **({"STEP": f"/files/pcb/{slug}/{slug}.step"} if step.exists() else {})},
              "stats": {"size mm": f"{bw:g} × {bh:g}", "layers": spec["board"]["layers"], "parts": len(clean),
                        "nets": len(netpins), "tracks": route.get("tracks", 0), "vias": route.get("vias", 0),
                        "unrouted": unrouted, "DRC errors": drc.get("errors"),
                        "ERC errors": sch_info.get("erc_errors", "n/a"),
                        "sch = pcb": {True: "yes", False: "NO"}.get(sch_info.get("netlist_matches_pcb"), "n/a")},
              "warnings": warnings[:8]}
    return res, visual
