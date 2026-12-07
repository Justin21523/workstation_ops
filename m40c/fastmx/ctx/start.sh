#!/bin/bash
# fast-mx runtime start (inside the container): buildah cannot re-layer the base image here, so the pinned patch
# chain is applied at start (what the upstream entry.sh does), with the prebuilt /ctx/r4d/r4d.so.  No WSL patches.
set -euo pipefail
rm -rf /patches /r4d /release
cp -a /ctx/patches /patches; cp -a /ctx/r4d /r4d; cp -a /ctx/release /release
export RADIANCE_GDN_NOFILL=1 RADIANCE_GDN_MODE_E=1 RADIANCE_DRAFTER_ATTN_A=1
ATLAS_QUIESCE=1 QWEN38_BUILD_ONLY=1 bash /release/scripts/entry.sh
echo "[fast-mx] patch chain applied; starting vLLM"
cd /
exec /opt/radiance_entrypoint.sh "$@"
