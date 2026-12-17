"""FORGE <-> Autodesk Fusion bridge (client side). The ForgeBridge add-in runs inside Fusion."""
from __future__ import annotations

import ast
import json
import os
import secrets
import shutil
import time
from pathlib import Path

import httpx

from .cad import CAD_DIR, _slug
from .memory import DATA_DIR

ADDIN_SRC = Path(__file__).resolve().parent.parent / "fusion" / "ForgeBridge"
ADDIN_DST = Path(os.environ.get("APPDATA", "")) / "Autodesk" / "Autodesk Fusion 360" / "API" / "AddIns" / "ForgeBridge"
FUSION_OUT = DATA_DIR / "fusion"
PORT = 8790


def fusion_exe() -> str | None:
    """Fusion's own executable, or None when it is not installed.

    The AddIns folder is not evidence: it survives an uninstall, so checking for
    it reports a Fusion that is not there. Fusion installs per-user under
    webdeploy, and the product has shipped as Fusion360.exe, FusionLauncher.exe
    and Fusion.exe, so match the family.
    """
    root = Path(os.environ.get("LOCALAPPDATA", "")) / "Autodesk" / "webdeploy" / "production"
    for exe in sorted(root.glob("*/Fusion*.exe"), reverse=True):
        return str(exe)
    return shutil.which("Fusion360") or shutil.which("Fusion")


def install_addin() -> dict:
    """Copy the add-in into Fusion's AddIns folder with a fresh token (idempotent, keeps an existing token)."""
    if not fusion_exe():
        raise ValueError(r"Autodesk Fusion does not seem to be installed (no Fusion executable under "
                         r"%LOCALAPPDATA%\Autodesk\webdeploy\production). If you just installed it, open "
                         r"Fusion once so it finishes unpacking.")
    ADDIN_DST.mkdir(parents=True, exist_ok=True)
    cfg_path = ADDIN_DST / "config.json"
    token = json.loads(cfg_path.read_text())["token"] if cfg_path.exists() else secrets.token_urlsafe(24)
    for f in ADDIN_SRC.iterdir():
        if f.is_file():
            shutil.copy2(f, ADDIN_DST / f.name)
    cfg_path.write_text(json.dumps({"token": token, "port": PORT}), encoding="utf-8")
    return {"installed_to": str(ADDIN_DST)}


def _token() -> str:
    cfg = ADDIN_DST / "config.json"
    if not cfg.exists():
        install_addin()
    return json.loads(cfg.read_text())["token"]


def _call(payload: dict, timeout: float = 200) -> dict:
    try:
        r = httpx.post(f"http://127.0.0.1:{PORT}/", json=payload, headers={"X-Forge-Token": _token()}, timeout=timeout)
    except httpx.ConnectError:
        raise ValueError("Fusion is not reachable. Open Autodesk Fusion; the ForgeBridge add-in starts automatically "
                         "(first time: Utilities > Add-Ins > Scripts and Add-Ins > Add-Ins > ForgeBridge > Run, tick 'Run on Startup').")
    data = r.json()
    if not data.get("ok", False):
        raise ValueError(f"Fusion: {data.get('error', 'unknown error')}")
    return data


ALLOWED_SCRIPT_IMPORTS = {"adsk", "math"}
BLOCKED = {"open", "exec", "eval", "compile", "__import__", "globals", "locals", "vars", "input", "breakpoint",
           "getattr", "setattr", "delattr", "os", "sys", "subprocess", "shutil", "socket", "pathlib", "importlib", "builtins"}


def _check_script(code: str) -> None:
    tree = ast.parse(code)
    for node in ast.walk(tree):
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            mods = [a.name.split(".")[0] for a in node.names] if isinstance(node, ast.Import) else [(node.module or "").split(".")[0]]
            if any(m not in ALLOWED_SCRIPT_IMPORTS for m in mods):
                raise ValueError("Fusion scripts may only import adsk.core / adsk.fusion and math")
        if isinstance(node, ast.Name) and node.id in BLOCKED:
            raise ValueError(f"'{node.id}' is not allowed in Fusion scripts")
        if isinstance(node, ast.Attribute) and node.attr.startswith("__"):
            raise ValueError("dunder access is not allowed in Fusion scripts")


def _part_file(part: str) -> Path:
    slug = _slug(part)
    for p in (CAD_DIR / slug / f"{slug}.step", DATA_DIR / "pcb" / slug / f"{slug}.step"):
        if p.exists():
            return p
    raise ValueError(f"No STEP for '{part}'. Build it with cad_model or pcb_design first.")


def fusion(action: str, part: str = "", code: str = "", format: str = "step", view: str = "iso",
           new_document: bool = True) -> tuple[dict, dict | None]:
    """Drive Autodesk Fusion through the ForgeBridge add-in."""
    FUSION_OUT.mkdir(parents=True, exist_ok=True)
    if action == "status":
        return _call({"action": "ping"}, timeout=10), None
    if action == "import_part":
        step = _part_file(part)
        res = _call({"action": "import_step", "path": str(step), "new_document": new_document})
        shot = FUSION_OUT / f"{_slug(part)}_{int(time.time())}.png"
        try:
            _call({"action": "screenshot", "path": str(shot), "view": view})
        except ValueError:
            shot = None
        vis = {"kind": "image", "title": f"Fusion · {part}", "src": f"/files/fusion/{shot.name}"} if shot and shot.exists() else None
        return res, vis
    if action == "info":
        return _call({"action": "info"}), None
    if action == "screenshot":
        shot = FUSION_OUT / f"view_{int(time.time())}.png"
        _call({"action": "screenshot", "path": str(shot), "view": view})
        return {"saved": str(shot)}, {"kind": "image", "title": "Fusion viewport", "src": f"/files/fusion/{shot.name}"}
    if action == "export":
        slug = _slug(part or "fusion_export")
        out = FUSION_OUT / f"{slug}.{format}"
        res = _call({"action": "export", "format": format, "path": str(out)})
        return {**res, "file": f"data/fusion/{out.name}"}, None
    if action == "export_to_forge":
        # pull the design that is open in Fusion into FORGE as a part (STEP), then inspect it
        from .cad_import import import_model
        name = part or "fusion_design"
        slug = _slug(name)
        folder = CAD_DIR / slug
        folder.mkdir(parents=True, exist_ok=True)
        _call({"action": "export", "format": "step", "path": str(folder / f"{slug}.step")})
        res, vis = import_model(folder / f"{slug}.step", name)
        res["source"] = "exported from the active Autodesk Fusion design"
        vis["description"] = "Pulled from Autodesk Fusion"
        return res, vis
    if action == "run_script":
        if not code.strip():
            raise ValueError("code is required")
        _check_script(code)
        res = _call({"action": "run_script", "code": code}, timeout=300)
        shot = FUSION_OUT / f"script_{int(time.time())}.png"
        try:
            _call({"action": "screenshot", "path": str(shot), "view": view})
            vis = {"kind": "image", "title": "Fusion · script result", "src": f"/files/fusion/{shot.name}"}
        except ValueError:
            vis = None
        return res, vis
    raise ValueError("action must be status, import_part, export_to_forge, info, screenshot, export or run_script")
