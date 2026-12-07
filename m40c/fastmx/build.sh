#!/bin/bash
# fast-mx image build without buildah (buildah cannot re-layer this docker-v2 gzip base): run + commit.
set -uo pipefail
F=/mnt/c/ai_projects/workstation_ops/m40c/fastmx
podman rm -f fastmx-build 2>/dev/null
podman run --name fastmx-build --network none -v $F/ctx:/ctx:ro \
  -e RADIANCE_GDN_NOFILL=1 -e RADIANCE_GDN_MODE_E=1 -e RADIANCE_DRAFTER_ATTN_A=1 \
  --entrypoint bash localhost/vllm-radiance:0.9.3-d45694209 -c '
set -euo pipefail
rm -rf /patches /r4d /release; cp -a /ctx/patches /patches; cp -a /ctx/r4d /r4d; cp -a /ctx/release /release
cd /r4d && ./build.sh
ATLAS_QUIESCE=1 QWEN38_BUILD_ONLY=1 bash /release/scripts/entry.sh
echo BUILD_STEPS_OK'
rc=$?
echo "RUN_RC=$rc"
[ $rc = 0 ] || exit $rc
podman commit --format docker \
  -c 'ENV RADIANCE_GDN_NOFILL=1 RADIANCE_GDN_MODE_E=1 RADIANCE_DRAFTER_ATTN_A=1' \
  -c 'WORKDIR /' -c 'ENTRYPOINT ["/opt/radiance_entrypoint.sh"]' fastmx-build localhost/fast-mx:2026.10.1-linux
echo "COMMIT_RC=$?"
podman rm fastmx-build >/dev/null
