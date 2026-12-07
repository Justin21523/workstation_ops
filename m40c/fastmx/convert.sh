#!/bin/bash
set -uo pipefail
F=/mnt/c/ai_projects/workstation_ops/m40c/fastmx
A=/mnt/c/ai_models/_incoming_m40c/vllm-radiance-0.9.3.oci.tar
podman save --format oci-archive -o $A localhost/vllm-radiance:0.9.3-d45694209 && echo SAVE_OK
podman load -i $A | tail -2 && echo LOAD_OK
