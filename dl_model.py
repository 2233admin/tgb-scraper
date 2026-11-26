"""下载微调用的小模型（HF 官方，失败自动换 hf-mirror）。"""
import os
import sys

os.environ.setdefault("HF_ENDPOINT", "https://hf-mirror.com")
from huggingface_hub import snapshot_download  # noqa: E402

repo = sys.argv[1] if len(sys.argv) > 1 else "Qwen/Qwen2.5-0.5B-Instruct"
dst = sys.argv[2] if len(sys.argv) > 2 else "models/qwen05-instruct"
p = snapshot_download(repo, local_dir=dst,
                      allow_patterns=["*.json", "*.txt", "*.safetensors", "*.model"])
print("OK", p)