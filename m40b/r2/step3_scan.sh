#!/bin/bash
# M40B r2 step 3: reference scan for ai_projects/ai_workstation_migration, workstation_ops/m* (except m40b), benchmarks/p12
PAT='ai_workstation_migration|workstation_ops/m([^4]|4[^0]|40[^b]|$)|workstation_ops/m40($|[^b])|benchmarks/p12'
EXC=(--exclude='*.bak_*' --exclude='*.bak' --exclude='*.pyc' --exclude='*.orig' --exclude-dir=.git --exclude-dir=__pycache__ --exclude-dir=node_modules)
{
grep -rInE "$PAT" "${EXC[@]}" ~/.config/systemd/user /etc/systemd/system /etc/systemd/user 2>/dev/null | sed 's/^/[units] /'
for b in $(which claude-local pi-local hermes-local opencode 2>/dev/null); do grep -InE "$PAT" "$(readlink -f $b)" | sed "s|^|[cli-bin $b] |"; done
grep -rInE "$PAT" "${EXC[@]}" ~/.claude-local ~/.config/claude-local ~/.pi ~/.config/pi ~/.hermes ~/.config/hermes ~/.config/opencode ~/.local/share/opencode/*.json 2>/dev/null | grep -v '/sessions\?/\|/history\|/projects/\|/log\|\.jsonl:' | sed 's/^/[cli-cfg] /'
grep -rInE "$PAT" "${EXC[@]}" ~/.local/bin ~/.bashrc ~/.profile ~/.bash_aliases ~/.local/share/applications 2>/dev/null | sed 's/^/[home] /'
H=/mnt/c/ai_projects/minimax-h3-comfyui
grep -rInE "$PAT" "${EXC[@]}" $H/backend/.env* $H/backend/config $H/config $H/backend/var/dev-project/*.json $H/backend/var/dev-project/*.toml $H/backend/var/dev-project/*.yaml /etc/h3-studio 2>/dev/null | sed 's/^/[h3] /'
timeout 600 grep -rIlE "$PAT" "${EXC[@]}" --exclude-dir=venv_strata --exclude-dir=models --exclude-dir=output --exclude-dir=input --exclude-dir=results --exclude-dir=sweeps --exclude-dir=logs --exclude-dir=workspace --exclude-dir=runs --exclude-dir=.venv --exclude-dir=venv /mnt/c/ai_tools 2>/dev/null | sed 's/^/[ai_tools] /'
}
