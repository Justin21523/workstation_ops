"""The real Discord renderer: with our summaries the preview is never cut, so Allow Once stays available."""
import os, json
os.environ["HERMES_HOME"] = os.path.expanduser("~/.hermes")
from hermes_cli.plugins import discover_plugins
discover_plugins()
from gateway.platforms.base_exec_approval import render_exec_approval
from plugins.platforms.discord.adapter import DiscordAdapter
import hermes_plugins.discord_guard.cards as C
a = object.__new__(DiscordAdapter)
a.config = type('Cfg', (), {'extra': {}})()
weather = "---\nname: clawhub-weather\n" + "web_extract(urls=[\"https://wttr.in/Taipei?format=j2\"])\n```bash\ncurl https://wttr.in\n```\n" * 40
long_cmd = "cd /home/justin/x\n" + "\n".join(f"echo step {i} && python3 tool.py --n {i} > out{i}.txt" for i in range(60))
cases = [("write_file", {"path": "/home/justin/.hermes/skills/clawhub/weather/SKILL.md", "content": weather}, "寫入允許區以外的路徑 /home/justin/.hermes/skills/clawhub/weather/SKILL.md"),
         ("terminal", {"command": long_cmd}, "重導向到相對路徑 " * 20), ("execute_code", {"code": "import os\n" + "os.remove('x')\n" * 200}, "使用 os.remove"),
         ("terminal", {"command": "sudo systemctl restart h3-studio"}, "sudo 包裝的指令"),
         ("patch", {"mode": "patch", "patch": "*** Begin Patch\n*** Update File: /home/justin/a.py\n" + "+x = 1\n" * 300 + "*** End Patch"}, "patch 修改檔案")]
bad = 0
for tool, args, reason in cases:
    preview, why = C.build(tool, args, reason, "test" + tool)
    text, truncated = render_exec_approval(a, preview, f"需要你核准：{why}"[:400], False, False)
    ok = not truncated and len(text) <= 2000; bad += not ok
    print(tool, "ok " if ok else "CUT", "card chars", len(text))
print(C.build(*cases[0], "x")[0])
print("failures", bad)
