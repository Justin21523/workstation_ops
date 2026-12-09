#!/usr/bin/env bash
# B1: mcp-gateway Bearer token for this client only (env file chmod 600; token never in configs)
[ -r "$HOME/.config/mcp-gateway/env.omp_local" ] && { set -a; . "$HOME/.config/mcp-gateway/env.omp_local"; set +a; }
# omp-local: oh-my-pi (omp) coding agent against the local ai-llm endpoint (127.0.0.1:8080, model qwen-local).
# Own agent dir /mnt/c/ai_tools/omp/agent (models.yml, lsp.yml, AGENTS.md -> /mnt/c/ai_tools/agents/AGENTS.md); nothing in ~/.pi or ~/.claude is touched.
# Runtime: bun (npm package, pinned) installed under /mnt/c/ai_tools/omp.  Non-interactive: omp-local -p "<task>".
set -uo pipefail
BASE="http://127.0.0.1:8080"
code=$(curl -s -o /dev/null -m 5 -w '%{http_code}' "$BASE/v1/models")
if [ "$code" != "200" ]; then
  echo "omp-local: $BASE/v1/models is not reachable (HTTP $code). 先執行 ai-llm fast" >&2
  exit 1
fi
OMP_HOME=/mnt/c/ai_tools/omp
export PI_CODING_AGENT_DIR="$OMP_HOME/agent"
# omp -p waits for EOF on a non-TTY stdin; close it unless the caller wants to pipe a prompt (OMP_LOCAL_ALLOW_STDIN=1)
if [ ! -t 0 ] && [ -z "${OMP_LOCAL_ALLOW_STDIN:-}" ]; then exec < /dev/null; fi
# B1b: MCP profile via --only-mcp (coding = knowledge | interactive = knowledge,web-read | desktop = + kwin); default interactive.
case "${MCP_PROFILE:-interactive}" in
  coding) ONLY=knowledge ;; interactive) ONLY=knowledge,web-read ;; desktop) ONLY=knowledge,web-read,kwin ;;
  create) ONLY=knowledge,create ;;
  *) echo "omp-local: unknown MCP_PROFILE=$MCP_PROFILE (coding|interactive|desktop|create)" >&2; exit 1 ;;
esac
THINK=(--thinking medium)
for a in "$@"; do case "$a" in --thinking|--thinking=*) THINK=() ;; esac; done
exec "$OMP_HOME/node_modules/.bin/bun" "$OMP_HOME/node_modules/@oh-my-pi/pi-coding-agent/dist/cli.js" --model ai-llm-local/qwen-local --only-mcp "$ONLY" "${THINK[@]}" "$@"
