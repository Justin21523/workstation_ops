"""Resolved auto-thread setting as the real adapter reads it from the loaded gateway config."""
import os
os.environ["HERMES_HOME"] = os.path.expanduser("~/.hermes")
from hermes_cli.plugins import discover_plugins
discover_plugins()
from gateway.config import load_gateway_config, Platform
from plugins.platforms.discord.adapter import DiscordAdapter
cfg = load_gateway_config().platforms[Platform("discord")]
a = object.__new__(DiscordAdapter); a.config = cfg
print("auto_thread:", a._extra_or_env_flag("auto_thread", "DISCORD_AUTO_THREAD", "true", truthy=True), "| reply_to_mode:", getattr(cfg, "reply_to_mode", None))
