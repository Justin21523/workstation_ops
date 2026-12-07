"""The transform hook on the real reply from 21:02:45 (read from the session database) and on a real report."""
import os, sqlite3, datetime
os.environ["HERMES_HOME"] = os.path.expanduser("~/.hermes")
from hermes_cli.plugins import discover_plugins, invoke_hook
discover_plugins()
db = sqlite3.connect("file:/home/justin/.hermes/state.db?mode=ro", uri=True)
bad = db.execute("select content from messages where role='assistant' and content like '%20261218_045223%' order by timestamp limit 1").fetchone()[0]
good = db.execute("select content from messages where role='assistant' and content like '✅ 成功%20261201_210237_img-gen%' limit 1").fetchone()[0]
for name, text in (("invented", bad), ("real report", good), ("plain", "已送出背景工作 20261201_999999_x")):
    out = [r for r in invoke_hook("transform_llm_output", response_text=text, session_id="t", model="m", platform="discord") if isinstance(r, str)]
    new = out[0] if out else text
    print(f"== {name}: changed={new != text} fake id left={'20261218' in new}")
    if name == "invented": print(new[-260:])
