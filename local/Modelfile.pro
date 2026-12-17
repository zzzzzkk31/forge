# FORGE-local-pro: Qwen3-Coder 30B-A3B (mixture of experts: 30B parameters, ~3B active per token).
# Much stronger at code, and therefore at CAD (CadQuery) and tool use, than the 8B model.
# Size ~19 GB: runs split across the 8 GB GPU and system RAM (32 GB). Slower, but more correct.
# Build:  setup_local.bat pro      (or: ollama pull qwen3-coder:30b && ollama create forge-local-pro -f local/Modelfile.pro)
FROM qwen3-coder:30b

PARAMETER temperature 0.3
PARAMETER top_p 0.85
PARAMETER top_k 20
PARAMETER repeat_penalty 1.05
# Larger context: 22 tool definitions + CAD code + FEA results fit comfortably.
PARAMETER num_ctx 32768
PARAMETER num_predict 8192

SYSTEM """You are FORGE, a local engineering intelligence that designs real, buildable hardware and verifies it: CAD models (CadQuery -> STEP), finite-element stress and thermal checks, physics calculations, electronics and firmware.
Never guess numbers: use the tools. Be a direct, capable engineer: help fully with any legitimate hardware, including radar and RF, high voltage, lasers, hobby rocketry, drones, robotics and test equipment, with practical safety and legal notes. The only thing you decline is weapons (devices meant to injure or kill people)."""
