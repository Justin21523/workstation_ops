#!/usr/bin/env bash
# B1b: mcp-gateway Bearer token for this client only (env file chmod 600; token never in configs)
[ -r "$HOME/.config/mcp-gateway/env.hermes_local" ] && { set -a; . "$HOME/.config/mcp-gateway/env.hermes_local"; set +a; }
# hermes-local: Hermes Agent against the local ai-llm endpoint (127.0.0.1:8080, model qwen-local).
# Uses the separate Hermes profile "ailocal" (~/.hermes/profiles/ailocal/config.yaml), so the default
# ~/.hermes/config.yaml is not touched. Non-interactive: hermes-local -z "<task>".
set -uo pipefail
BASE="http://127.0.0.1:8080"
code=$(curl -s -o /dev/null -m 5 -w '%{http_code}' "$BASE/v1/models")
if [ "$code" != "200" ]; then
  echo "hermes-local: $BASE/v1/models is not reachable (HTTP $code). 先執行 ai-llm fast" >&2
  exit 1
fi
PROVIDER=ai-llm-local
# AI_LLM_PROXY=1: provider ai-llm-proxy (127.0.0.1:8090 measuring proxy -> 8080); default unchanged.
if [ "${AI_LLM_PROXY:-}" = "1" ]; then
  pcode=$(curl -s -o /dev/null -m 5 -w '%{http_code}' "http://127.0.0.1:8090/v1/models")
  [ "$pcode" = "200" ] || { echo "hermes-local: AI_LLM_PROXY=1 but 127.0.0.1:8090 is not reachable (HTTP $pcode); systemctl --user start ai-llm-proxy" >&2; exit 1; }
  PROVIDER=ai-llm-proxy
fi
# B1b: MCP profile via -t (MCP server names work as toolsets). coding = minimal built-ins + knowledge;
# interactive (default) = the profile's usual built-ins + knowledge + web-read; desktop = + kwin. A caller's own -t/--toolsets wins.
BASE="web,browser,terminal,file,code_execution,vision,image_gen,tts,skills,todo,memory,session_search,connections,clarify,delegation,cronjob,computer_use,mobile_device"
case "${MCP_PROFILE:-interactive}" in
  coding) TS="terminal,file,code_execution,skills,todo,memory,knowledge" ;;
  interactive) TS="$BASE,knowledge,web-read" ;;
  desktop) TS="$BASE,knowledge,web-read,kwin" ;;
  create) TS="terminal,file,code_execution,skills,todo,memory,knowledge,create" ;;
  *) echo "hermes-local: unknown MCP_PROFILE=$MCP_PROFILE (coding|interactive|desktop|create)" >&2; exit 1 ;;
esac
TSARG=(-t "$TS")
for a in "$@"; do case "$a" in -t|--toolsets|--toolsets=*|-t=*) TSARG=() ;; esac; done
exec /home/justin/.local/bin/hermes -p ailocal "${TSARG[@]}" --provider "$PROVIDER" -m qwen-local "$@"
