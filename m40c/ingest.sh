#!/bin/bash
T=/mnt/c/ai_models/_incoming_m40c; AM=/mnt/c/ai_tools/ai-models/ai-models
$AM ingest $T/awq-mxfp4 --to /mnt/c/ai_models/llm/qwen/qwen3.8-27b-1.0/quark-awq-mxfp4 --src amd/Qwen3.8-27B-Quark-AWQ-MXFP4@5233554c5fa56afda40150556b95573c2d7d29c0 --license apache-2.0 && echo INGEST_AWQ_OK
$AM ingest $T/dflash2-fp8 --to /mnt/c/ai_models/llm/qwen/qwen3.8-27b-1.0/dflash2-fp8 --src tcclaviger/Qwen3.8-27B-DFlash2-FP8@ee0cb26a8279b7910cc28d82a8a3e15e4728d56f --license apache-2.0 && echo INGEST_DRAFT_OK
