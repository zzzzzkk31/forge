"""FORGE schematic: write a REAL, editable KiCad schematic (.kicad_sch) for a pcb_design circuit.

- Simple parts (R, C, L, D, LED, connectors, push buttons, crystals) use KiCad's own library symbols, copied into the file.
- ICs/modules get a generated symbol whose pin NUMBERS are exactly the footprint pads (names from the KiCad symbol
  library or the circuit), so schematic and PCB always agree.
- Nets are connected with labels placed exactly on pin endpoints; unused pins get no-connect flags.
- kicad-cli then runs ERC, exports the netlist (checked against the circuit) and renders SVG/PDF.
"""
from __future__ import annotations

import json
import re
import subprocess
import uuid
from pathlib import Path

G = 2.54          # schematic grid (100 mil)


def _u() -> str:
    return str(uuid.uuid4())


def _q(s) -> str:
    return '"' + str(s).replace("\\", "\\\\").replace('"', '\\"') + '"'


def _snap(v: float) -> float:
    return round(round(v / 1.27) * 1.27, 4)


# ------------------------------------------------------------------ library symbols
SIMPLE = {"R": "Device:R", "C": "Device:C", "L": "Device:L", "D": "Device:D", "LED": "Device:LED", "Y": "Device:Crystal",
          "SW": "Switch:SW_Push", "BT": "Device:Battery_Cell", "F": "Device:Fuse", "FB": "Device:FerriteBead"}


def _lib_block(lib_root: Path, lib: str, name: str) -> str | None:
    path = lib_root / f"{lib}.kicad_sym"
    if not path.exists():
        return None
    t = path.read_text(encoding="utf-8", errors="replace")
    i = t.find(f'\n\t(symbol "{name}"\n')
    if i < 0:
        return None
    i += 1
    depth, j, in_str = 0, i, False
    while j < len(t):
        ch = t[j]
        if in_str:
            if ch == "\\":
                j += 1
            elif ch == '"':
                in_str = False
        elif ch == '"':
            in_str = True
        elif ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
            if depth == 0:
                break
        j += 1
    block = t[i:j + 1]
    if "(extends" in block[:600]:
        return None                                   # inherited symbols are not copied (use a generated one)
    return block


def _pins_of_block(block: str) -> list[dict]:
    pins = []
    for m in re.finditer(r'\(pin\s+(\w+)\s+\w+\s*\(at\s+([-\d.]+)\s+([-\d.]+)\s+([-\d.]+)\)\s*\(length\s+([-\d.]+)\)(.*?)\(number\s+"([^"]*)"', block, re.S):
        nm = re.search(r'\(name\s+"([^"]*)"', m.group(6))
        pins.append({"type": m.group(1), "x": float(m.group(2)), "y": float(m.group(3)), "angle": float(m.group(4)),
                     "length": float(m.group(5)), "number": m.group(7), "name": nm.group(1) if nm else ""})
    return pins


def _simple_symbol(comp: dict, n_pins: int) -> str | None:
    if comp.get("symbol"):
        return comp["symbol"]
    ref = re.match(r"[A-Za-z]+", comp["ref"]).group(0).upper()
    if ref == "J" or ref == "P" or ref == "CN":
        return f"Connector_Generic:Conn_01x{n_pins:02d}" if n_pins <= 40 else None
    if ref == "D" and "led" in (comp.get("value", "") + comp.get("footprint", "")).lower():
        return SIMPLE["LED"]
    if ref in SIMPLE and n_pins == 2:
        return SIMPLE[ref]
    if ref == "Y" and n_pins in (2,):
        return SIMPLE["Y"]
    return None


def _box_symbol(sym_name: str, ref_prefix: str, value: str, pins: list[tuple[str, str]]) -> tuple[str, list[dict]]:
    """Generated rectangle symbol; pins = [(number, name)] split left/right. Returns (sexpr, pin geometry)."""
    pins = sorted(pins, key=lambda p: (len(p[0]), p[0]))
    half = (len(pins) + 1) // 2
    left, right = pins[:half], pins[half:]
    rows = max(len(left), len(right), 1)
    name_w = max([len(n or num) for num, n in pins] + [4])
    w = round(max(7.62, 2 * name_w * 1.1 + 5.08) / G) * G      # room for left + right pin names (~1.1 mm/char)
    h = rows * G + G
    top = _snap(h / 2)
    body = sym_name.split(":", 1)[1]
    geo, pin_s = [], []
    for side, plist in (("L", left), ("R", right)):
        for k, (num, nm) in enumerate(plist):
            y = _snap(top - G - k * G)
            x = -w / 2 - G if side == "L" else w / 2 + G
            ang = 0 if side == "L" else 180
            geo.append({"number": num, "name": nm, "x": x, "y": y, "angle": ang, "length": G, "type": "passive"})
            pin_s.append(f'(pin passive line (at {x:.3f} {y:.3f} {ang}) (length {G}) (name {_q(nm or num)} (effects (font (size 1.27 1.27)))) '
                         f'(number {_q(num)} (effects (font (size 1.27 1.27)))))')
    s = (f'(symbol {_q(sym_name)} (pin_names (offset 1.016)) (exclude_from_sim no) (in_bom yes) (on_board yes)\n'
         f'  (property "Reference" {_q(ref_prefix)} (at 0 {top + 1.27:.3f} 0) (effects (font (size 1.27 1.27))))\n'
         f'  (property "Value" {_q(value)} (at 0 {-top - 1.27:.3f} 0) (effects (font (size 1.27 1.27))))\n'
         f'  (property "Footprint" "" (at 0 0 0) (effects (font (size 1.27 1.27)) (hide yes)))\n'
         f'  (property "Datasheet" "" (at 0 0 0) (effects (font (size 1.27 1.27)) (hide yes)))\n'
         f'  (property "Description" "FORGE generated symbol" (at 0 0 0) (effects (font (size 1.27 1.27)) (hide yes)))\n'
         f'  (symbol {_q(body + "_0_1")} (rectangle (start {-w / 2:.3f} {top:.3f}) (end {w / 2:.3f} {-top:.3f}) '
         f'(stroke (width 0.254) (type default)) (fill (type background))))\n'
         f'  (symbol {_q(body + "_1_1")} {" ".join(pin_s)})\n)')
    return s, geo


# ------------------------------------------------------------------ writer
def write_schematic(name: str, components: list[dict], pin_names: dict, folder: Path, kicad: dict) -> dict:
    lib_root = kicad["symbols"]
    root_uuid = _u()
    lib_defs: dict[str, str] = {}
    placed = []
    x0, y0 = 30.48, 30.48
    col_x, col_y, col_w = x0, y0, 0.0
    page_h = 190.0                                            # several columns instead of one long strip
    for c in components:
        pads = sorted(c["pins"].keys(), key=lambda s: (len(s), s))
        sym = _simple_symbol(c, len(pads))
        geo = None
        if sym:
            lib, sname = sym.split(":", 1)
            block = _lib_block(lib_root, lib, sname)
            if block:
                lgeo = _pins_of_block(block)
                if {p["number"] for p in lgeo} >= set(pads) and lgeo:
                    geo = lgeo
                    if sym not in lib_defs:
                        lib_defs[sym] = block.replace(f'(symbol "{sname}"', f'(symbol "{sym}"', 1)
        if geo is None:                                     # generated symbol, pins = footprint pads
            sym = f"FORGE:{c['ref']}"
            nm = pin_names.get(c["ref"], {})
            text, geo = _box_symbol(sym, re.match(r"[A-Za-z]+", c["ref"]).group(0), c.get("value", ""), [(p, nm.get(p, "")) for p in pads])
            lib_defs[sym] = text
        xs = [p["x"] for p in geo] or [0]
        ys = [p["y"] for p in geo] or [0]
        w = (max(xs) - min(xs)) + 40
        h = (max(ys) - min(ys)) + 20
        if col_y + h > page_h:
            col_x += col_w + 20; col_y = y0; col_w = 0
        cx = _snap(col_x - min(xs) + 18)
        cy = _snap(col_y + max(ys) + 8)
        placed.append((c, sym, geo, cx, cy))
        col_y += h
        col_w = max(col_w, w)
    width = col_x + col_w + 40
    paper = "A3" if width <= 410 else ("A2" if width <= 584 else "A1")
    out = ['(kicad_sch (version 20250114) (generator "forge") (generator_version "1.0")',
           f'  (uuid {_q(root_uuid)})', f'  (paper {_q(paper)})',
           f'  (title_block (title {_q(name)}) (comment 1 "generated by FORGE - edit freely in KiCad"))',
           "  (lib_symbols", *["    " + v.replace("\n", "\n    ") for v in lib_defs.values()], "  )"]
    nets_drawn = 0
    for c, sym, geo, cx, cy in placed:
        pads = c["pins"]
        out.append(f'  (symbol (lib_id {_q(sym)}) (at {cx:.3f} {cy:.3f} 0) (unit 1) (exclude_from_sim no) (in_bom yes) (on_board yes) (dnp no)')
        out.append(f'    (uuid {_q(_u())})')
        ytop = max([p["y"] for p in geo] + [2.54]) + 3.81
        ybot = -min([p["y"] for p in geo] + [-2.54]) + 3.81
        out.append(f'    (property "Reference" {_q(c["ref"])} (at {cx:.3f} {cy - ytop:.3f} 0) (effects (font (size 1.27 1.27))))')
        out.append(f'    (property "Value" {_q(c.get("value", ""))} (at {cx:.3f} {cy + ybot:.3f} 0) (effects (font (size 1.27 1.27))))')
        out.append(f'    (property "Footprint" {_q(c["footprint"])} (at {cx:.3f} {cy:.3f} 0) (effects (font (size 1.27 1.27)) (hide yes)))')
        for p in geo:
            out.append(f'    (pin {_q(p["number"])} (uuid {_q(_u())}))')
        out.append(f'    (instances (project {_q(name)} (path {_q("/" + root_uuid)} (reference {_q(c["ref"])}) (unit 1))))')
        out.append("  )")
        for p in geo:
            px, py = _snap(cx + p["x"]), _snap(cy - p["y"])            # symbol y is up, schematic y is down
            net = pads.get(p["number"])
            if net:
                ang = {0: 180, 180: 0, 90: 270, 270: 90}.get(int(p["angle"]) % 360, 0)
                just = "right" if ang == 180 else ("left" if ang == 0 else "left")
                out.append(f'  (label {_q(net)} (at {px:.3f} {py:.3f} {ang}) (effects (font (size 1.27 1.27)) (justify {just} bottom)) (uuid {_q(_u())}))')
                nets_drawn += 1
            else:
                out.append(f'  (no_connect (at {px:.3f} {py:.3f}) (uuid {_q(_u())}))')
    # PWR_FLAG on every net that feeds a power-input pin (tells ERC the net is powered, as in hand-drawn KiCad designs)
    power_nets = sorted({c["pins"][p["number"]] for c, sym, geo, cx, cy in placed for p in geo
                         if p.get("type") == "power_in" and c["pins"].get(p["number"])})
    if power_nets:
        flag = _lib_block(lib_root, "power", "PWR_FLAG")
        if flag:
            out.insert(out.index("  )"), "    " + flag.replace('(symbol "PWR_FLAG"', '(symbol "power:PWR_FLAG"', 1).replace("\n", "\n    "))
            fx = _snap(col_x + col_w + 30)
            for k, netname in enumerate(power_nets):
                fy = _snap(y0 + 12 + k * 12.7)
                ref = f"#FLG{k + 1:02d}"
                out.append(f'  (symbol (lib_id "power:PWR_FLAG") (at {fx:.3f} {fy:.3f} 0) (unit 1) (exclude_from_sim no) (in_bom yes) (on_board yes) (dnp no)')
                out.append(f'    (uuid {_q(_u())})')
                out.append(f'    (property "Reference" {_q(ref)} (at {fx:.3f} {fy - 3.81:.3f} 0) (effects (font (size 1.27 1.27)) (hide yes)))')
                out.append(f'    (property "Value" "PWR_FLAG" (at {fx:.3f} {fy - 3.81:.3f} 0) (effects (font (size 1.27 1.27))))')
                out.append(f'    (property "Footprint" "" (at {fx:.3f} {fy:.3f} 0) (effects (font (size 1.27 1.27)) (hide yes)))')
                out.append(f'    (pin "1" (uuid {_q(_u())}))')
                out.append(f'    (instances (project {_q(name)} (path {_q("/" + root_uuid)} (reference {_q(ref)}) (unit 1))))')
                out.append("  )")
                out.append(f'  (label {_q(netname)} (at {fx:.3f} {fy:.3f} 0) (effects (font (size 1.27 1.27)) (justify left bottom)) (uuid {_q(_u())}))')
    out += ['  (sheet_instances (path "/" (page "1")))', ")"]
    path = folder / f"{folder.name}.kicad_sch"
    path.write_text("\n".join(out) + "\n", encoding="utf-8")
    return {"file": path, "symbols": len(placed), "labels": nets_drawn, "paper": paper}


def check_schematic(sch: Path, expected_nets: dict, kicad: dict, env: dict) -> dict:
    """ERC + netlist round trip + SVG render with kicad-cli."""
    cli = kicad["cli"]
    res = {}
    erc = sch.with_suffix(".erc.json")
    subprocess.run([cli, "sch", "erc", "--format", "json", "--severity-error", "-o", str(erc), str(sch)],
                   capture_output=True, text=True, timeout=180, env=env)
    if erc.exists():
        d = json.loads(erc.read_text(encoding="utf-8"))
        viol = [v for s in d.get("sheets", []) for v in s.get("violations", [])]
        kinds: dict[str, int] = {}
        for v in viol:
            kinds[v.get("type", "?")] = kinds.get(v.get("type", "?"), 0) + 1
        res["erc_errors"] = len(viol)
        res["erc_by_type"] = kinds
    net = sch.with_suffix(".net.xml")
    p = subprocess.run([cli, "sch", "export", "netlist", "--format", "kicadxml", "-o", str(net), str(sch)],
                       capture_output=True, text=True, timeout=180, env=env)
    if net.exists():
        xml = net.read_text(encoding="utf-8", errors="replace")
        got = {}
        for m in re.finditer(r'<net code="\d+" name="([^"]*)"[^>]*>(.*?)</net>', xml, re.S):
            nodes = re.findall(r'<node ref="([^"]+)" pin="([^"]+)"', m.group(2))
            nm = m.group(1).lstrip("/")
            if not nm.startswith("unconnected-") and not nm.startswith("Net-("):
                got[nm] = sorted(f"{r}.{pn}" for r, pn in nodes)
        exp = {k: sorted(v) for k, v in expected_nets.items()}
        mismatch = [k for k in exp if got.get(k) != exp[k]]
        res["netlist_matches_pcb"] = not mismatch
        if mismatch:
            res["netlist_mismatch"] = {k: {"schematic": got.get(k), "pcb": exp[k]} for k in mismatch[:5]}
    else:
        res["netlist_error"] = (p.stderr or p.stdout)[-400:]
    svg_dir = sch.parent / "sch_svg"
    svg_dir.mkdir(exist_ok=True)
    subprocess.run([cli, "sch", "export", "svg", "-o", str(svg_dir), "--no-background-color", str(sch)],
                   capture_output=True, text=True, timeout=180, env=env)
    svgs = sorted(svg_dir.glob("*.svg"))
    if svgs:
        res["svg"] = svgs[0]
    pdf = sch.with_suffix(".pdf")
    subprocess.run([cli, "sch", "export", "pdf", "-o", str(pdf), str(sch)], capture_output=True, text=True, timeout=180, env=env)
    if pdf.exists():
        res["pdf"] = pdf
    return res
