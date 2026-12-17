@echo off
rem Builds the modded local FORGE model.
rem   setup_local.bat        -> forge-local      (Qwen3 8B, ~5 GB, fast, weaker)
rem   setup_local.bat pro    -> forge-local-pro  (Qwen3-Coder 30B, ~19 GB, slower, much better at CAD/code)
rem FORGE automatically uses forge-local-pro when it is installed.
cd /d "%~dp0"
where ollama >nul 2>nul || (echo Install Ollama first: https://ollama.com/download & pause & exit /b 1)
if /i "%1"=="pro" (
  ollama pull qwen3-coder:30b
  ollama create forge-local-pro -f local\Modelfile.pro
) else (
  ollama pull qwen3:8b
  ollama create forge-local -f local\Modelfile
)
echo.
echo Done. Start FORGE with run.bat and switch ENGINE to LOCAL.
pause
