import wave
import sys
import numpy as np

path = sys.argv[1] if len(sys.argv) > 1 else "voice/full_audio.wav"
with wave.open(path, "rb") as w:
    sr = w.getframerate()
    data = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16).astype(np.float32) / 32768.0

frame_ms = 100
hop = int(sr * frame_ms / 1000)
frames = len(data) // hop
rms = np.sqrt(np.mean(data[: frames * hop].reshape(frames, hop) ** 2, axis=1) + 1e-9)
db = 20 * np.log10(rms + 1e-9)

sorted_db = np.sort(db)
noise_floor = np.percentile(db[db > sorted_db[int(len(sorted_db) * 0.05)]], 10)
peak = db.max()
print(f"total={len(data)/sr:.1f}s noise_floor={noise_floor:.1f}dB peak={peak:.1f}dB")

thr = max(noise_floor + 12.0, peak - 28.0)
voiced = db > thr

segs = []
start = None
for i, v in enumerate(voiced):
    if v and start is None:
        start = i
    elif not v and start is not None:
        if (i - start) * frame_ms >= 1500:
            segs.append((start * frame_ms / 1000, i * frame_ms / 1000))
        start = None
if start is not None:
    segs.append((start * frame_ms / 1000, len(voiced) * frame_ms / 1000))

# merge gaps < 0.35s
merged = []
for s, e in segs:
    if merged and s - merged[-1][1] < 0.35:
        merged[-1][1] = e
    else:
        merged.append([s, e])

print("segments (start-end dur):")
for s, e in merged:
    print(f"  {s:7.2f} - {e:7.2f}  {e-s:5.2f}s")
