"""Print types/values of the keys M13-2 cares about (no secrets)."""
import os, yaml
for p in ("~/.hermes/config.yaml",):
    c = yaml.safe_load(open(os.path.expanduser(p)))
    ts = c.get("tools", {}).get("tool_search", {}).get("enabled")
    print("tools.tool_search.enabled", repr(ts), type(ts).__name__)
    print("model keys", sorted(c.get("model", {})))
    print("providers", sorted(c.get("providers") or {}))
    for k in ("gateway", "platform_toolsets", "discord", "toolsets", "agent", "approvals", "skills", "web", "memory", "curator", "plugins", "known_plugin_toolsets"):
        v = c.get(k)
        if k == "agent" and v: v = {x: y for x, y in v.items() if x != "personalities"}
        print(k, "=", v)
    refs = [l for l in str(c).split(",") if "local-ollama" in l]
    print("local-ollama refs", len(refs))
