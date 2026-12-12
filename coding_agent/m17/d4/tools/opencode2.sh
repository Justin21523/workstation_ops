#!/usr/bin/env bash
# opencode 2.x side-by-side wrapper (M17 D4). Isolated config/data/state; never touches ~/.config/opencode (1.x) or its data.
set -euo pipefail
O=/mnt/c/ai_tools/opencode2
export OPENCODE_CONFIG_DIR=$O/config
export XDG_CONFIG_HOME=$O/home/xdg_config XDG_DATA_HOME=$O/home/data XDG_STATE_HOME=$O/home/state XDG_CACHE_HOME=$O/home/cache
mkdir -p "$XDG_CONFIG_HOME"
export OPENCODE_DISABLE_AUTOUPDATE=1 OPENCODE_DISABLE_MODELS_FETCH=1 OPENCODE_DISABLE_LSP_DOWNLOAD=true OPENCODE_DISABLE_CLAUDE_CODE=true
export AGENT_START_CWD="$(pwd -P)"; export AGENT_PROJECT_ROOT="$(git rev-parse --show-toplevel 2>/dev/null || pwd -P)"
set -a; . "$HOME/.config/mcp-gateway/env.opencode"; set +a
exec "$O/bin/opencode" "$@"
