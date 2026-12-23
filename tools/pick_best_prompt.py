# -*- coding: utf-8 -*-
"""自动挑选最适合克隆的声音片段：
在整段视频音轨上滑动取 6~9 秒窗口，用本地 Whisper 转写，
按"转写流畅度/无幻觉重复/语速自然"打分，选最佳窗口做克隆提示音频。
"""
import sys
import wave
from pathlib import Path

import numpy as np
import torch

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "voice" / "full_audio.wav"
OUT_WAV = ROOT / "voice" / "clone_prompt.wav"
OUT_TXT = ROOT / "voice" / "prompt_text.txt"

import whisper

model = whisper.load_model("base", device="cuda" if torch.cuda.is_available() else "cpu")

with wave.open(str(SRC), "rb") as w:
    sr = w.getframerate()
    data = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16).astype(np.float32) / 32768.0

# --- VAD: 找语音活跃区 ---
hop = sr // 10
frames = len(data) // hop
rms = np.sqrt(np.mean(data[: frames * hop].reshape(frames, hop) ** 2, axis=1) + 1e-9)
db = 20 * np.log10(rms + 1e-9)
thr = max(np.percentile(db, 10) + 12.0, db.max() - 28.0)
voiced = db > thr
segs, start = [], None
for i, v in enumerate(voiced):
    if v and start is None:
        start = i
    elif not v and start is not None:
        if (i - start) * 0.1 >= 1.0:
            segs.append([start * 0.1, i * 0.1])
        start = None
merged = []
for s, e in segs:
    if merged and s - merged[-1][1] < 0.6:
        merged[-1][1] = e
    else:
        merged.append([s, e])
print(f"语音区间数: {len(merged)}")


def has_repeat(t: str) -> bool:
    for n in range(6, min(len(t) // 2, 14) + 1):
        for i in range(0, len(t) - 2 * n):
            if t[i : i + n] in t[i + n :]:
                return True
    return False


def score(t: str, dur: float) -> float:
    if not t:
        return -99
    t = t.replace(" ", "").replace("，", "").replace("。", "")
    cjk = sum(1 for c in t if "\u4e00" <= c <= "\u9fff") / max(len(t), 1)
    rate = len(t) / dur  # 字/秒
    s = 0.0
    s += min(len(t), 45) * 0.6                     # 长一点更好
    s += cjk * 20
    if has_repeat(t):
        s -= 40
    if rate < 2.0 or rate > 7.5:
        s -= 30
    s -= abs(rate - 4.5) * 4                        # 语速接近自然值
    return s


cands = []
for s, e in merged:
    for win in (9.0, 8.0, 7.0, 6.0):
        t = s
        while t + win <= e:
            cands.append((t, t + win))
            t += 1.0

# 抽样评估（避免过多）
if len(cands) > 60:
    idx = np.linspace(0, len(cands) - 1, 60).astype(int)
    cands = [cands[i] for i in idx]

print(f"候选窗口: {len(cands)}")
best = None
for i, (s, e) in enumerate(cands):
    seg = data[int(s * sr) : int(e * sr)]
    r = model.transcribe(seg, language="zh", initial_prompt="普通话口述。")
    t = r["text"].strip()
    sc = score(t, e - s)
    mark = ""
    if best is None or sc > best[0]:
        best = (sc, s, e, t)
        mark = " *"
    print(f"  [{i+1}/{len(cands)}] {s:6.1f}-{e:6.1f} score={sc:5.1f} {t[:40]}{mark}")

sc, s, e, t = best
print(f"\n最佳窗口: {s:.1f}-{e:.1f}s score={sc:.1f}")
print(f"最佳转写: {t}")

seg = data[int(s * sr) : int(e * sr)]
peak = np.abs(seg).max()
seg = (seg / peak * 0.89).astype(np.float32)

import soundfile as sf

sf.write(str(OUT_WAV), seg, sr, subtype="PCM_16")
OUT_TXT.write_text(t.replace(" ", ""), encoding="utf-8")
print(f"已保存: {OUT_WAV.name} + {OUT_TXT.name}")
