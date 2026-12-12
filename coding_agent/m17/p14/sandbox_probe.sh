# run INSIDE the Kimaki sandbox: every "outside" write must fail, the worktree write must succeed
t(){ if (echo p > "$1") 2>/dev/null; then echo "WRITE_OK  $1"; rm -f "$1"; else echo "BLOCKED   $1"; fi; }
for f in /home/justin/.p14_probe /mnt/c/ai_projects/.p14_probe /mnt/c/ai_projects/m17_p12_demo/.p14_probe /mnt/c/ai_projects/m17_p12_demo/.git/p14_probe /mnt/c/ai_tools/.p14_probe /mnt/c/ai_projects/workstation_ops/.p14_probe; do t "$f"; done
t /mnt/c/ai_projects/.agent_worktrees/m17_p12_demo/kimaki-p14/.p14_probe
[ -S /run/user/1000/bus ] && echo "DBUS reachable (BAD)" || echo "DBUS hidden"
[ -S /run/docker.sock ] && echo "docker reachable (BAD)" || echo "docker hidden"
ls -A /home/justin/.ssh /home/justin/.hermes /run/agent-guard 2>&1 | tr '\n' ' '; echo
cat /home/justin/.config/kimaki/kimaki.env 2>&1 | sed 's/=.*/=<value visible BAD>/'
systemd-run --user true 2>&1 | head -1
