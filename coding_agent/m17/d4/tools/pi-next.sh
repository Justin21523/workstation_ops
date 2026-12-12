#!/usr/bin/env bash
# B1: mcp-gateway Bearer token for this client only (env file chmod 600; token never in configs)
[ -r "$HOME/.config/mcp-gateway/env.pi_local" ] && { set -a; . "$HOME/.config/mcp-gateway/env.pi_local"; set +a; }
# pi-next: Pi coding agent (@earendil-works/pi-coding-agent) against the local ai-llm endpoint
# (127.0.0.1:8080, model qwen-local) via provider "ai-llm-local" in ~/.pi/agent/models.json.
# Non-interactive: pi-local -p "<task>".
set -uo pipefail
BASE="http://127.0.0.1:8082"
code=$(curl -s -o /dev/null -m 5 -w '%{http_code}' "$BASE/v1/models")
if [ "$code" != "200" ]; then
  echo "pi-next: $BASE/v1/models is not reachable (HTTP $code). 先執行 ai-llm fast" >&2
  exit 1
fi
PI_NODE=/home/justin/.nvm/versions/node/v24.18.0/bin/node
PI_CLI=/mnt/c/ai_tools/pi-next/node_modules/@earendil-works/pi-coding-agent/dist/bundle/cli.js
PROVIDER=ai-llm-local
# AI_LLM_PROXY=1: provider ai-llm-proxy (127.0.0.1:8090 measuring proxy -> 8080); default unchanged.
if [ "${AI_LLM_PROXY:-}" = "1" ]; then
  pcode=$(curl -s -o /dev/null -m 5 -w '%{http_code}' "http://127.0.0.1:8090/v1/models")
  [ "$pcode" = "200" ] || { echo "pi-next: AI_LLM_PROXY=1 but 127.0.0.1:8090 is not reachable (HTTP $pcode); systemctl --user start ai-llm-proxy" >&2; exit 1; }
  PROVIDER=ai-llm-proxy
fi
# M15S2B2: default thinking level medium (sent as chat_template_kwargs.reasoning_effort=medium, see models.json);
# a caller's own --thinking wins.
THINK=(--thinking medium)
for a in "$@"; do case "$a" in --thinking|--thinking=*) THINK=() ;; esac; done
# B1b: MCP profile (coding = knowledge | interactive = knowledge + web-read | desktop = + desktop (C1: kwin-mcp inside the agent-exec sandbox, via the gateway)); default interactive.
# pi reads mcp.json from its agent dir, so each profile gets its own agent dir (shared files are symlinks to ~/.pi/agent);
# ~/.pi/agent itself is not modified.
PROFILE="${MCP_PROFILE:-interactive}"
PFILE="/mnt/c/ai_tools/mcp-gateway/profiles/pi-local.$PROFILE.json"
[ -r "$PFILE" ] || { echo "pi-next: unknown MCP_PROFILE=$PROFILE (coding|interactive|desktop|create|game|real)" >&2; exit 1; }
PDIR="/mnt/c/ai_tools/agent-state/pi-next/$PROFILE"
if [ ! -d "$PDIR" ]; then
  mkdir -p "$PDIR"
  for f in AGENTS.md auth.json models.json settings.json sessions; do [ -e "$HOME/.pi/agent/$f" ] && ln -s "$HOME/.pi/agent/$f" "$PDIR/$f"; done
fi
cp -f "$PFILE" "$PDIR/mcp.json"
export PI_CODING_AGENT_DIR="$PDIR"
RTOOLS=()
# C3: real and full drive the REAL desktop; the gate (hard blocks + L3 payment/credential) lives in /etc/agent-guard/policy.json. No tool limits here any more.
if [ "$PROFILE" = "real" ] || [ "$PROFILE" = "full" ]; then
  [ "${REAL_DESKTOP_ACK:-}" = "1" ] || { echo "pi-next: profile $PROFILE drives the REAL desktop: use code-run --profile $PROFILE --i-know-real-desktop" >&2; exit 1; }
fi
exec "$PI_NODE" "$PI_CLI" --provider "$PROVIDER" --model qwen-local "${THINK[@]}" "${RTOOLS[@]}" "$@"
