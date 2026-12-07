#!/bin/bash
set -uo pipefail
T=/mnt/c/ai_models/_incoming_m40c
hf download amd/Qwen3.8-27B-Quark-AWQ-MXFP4 --revision 5233554c5fa56afda40150556b95573c2d7d29c0 --local-dir $T/awq-mxfp4 && echo AWQ_OK
hf download tcclaviger/Qwen3.8-27B-DFlash2-FP8 --revision ee0cb26a8279b7910cc28d82a8a3e15e4728d56f --local-dir $T/dflash2-fp8 && echo DRAFT_OK
