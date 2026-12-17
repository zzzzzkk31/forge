"""ForgeBridge: lets FORGE drive Autodesk Fusion.

Runs a small HTTP server on 127.0.0.1 (localhost only, token-protected). Each request is handed to Fusion's
main thread through a custom event, because the Fusion API may only be used from the main thread.
Actions: ping, import_step, info, screenshot, export, run_script.
"""
import json
import math
import os
import threading
import traceback
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import adsk.core
import adsk.fusion

HERE = os.path.dirname(os.path.abspath(__file__))
EVENT_ID = "ForgeBridgeRequest"
app = None
ui = None
_handlers = []
_server = None
_pending = {}


def _config():
    with open(os.path.join(HERE, "config.json"), encoding="utf-8") as f:
        return json.load(f)


def _design():
    product = app.activeProduct
    design = adsk.fusion.Design.cast(product)
    if not design:
        raise RuntimeError("The active document is not a Fusion design.")
    return design


def _bodies(design):
    root = design.rootComponent
    out = []
    for comp in [root] + [o.component for o in root.allOccurrences]:
        for b in comp.bRepBodies:
            p = b.physicalProperties
            out.append({"component": comp.name, "body": b.name, "volume_cm3": round(p.volume, 4),
                        "mass_kg": round(p.mass, 5), "area_cm2": round(p.area, 3)})
    return out


def _handle(req):
    action = req.get("action")
    if action == "ping":
        doc = app.activeDocument
        return {"ok": True, "fusion_version": app.version, "document": doc.name if doc else None}

    if action == "import_step":
        path = req["path"]
        if not os.path.isfile(path):
            raise RuntimeError(f"file not found: {path}")
        if req.get("new_document", True):
            app.documents.add(adsk.core.DocumentTypes.FusionDesignDocumentType)
        design = _design()
        opts = app.importManager.createSTEPImportOptions(path)
        app.importManager.importToTarget(opts, design.rootComponent)
        app.activeViewport.fit()
        return {"ok": True, "imported": os.path.basename(path), "bodies": _bodies(design)}

    if action == "info":
        design = _design()
        root = design.rootComponent
        params = [{"name": p.name, "expression": p.expression, "value": p.value, "unit": p.unit}
                  for p in design.userParameters]
        return {"ok": True, "document": app.activeDocument.name, "components": root.allOccurrences.count + 1,
                "bodies": _bodies(design), "user_parameters": params,
                "timeline_features": design.timeline.count if design.designType == adsk.fusion.DesignTypes.ParametricDesignType else 0}

    if action == "screenshot":
        path = req["path"]
        vp = app.activeViewport
        if req.get("view") in ("iso", "top", "front", "right"):
            cam = vp.camera
            cam.viewOrientation = {"iso": adsk.core.ViewOrientations.IsoTopRightViewOrientation,
                                   "top": adsk.core.ViewOrientations.TopViewOrientation,
                                   "front": adsk.core.ViewOrientations.FrontViewOrientation,
                                   "right": adsk.core.ViewOrientations.RightViewOrientation}[req["view"]]
            cam.isFitView = True
            vp.camera = cam
        vp.fit()
        ok = vp.saveAsImageFile(path, int(req.get("width", 1200)), int(req.get("height", 800)))
        return {"ok": bool(ok), "path": path}

    if action == "export":
        design = _design()
        em = design.exportManager
        fmt, path = req.get("format", "step").lower(), req["path"]
        if fmt == "step":
            opts = em.createSTEPExportOptions(path)
        elif fmt == "stl":
            opts = em.createSTLExportOptions(design.rootComponent, path)
        elif fmt == "f3d":
            opts = em.createFusionArchiveExportOptions(path)
        else:
            raise RuntimeError("format must be step, stl or f3d")
        return {"ok": bool(em.execute(opts)), "path": path}

    if action == "run_script":
        design = _design()
        ns = {"adsk": adsk, "app": app, "design": design, "root": design.rootComponent, "math": math, "result": None}
        exec(compile(req["code"], "forge_fusion_script", "exec"), ns)
        app.activeViewport.fit()
        res = ns.get("result")
        return {"ok": True, "result": res if isinstance(res, (str, int, float, list, dict, type(None))) else str(res),
                "bodies": _bodies(design)}

    raise RuntimeError(f"unknown action {action}")


class _MainThreadHandler(adsk.core.CustomEventHandler):
    def notify(self, args):
        job = _pending.get(args.additionalInfo)
        if not job:
            return
        try:
            job["resp"] = _handle(job["req"])
        except Exception:
            job["resp"] = {"ok": False, "error": traceback.format_exc()[-1500:]}
        finally:
            job["done"].set()


class _HTTP(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _reply(self, code, obj):
        body = json.dumps(obj).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        cfg = _config()
        if self.headers.get("X-Forge-Token") != cfg["token"]:
            return self._reply(403, {"ok": False, "error": "bad token"})
        try:
            req = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}")
        except ValueError:
            return self._reply(400, {"ok": False, "error": "bad json"})
        rid = uuid.uuid4().hex
        job = {"req": req, "done": threading.Event(), "resp": None}
        _pending[rid] = job
        app.fireCustomEvent(EVENT_ID, rid)
        finished = job["done"].wait(timeout=float(req.get("timeout", 180)))
        _pending.pop(rid, None)
        self._reply(200 if finished else 504, job["resp"] if finished else {"ok": False, "error": "Fusion did not respond in time (busy dialog open?)"})


def run(context):
    global app, ui, _server
    try:
        app = adsk.core.Application.get()
        ui = app.userInterface
        try:
            app.unregisterCustomEvent(EVENT_ID)
        except Exception:
            pass
        event = app.registerCustomEvent(EVENT_ID)
        h = _MainThreadHandler()
        event.add(h)
        _handlers.append(h)
        port = int(_config().get("port", 8790))
        _server = ThreadingHTTPServer(("127.0.0.1", port), _HTTP)
        threading.Thread(target=_server.serve_forever, daemon=True).start()
    except Exception:
        if ui:
            ui.messageBox("ForgeBridge failed to start:\n" + traceback.format_exc())


def stop(context):
    global _server
    try:
        if _server:
            _server.shutdown()
            _server.server_close()
            _server = None
        app.unregisterCustomEvent(EVENT_ID)
    except Exception:
        pass
