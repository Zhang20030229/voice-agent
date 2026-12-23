# -*- coding: utf-8 -*-
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
COSY = ROOT / "engine" / "CosyVoice"
sys.path.insert(0, str(COSY))
sys.path.insert(0, str(COSY / "third_party" / "Matcha-TTS"))

import torchaudio
from cosyvoice.cli.cosyvoice import CosyVoice2

model = CosyVoice2(str(ROOT / "engine" / "models" / "CosyVoice2-0.5B"), load_jit=False, load_trt=False, fp16=True)
prompt_speech = str(ROOT / "voice" / "clone_prompt.wav")
prompt_text = (ROOT / "voice" / "prompt_text.txt").read_text(encoding="utf-8").strip()
print("prompt_text =", prompt_text)

for out in model.inference_zero_shot("嘿，我在呢，现在你听到的就是用你自己的声音在说话。", prompt_text, prompt_speech, stream=False, speed=1.0):
    wav = out["tts_speech"]
    print("generated:", wav.shape, wav.dtype)
    torchaudio.save(str(ROOT / "voice" / "direct_test.wav"), wav, 24000)
print("DONE")
