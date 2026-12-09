#!/usr/bin/env bash
# B1: mcp-gateway Bearer token for this client only (env file chmod 600; token never in configs)
[ -r "$HOME/.config/mcp-gateway/env.claude_local" ] && { set -a; . "$HOME/.config/mcp-gateway/env.claude_local"; set +a; }
# claude-local: run Claude Code against the local ai-llm endpoint (127.0.0.1:8080, model qwen-local).
# Everything is exported only into this process; ~/.claude/settings.json and the cloud login are not touched.
set -uo pipefail

BASE="http://127.0.0.1:8080"
code=$(curl -s -o /dev/null -m 5 -w '%{http_code}' "$BASE/v1/models")
if [ "$code" != "200" ]; then
  echo "claude-local: $BASE/v1/models is not reachable (HTTP $code). 先執行 ai-llm fast" >&2
  exit 1
fi

# AI_LLM_PROXY=1: go through the measuring proxy ai-llm-proxy (127.0.0.1:8090 -> 8080); default unchanged.
if [ "${AI_LLM_PROXY:-}" = "1" ]; then
  pcode=$(curl -s -o /dev/null -m 5 -w '%{http_code}' "http://127.0.0.1:8090/v1/models")
  [ "$pcode" = "200" ] || { echo "claude-local: AI_LLM_PROXY=1 but 127.0.0.1:8090 is not reachable (HTTP $pcode); systemctl --user start ai-llm-proxy" >&2; exit 1; }
  export ANTHROPIC_BASE_URL="http://127.0.0.1:8090"
else
  export ANTHROPIC_BASE_URL="$BASE"
fi
export ANTHROPIC_AUTH_TOKEN=dummy
export ANTHROPIC_MODEL=qwen-local
export ANTHROPIC_DEFAULT_HAIKU_MODEL=qwen-local
export ANTHROPIC_DEFAULT_SONNET_MODEL=qwen-local
export ANTHROPIC_DEFAULT_OPUS_MODEL=qwen-local
export CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC=1
# A2a fix: tell Claude Code the real context window of the running backend (it assumes 1M tokens for unknown model ids).
# llama.cpp: /props default_generation_settings.n_ctx; vLLM (fast/fast-mx): /v1/models data[0].max_model_len; neither -> 131072.
CTX_SRC=props
CTX=$(curl -s -m 3 "$BASE/props" | python3 -c 'import sys,json;print(int(json.load(sys.stdin)["default_generation_settings"]["n_ctx"]))' 2>/dev/null)
if [ -z "$CTX" ]; then
  CTX_SRC=v1_models.max_model_len
  CTX=$(curl -s -m 3 "$BASE/v1/models" | python3 -c 'import sys,json;print(int(json.load(sys.stdin)["data"][0]["max_model_len"]))' 2>/dev/null)
fi
if [ -z "$CTX" ]; then CTX_SRC=fallback; CTX=131072; fi
export CLAUDE_CODE_MAX_CONTEXT_TOKENS="${CLAUDE_CODE_MAX_CONTEXT_TOKENS:-$CTX}"
echo "claude-local: CLAUDE_CODE_MAX_CONTEXT_TOKENS=$CLAUDE_CODE_MAX_CONTEXT_TOKENS (source: $CTX_SRC)" >&2
# A2a: isolated config dir (shared AGENTS.md as CLAUDE.md + shared skills); the paid Claude Code ~/.claude is not read or touched.
export CLAUDE_CONFIG_DIR="${CLAUDE_LOCAL_CONFIG_DIR:-/mnt/c/ai_tools/agent-state/claude-local}"
# vllm-radiance (fast) rejects Claude Code's default effort "high" with HTTP 500
# ("Supported types are xhigh, medium, and low"); medium is accepted. Override by setting it before calling.
export CLAUDE_CODE_EFFORT_LEVEL="${CLAUDE_CODE_EFFORT_LEVEL:-medium}"
# The auto permission mode's safety check cannot run against a local endpoint (every Bash call is refused),
# so default to the normal permission mode unless the caller chose one.
# M7P1B: kwin-mcp (isolated virtual KWin desktop, audited wrapper) for claude-local only - the global ~/.claude.json
# is not touched, so cloud Claude Code sessions do not get it.  CLAUDE_LOCAL_NO_KWIN=1 leaves it out.
# B1b: MCP profile (coding = knowledge | interactive = knowledge + web-read | desktop = + kwin). Default interactive;
# code-run sets MCP_PROFILE=coding. Per-run --mcp-config file; the global config is untouched.
PROFILE="${MCP_PROFILE:-interactive}"
[ "${CLAUDE_LOCAL_NO_KWIN:-}" = "1" ] && [ "$PROFILE" = "desktop" ] && PROFILE=interactive
PFILE="/mnt/c/ai_tools/mcp-gateway/profiles/claude-local.$PROFILE.json"
[ -r "$PFILE" ] || { echo "claude-local: unknown MCP_PROFILE=$PROFILE (coding|interactive|desktop|create)" >&2; exit 1; }
MCP=(--strict-mcp-config --mcp-config "$PFILE")
case " $* " in
  *" --permission-mode"*|*" --dangerously-skip-permissions "*) exec claude "${MCP[@]}" "$@" ;;
  *) exec claude --permission-mode default "${MCP[@]}" "$@" ;;
esac
