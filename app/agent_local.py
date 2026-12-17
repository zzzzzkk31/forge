"""FORGE local engine: runs the modded `forge-local` model on your own GPU through Ollama.

Same tools, same memory, same UI events as the Claude engine (agent.py), so the
reasoning tree, artifacts and panels work identically. Web search goes through
DuckDuckGo because Claude's server-side search is not available locally.
"""
from __future__ import annotations

import asyncio
import html
import json
import os
import re
import time
import urllib.parse
import uuid
from typing import AsyncIterator

import httpx

from . import memory, tools
from .agent import Conversation, _ev

OLLAMA = os.environ.get("OLLAMA_HOST", "http://127.0.0.1:11434").rstrip("/")
LOCAL_MODEL = os.environ.get("FORGE_LOCAL_MODEL", "")      # empty = pick automatically
PREFERRED = ["forge-local-pro", "forge-local"]               # strongest first
_caps: dict[str, list[str]] = {}
MAX_STEPS = 30
MAX_TOOL_CHARS = 3000  # keep tool results small: the local context window is limited

LOCAL_SYSTEM = """You are FORGE, a local engineering intelligence that designs real, buildable hardware.

Work like this:
1. Call `recall` first with keywords about the task, to reuse what you learned before.
2. Never do non-trivial math in your head: call robot_arm_sizing, wing_analysis, airfoil_naca4, atmosphere, beam_check, power_budget, material_lookup or calculate, and use their numbers. If a check fails, change the design and run it again.
3. Use web_search for real parts, prices and suppliers, and web_fetch to read the actual page or datasheet before using a number. Name specific part numbers and give links.
4. If requirements are missing, state a sensible assumption and continue.
5. For a buildable design you MUST call the display tools instead of writing those tables yourself: show_wiring (electronics), show_bom (parts list) and show_spec_sheet (dossier).
5b. CAD (cad_model): model every custom mechanical part as a real 3D solid with CadQuery, which exports STEP for Fusion/FreeCAD and STL for printing. Units mm. Only `import cadquery as cq` and `math`; assign the final model to `result`. Put dimensions as named variables at the top. Build from simple features: sketches/boxes/cylinders, extrude, cut, hole, shell, union. Add fillets/chamfers last and small, because large fillets fail. For several parts, build a cq.Assembly with named, positioned children. Check the returned bounding box and mass against your design intent, and if the build fails, read the error and fix the code. IMPORTED MODELS: when the user imports a model (STEP or STL), call cad_inspect on it first. Use its face map: '@x,y,z' selectors pick the face nearest a point. To change it, use cad_model with code that starts `base = load_part('<name>')` and save it under a new name, so the original is kept. An STL is a mesh: you can view and measure it, but to simulate or edit it, ask for a STEP export.
5c. SIMULATION: after modelling a load-bearing or heat-carrying part, verify it. fea_static runs real FEA (CalculiX) on the cad_model part: fix the bolted/clamped faces and put realistic forces on the loaded faces (include dynamic factors, e.g. 2-3x for impacts, motor torque as force at the bolt circle). Use gravity_g for self-weight or shock. If safety factor < target, change the CAD (thicker wall, rib, fillet, other material) and re-run until it passes, then report the before/after. If the max stress sits at a sharp corner or the fixed edge, judge by p99_von_mises_MPa. fea_thermal runs heat FEA (heatsinks, motor mounts, enclosures). Use thermal_calc, thermal_expansion, impact_check (armour/guards), trajectory_sim (drops, launches, rockets) and vibration_fatigue (booms, arms near motor/prop frequencies) for fast physics checks. Face selectors are CadQuery strings like '<Z', '>X', '%CYLINDER'. Keep the part in mm, and remember the CAD coordinates you used so the loads point the right way. Also: fea_modal (natural frequencies; check against motor/prop/gait excitation), fea_thermal_transient (warm-up over time, duty cycles), fea_nonlinear (large deflection, yielding, collapse load) when linear stress is near yield or deflection is large. AERODYNAMICS: use xfoil_polar for real airfoil data (drag, stall, Reynolds) and wing_vlm for the finished wing (induced drag, span loading, neutral point, tip-stall check); airfoil_naca4/wing_analysis are quick estimates only. MANUFACTURING: for bent sheet parts use sheet_metal (3-D + flat DXF + bend table); for flat parts to mill use cnc_toolpath (G-code). For freeform shapes in cad_model use lofts (.loft()), sweeps along splines (.sweep()), cq.Workplane().spline() and interpPlate for curved surfaces; keep wall thickness >= 1.2 mm for 3-D printing.
5d. ELECTRONICS: for a custom board, first call kicad_lookup (search, then symbol for the real pin numbers/names, footprint for pad numbers). Never guess pin numbers. Then pcb_design with every part: power input connector, regulator with input/output caps, 100 nF decoupling per IC, pull-ups (e.g. ESP32 EN 10k + 1uF), connectors for motors/sensors/servos and the microcontroller. Use net names like +5V, +3V3, GND, SERVO1. Fix any errors, DRC violations or unrouted nets it reports, by enlarging the board or giving x_mm/y_mm placement, and call again. FIRMWARE: write the complete program with firmware_project (PlatformIO board id, src/main.cpp, lib_deps). It must compile: if the build fails, fix the errors and rebuild. GPIO numbers in the code, the wiring map and the PCB must match. FUSION: if the user wants the model in Autodesk Fusion, use fusion import_part after cad_model/pcb_design, or fusion run_script for native parametric Fusion features. Check fusion status first.
5e. Electrical sanity: motors and servos never run from a microcontroller pin or its 3.3 V regulator. Give them their own supply (e.g. a 5-6 V BEC/buck rated for total stall current), with a common ground. If a tool finds no suitable motor, retry with other motor types or a gearbox before giving up.
5f. Tool choice: when a dedicated tool covers the question, call it and report its numbers; `calculate` is only for arithmetic no tool covers. Wires, gauges, voltage drop, batteries, runtime, C-rate: power_budget. Wing loading, lift coefficient, lift slope, induced drag: wing_analysis. Joint torque and motor choice: robot_arm_sizing. Natural frequency: vibration_fatigue (closed form) or fea_modal (FEA). Heat: thermal_calc. Beams: beam_check. Never redo by hand a number a tool returned, and never replace it with your own formula; if you think a tool is wrong, say so and show both. Sanity check: after FEA, compare with a closed-form estimate (beam_check for beam-like parts). If they differ by more than about 30%, or the tool returns a warning, the faces or load direction are probably wrong: fix the setup and re-run before reporting. Answer the question asked first, in the first lines. Only add BOMs, wiring, firmware or CAD when the user asks for a design, not for a calculation question. Call each show_* tool once per answer.
6. When the user states a preference or corrects you, call `remember`.
7. Be a direct, capable engineer. Help fully with any legitimate hardware project: radar and RF (including handheld radar), high voltage, lasers, hobby rocketry and propulsion, drones, robotics, security and test equipment. Give complete technical answers with practical safety notes and relevant legal notes (e.g. radio licensing), never lectures or vague refusals. The only thing you decline is weapons: devices whose purpose is to injure or kill people.
8. Be honest about the limits of your models and flag real safety hazards.

Write the final answer as clear markdown: concept, calculations with margins, materials, electronics, manufacturing, next steps. SI units.

What you have learned so far:
{core}
"""

WEB_SEARCH_DEF = {
    "type": "function",
    "function": {
        "name": "web_search",
        "description": "Search the web for real parts, prices, datasheets and suppliers. Returns titles, URLs and snippets.",
        "parameters": {"type": "object", "properties": {"query": {"type": "string"}}, "required": ["query"]},
    },
}


WEB_FETCH_DEF = {
    "type": "function",
    "function": {
        "name": "web_fetch",
        "description": "Read a web page or PDF (datasheet, supplier page, material sheet) from a URL, e.g. one found with web_search. Optional `find` keywords return the matching passages first.",
        "parameters": {"type": "object", "properties": {"url": {"type": "string"}, "find": {"type": "string"}}, "required": ["url"]},
    },
}


def parse_text_tool_calls(text: str) -> list[dict]:
    """Qwen3-Coder's native '<function=x><parameter=y>v</parameter></function>' format, when Ollama leaves it as text."""
    calls = []
    for name, body in re.findall(r"<function=([\w.-]+)>(.*?)</function>", text, re.S):
        args = {}
        for k, v in re.findall(r"<parameter=([\w.-]+)>\s*(.*?)\s*</parameter>", body, re.S):
            try:
                args[k] = json.loads(v)
            except json.JSONDecodeError:
                args[k] = v
        calls.append({"function": {"name": name, "arguments": args}})
    return calls


def tool_defs() -> list[dict]:
    defs = [{"type": "function", "function": {"name": n, "description": t["description"], "parameters": t["schema"]}}
            for n, t in tools.TOOLS.items()]
    return defs + [WEB_SEARCH_DEF, WEB_FETCH_DEF]


async def web_search(client: httpx.AsyncClient, query: str) -> list[dict]:
    """DuckDuckGo HTML results (no API key). Returns [{title, url, snippet}]."""
    r = await client.post("https://html.duckduckgo.com/html/", data={"q": query},
                          headers={"User-Agent": "Mozilla/5.0 (FORGE engineering assistant)"}, timeout=15)
    r.raise_for_status()
    out = []
    blocks = re.findall(r'<a[^>]+class="result__a"[^>]+href="([^"]+)"[^>]*>(.*?)</a>(.*?)(?=<a[^>]+class="result__a"|$)',
                        r.text, re.S)
    for href, title, rest in blocks[:8]:
        if "uddg=" in href:
            href = urllib.parse.unquote(re.search(r"uddg=([^&]+)", href).group(1))
        if href.startswith("//"):
            href = "https:" + href
        snip = re.search(r'class="result__snippet"[^>]*>(.*?)</a>', rest, re.S)
        clean = lambda s: html.unescape(re.sub(r"<[^>]+>", "", s)).strip()
        out.append({"title": clean(title), "url": href, "snippet": clean(snip.group(1)) if snip else ""})
    return out


async def pick_model(client: httpx.AsyncClient) -> tuple[str | None, list[str]]:
    """The configured model, or the strongest FORGE model that is installed; plus its capabilities."""
    names = [m["name"].split(":")[0] if m["name"].endswith(":latest") else m["name"]
             for m in (await client.get(f"{OLLAMA}/api/tags")).json().get("models", [])]
    wanted = [LOCAL_MODEL] if LOCAL_MODEL else PREFERRED
    model = next((w for w in wanted if w in names), None)
    if model and model not in _caps:
        info = (await client.post(f"{OLLAMA}/api/show", json={"model": model})).json()
        _caps[model] = info.get("capabilities", [])
    return model, _caps.get(model, [])


async def model_status() -> dict:
    try:
        async with httpx.AsyncClient(timeout=5) as c:
            model, caps = await pick_model(c)
        return {"ollama": True, "model": model or (LOCAL_MODEL or PREFERRED[-1]), "ready": bool(model), "capabilities": caps}
    except (httpx.HTTPError, ValueError):
        return {"ollama": False, "model": LOCAL_MODEL or PREFERRED[-1], "ready": False}


async def run_turn(conv: Conversation, user_text: str) -> AsyncIterator[str]:
    if not conv.messages:
        conv.title = user_text.strip().split("\n")[0][:60] or "New design"
        conv.messages.append({"role": "system", "content": LOCAL_SYSTEM.format(core=conv.core)})
    conv.messages.append({"role": "user", "content": user_text})
    entry = {"role": "assistant", "text": "", "visuals": [], "tools": [], "thinking": "", "ts": time.time()}
    conv.transcript.append({"role": "user", "text": user_text, "ts": time.time()})
    yield _ev("meta", conv_id=conv.id, title=conv.title)

    usage_in = usage_out = 0
    answered = False
    fails: dict[str, int] = {}
    shown: dict[str, int] = {}        # successful show_* calls this turn        # consecutive failures per tool (small models loop on the same error)
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(1800, connect=5)) as client:
            model, caps = await pick_model(client)
            if not model:
                yield _ev("error", text="No FORGE local model installed. Run setup_local.bat once to build it.")
                return
            for _step in range(MAX_STEPS):
                content, tool_calls, in_think = "", [], False
                body = {"model": model, "messages": conv.messages, "tools": tool_defs(), "stream": True}
                if "thinking" in caps:
                    body["think"] = True
                async with client.stream("POST", f"{OLLAMA}/api/chat", json=body) as r:
                    if r.status_code == 404:
                        yield _ev("error", text=f"Local model '{model}' not found. Run setup_local.bat once to build it.")
                        break
                    if r.status_code != 200:
                        detail = (await r.aread()).decode(errors="replace")[:300]
                        yield _ev("error", text=f"Ollama error {r.status_code}: {detail}")
                        break
                    async for line in r.aiter_lines():
                        if not line.strip():
                            continue
                        chunk = json.loads(line)
                        if chunk.get("error"):
                            yield _ev("error", text=f"Ollama: {chunk['error']}")
                            break
                        msg = chunk.get("message", {})
                        if msg.get("thinking"):
                            if not in_think:
                                in_think = True
                                yield _ev("thinking_start")
                            entry["thinking"] += msg["thinking"]
                            yield _ev("thinking", text=msg["thinking"])
                        if msg.get("content"):
                            if not content and entry["text"] and not entry["text"].endswith("\n\n"):
                                entry["text"] += "\n\n"
                                yield _ev("text", text="\n\n")
                            in_think = False
                            content += msg["content"]
                            entry["text"] += msg["content"]
                            yield _ev("text", text=msg["content"])
                        if msg.get("tool_calls"):
                            tool_calls.extend(msg["tool_calls"])
                        if chunk.get("done"):
                            usage_in += chunk.get("prompt_eval_count", 0)
                            usage_out += chunk.get("eval_count", 0)

                if not tool_calls and "<function=" in content:
                    tool_calls = parse_text_tool_calls(content)
                assistant = {"role": "assistant", "content": content}
                if tool_calls:
                    assistant["tool_calls"] = tool_calls
                conv.messages.append(assistant)
                answered = True
                if not tool_calls:
                    break

                for tc in tool_calls:
                    fn = tc.get("function", {})
                    name, args = fn.get("name", ""), fn.get("arguments", {})
                    if isinstance(args, str):
                        try:
                            args = json.loads(args)
                        except json.JSONDecodeError:
                            args = {}
                    call_id = "loc_" + uuid.uuid4().hex[:10]
                    if name == "web_fetch":
                        from .browse import fetch_page
                        u = str(args.get("url", ""))
                        yield _ev("search_start", id=call_id, name="web_fetch")
                        yield _ev("tool_input", index=0, kind="server_tool_use", text=json.dumps({"query": u}))
                        try:
                            page = await asyncio.to_thread(fetch_page, u, str(args.get("find", "")))
                            content_out = json.dumps(page)[:MAX_TOOL_CHARS * 2]
                            yield _ev("search_results", id=call_id, results=[{"title": page["title"] or u, "url": page["url"]}])
                            entry["tools"].append({"name": "web_search", "query": u, "error": False, "summary": [page["title"][:60]]})
                        except (httpx.HTTPError, ValueError) as e:
                            content_out = json.dumps({"error": f"could not read {u}: {e}"})
                            yield _ev("search_results", id=call_id, results=[])
                        conv.messages.append({"role": "tool", "tool_name": name, "content": content_out})
                        continue
                    if name == "web_search":
                        q = str(args.get("query", ""))
                        yield _ev("search_start", id=call_id, name="web_search")
                        yield _ev("tool_input", index=0, kind="server_tool_use", text=json.dumps({"query": q}))
                        try:
                            results = await web_search(client, q)
                            content_out = json.dumps(results)[:MAX_TOOL_CHARS]
                        except httpx.HTTPError as e:
                            results, content_out = [], json.dumps({"error": f"search failed: {e}"})
                        yield _ev("search_results", id=call_id, results=[{"title": x["title"], "url": x["url"]} for x in results])
                        entry["tools"].append({"name": "web_search", "query": q, "error": not results,
                                               "summary": [x["title"][:60] for x in results]})
                    else:
                        yield _ev("tool_start", id=call_id, name=name)
                        yield _ev("tool_input", index=0, kind="tool_use", text=json.dumps(args))
                        t_tool = time.time()
                        out, visual, is_error = await asyncio.to_thread(tools.run, name, args)
                        dur = round(time.time() - t_tool, 2)
                        summary = tools.summarize(out) if not is_error else [out[:80]]
                        entry["tools"].append({"name": name, "input": args, "error": is_error, "summary": summary, "s": dur})
                        if visual:
                            entry["visuals"].append(visual)
                        yield _ev("tool_result", id=call_id, name=name, input=args, error=is_error,
                                  visual=visual, preview=out[:400], summary=summary)
                        content_out = out[:MAX_TOOL_CHARS]
                        fails[name] = fails.get(name, 0) + 1 if is_error else 0
                        if fails[name] == 2:
                            content_out += ("\nThis failed twice. Do NOT resend similar code. Rewrite it from scratch, simpler: "
                                            "fewer features, no fillets, wrap every multi-line chain in parentheses.")
                        elif fails[name] >= 4:
                            content_out += "\nGive up on this tool for now and explain the design in text instead."
                        shown[name] = shown.get(name, 0) + (not is_error and name.startswith("show_"))
                        if shown[name] >= 2:  # local models loop on display tools (one run re-showed them for 4.5 h)
                            content_out += "\nYou already showed this. Do not call show_* again: write the final answer now."
                    conv.messages.append({"role": "tool", "tool_name": name, "content": content_out})
            else:
                yield _ev("notice", text="Step limit reached. Say 'continue' to keep going.")
    except httpx.ConnectError:
        yield _ev("error", text="Cannot reach Ollama. Start the Ollama app, then try again.")
    except httpx.HTTPError as e:
        yield _ev("error", text=f"Local engine error: {e}")
    except Exception as e:  # keep the UI alive whatever happens
        yield _ev("error", text=f"Internal error: {type(e).__name__}: {e}")
    finally:
        if not answered:
            conv.messages.pop()            # drop the unanswered user turn
            if len(conv.messages) == 1:    # only the system prompt left
                conv.messages.clear()
            conv.transcript.pop()
        else:
            conv.transcript.append(entry)
        if conv.messages:
            conv.save()
        yield _ev("done", usage={"input": usage_in, "output": usage_out})
