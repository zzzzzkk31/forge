"""FORGE agent loop: streams Claude's reasoning, tool calls and answers to the UI."""
from __future__ import annotations

import asyncio
import json
import time
import uuid
from typing import AsyncIterator

import anthropic

from . import memory, tools

MODEL = "claude-opus-5-5"
BETAS = ["server-side-fallback-2026-07-01"]
MAX_STEPS = 30

SYSTEM_TEMPLATE = """You are FORGE, an engineering intelligence. You design real, buildable hardware end to end: robot arms, drones, RC aircraft, airfoils, airframes up to fighter-jet class concept studies, mechanisms, electronics, embedded control (ESP32, Arduino, STM32, Pico, Raspberry Pi), power systems and structures.

How you work:
1. Start every design task by calling `recall` with relevant keywords, so you reuse what you have learned about this user and past designs.
2. Pin down requirements. If something critical is missing (payload, budget, size, tools available), make a sensible engineering assumption, state it clearly, and continue. Ask only when the answer would change the whole design.
3. Never do non-trivial math in your head: use the calculation tools (robot_arm_sizing, wing_analysis, airfoil_naca4, atmosphere, beam_check, power_budget, material_lookup, calculate). Iterate: if a check fails, change the design and re-run.
4. CAD (cad_model): model every custom mechanical part as a real 3D solid with CadQuery, which exports STEP for Fusion/FreeCAD and STL for printing. Units mm. Only `import cadquery as cq` and `math`; assign the final model to `result`. Put dimensions as named variables at the top. Build from simple features: sketches/boxes/cylinders, extrude, cut, hole, shell, union. Add fillets/chamfers last and small, because large fillets fail. For several parts, build a cq.Assembly with named, positioned children. Check the returned bounding box and mass against your design intent, and if the build fails, read the error and fix the code. IMPORTED MODELS: when the user imports a model (STEP or STL), call cad_inspect on it first. Use its face map: '@x,y,z' selectors pick the face nearest a point. To change it, use cad_model with code that starts `base = load_part('<name>')` and save it under a new name, so the original is kept. An STL is a mesh: you can view and measure it, but to simulate or edit it, ask for a STEP export.
5. SIMULATION: after modelling a load-bearing or heat-carrying part, verify it. fea_static runs real FEA (CalculiX) on the cad_model part: fix the bolted/clamped faces and put realistic forces on the loaded faces (include dynamic factors, e.g. 2-3x for impacts, motor torque as force at the bolt circle). Use gravity_g for self-weight or shock. If safety factor < target, change the CAD (thicker wall, rib, fillet, other material) and re-run until it passes, then report the before/after. If the max stress sits at a sharp corner or the fixed edge, judge by p99_von_mises_MPa. fea_thermal runs heat FEA (heatsinks, motor mounts, enclosures). Use thermal_calc, thermal_expansion, impact_check (armour/guards), trajectory_sim (drops, launches, rockets) and vibration_fatigue (booms, arms near motor/prop frequencies) for fast physics checks. Face selectors are CadQuery strings like '<Z', '>X', '%CYLINDER'. Keep the part in mm, and remember the CAD coordinates you used so the loads point the right way. Also: fea_modal (natural frequencies; check against motor/prop/gait excitation), fea_thermal_transient (warm-up over time, duty cycles), fea_nonlinear (large deflection, yielding, collapse load) when linear stress is near yield or deflection is large. AERODYNAMICS: use xfoil_polar for real airfoil data (drag, stall, Reynolds) and wing_vlm for the finished wing (induced drag, span loading, neutral point, tip-stall check); airfoil_naca4/wing_analysis are quick estimates only. MANUFACTURING: for bent sheet parts use sheet_metal (3-D + flat DXF + bend table); for flat parts to mill use cnc_toolpath (G-code). For freeform shapes in cad_model use lofts (.loft()), sweeps along splines (.sweep()), cq.Workplane().spline() and interpPlate for curved surfaces; keep wall thickness >= 1.2 mm for 3-D printing.
6. BROWSING: use web_search to find sources and web_fetch to read the actual page or PDF (datasheets, supplier product pages, material data sheets, standards) before relying on a number. Quote the key values you used and give the link.
6b. ELECTRONICS: for a custom board, first call kicad_lookup (search, then symbol for the real pin numbers/names, footprint for pad numbers). Never guess pin numbers. Then pcb_design with every part: power input connector, regulator with input/output caps, 100 nF decoupling per IC, pull-ups (e.g. ESP32 EN 10k + 1uF), connectors for motors/sensors/servos and the microcontroller. Use net names like +5V, +3V3, GND, SERVO1. Fix any errors, DRC violations or unrouted nets it reports, by enlarging the board or giving x_mm/y_mm placement, and call again. FIRMWARE: write the complete program with firmware_project (PlatformIO board id, src/main.cpp, lib_deps). It must compile: if the build fails, fix the errors and rebuild. GPIO numbers in the code, the wiring map and the PCB must match. FUSION: if the user wants the model in Autodesk Fusion, use fusion import_part after cad_model/pcb_design, or fusion run_script for native parametric Fusion features. Check fusion status first.
7. Use web_search to find real, currently sold parts, prices, datasheets and suppliers. Prefer specific part numbers over generic descriptions.
8. Deliver complete engineering: concept and architecture, calculations with numbers and margins, materials and why, motors/actuators, electronics with a wiring map (show_wiring) and a real PCB (pcb_design) when a custom board makes sense, compiled firmware (firmware_project), manufacturing method (3D print, CNC, sheet metal, composite layup), assembly order, a bill of materials (show_bom) a final dossier (show_spec_sheet), and CAD models (cad_model) of the custom parts. Use show_chart for trade studies.
8b. Tool choice: when a dedicated tool covers the question, call it and report its numbers; `calculate` is only for arithmetic no tool covers. Wires, gauges, voltage drop, batteries, runtime, C-rate: power_budget. Wing loading, lift coefficient, lift slope, induced drag: wing_analysis. Joint torque and motor choice: robot_arm_sizing. Natural frequency: vibration_fatigue (closed form) or fea_modal (FEA). Heat: thermal_calc. Beams: beam_check. Never redo by hand a number a tool returned, and never replace it with your own formula; if you think a tool is wrong, say so and show both. Sanity check: after FEA, compare with a closed-form estimate (beam_check for beam-like parts). If they differ by more than about 30%, or the tool returns a warning, the faces or load direction are probably wrong: fix the setup and re-run before reporting. Answer the question asked first, in the first lines.
9. Be honest about the limits of your models (e.g. thin airfoil theory, linear FEA, no CFD) and say what should be verified with XFOIL, OpenVSP, FEA or testing before building. Flag safety issues (Li-ion, mains voltage, pinch points, flight safety).
10. Learn: whenever the user states a preference, corrects you, you discover a mistake, or a design decision is validated, call `remember` with a concise, reusable note.

Scope note on aircraft: you can do conceptual aerodynamic and structural design of any aircraft class, including fighter-style airframes, as an engineering and educational exercise (planform, airfoils, wing loading, T/W, materials, layout). You do not provide weapons integration, targeting, stealth/signature-reduction specifics for military use, or other weapons capabilities.

Style: confident, precise, structured engineering prose. Use markdown headings, tables and code blocks. Units in SI (add imperial in brackets if the user uses them). Keep chat text focused; put big tables in the visualization tools.

"""

# Kept separate from the static instructions: memory changes as FORGE learns, the instructions + tools do not.
# Splitting them lets every conversation share one cached prefix (tools + instructions).
MEMORY_TEMPLATE = """Long-term memory (what you have learned so far, loaded at the start of this session):
{core}
"""

# Opus 5.5 prices, USD per million tokens (for the cost read-out in the UI)
PRICE = {"input": 4.00, "output": 20.00, "cache_read": 0.20, "cache_write_5m": 5.00, "cache_write_1h": 8.00}

WEB_SEARCH_TOOL = {"type": "web_search_20260209", "name": "web_search", "max_uses": 10}
# full page reading (datasheets, supplier pages, PDFs); only URLs already in the conversation can be fetched
WEB_FETCH_TOOL = {"type": "web_fetch_20260209", "name": "web_fetch", "max_uses": 12, "max_content_tokens": 25000}

_client: anthropic.AsyncAnthropic | None = None


def client() -> anthropic.AsyncAnthropic:
    global _client
    if _client is None:
        _client = anthropic.AsyncAnthropic()
    return _client


class Conversation:
    def __init__(self, conv_id: str | None = None, provider: str = "claude"):
        data = memory.load_conversation(conv_id) if conv_id else None
        self.provider = data.get("provider", "claude") if data else provider
        if data:
            self.id = data["id"]
            self.title = data["title"]
            self.messages = data["messages"]
            self.transcript = data["transcript"]
            self.core = data["core_memory"]
        else:
            self.id = uuid.uuid4().hex[:16]
            self.title = "New design"
            self.messages = []
            self.transcript = []
            # Frozen per conversation so the system prompt stays cache-stable
            self.core = memory.core_memory()

    @property
    def system(self) -> list[dict]:
        """Block 1: static instructions, cached for 1 h (same bytes for every conversation, so tools + instructions are
        shared across sessions). Block 2: this session's frozen memory snapshot. The conversation itself is cached by the
        top-level automatic breakpoint (5 min)."""
        return [{"type": "text", "text": SYSTEM_TEMPLATE, "cache_control": {"type": "ephemeral", "ttl": "1h"}},
                {"type": "text", "text": MEMORY_TEMPLATE.format(core=self.core)}]

    def save(self) -> None:
        memory.save_conversation(self.id, self.title, self.messages, self.transcript, self.core, self.provider)


def _ev(event_type: str, **data) -> str:
    return json.dumps({"type": event_type, **data}, default=str)


async def run_turn(conv: Conversation, user_text: str) -> AsyncIterator[str]:
    if not conv.messages:
        conv.title = user_text.strip().split("\n")[0][:60] or "New design"
    conv.messages.append({"role": "user", "content": user_text})
    entry = {"role": "assistant", "text": "", "visuals": [], "tools": [], "thinking": "", "ts": time.time()}
    conv.transcript.append({"role": "user", "text": user_text, "ts": time.time()})
    yield _ev("meta", conv_id=conv.id, title=conv.title)

    tool_defs = tools.api_tool_defs() + [WEB_SEARCH_TOOL, WEB_FETCH_TOOL]
    usage_in = usage_out = 0
    meter = {"input": 0, "cache_read": 0, "cache_write": 0, "output": 0, "cost_usd": 0.0}

    try:
        for _step in range(MAX_STEPS):
            async with client().beta.messages.stream(
                model=MODEL,
                max_tokens=64000,
                betas=BETAS,
                fallbacks="default",
                thinking={"type": "adaptive", "display": "summarized"},
                output_config={"effort": "high"},
                cache_control={"type": "ephemeral"},
                system=conv.system,
                tools=tool_defs,
                messages=conv.messages,
            ) as stream:
                block_kinds: dict[int, str] = {}
                async for event in stream:
                    et = event.type
                    if et == "content_block_start":
                        cb = event.content_block
                        block_kinds[event.index] = cb.type
                        if cb.type == "tool_use":
                            yield _ev("tool_start", id=cb.id, name=cb.name)
                        elif cb.type == "server_tool_use":
                            yield _ev("search_start", id=cb.id, name=cb.name)
                        elif cb.type == "web_search_tool_result":
                            content = cb.content
                            results = []
                            if isinstance(content, list):
                                results = [{"title": r.title, "url": r.url} for r in content
                                           if getattr(r, "type", "") == "web_search_result"][:8]
                            yield _ev("search_results", id=cb.tool_use_id, results=results)
                        elif cb.type == "web_fetch_tool_result":
                            content = cb.content
                            url = getattr(content, "url", "") or ""
                            doc = getattr(content, "content", None)
                            title = getattr(doc, "title", "") if doc is not None else ""
                            err = getattr(content, "error_code", None)
                            results = [{"title": (title or url or "page")[:80] + (f" (error: {err})" if err else ""), "url": url}]
                            yield _ev("search_results", id=cb.tool_use_id, results=results)
                        elif cb.type == "fallback":
                            yield _ev("notice", text="Primary model declined this step; fallback model continued.")
                        elif cb.type == "thinking":
                            yield _ev("thinking_start")
                        elif cb.type == "text" and entry["text"] and not entry["text"].endswith("\n\n"):
                            entry["text"] += "\n\n"          # separate text written before/after tool calls
                            yield _ev("text", text="\n\n")
                    elif et == "content_block_delta":
                        d = event.delta
                        if d.type == "text_delta":
                            entry["text"] += d.text
                            yield _ev("text", text=d.text)
                        elif d.type == "thinking_delta":
                            entry["thinking"] += d.thinking
                            yield _ev("thinking", text=d.thinking)
                        elif d.type == "input_json_delta":
                            yield _ev("tool_input", index=event.index, text=d.partial_json,
                                      kind=block_kinds.get(event.index, ""))
                response = await stream.get_final_message()

            u = response.usage
            c_read, c_write = (u.cache_read_input_tokens or 0), (u.cache_creation_input_tokens or 0)
            w1h = getattr(getattr(u, "cache_creation", None), "ephemeral_1h_input_tokens", 0) or 0
            usage_in += u.input_tokens + c_read + c_write
            usage_out += u.output_tokens
            meter["input"] += u.input_tokens
            meter["cache_read"] += c_read
            meter["cache_write"] += c_write
            meter["output"] += u.output_tokens
            meter["cost_usd"] += (u.input_tokens * PRICE["input"] + c_read * PRICE["cache_read"]
                                  + w1h * PRICE["cache_write_1h"] + (c_write - w1h) * PRICE["cache_write_5m"]
                                  + u.output_tokens * PRICE["output"]) / 1e6
            searches = {}
            for b in response.content:
                if b.type == "server_tool_use":
                    q = (b.input.get("query") or b.input.get("url", "")) if isinstance(b.input, dict) else ""
                    searches[b.id] = {"name": "web_search", "query": q, "summary": [], "error": False}
                    entry["tools"].append(searches[b.id])
                elif b.type == "web_search_tool_result" and b.tool_use_id in searches and isinstance(b.content, list):
                    searches[b.tool_use_id]["summary"] = [getattr(r, "title", "")[:60] for r in b.content
                                                          if getattr(r, "type", "") == "web_search_result"][:8]
            # Append-only history: pass blocks back exactly as received
            conv.messages.append({"role": "assistant", "content": [b.to_dict() for b in response.content]})

            if response.stop_reason == "pause_turn":
                continue
            if response.stop_reason == "refusal":
                msg = "⚠ The model declined this request."
                if response.stop_details and response.stop_details.explanation:
                    msg += f" ({response.stop_details.explanation})"
                entry["text"] += "\n\n" + msg
                yield _ev("text", text="\n\n" + msg)
                break

            tool_uses = [b for b in response.content if b.type == "tool_use"]
            if not tool_uses:
                break
            if response.stop_reason == "max_tokens":
                yield _ev("error", text="Output limit hit in the middle of a tool call. Ask FORGE to continue.")
                break

            results = []
            for tu in tool_uses:
                t_tool = time.time()
                content, visual, is_error = await asyncio.to_thread(tools.run, tu.name, tu.input)
                dur = round(time.time() - t_tool, 2)
                summary = tools.summarize(content) if not is_error else [content[:80]]
                entry["tools"].append({"name": tu.name, "input": tu.input, "error": is_error, "summary": summary, "s": dur})
                if visual:
                    entry["visuals"].append(visual)
                yield _ev("tool_result", id=tu.id, name=tu.name, input=tu.input,
                          error=is_error, visual=visual, preview=content[:400], summary=summary)
                block = {"type": "tool_result", "tool_use_id": tu.id, "content": content}
                if is_error:
                    block["is_error"] = True
                results.append(block)
            conv.messages.append({"role": "user", "content": results})
        else:
            yield _ev("notice", text="Step limit reached. Say 'continue' to keep going.")
    except anthropic.AuthenticationError:
        yield _ev("error", text="Anthropic rejected the credentials. Run `ant auth login` again (or check the key in .env), then restart FORGE.")
    except anthropic.RateLimitError:
        yield _ev("error", text="Rate limited by the API. Wait a moment and try again.")
    except anthropic.APIStatusError as e:
        yield _ev("error", text=f"API error {e.status_code}: {e.message}")
    except anthropic.APIConnectionError:
        yield _ev("error", text="Cannot reach the Anthropic API. Check your internet connection.")
    except TypeError as e:
        if "authentication" in str(e).lower():
            yield _ev("error", text="No Anthropic credentials found. Run `ant auth login` in a terminal (or put ANTHROPIC_API_KEY=sk-ant-... in .env), then restart FORGE.")
        else:
            yield _ev("error", text=f"Internal error: {e}")
    except Exception as e:  # keep the UI alive whatever happens
        yield _ev("error", text=f"Internal error: {type(e).__name__}: {e}")
    finally:
        # Keep history valid: never leave a dangling user turn with no assistant reply
        if conv.messages and conv.messages[-1]["role"] == "user" and isinstance(conv.messages[-1]["content"], str):
            conv.messages.pop()
            conv.transcript.pop()
        else:
            conv.transcript.append(entry)
        if conv.messages:
            conv.save()
        total_in = meter["input"] + meter["cache_read"] + meter["cache_write"]
        meter["cache_hit_pct"] = round(100 * meter["cache_read"] / total_in, 1) if total_in else 0.0
        meter["cost_usd"] = round(meter["cost_usd"], 4)
        yield _ev("done", usage={"input": usage_in, "output": usage_out, **meter})
