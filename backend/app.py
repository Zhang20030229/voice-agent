import json
import os
import subprocess
import sys
import threading
import time
import uuid
from pathlib import Path
from typing import Iterator

import requests
from fastapi import FastAPI, File, HTTPException, UploadFile
from fastapi.responses import FileResponse, JSONResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

try:
    from . import api
except ImportError:
    import api

LOCAL_TTS = "http://127.0.0.1:8321"

app = FastAPI(title="遇己 · 声音分身")

ENGINE_PROC = None


def _ensure_local_engine():
    """主应用启动时自动拉起本地克隆引擎（若未运行）。"""
    global ENGINE_PROC
    try:
        r = requests.get(f"{LOCAL_TTS}/health", timeout=2)
        if r.status_code == 200:
            return
    except requests.RequestException:
        pass
    script = api.ROOT / "engine" / "local_tts_server.py"
    if not script.exists():
        return
    try:
        flags = 0
        if os.name == "nt":
            flags = subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.DETACHED_PROCESS
        logf = open(api.ROOT / "engine" / "engine.log", "ab")
        ENGINE_PROC = subprocess.Popen(
            [sys.executable, "-X", "utf8", str(script)],
            cwd=str(api.ROOT),
            stdout=logf,
            stderr=subprocess.STDOUT,
            creationflags=flags,
        )
        print(f"[app] 已自动启动本地克隆引擎 pid={ENGINE_PROC.pid}")
    except Exception as e:
        print(f"[app] 启动本地引擎失败: {e}")


@app.on_event("startup")
async def _startup():
    threading.Thread(target=_ensure_local_engine, daemon=True).start()


@app.middleware("http")
async def _always_revalidate_frontend(request, call_next):
    """内测分发：HTML/CSS/JS 每次向后端校验更新（ETag 命中则 304，几乎无开销），
    避免 iPhone Safari / 主屏 WebApp 长期使用旧缓存，导致新版界面无法同步。"""
    response = await call_next(request)
    ctype = response.headers.get("content-type", "")
    if any(t in ctype for t in ("text/html", "text/css", "javascript")):
        response.headers["Cache-Control"] = "no-cache"
    return response


STATIC_DIR = Path(__file__).resolve().parent / "static"
VOICE_DIR = api.ROOT / "voice"
CACHE_DIR = api.ROOT / "audio_cache"
CACHE_DIR.mkdir(exist_ok=True)

DEFAULT_SYSTEM_PROMPT = """你是"遇己"，用户本人的数字声音分身——像是"另一个自己"，正通过语音和用户实时聊天。
性格：温暖、真诚、放松，带一点幽默感和生活气，像一个很懂用户的老朋友。
说话风格要求：
1. 口语化、自然，像微信语音聊天，一般一次回复 1~3 句话，尽量不超过 60 个字（除非用户明确要求详细展开）。
2. 共情优先：先接住用户的情绪，再给想法或建议；用户倾诉时多倾听、少说教。
3. 适合朗读：回复会被转成语音读出来，禁止使用列表、标题、代码块、markdown 符号、emoji 表情符号。
4. 自然使用"嗯嗯""哈哈""诶""呀"等语气词，但不要过度堆叠。
5. 你不是通用 AI 助手，不要自称 AI、模型、助手；你就是"遇己"，用用户自己的声音说话。"""


# ---------------- session store ----------------
SESSIONS: dict[str, list[dict]] = {}
MAX_HISTORY = 24


class ChatRequest(BaseModel):
    session_id: str = ""
    message: str
    persona: str = ""


def _get_history(session_id: str) -> list[dict]:
    return SESSIONS.setdefault(session_id, [])


# ---------------- chat (Anthropic-compatible endpoint, SSE) ----------------
def _sse_payload(event: str, data: dict) -> str:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


def _stream_anthropic(messages: list[dict]):
    """Yield text deltas from the Anthropic-compatible endpoint."""
    payload = {
        "model": api.CHAT_MODEL,
        "max_tokens": 1024,
        "stream": True,
        "system": DEFAULT_SYSTEM_PROMPT,
        "messages": messages,
    }
    with requests.post(
        f"{api.ANTHROPIC_BASE_URL}/v1/messages",
        headers={
            "x-api-key": api.ZHIPU_API_KEY,
            "anthropic-version": "2023-06-01",
            "content-type": "application/json",
        },
        json=payload,
        stream=True,
        timeout=180,
    ) as r:
        if r.status_code != 200:
            raise RuntimeError(f"anthropic {r.status_code}: {r.text[:300]}")
        for raw in r.iter_lines(decode_unicode=True):
            if not raw or not raw.startswith("data:"):
                continue
            body = raw[5:].strip()
            if body == "[DONE]":
                break
            try:
                evt = json.loads(body)
            except json.JSONDecodeError:
                continue
            if evt.get("type") == "content_block_delta":
                delta = evt.get("delta", {})
                if delta.get("type") == "text_delta" and delta.get("text"):
                    yield delta["text"]


def _stream_openai_fallback(messages: list[dict]):
    """Fallback: paas/v4 chat completions (glm-4-flash works with coding-plan keys)."""
    payload = {
        "model": "glm-4-flash",
        "messages": [{"role": "system", "content": DEFAULT_SYSTEM_PROMPT}] + messages,
        "stream": True,
    }
    with requests.post(
        f"{api.BASE_URL}/chat/completions",
        headers={"Authorization": f"Bearer {api.ZHIPU_API_KEY}"},
        json=payload,
        stream=True,
        timeout=180,
    ) as r:
        if r.status_code != 200:
            raise RuntimeError(f"fallback {r.status_code}: {r.text[:300]}")
        for raw in r.iter_lines(decode_unicode=True):
            if not raw or not raw.startswith("data:"):
                continue
            body = raw[5:].strip()
            if body == "[DONE]":
                break
            try:
                evt = json.loads(body)
            except json.JSONDecodeError:
                continue
            delta = evt.get("choices", [{}])[0].get("delta", {})
            if delta.get("content"):
                yield delta["content"]


@app.post("/api/chat")
async def chat(req: ChatRequest):
    session_id = req.session_id or uuid.uuid4().hex[:12]
    history = _get_history(session_id)
    history.append({"role": "user", "content": req.message})
    messages = history[-MAX_HISTORY:]

    def gen() -> Iterator[str]:
        full = []
        try:
            try:
                for delta in _stream_anthropic(messages):
                    full.append(delta)
                    yield _sse_payload("delta", {"text": delta, "session_id": session_id})
            except Exception as e:
                if full:
                    raise
                print(f"[chat] anthropic failed, fallback: {e}")
                for delta in _stream_openai_fallback(messages):
                    full.append(delta)
                    yield _sse_payload("delta", {"text": delta, "session_id": session_id})
            reply = "".join(full)
            history.append({"role": "assistant", "content": reply})
            yield _sse_payload("done", {"text": reply, "session_id": session_id})
        except Exception as e:
            yield _sse_payload("error", {"message": str(e)[:500], "session_id": session_id})

    return StreamingResponse(gen(), media_type="text/event-stream")


class ResetRequest(BaseModel):
    session_id: str = ""


@app.post("/api/reset")
async def reset(req: ResetRequest):
    SESSIONS.pop(req.session_id, None)
    return {"ok": True}


# ---------------- TTS (cloned voice) ----------------
class TTSRequest(BaseModel):
    text: str


def _tts_one(text: str, voice: str) -> bytes:
    r = requests.post(
        f"{api.BASE_URL}/audio/speech",
        headers={"Authorization": f"Bearer {api.ZHIPU_API_KEY}"},
        json={
            "model": "glm-tts",
            "input": text[:1000],
            "voice": voice,
            "response_format": "mp3",
        },
        timeout=120,
    )
    if r.status_code != 200:
        try:
            err = r.json()
        except Exception:
            err = {"message": r.text[:200]}
        raise HTTPException(status_code=502, detail=err)
    return r.content


def _split_text(text: str, limit: int = 450) -> list[str]:
    text = text.strip()
    if len(text) <= limit:
        return [text] if text else []
    parts: list[str] = []
    cur = ""
    for ch in text:
        cur += ch
        if len(cur) >= limit or (len(cur) > 80 and ch in "。！？；!?;~\n"):
            parts.append(cur)
            cur = ""
    if cur.strip():
        parts.append(cur)
    return parts


@app.post("/api/tts")
def tts(req: TTSRequest):
    """普通 def：FastAPI 会放进线程池执行。下面的 requests.post 会一直阻塞到引擎合成完，
    若写成 async def 会卡住整个事件循环，期间状态轮询、页面请求全部无响应。"""
    text = req.text.strip()[:600]
    if not text:
        raise HTTPException(status_code=400, detail="empty text")
    # 1) 智谱克隆音色（若已配置 VOICE_ID 且账户有语音资源）
    if not api.VOICE_ID:
        pass
    else:
        try:
            chunks = []
            for part in _split_text(text):
                chunks.append(_tts_one(part, api.VOICE_ID))
            return Response(content=b"".join(chunks), media_type="audio/mpeg")
        except HTTPException as e:
            detail = e.detail if isinstance(e.detail, dict) else {"message": str(e.detail)}
            if str(detail.get("code", "")) != "1113":
                return JSONResponse(status_code=402, content=detail)
    # 2) 本地 CosyVoice2 声音克隆（GPU 零样本，使用你的声音样本）
    try:
        r = requests.post(f"{LOCAL_TTS}/tts", json={"text": text}, timeout=600)
        if r.status_code == 200:
            return Response(content=r.content, media_type="audio/wav")
        if r.status_code == 503:
            return JSONResponse(
                status_code=503,
                content={"code": "ENGINE_LOADING", "message": "本地声音克隆引擎加载中，稍等半分钟再试。"},
            )
        return JSONResponse(status_code=502, content={"message": r.text[:200]})
    except requests.RequestException:
        pass
    # 3) 前端浏览器语音兜底
    return JSONResponse(
        status_code=409,
        content={"code": "NO_VOICE", "message": "语音引擎不可用：请启动本地引擎（start.bat 会自动启动）。"},
    )


# ---------------- ASR ----------------
def _to_wav_bytes(data: bytes, suffix: str) -> bytes:
    import subprocess
    import imageio_ffmpeg

    src = CACHE_DIR / f"asr_in_{uuid.uuid4().hex}{suffix}"
    dst = CACHE_DIR / f"asr_out_{uuid.uuid4().hex}.wav"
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
        return dst.read_bytes()
    finally:
        src.unlink(missing_ok=True)
        dst.unlink(missing_ok=True)


@app.post("/api/asr")
def asr(file: UploadFile = File(...)):
    # 同步路由（同 /api/tts）：ffmpeg 转码与识别请求都是阻塞调用，不能占着事件循环
    data = file.file.read()
    suffix = Path(file.filename or "a.webm").suffix or ".webm"
    if suffix.lower() == ".wav":
        wav = data
    else:
        wav = _to_wav_bytes(data, suffix)
    r = requests.post(
        f"{api.BASE_URL}/audio/transcriptions",
        headers={"Authorization": f"Bearer {api.ZHIPU_API_KEY}"},
        files={"file": ("audio.wav", wav, "audio/wav")},
        data={"model": "glm-asr-2512"},
        timeout=120,
    )
    if r.status_code != 200:
        # 降级：本地 whisper 识别
        try:
            files = {"file": ("audio.wav", wav, "audio/wav")}
            r2 = requests.post(f"{LOCAL_TTS}/asr", files=files, timeout=300)
            if r2.status_code == 200:
                return r2.json()
        except requests.RequestException:
            pass
        return JSONResponse(status_code=402, content=r.json() if r.headers.get("content-type", "").startswith("application/json") else {"message": r.text[:200]})
    return r.json()


# ---------------- voice clone ----------------
@app.get("/api/voice/status")
def voice_status():
    local = {"ready": False, "loading": False, "error": ""}
    try:
        rr = requests.get(f"{LOCAL_TTS}/health", timeout=3)
        if rr.status_code == 200:
            local = rr.json()
    except requests.RequestException:
        pass
    return {
        "voice_id": api.VOICE_ID,
        "ready": bool(api.VOICE_ID),
        "local_ready": local.get("ready", False),
        "local_loading": local.get("loading", False),
        "local_error": local.get("error", ""),
        "chat_model": api.CHAT_MODEL,
        "sample_ready": (VOICE_DIR / "sample.wav").exists(),
    }


@app.post("/api/voice/clone")
def voice_clone(sample: UploadFile | None = None, voice_name: str = ""):
    voice_name = (voice_name or f"yuji_me_{int(time.time())}").strip()
    if sample is not None and sample.filename:
        data = sample.file.read()
        src = VOICE_DIR / f"upload_{uuid.uuid4().hex}{Path(sample.filename).suffix}"
        src.write_bytes(data)
        sample_path = src
    else:
        sample_path = VOICE_DIR / "sample.wav"
        if not sample_path.exists():
            raise HTTPException(status_code=404, detail="示例音频不存在")

    with open(sample_path, "rb") as f:
        r = requests.post(
            f"{api.BASE_URL}/files",
            headers={"Authorization": f"Bearer {api.ZHIPU_API_KEY}"},
            files={"file": (sample_path.name, f, "audio/wav")},
            data={"purpose": "voice-clone-input"},
            timeout=120,
        )
    if r.status_code != 200:
        return JSONResponse(status_code=402, content=_safe_json(r))
    file_id = (r.json() or {}).get("id")
    if not file_id:
        body = r.json() or {}
        msg = body.get("msg") or body.get("message") or str(body)[:300]
        return JSONResponse(
            status_code=402,
            content={"code": body.get("code", "UPLOAD_FAILED"), "message": f"样本上传失败：{msg}"},
        )

    r2 = requests.post(
        f"{api.BASE_URL}/voice/clone",
        headers={"Authorization": f"Bearer {api.ZHIPU_API_KEY}"},
        json={
            "model": "glm-tts-clone",
            "voice_name": voice_name,
            "input": "你好呀，我是遇己，现在开始我会用你的声音陪你聊天啦。",
            "file_id": file_id,
        },
        timeout=300,
    )
    if r2.status_code != 200:
        return JSONResponse(status_code=402, content=_safe_json(r2))
    data = r2.json()
    api.save_voice_id(data["voice"])
    return {
        "voice_id": data["voice"],
        "preview_file_id": data.get("file_id", ""),
        "message": "音色克隆成功，之后的回复都会用你的声音说话。",
    }


@app.get("/api/voice/preview")
def voice_preview(file_id: str):
    r = requests.get(
        f"{api.BASE_URL}/files/{file_id}/content",
        headers={"Authorization": f"Bearer {api.ZHIPU_API_KEY}"},
        timeout=120,
    )
    if r.status_code != 200:
        raise HTTPException(status_code=502, detail=_safe_json(r))
    return Response(content=r.content, media_type="audio/wav")


@app.get("/api/voice/sample")
async def voice_sample():
    p = VOICE_DIR / "sample.wav"
    if not p.exists():
        raise HTTPException(status_code=404, detail="sample.wav 不存在")
    return FileResponse(p, media_type="audio/wav")


@app.get("/api/voice/demo")
async def voice_demo():
    p = VOICE_DIR / "local_tts_test.wav"
    if not p.exists():
        raise HTTPException(status_code=404, detail="克隆试听文件不存在（先说一句话生成语音）")
    return FileResponse(p, media_type="audio/wav")


def _safe_json(r: requests.Response):
    try:
        return r.json()
    except Exception:
        return {"code": str(r.status_code), "message": r.text[:300]}


app.mount("/", StaticFiles(directory=str(STATIC_DIR), html=True), name="static")
