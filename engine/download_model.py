# -*- coding: utf-8 -*-
from pathlib import Path

from modelscope import snapshot_download

# 权重放在脚本同级的 engine/models/ 下（已被 .gitignore 忽略），换机器也能直接用
target = Path(__file__).resolve().parent / "models" / "CosyVoice2-0.5B"
snapshot_download("iic/CosyVoice2-0.5B", local_dir=str(target))
print("DONE", target)
