# -*- coding: utf-8 -*-
"""本地声音克隆引擎 (CosyVoice2-0.5B, GPU)

端口 8321:
  GET  /health  -> {"ready": bool, "loading": bool}
  POST /tts     {text, speed} -> audio/wav (用你的声音克隆合成)
  POST /asr     multipart file -> {"text": ...} (whisper 本地识别)
"""
import io
import os
import sys
import threading
import time
import wave
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent          # voice-agent/
ENGINE = Path(__file__).resolve().parent               # engine/
COSY = ENGINE / "CosyVoice"
MODEL_DIR = ENGINE / "models" / "CosyVoice2-0.5B"
SAMPLE_WAV = ROOT / "voice" / "clone_prompt.wav"
PROMPT_TEXT_FILE = ROOT / "voice" / "prompt_text.txt"

sys.path.insert(0, str(COSY))
sys.path.insert(0, str(COSY / "third_party" / "Matcha-TTS"))
os.environ.setdefault("PYTHONIOENCODING", "utf-8")

from fastapi import FastAPI, File, HTTPException, UploadFile
from fastapi.responses import JSONResponse
from pydantic import BaseModel
import numpy as np
import soundfile as sf
import torch
import torchaudio

app = FastAPI(title="遇己本地声音克隆引擎")

STATE = {"ready": False, "loading": False, "error": "", "warm": False}
LOCK = threading.Lock()
COSY_MODEL = None
WHISPER_MODEL = None
PROMPT_SPEECH = None
PROMPT_TEXT = ""


def log(msg: str):
    print(f"[engine {time.strftime('%H:%M:%S')}] {msg}", flush=True)


def load_whisper():
    global WHISPER_MODEL
    if WHISPER_MODEL is not None:
        return WHISPER_MODEL
    import whisper

    log("加载 whisper-base ...")
    WHISPER_MODEL = whisper.load_model("base", device="cuda" if torch.cuda.is_available() else "cpu")
    return WHISPER_MODEL


def audio_to_array(path: Path) -> np.ndarray:
    """读取音频为 16k 单声道 float32，绕过 whisper 内部的 ffmpeg 依赖。"""
    audio, sr = sf.read(str(path), dtype="float32")
    if audio.ndim > 1:
        audio = audio.mean(axis=1)
    if sr != 16000:
        audio = torchaudio.functional.resample(torch.from_numpy(audio), sr, 16000).numpy()
    return audio


def ensure_prompt():
    """确保存在 clone_prompt.wav 与对应文本（自动用 whisper 转写）。"""
    global PROMPT_TEXT
    if PROMPT_TEXT_FILE.exists():
        PROMPT_TEXT = PROMPT_TEXT_FILE.read_text(encoding="utf-8").strip()
        if PROMPT_TEXT and SAMPLE_WAV.exists():
            return
    if not SAMPLE_WAV.exists():
        src = ROOT / "voice" / "sample.wav"
        if not src.exists():
            raise RuntimeError("voice/sample.wav 不存在")
        # CosyVoice2 建议 3~10 秒提示音频，从 11.9s 样本截取中段 9.5s
        import subprocess
        import imageio_ffmpeg

        subprocess.run(
            [
                imageio_ffmpeg.get_ffmpeg_exe(), "-y", "-loglevel", "error",
                "-i", str(src), "-ss", "1.2", "-t", "9.5",
                "-ar", "16000", "-ac", "1", "-c:a", "pcm_s16le", str(SAMPLE_WAV),
            ],
            check=True,
            timeout=60,
        )
    m = load_whisper()
    result = m.transcribe(audio_to_array(SAMPLE_WAV), language="zh", initial_prompt="普通话教程口述。")
    PROMPT_TEXT = result["text"].strip().replace(" ", "")
    PROMPT_TEXT_FILE.write_text(PROMPT_TEXT, encoding="utf-8")
    log(f"prompt_text: {PROMPT_TEXT}")


@app.on_event("startup")
def startup():
    global COSY_MODEL, PROMPT_SPEECH

    def _load():
        global COSY_MODEL, PROMPT_SPEECH
        STATE["loading"] = True
        try:
            ensure_prompt()
            from cosyvoice.cli.cosyvoice import CosyVoice2

            log(f"加载 CosyVoice2 模型 ({MODEL_DIR}) ...")
            t0 = time.time()
            COSY_MODEL = CosyVoice2(str(MODEL_DIR), load_jit=False, load_trt=False, fp16=True)
            PROMPT_SPEECH = str(SAMPLE_WAV)  # 此版本 frontend 需要文件路径，内部自行按 16k/24k 加载
            STATE["ready"] = True
            log(f"模型就绪，耗时 {time.time() - t0:.1f}s")
        except Exception as e:
            STATE["error"] = f"{type(e).__name__}: {e}"
            log(f"加载失败 {STATE['error']}")
            import traceback

            traceback.print_exc()
        finally:
            STATE["loading"] = False

    threading.Thread(target=_load, daemon=True).start()


@app.get("/health")
def health():
    return {"ready": STATE["ready"], "loading": STATE["loading"], "error": STATE["error"], "warm": STATE["warm"]}


class TTSReq(BaseModel):
    text: str
    speed: float = 1.0


def _split(text: str, limit: int = 60) -> list[str]:
    text = text.strip()
    if not text:
        return []
    parts, cur = [], ""
    for ch in text:
        cur += ch
        if ch in "。！？；!?;~\n" or len(cur) >= limit:
            parts.append(cur.strip())
            cur = ""
    if cur.strip():
        parts.append(cur.strip())
    return parts


@app.post("/tts")
def tts(req: TTSReq):
    if not STATE["ready"]:
        return JSONResponse(status_code=503, content={"message": "本地引擎尚未就绪", "error": STATE["error"]})
    text = req.text.strip()[:600]
    if not text:
        raise HTTPException(status_code=400, detail="empty text")
    chunks = []
    t0 = time.time()
    with LOCK:
        for part in _split(text):
            for out in COSY_MODEL.inference_zero_shot(
                part, PROMPT_TEXT, PROMPT_SPEECH, stream=False, speed=float(req.speed)
            ):
                wav = out["tts_speech"].cpu().numpy().squeeze()
                chunks.append(wav)
        STATE["warm"] = True
    audio = np.concatenate(chunks) if chunks else np.zeros(1, dtype=np.float32)
    pcm = (np.clip(audio, -1, 1) * 32767).astype(np.int16)
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(24000)
        w.writeframes(pcm.tobytes())
    log(f"tts {len(text)}字 -> {len(audio)/24000:.1f}s 音频, 耗时 {time.time()-t0:.1f}s")
    return __import__("fastapi").responses.Response(content=buf.getvalue(), media_type="audio/wav")


@app.post("/asr")
async def asr(file: UploadFile = File(...)):
    import subprocess
    import uuid

    import imageio_ffmpeg
    import soundfile as sf

    data = await file.read()
    src = ENGINE / f"asr_{uuid.uuid4().hex}{Path(file.filename or 'a.webm').suffix}"
    dst = ENGINE / f"asr_{uuid.uuid4().hex}.wav"
    src.write_bytes(data)
    try:
        subprocess.run(
            [
                imageio_ffmpeg.get_ffmpeg_exe(), "-y", "-loglevel", "error",
                "-i", str(src), "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le", str(dst),
            ],
            check=True,
            timeout=60,
        )
        m = load_whisper()
        result = m.transcribe(audio_to_array(dst), language="zh")
        return {"text": result["text"].strip().replace(" ", "")}
    finally:
        src.unlink(missing_ok=True)
        dst.unlink(missing_ok=True)


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host="127.0.0.1", port=8321, log_level="warning")
