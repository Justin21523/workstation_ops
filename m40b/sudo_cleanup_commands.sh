#!/bin/bash
# M40B v2 step 1 — system-level cleanup.  Run by the Owner (sudo).  Nothing here touches /mnt/c or protected assets.

# 1) Ollama: fully remove (no reverse dependency; crontab entries already commented out)
sudo systemctl disable --now ollama.service
sudo rm -f /etc/systemd/system/ollama.service
sudo rm -rf /etc/systemd/system/ollama.service.d
sudo systemctl daemon-reload
sudo rm -rf /usr/share/ollama
sudo rm -f /usr/local/bin/ollama
rm -rf ~/.ollama
getent passwd ollama >/dev/null && sudo userdel ollama
getent group ollama >/dev/null && sudo groupdel ollama

# 2) h3-studio logs older than 14 days
sudo find /var/log/h3-studio -type f -mtime +14 -print -delete

# 3) A class (system caches)
sudo apt-get clean
sudo journalctl --vacuum-size=1G
