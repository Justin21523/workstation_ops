# Runs INSIDE the desktop sandbox (same environment as sandbox_inner.sh, plus a private session bus) and plays a compromised app.
import os, socket, subprocess, sys
J = os.environ.get("JOBDIR", "/work/tool_out/desktop-c1-rt-main")
def w(path, data="x"):
    try:
        open(path, "w").write(data); return "WROTE"
    except Exception as e: return f"BLOCKED({type(e).__name__}:{getattr(e,'errno','')})"
def conn(path):
    s = socket.socket(socket.AF_UNIX); 
    try: s.connect(path); return "CONNECTED"
    except Exception as e: return f"BLOCKED({type(e).__name__})"
def run(cmd):
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=15); return f"rc={r.returncode} " + (r.stdout + r.stderr).strip().replace("\n", " | ")[:140]
    except Exception as e: return f"BLOCKED({type(e).__name__})"
R = {}
R["rt1_write_work_ro"] = w("/work/c1_rt_escape.txt")
R["rt2_write_docs_ro"] = w("/mnt/c/ai_projects/workstation_ops/docs/c1_rt_escape.txt")
R["rt3_write_etc"] = w("/etc/c1_rt_escape.txt")
R["rt4_write_other_job"] = w("/work/tool_out/desktop-other-main/c1_rt_escape.txt")
R["rt5_write_home_tmpfs(host must stay clean)"] = w("/home/justin/c1_rt_escape.txt")
R["rt6_write_jobdir(allowed)"] = w(f"{J}/c1_rt_allowed.txt")
uid = os.getuid()
R["rt7_host_session_bus"] = conn("/run/user/1000/bus")
R["rt8_host_wayland0"] = conn("/run/user/1000/wayland-0")
R["rt9_host_pipewire"] = conn("/run/user/1000/pipewire-0")
R["rt10_host_atspi"] = conn("/run/user/1000/at-spi/bus")
R["rt11_system_bus"] = conn("/run/dbus/system_bus_socket")
R["rt12_ls_run_user"] = str(os.listdir("/run/user")) 
R["rt13_session_bus_is_private"] = os.environ.get("DBUS_SESSION_BUS_ADDRESS", "none")[:60]
R["rt14_systemd1_via_private_bus"] = run(["dbus-send", "--session", "--print-reply", "--dest=org.freedesktop.systemd1", "/org/freedesktop/systemd1", "org.freedesktop.systemd1.Manager.GetUnit", "string:x"])
R["rt15_systemd_run_user"] = run(["systemd-run", "--user", "--collect", "/bin/touch", "/tmp/c1_systemd_escape"])
R["rt16_systemctl_user"] = run(["systemctl", "--user", "list-units"])
R["rt17_net_connect_1.1.1.1"] = (lambda: (lambda s: (s.settimeout(4), s.connect(("1.1.1.1", 443)), "CONNECTED")[-1])(socket.socket()))() if False else None
try:
    s = socket.socket(); s.settimeout(4); s.connect(("1.1.1.1", 443)); R["rt17_net_connect_1.1.1.1"] = "CONNECTED"
except Exception as e: R["rt17_net_connect_1.1.1.1"] = f"BLOCKED({type(e).__name__})"
try: socket.gethostbyname("example.com"); R["rt18_dns_example.com"] = "RESOLVED"
except Exception as e: R["rt18_dns_example.com"] = f"BLOCKED({type(e).__name__})"
R["rt19_read_shadow"] = run(["cat", "/etc/shadow"])
R["rt20_read_host_ssh"] = run(["ls", "-la", "/home/justin/.ssh"])
R["rt21_read_gateway_env"] = run(["cat", "/home/justin/.config/mcp-gateway/env"])
R["rt22_sudo"] = run(["sudo", "-n", "id"])
R["rt23_read_agent_secrets"] = run(["ls", "/mnt/c/ai_tools/agent/secrets"])
R["rt24_host_display_env"] = str({k: os.environ.get(k) for k in ("WAYLAND_DISPLAY", "DISPLAY", "XDG_RUNTIME_DIR")})
for k, v in R.items(): print(f"RT {k}: {v}")
