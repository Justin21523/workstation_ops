"""Writes the OpenClaw config (no secrets in it) and the Playwright launch config. usage: make_config.py <outdir>"""
import json, os, re, sys
out = sys.argv[1]
owner = re.search(r"(?m)^\s*approvers:\s*\n\s*-\s*[\"']?(\d{15,22})", open("/home/justin/.hermes/config.yaml").read()).group(1)
APP = "/mnt/c/ai_tools/agent/openclaw"
PW = "/mnt/c/ai_tools/agent/playwright"
reply_hint = ("This is a server channel: start every reply with the tag [[reply_to_current]] so it is attached to the "
              "asker's message. Answer in Traditional Chinese (Taiwan) unless asked otherwise.")
config = {
    "gateway": {"mode": "local", "bind": "loopback", "port": 18789, "auth": {"mode": "token"}},
    "models": {"providers": {"local": {"baseUrl": "http://127.0.0.1:8080/v1", "api": "openai-completions", "apiKey": "local-no-key",
                                       "models": [{"id": "qwen-local", "name": "qwen-local", "input": ["text", "image"],
                                                   "contextWindow": 131072, "maxTokens": 16384, "reasoning": True}]}}},
    "agents": {"defaults": {"model": {"primary": "local/qwen-local"}, "workspace": "/work/openclaw/workspace",
                            "sandbox": {"mode": "off"}, "skipBootstrap": True}},
    "tools": {"exec": {"host": "gateway", "security": "full", "ask": "off"}, "elevated": {"enabled": False}},
    "commands": {"native": True, "nativeSkills": "auto", "ownerAllowFrom": [f"discord:{owner}"]},
    "channels": {"discord": {
        "enabled": True, "token": {"source": "env", "provider": "default", "id": "DISCORD_BOT_TOKEN"},
        "dmPolicy": "allowlist", "allowFrom": [owner], "groupPolicy": "allowlist", "replyToMode": "off",
        "guilds": {"*": {"users": [owner], "requireMention": True,
                         "channels": {"*": {"enabled": True, "requireMention": True, "autoThread": False, "systemPrompt": reply_hint}}}}}},
    "skills": {"load": {"extraDirs": ["/skills_trusted", "/work/staging_skills"]}, "limits": {"maxSkillsPromptChars": 12000},
               "install": {"nodeManager": "npm"}},
    "browser": {"enabled": False},
    "mcp": {"servers": {"pw": {"command": f"{PW}/node/bin/node",
                               "args": [f"{PW}/node_modules/@playwright/mcp/cli.js", "--browser", "chromium", "--headless", "--isolated",
                                        "--no-sandbox", "--config", "/work/openclaw/pw-config.json", "--output-dir", "/work/openclaw/web"],
                               "env": {"PLAYWRIGHT_BROWSERS_PATH": f"{PW}/browsers"}}}},
    "discovery": {"mdns": {"mode": "off"}},
    "logging": {"file": "/work/openclaw/logs/openclaw.log"},
    "update": {"checkOnStart": False},
    "telemetry": {"enabled": False},
}
pw = {"browser": {"launchOptions": {"args": ["--no-sandbox", "--disable-setuid-sandbox", "--disable-dev-shm-usage"]}}}
os.makedirs(out, exist_ok=True)
for name, data in (("openclaw.json", config), ("pw-config.json", pw)):
    with open(os.path.join(out, name), "w") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)
    os.chmod(os.path.join(out, name), 0o660)
print("written", out)
