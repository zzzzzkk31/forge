"""FORGE desktop application.

Starts the FORGE server invisibly, opens it in its own app window (Microsoft Edge app mode: no tabs, no address
bar, own taskbar entry and icon) and stops the server when the window is closed. Start it with pythonw (no console),
or through the Desktop / Start Menu shortcut made by install_app.bat.
"""
import os
import shutil
import socket
import subprocess
import sys
import threading
import time
import webbrowser
from pathlib import Path

HERE = Path(__file__).resolve().parent
os.chdir(HERE)
sys.path.insert(0, str(HERE))

# optional API key from .env (otherwise the `ant auth login` sign-in is used)
env_file = HERE / ".env"
if env_file.exists():
    for line in env_file.read_text(encoding="utf-8").splitlines():
        if "=" in line and not line.strip().startswith("#"):
            k, v = line.split("=", 1)
            os.environ.setdefault(k.strip(), v.strip())

LOG = HERE / "data" / "forge_app.log"
LOG.parent.mkdir(parents=True, exist_ok=True)
if sys.executable.lower().endswith("pythonw.exe"):          # no console: keep a log instead
    sys.stdout = sys.stderr = open(LOG, "a", encoding="utf-8", buffering=1)


def free_port(preferred=8777):
    for port in [preferred, *range(8781, 8800)]:
        with socket.socket() as s:
            try:
                s.bind(("127.0.0.1", port))
                return port
            except OSError:
                continue
    return 0


def find_edge():
    for p in [os.environ.get("ProgramFiles(x86)", "") + r"\Microsoft\Edge\Application\msedge.exe",
              os.environ.get("ProgramFiles", "") + r"\Microsoft\Edge\Application\msedge.exe",
              shutil.which("msedge") or ""]:
        if p and Path(p).exists():
            return p
    return None


def main():
    import uvicorn
    from app.server import app

    port = free_port()
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    threading.Thread(target=server.run, daemon=True).start()
    for _ in range(300):                                     # wait until the server answers (max 30 s)
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=0.2):
                break
        except OSError:
            time.sleep(0.1)
    url = f"http://127.0.0.1:{port}/"
    if os.environ.get("FORGE_APP_SMOKE"):                    # test hook: report and stop without opening a window
        import urllib.request
        print("SMOKE", port, urllib.request.urlopen(url + "api/status", timeout=10).read().decode()[:120], find_edge())
        server.should_exit = True
        return
    edge = find_edge()
    if edge:
        profile = HERE / "data" / "app_window"
        proc = subprocess.Popen([edge, f"--app={url}", f"--user-data-dir={profile}", "--window-size=1600,980",
                                 "--no-first-run", "--no-default-browser-check", "--disable-features=Translate",
                                 "--force-device-scale-factor=1"])
        proc.wait()                                          # the window was closed
    else:                                                    # no Edge: use the default browser, stop on Ctrl+C
        webbrowser.open(url)
        try:
            while True:
                time.sleep(1)
        except KeyboardInterrupt:
            pass
    server.should_exit = True
    time.sleep(0.5)


if __name__ == "__main__":
    main()
