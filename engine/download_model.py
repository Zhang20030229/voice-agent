# -*- coding: utf-8 -*-
from modelscope import snapshot_download

snapshot_download(
    "iic/CosyVoice2-0.5B",
    local_dir=r"C:\Users\10238\Desktop\个人文件\遇己-辅助功能编写\voice-agent\engine\models\CosyVoice2-0.5B",
)
print("DONE")
