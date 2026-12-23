# -*- coding: utf-8 -*-
import time

import requests

BASE = "http://127.0.0.1:8321"

h = requests.get(f"{BASE}/health", timeout=5).json()
print("health:", h)
assert h["ready"], "engine not ready"

text = "嘿，我在呢。现在你听到的，就是用你自己的声音在说话，感觉怎么样？"
t0 = time.time()
r = requests.post(f"{BASE}/tts", json={"text": text}, timeout=600)
print("tts:", r.status_code, len(r.content), "bytes", f"{time.time()-t0:.1f}s", r.headers.get("content-type"))
assert r.status_code == 200, r.text[:300]
with open("voice/local_tts_test.wav", "wb") as f:
    f.write(r.content)

import wave

with wave.open("voice/local_tts_test.wav") as w:
    print(f"audio: {w.getnframes()/w.getframerate():.2f}s @ {w.getframerate()}Hz")

# ASR round-trip: recognize what we just synthesized
t0 = time.time()
with open("voice/local_tts_test.wav", "rb") as f:
    r2 = requests.post(f"{BASE}/asr", files={"file": ("t.wav", f, "audio/wav")}, timeout=600)
print("asr:", r2.status_code, f"{time.time()-t0:.1f}s", r2.json())
