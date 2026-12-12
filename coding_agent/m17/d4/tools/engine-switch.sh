#!/usr/bin/env bash
# engine-switch <fast|iq3s|q6|status>  : guarded wrapper around ai-llm (M17 D4).
# Refuses to switch while H3 / ComfyUI / the GPU lease is busy, and says why.  Same-engine requests are a no-op.
set -uo pipefail
want=${1:-status}
cur=$(ai-llm status 2>/dev/null | sed -n 's/^active profile: \([a-z0-9-]*\).*/\1/p' | head -1)
[ "$want" = status ] && { echo "engine: ${cur:-unknown}"; exit 0; }
case "$want" in fast|iq3s|q6) ;; *) echo "engine-switch: unknown engine '$want' (fast|iq3s|q6)" >&2; exit 2;; esac
[ "$want" = "$cur" ] && { echo "engine already $cur"; exit 0; }
why=()
st=$(gpu-lease status 2>&1)
echo "$st" | grep -q -E '^  leases: none' || why+=("gpu-lease has an active lease: $(echo "$st" | grep '^  leases:' | head -1)")
echo "$st" | grep -q -E '^  waiting: none' || why+=("gpu-lease has waiting requests")
echo "$st" | grep -q -E 'ComfyUI /queue: idle' || why+=("ComfyUI queue is not idle (H3 render in progress)")
if [ "$want" = q6 ]; then   # q6 needs the 5080 box quiet: refuse while h3-studio is active
  systemctl is-active --quiet h3-studio.service && why+=("q6 is exclusive and h3-studio.service is active")
fi
if [ ${#why[@]} -gt 0 ]; then echo "engine-switch REFUSED ($cur -> $want):"; printf '  - %s\n' "${why[@]}"; exit 3; fi
echo "engine-switch: $cur -> $want"; ai-llm "$want"
