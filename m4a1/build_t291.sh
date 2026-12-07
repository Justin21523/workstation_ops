#!/bin/bash
export UV_CACHE_DIR=/mnt/c/ai_cache/uv UV_LINK_MODE=copy UV_HTTP_TIMEOUT=900 UV_CONCURRENT_DOWNLOADS=4
cd /mnt/c/ai_tools/comfyui-next
[ -d venv_t291 ] || uv venv --python 3.12 venv_t291
uv pip install --python venv_t291/bin/python torch==2.9.1 torchvision==0.24.1 torchaudio==2.9.1 --index-url https://download.pytorch.org/whl/cu130 && \
uv pip install --python venv_t291/bin/python -r requirements.txt && echo BUILD_DONE
venv_t291/bin/python -c "import torch;print('torch',torch.__version__,torch.version.cuda,torch.cuda.get_device_capability(0))"
