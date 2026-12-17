@echo off
cd /d "%~dp0"
rem Optional: a .env file with ANTHROPIC_API_KEY=sk-ant-...  (otherwise your `ant auth login` sign-in is used)
if "%ANTHROPIC_API_KEY%"=="" (
  if exist .env (for /f "usebackq tokens=1,* delims==" %%a in (".env") do set "%%a=%%b")
)
pip install -q -r requirements.txt
start "" http://127.0.0.1:8777
python -m app.server
