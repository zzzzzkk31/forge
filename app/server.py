"""FORGE web server. Run:  python -m app.server   then open http://127.0.0.1:8777"""
from __future__ import annotations

import os
from pathlib import Path

import asyncio
import json
import re

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import agent, agent_local, memory

STATIC = Path(__file__).resolve().parent / "static"
FORGE_VERSION = "3.2"   # bump together with FORGE_UI_VERSION in static/app.js
app = FastAPI(title="FORGE")
_convs: dict[str, agent.Conversation] = {}


class ChatIn(BaseModel):
    conv_id: str | None = None
    message: str
    provider: str = "claude"  # "claude" or "local"


class FeedbackIn(BaseModel):
    conv_id: str
    rating: int  # +1 / -1
    note: str = ""


class MemoryIn(BaseModel):
    content: str
    category: str = "preference"
    importance: int = 4


def _conv(conv_id: str | None, provider: str = "claude") -> agent.Conversation:
    if conv_id and conv_id in _convs:
        return _convs[conv_id]
    c = agent.Conversation(conv_id, provider)
    _convs[c.id] = c
    return c


@app.post("/api/chat")
async def chat(body: ChatIn):
    if not body.message.strip():
        raise HTTPException(400, "empty message")
    provider = "local" if body.provider == "local" else "claude"
    conv = _conv(body.conv_id, provider)
    if conv.provider != provider:  # never mix message formats inside one session
        conv = _conv(None, provider)
    engine = agent_local if conv.provider == "local" else agent

    async def gen():
        async for ev in engine.run_turn(conv, body.message):
            yield f"data: {ev}\n\n"
    return StreamingResponse(gen(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


def _ant_signed_in() -> bool:
    """True when `ant auth login` has stored credentials (the SDK uses them automatically)."""
    roots = [Path(os.environ.get("APPDATA", "")) / "Anthropic", Path.home() / ".config" / "anthropic"]
    return any(any((r / "credentials").glob("*.json")) for r in roots if (r / "credentials").is_dir())


@app.get("/api/status")
async def status():
    has_key = bool(os.environ.get("ANTHROPIC_API_KEY") or os.environ.get("ANTHROPIC_AUTH_TOKEN")) or _ant_signed_in()
    return {"version": FORGE_VERSION, "model": agent.MODEL, "credentials": has_key, "local": await agent_local.model_status(),
            "memories": len(memory.all_items()),
            "conversations": len(memory.list_conversations())}


PHASE_OF = {
    "recall": "MEMORY", "remember": "MEMORY",
    "web_search": "RESEARCH", "web_fetch": "RESEARCH", "kicad_lookup": "RESEARCH", "cad_inspect": "RESEARCH",
    "cad_model": "DESIGN", "show_wiring": "DESIGN", "show_chart": "DESIGN", "show_bom": "DESIGN", "pcb_design": "DESIGN",
    "firmware_project": "DESIGN", "fusion": "DESIGN", "sheet_metal": "DESIGN", "cnc_toolpath": "DESIGN",
    "show_spec_sheet": "REPORT",
}
_forest_cache: dict[str, tuple[float, dict]] = {}


def _summarize_conversation(path: Path) -> dict | None:
    """Per-project usage for the 3D forest: tool calls per phase with counts, time spent and result leaves."""
    mtime = path.stat().st_mtime
    hit = _forest_cache.get(str(path))
    if hit and hit[0] == mtime:
        return hit[1]
    try:
        d = json.loads(path.read_text(encoding="utf-8"))
    except (ValueError, OSError):
        return None
    phases: dict[str, dict] = {}
    turns = reasoning = report_chars = 0
    for t in d.get("transcript", []):
        if t.get("role") == "user":
            turns += 1
            continue
        reasoning += 1 if t.get("thinking") else 0
        report_chars += len(t.get("text", ""))
        for tool in t.get("tools", []):
            name = tool.get("name", "?")
            ph = PHASE_OF.get(name, "ANALYZE")
            slot = phases.setdefault(ph, {}).setdefault(name, {"count": 0, "seconds": 0.0, "leaves": 0, "errors": 0})
            slot["count"] += 1
            slot["seconds"] += float(tool.get("s", 0) or 0)
            slot["leaves"] += min(len(tool.get("summary") or []), 9)
            slot["errors"] += 1 if tool.get("error") else 0
    if report_chars:
        phases.setdefault("REPORT", {}).setdefault("synthesis", {"count": 0, "seconds": 0.0, "leaves": 0, "errors": 0})
        phases["REPORT"]["synthesis"].update(count=max(1, turns), leaves=min(9, report_chars // 600))
    out = {"id": d["id"], "title": d.get("title", "project"), "provider": d.get("provider", "claude"),
           "updated": d.get("updated", mtime), "turns": turns, "reasoning": reasoning, "phases": phases}
    _forest_cache[str(path)] = (mtime, out)
    return out


@app.get("/api/forest")
def forest():
    folder = memory.CONV_DIR
    if not folder.exists():
        return []
    items = [x for x in (_summarize_conversation(f) for f in folder.glob("*.json")) if x]
    return sorted(items, key=lambda x: x["updated"])


@app.get("/api/conversations")
def conversations():
    return memory.list_conversations()


@app.get("/api/conversations/{conv_id}")
def conversation(conv_id: str):
    c = memory.load_conversation(conv_id)
    if not c:
        raise HTTPException(404)
    return {"id": c["id"], "title": c["title"], "transcript": c["transcript"]}


@app.delete("/api/conversations/{conv_id}")
def delete_conversation(conv_id: str):
    _convs.pop(conv_id, None)
    return {"deleted": memory.delete_conversation(conv_id)}


@app.get("/api/memory")
def get_memory():
    return memory.all_items()


@app.post("/api/memory")
def add_memory(body: MemoryIn):
    return memory.remember(body.content, body.category, [], body.importance)


@app.delete("/api/memory/{entry_id}")
def del_memory(entry_id: str):
    return {"deleted": memory.forget(entry_id)}


@app.post("/api/feedback")
def feedback(body: FeedbackIn):
    c = memory.load_conversation(body.conv_id)
    title = c["title"] if c else "a design"
    verdict = "liked" if body.rating > 0 else "was unhappy with"
    text = f"User {verdict} the result for '{title}'." + (f" Feedback: {body.note}" if body.note else "")
    e = memory.remember(text, "feedback", ["feedback"], 4 if body.note else 2)
    return {"stored": e["id"]}


MAX_UPLOAD = 100 * 1024 * 1024


@app.post("/api/upload")
async def upload(request: Request, filename: str, name: str = "", material: str = ""):
    """Import the user's own model (raw file body): STEP/STP become full parts, STL is view/measure only."""
    from .cad_import import import_model
    ext = Path(filename).suffix.lower()
    if ext not in (".step", ".stp", ".stl"):
        raise HTTPException(400, "Only .step, .stp and .stl files can be imported (Fusion: File > Export > STEP).")
    body = await request.body()
    if not body:
        raise HTTPException(400, "empty file")
    if len(body) > MAX_UPLOAD:
        raise HTTPException(413, "file larger than 100 MB")
    part = (name or Path(filename).stem).strip() or "imported part"
    tmp_dir = memory.DATA_DIR / "uploads"
    tmp_dir.mkdir(parents=True, exist_ok=True)
    tmp = tmp_dir / (re.sub(r"[^A-Za-z0-9._-]+", "_", Path(filename).stem)[:60] + ext)
    tmp.write_bytes(body)
    try:
        res, visual = await asyncio.to_thread(import_model, tmp, part, material)
    except ValueError as e:
        raise HTTPException(422, str(e))
    finally:
        tmp.unlink(missing_ok=True)
    return {"part": part, "result": res, "visual": visual}


# ------------------------------------------------------------------ boards: flash + serial monitor
class FlashIn(BaseModel):
    project: str
    port: str | None = None


class SendIn(BaseModel):
    port: str
    text: str
    newline: str = "\n"


@app.get("/api/serial/ports")
def serial_ports():
    from . import serialmon
    return serialmon.list_ports()


@app.post("/api/firmware/flash")
async def flash(body: FlashIn, request: Request):
    """Upload a FORGE firmware project to a board; streams PlatformIO's output as server-sent events."""
    from . import serialmon
    try:
        proc = serialmon.flash_process(body.project, body.port)
    except ValueError as e:
        raise HTTPException(400, str(e))

    async def gen():
        loop = asyncio.get_running_loop()
        while True:
            line = await loop.run_in_executor(None, proc.stdout.readline)
            if not line:
                break
            yield f"data: {json.dumps({'type': 'line', 'text': line.rstrip()})}\n\n"
            if await request.is_disconnected():
                proc.kill()
                return
        code = await loop.run_in_executor(None, proc.wait)
        yield f"data: {json.dumps({'type': 'done', 'ok': code == 0, 'code': code})}\n\n"
    return StreamingResponse(gen(), media_type="text/event-stream", headers={"Cache-Control": "no-cache"})


@app.get("/api/serial/monitor")
async def serial_monitor(port: str, request: Request, baud: int = 115200):
    """Stream lines from a board's serial port (server-sent events) until the client disconnects."""
    from . import serialmon
    try:
        ser = await asyncio.to_thread(serialmon.open_port, port, baud)
    except Exception as e:
        raise HTTPException(409, f"cannot open {port}: {e}")

    async def gen():
        buf = b""
        try:
            yield f"data: {json.dumps({'type': 'open', 'port': port, 'baud': baud})}\n\n"
            while not await request.is_disconnected():
                try:
                    chunk = await asyncio.to_thread(ser.read, 512)
                except Exception as e:
                    yield f"data: {json.dumps({'type': 'error', 'text': str(e)})}\n\n"
                    break
                if not chunk:
                    continue
                buf += chunk
                *lines, buf = buf.split(b"\n")
                for ln in lines:
                    yield f"data: {json.dumps({'type': 'line', 'text': ln.decode('utf-8', 'replace').rstrip()})}\n\n"
        finally:
            serialmon.close(port)
    return StreamingResponse(gen(), media_type="text/event-stream", headers={"Cache-Control": "no-cache"})


@app.post("/api/serial/send")
def serial_send(body: SendIn):
    from . import serialmon
    try:
        serialmon.send(body.port, body.text, body.newline)
    except ValueError as e:
        raise HTTPException(409, str(e))
    return {"sent": True}


@app.get("/api/demo")
def demo():
    """Real tool outputs, no API call: lets you preview the visualization bay."""
    from . import tools
    links = [{"length_m": 0.3, "mass_kg": 0.4}, {"length_m": 0.25, "mass_kg": 0.3}, {"length_m": 0.08, "mass_kg": 0.1}]
    calls = [
        ("robot_arm_sizing", {"links": links, "payload_kg": 1.0}),
        ("airfoil_naca4", {"code": "2412", "alpha_deg": 4}),
        ("wing_analysis", {"span_m": 10, "root_chord_m": 5.5, "tip_chord_m": 1.2, "sweep_le_deg": 40, "mass_kg": 15000,
                           "cruise_speed_m_s": 250, "altitude_m": 9000, "thrust_available_N": 120000}),
        ("show_wiring", {"title": "Arm controller", "controller": "ESP32-WROOM-32", "connections": [
            {"from": "GPIO25", "to": "TMC2209 #1 STEP", "signal": "STEP"}, {"from": "GPIO26", "to": "TMC2209 #1 DIR", "signal": "DIR"},
            {"from": "GPIO21", "to": "AS5600 SDA", "signal": "I2C SDA"}, {"from": "GPIO22", "to": "AS5600 SCL", "signal": "I2C SCL"},
            {"from": "GPIO18", "to": "DS5160 servo", "signal": "PWM"}, {"from": "GND", "to": "Common GND", "signal": "GND"},
            {"from": "VIN 5V", "to": "Buck 24V->5V OUT", "signal": "5V"}]}),
        ("cad_model", {"name": "NEMA23 shoulder bracket", "material": "al_6061_t6",
                       "description": "L-bracket holding a NEMA23 stepper: 6 mm 6061 plate, 47.14 mm bolt square, two gussets.",
                       "code": (Path(__file__).parent / "demo_parts" / "nema23_bracket.py").read_text(encoding="utf-8")}),
        ("fea_static", {"part": "NEMA23 shoulder bracket", "material": "al_6061_t6", "fixed_faces": ["<Z"],
                        "loads": [{"faces": "<X", "force_N": [0, 0, -400]}], "safety_factor_target": 2}),
        ("fea_thermal", {"part": "NEMA23 shoulder bracket", "material": "al_6061_t6",
                         "heat_inputs": [{"faces": "<X", "power_W": 8}], "convection_h_W_m2K": 10}),
        ("show_bom", {"title": "Demo BOM", "items": [
            {"part": "NEMA23 stepper 3 Nm", "qty": 1, "spec": "112 mm, 4.2 A", "unit_price": 45, "supplier": "StepperOnline"},
            {"part": "TMC2209 driver", "qty": 3, "spec": "UART, 2 A rms", "unit_price": 6, "supplier": "AliExpress"},
            {"part": "ESP32 DevKitC", "qty": 1, "spec": "WROOM-32", "unit_price": 9, "supplier": "Mouser"}]}),
        ("show_chart", {"title": "Drag polar", "x_label": "CD", "y_label": "CL", "series": [
            {"name": "clean", "points": [[0.02 + 0.12 * (c / 10) ** 2, c / 10] for c in range(-2, 13)]}]}),
    ]
    out = []
    for name, args in calls:
        content, visual, err = tools.run(name, args)
        out.append({"name": name, "input": args, "visual": visual, "summary": tools.summarize(content), "error": err})
    return out


@app.get("/")
def index():
    return FileResponse(STATIC / "index.html")


app.mount("/static", StaticFiles(directory=STATIC), name="static")
(memory.DATA_DIR / "cad").mkdir(parents=True, exist_ok=True)
app.mount("/files/cad", StaticFiles(directory=memory.DATA_DIR / "cad"), name="cad")
for _sub in ("pcb", "firmware", "fusion"):
    (memory.DATA_DIR / _sub).mkdir(parents=True, exist_ok=True)
    app.mount(f"/files/{_sub}", StaticFiles(directory=memory.DATA_DIR / _sub), name=_sub)


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="127.0.0.1", port=int(os.environ.get("FORGE_PORT", 8777)))
