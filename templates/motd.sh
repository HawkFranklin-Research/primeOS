#!/usr/bin/env bash
# Dynamic login banner for Hawk-OS Portable Extended Coder

HOST=$(hostname)
KERNEL=$(uname -r)
IP_ADDR=$(hostname -I 2>/dev/null | awk '{print $1}')
GPU=$(lspci 2>/dev/null | grep -iE 'vga|3d|display' | head -n 1 | sed 's/.*: //')
OLLAMA_STATE=$(systemctl is-active ollama 2>/dev/null || echo "inactive")

cat << EOF
====================================================================
  HAWK-OS 26.04 LTS — Portable Extended Coder  [${HOST}]
====================================================================
  Kernel  : ${KERNEL}
  IP      : ${IP_ADDR:-offline (run 'nmtui' to connect Wi-Fi)}
  GPU     : ${GPU:-unknown}
  Ollama  : ${OLLAMA_STATE} (http://127.0.0.1:11434)
--------------------------------------------------------------------
  Quick commands:
    opencode          Launch OpenCode CLI (dev branch, /opt/opencode)
    ollama pull ...   Download a local coding model on this host
    rea --help        REA MCP & CLI (/opt/rea)
    colab --help      Google Colab CLI (uv tool)
    conda --version   Miniconda Python (/opt/miniconda3)
    nmtui             Connect to Wi-Fi on any laptop
====================================================================
EOF
