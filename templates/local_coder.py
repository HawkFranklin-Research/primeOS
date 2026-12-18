"""Run OpenCode against an explicit local Ollama endpoint without cloud fallback."""

import json
import os
import sys
from pathlib import Path

model = sys.argv[1]
endpoint = os.environ.get("PRIME_ENDPOINT", "http://127.0.0.1:11434")
os.environ["OPENCODE_DISABLE_MODELS_FETCH"] = "1"
os.environ["OPENCODE_CONFIG_CONTENT"] = json.dumps(
    {
        "enabled_providers": ["ollama"],
        "model": "ollama/" + model,
        "provider": {
            "ollama": {
                "npm": "@ai-sdk/openai-compatible",
                "name": "Local Ollama",
                "options": {"baseURL": endpoint + "/v1"},
                "models": {model: {"name": model, "tool_call": True}},
            }
        },
    }
)
binary = Path(__file__).resolve().parent / "bin/opencode"
if not binary.exists():
    binary = Path("/usr/local/bin/opencode")
os.execv(binary, [str(binary), "--standalone", *sys.argv[2:]])
