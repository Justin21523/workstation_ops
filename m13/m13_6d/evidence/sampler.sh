#!/bin/bash
while true; do echo "$(date +%s),$(awk '/MemAvailable/{print $2}' /proc/meminfo),$(nvidia-smi --query-gpu=memory.used --format=csv,noheader,nounits -i 0 | head -1),$(awk '/^oom /{print $2}' /sys/fs/cgroup/user.slice/user-1000.slice/user@1000.service/app.slice/ai-comfyui.service/memory.events)"; sleep 1; done
