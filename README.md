# FORGE — Engineering Intelligence

An AI engineering assistant with a sci-fi HUD interface. Describe what you want to build (a robot arm, an RC plane, a drone, a fighter-style airframe concept) and FORGE works it out end to end:

- **Real calculations**, not guesses: joint torques and motor/gearbox selection, NACA airfoils (thin-airfoil theory), wing analysis (DATCOM lift slope, Oswald e, L/D, stall, Mach), ISA atmosphere, beam stress/deflection, power budgets (regulators, runtime, C-rating, fuses, wire gauge).
- **Real parts**: searches the web for current parts, prices and suppliers.
- **Visualization bay**: airfoil plots, wing planforms, arm kinematics, wiring/pin maps (ESP32 and others), BOMs with links, charts, design dossiers.
- **Learns**: long-term memory in `data/knowledge.json`. FORGE saves your preferences, corrections and validated design choices, and loads them into every new session. Use ▲/▼ under each answer to teach it, or open the **Memory Bank** to add notes such as "I own a Bambu P1S" or "budget €300".

## Desktop app

Double-click **FORGE** on your Desktop or in the Start Menu. FORGE starts invisibly and opens in its own window, and the server stops when you close the window. (`install_app.bat` recreates the shortcuts; `run.bat` still works for a browser tab.)

## Run

1. Sign in once with the Anthropic CLI (installed at `%LOCALAPPDATA%\Programs\ant`):
   ```
   ant auth login
   ```
   Alternatively, put `ANTHROPIC_API_KEY=sk-ant-...` in a `.env` file next to `run.bat`.
2. Double-click `run.bat`. The UI opens at http://127.0.0.1:8777

Preview without a key: http://127.0.0.1:8777/?demo plays a scripted run (real calculator output) so you can watch the tree grow.
Add `&theme=dark` for night mode, `&speed=2` to slow it down, or toggle ◐ NIGHT in the top bar.

## Engines

Switch with **ENGINE** in the top bar. Sessions never mix engines.

- **Claude** (`claude-opus-5-5`): best engineering judgement. Uses your `ant auth login` sign-in and costs API credit.
- **Local**: an open model modded with FORGE's instructions and tuned parameters. Runs free and offline on your GPU through Ollama, with web search via DuckDuckGo. FORGE picks the strongest one you have installed:
  - `forge-local-pro` (`setup_local.bat pro`): Qwen3-Coder 30B, ~19 GB, split over GPU and RAM. Slower but much better at CAD and code. Recommended.
  - `forge-local` (`setup_local.bat`): Qwen3 8B, ~5 GB. Fast, but its CAD geometry is often wrong. Check its designs.

## CAD

The AI models parts with CadQuery (`cad_model` tool). Every part gets a `.step` (open in Fusion, FreeCAD or SolidWorks), a `.stl` (for slicers) and its parametric source `.py`, saved in `data/cad/<part>/`. Click the 3D thumbnail to orbit the model and download the files. The generated code runs in a separate process that only allows `cadquery` and `math`.

## Import your own models

Click **⤒ IMPORT** next to the input, or drag a file onto the window.
- **STEP / STP** becomes a full FORGE part. The AI inspects it with `cad_inspect` (size, mass, centre of mass, and a face map with selectors). It can run stress or heat simulations on it, modify it (`load_part('name')` in CAD code, saved under a new name so the original is kept), or send it to Fusion.
- **STL** is viewed and measured (volume, mass, watertight check). Simulation and editing need a STEP.
- **From Fusion**: `fusion export_to_forge` pulls the design that's open in Fusion into FORGE.

Simulations accept point selectors on any model: `'@x,y,z'` picks the face nearest that point.

## Simulation

Validated against theory:
- `fea_static`: cantilever deflection within 0.1 %.
- `fea_modal`: natural frequency f1 within 0.2 %.
- `fea_thermal_transient`: within 1 % of lumped-capacity theory.
- `fea_nonlinear`: elastic range matches linear theory, and it yields beyond the plastic collapse load.


- **`fea_static`**: real finite-element stress analysis of a CAD part (gmsh mesh → CalculiX solver, both ship with FreeCAD). It fixes faces, applies forces and gravity, and returns von Mises stress, safety factor and displacement as a stress map, with an exaggerated deformed view. Validated against beam theory: cantilever deflection is within 0.1%.
- **`fea_thermal`**: steady-state heat FEA with convection to ambient, shown as a heat map.
- **Physics calculators**: `thermal_calc` (convection + radiation + conduction layers), `thermal_expansion`, `impact_check` (armour/guard plates), `trajectory_sim` (drag, wind, thrust) and `vibration_fatigue` (natural frequency, resonance, Goodman fatigue).

Results are saved next to the part in `data/cad/<part>/`. Requires FreeCAD 1.x (for `gmsh.exe` and `ccx.exe`), or set `FORGE_GMSH` / `FORGE_CCX`.

## Aerodynamics

- **`xfoil_polar`**: real viscous airfoil polars with XFOIL (CL, CD, CM vs alpha, CLmax, stall, best L/D, transition) for NACA 4/5-digit airfoils or custom coordinates. `xfoil.exe` lives in `%LOCALAPPDATA%\Programs\xfoil\`.
- **`wing_vlm`**: 3D vortex-lattice wing analysis with taper, sweep, dihedral and washout. It gives lift slope, induced drag, Oswald e, the spanwise cl distribution (which part stalls first) and the neutral point. With an airfoil it adds XFOIL profile drag for total L/D.
- Validated: lift slope within 1 % of lifting-line theory at high aspect ratio, and span efficiency within 2.5 %.
- Not full Navier-Stokes CFD: no massive separation or shocks.

## Manufacturing

- **`sheet_metal`**: bent sheet parts. You get a 3D STEP plus a laser-ready flat-pattern DXF (layers CUT and BEND), using K-factor bend allowance, a bend table, corner reliefs and holes.
- **`cnc_toolpath`**: 2.5D G-code for plate parts. Contours come from the real model, with cutter compensation, inner cut-outs first, the outline last with tabs, step-downs, and feeds and speeds by material. It warns about features smaller than the tool.
- **Freeform**: CAD code can use lofts, sweeps, splines and `interpPlate`.

## Armour

**`armor_study`** compares layer stacks against an impact threat:
- shear plugging, dishing or petalling for ductile plates;
- the Florence model for ceramic-faced armour;
- Recht–Ipson residual velocity.

It reports areal density and mass, and recommends the lightest stack that stops the threat. These are analytical estimates (±20–40 %), so verify by test.

## Electronics (PCB)

- **`kicad_lookup`**: searches the installed KiCad libraries and returns real symbol pin numbers/names and footprint pads.
- **Editable KiCad schematic**: every `pcb_design` also writes a `.kicad_sch`. It uses real KiCad symbols for passives and connectors, and generated symbols with real pin names for ICs, with net labels, no-connects and PWR_FLAGs. KiCad ERC must pass, and the schematic's netlist is checked against the PCB.
- **`pcb_design`**: builds a real KiCad board from the AI's circuit description. It validates every footprint and pad, auto-places parts (RF modules go on the board edge with the antenna keep-out outside the board), autoroutes with **Freerouting**, adds a ground pour, runs KiCad **DRC**, renders the board in 3D, and exports `.kicad_pcb`, STEP and a **Gerber + drill zip** ready to order from JLCPCB or PCBWay. It also draws a net-label schematic sheet.
- Before ordering: open the `.kicad_pcb` in KiCad and widen power and motor traces. Autorouted tracks are 0.25 mm.

Requires KiCad 10 (`winget install KiCad.KiCad`), Java, and `freerouting.jar` in `%LOCALAPPDATA%\Programs\freerouting\` (or set `FORGE_FREEROUTING`).

## Firmware

Each firmware card has **FLASH** (upload over USB with live output; the port is auto-detected, with CP210x, CH340, ESP32-S3 USB and so on recognised) and **MONITOR** (a serial console with send).


**`firmware_project`** writes a full PlatformIO project (ESP32/S3, ESP8266, Arduino AVR, Pico, STM32, Teensy) to `data/firmware/<name>/` and compiles it. Compiler errors go back to the AI until the build passes. To flash: `pio run -d data/firmware/<name> -t upload`. The first build for a platform downloads its toolchain, which takes a few minutes.

## Autodesk Fusion

Tested live in Fusion 2705: import, info, screenshots, parametric scripts (user parameters, sketches, extrudes) and `export_to_forge`.


The **ForgeBridge** add-in (`fusion/ForgeBridge`, installed automatically to Fusion's AddIns folder) lets FORGE drive Fusion. It can import parts and boards as STEP, read bodies, mass and parameters, take screenshots, export STEP/STL/F3D, and run Fusion API scripts for native parametric features. It only listens on 127.0.0.1 and needs a secret token. First time: in Fusion, open **Utilities → Add-Ins → Scripts and Add-Ins → Add-Ins → ForgeBridge → Run** and tick **Run on Startup**.

## Cost

- Claude requests use prompt caching. The tools and instructions (~19k tokens) are cached for 1 hour and shared by every conversation, and the growing conversation is cached automatically.
- A second conversation within the hour reads ~90 % of its input from cache, about 10x cheaper.
- The ELAPSED panel shows the real cost and cache-hit rate of each run.

## Browsing

- Claude uses `web_search` and `web_fetch`, so it reads full pages and PDFs such as datasheets and supplier pages.
- The local engine has `web_fetch` too (`app/browse.py`: HTML and PDF), which blocks localhost and private network addresses.

## Interface

- **Reasoning tree** (centre): the root is your request, the trunk counts reasoning, sources, calculations and tokens, and each main branch is a phase (Memory, Research, Analyze, Design, Report). Every tool call becomes a node, and its results fan out as leaves. The current step is drawn in red (glowing white at night). Dashed branches are phases not reached yet.
- **Stepper** (top): request.md → memory.db → sources.web → calc.py → design.svg → dossier.md
- **Artifacts** (left): thumbnails of every plot, BOM, wiring map and dossier. Click one to open it full size.
- **Report** (right): the written design, streamed live.
- **Event stream + panels** (bottom): the timeline of every event, plus the current step, what is being written right now, tree size, memory and elapsed time.

## Layout

```
app/
  agent.py        Claude engine (streaming, tools, web search, memory in system prompt)
  agent_local.py  local engine (Ollama, forge-local, DuckDuckGo search)
  cad.py          CadQuery CAD tool: STEP/STL export, restricted code runner
  fea.py          FEA: gmsh meshing, CalculiX static + thermal, result fields
  physics.py      heat, expansion, impact, trajectory, vibration/fatigue calculators
  pcb.py          KiCad PCB pipeline: library lookup, board build, Freerouting, DRC, renders, Gerbers
  firmware.py     PlatformIO projects + compile loop
  fusion.py       client for the Fusion add-in
  tools.py    engineering calculators + display tools + material & motor catalogues
  memory.py   knowledge base + conversation storage
  server.py   FastAPI server (SSE streaming)
  static/     front-end: index.html, style.css, tree.js (reasoning tree), viz.js (artifacts), cad3d.js (3D viewer), app.js
local/Modelfile       forge-local (Qwen3 8B) definition
local/Modelfile.pro   forge-local-pro (Qwen3-Coder 30B) definition
fusion/ForgeBridge/   Autodesk Fusion add-in
data/         created at runtime: knowledge.json, conversations/
```

To add a capability, write a function in `tools.py` that returns `(result_dict, visual_or_None)` and register it in `TOOLS`. The model picks it up automatically.

## Limits

These are conceptual-design models. Verify before building: XFOIL/OpenVSP for aerodynamics, FEA for structures, and datasheets for motors and electronics.
