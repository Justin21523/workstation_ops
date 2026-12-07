"""Read-only: which messaging platforms would the gateway enable for each profile?"""
import glob, os, sys
root = os.path.expanduser("~/.hermes")
sys.path.insert(0, root + "/hermes-agent")
from dotenv import load_dotenv
import hermes_constants
from gateway.config import load_gateway_config
base = dict(os.environ)
for home in [root] + sorted(glob.glob(root + "/profiles/*")):
    os.environ.clear(); os.environ.update(base); os.environ["HERMES_HOME"] = home
    if os.path.exists(home + "/.env"):
        load_dotenv(home + "/.env", override=True)
    cfg = load_gateway_config()
    on = [str(getattr(p, "value", p)) for p, c in cfg.platforms.items() if getattr(c, "enabled", False)]
    conn = [str(getattr(p, "value", p)) for p in cfg.get_connected_platforms()]
    print(os.path.relpath(home, root), "enabled=", on, "connectable=", conn)
