# -*- coding: utf-8 -*-
"""遇己语音 API：把本地克隆引擎包成给其他程序 / Agent 调用的 HTTP 接口。

在项目根目录启动（或双击 start_api.bat）：
    python backend/voice_api.py                 # 监听 0.0.0.0:8330
    python backend/voice_api.py --port 8330     # 端口被占时换一个

接口（除 /v1/health 外都要带请求头 Authorization: Bearer <令牌>）：
    GET  /v1/health                  服务与引擎状态，不需要令牌
    POST /v1/tts                     {text, speed?, sample_rate?, wait?} -> audio/wav
    GET  /v1/audio/{key}             重新下载一段已合成的音频
    POST /v1/cache/warm              {texts: [...], speed?} 预先合成常用台词

- 合成结果按「文字 + 语速」缓存在 audio_cache/voice_api/，重复的句子直接返回。
- 引擎没在运行时自动拉起；wait=true 会等到引擎就绪再合成，否则返回 503 ENGINE_LOADING。
- 令牌保存在 .env 的 VOICE_API_TOKEN，首次启动自动生成。令牌等于「用你的声音说话」的权限，
  只放在可信的局域网里用，不要做端口转发或暴露到公网。
"""
import argparse
import ctypes
import hashlib
import io
import logging
import logging.handlers
import os
import re
import secrets
import socket
import subprocess
import sys
import threading
import time
import uuid
import wave
from contextlib import asynccontextmanager
from pathlib import Path

import requests
from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.responses import FileResponse, JSONResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, Field

if __package__:  # python -m uvicorn backend.voice_api:app
    from . import api, engine_manager
else:  # python backend/voice_api.py
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import api
    import engine_manager

ENGINE = engine_manager.LOCAL_TTS
NATIVE_RATE = 24000  # CosyVoice2 的输出采样率
CACHE_DIR = api.ROOT / "audio_cache" / "voice_api"
LOG_PATH = api.ROOT / "audio_cache" / "voice_api.log"
MAX_TEXT = 200  # 单次合成的字数上限
WAIT_TIMEOUT = 600  # wait=true 时最多等引擎多久（秒），冷启动加载模型可能要几分钟
_KEY_RE = re.compile(r"[0-9a-f]{40}(_\d+)?")

log = logging.getLogger("voice_api")
if not log.handlers:
    log.setLevel(logging.INFO)
    _fmt = logging.Formatter("%(asctime)s %(message)s", "%Y-%m-%d %H:%M:%S")
    _sh = logging.StreamHandler()
    _sh.setFormatter(_fmt)
    log.addHandler(_sh)
    try:
        CACHE_DIR.mkdir(parents=True, exist_ok=True)
        _fh = logging.handlers.RotatingFileHandler(
            LOG_PATH, maxBytes=2_000_000, backupCount=3, encoding="utf-8"
        )
        _fh.setFormatter(_fmt)
        log.addHandler(_fh)
    except OSError:
        pass
    log.propagate = False


def load_token() -> str:
    """读取 .env 里的 VOICE_API_TOKEN；没有就生成一个并追加到 .env。"""
    token = os.environ.get("VOICE_API_TOKEN", "").strip()
    if token:
        return token
    token = secrets.token_urlsafe(32)
    env_path = api.ROOT / ".env"
    needs_newline = (
        env_path.exists() and env_path.stat().st_size > 0 and not env_path.read_bytes().endswith(b"\n")
    )
    with open(env_path, "a", encoding="utf-8") as f:
        if needs_newline:
            f.write("\n")
        f.write(f"VOICE_API_TOKEN={token}\n")
    os.environ["VOICE_API_TOKEN"] = token
    return token


_TOKEN = load_token()


class EngineNotReady(Exception):
    """引擎未就绪（没在运行，或模型还在加载）。"""

    def __init__(self, state: dict):
        super().__init__("engine not ready")
        self.state = state

    def describe(self) -> str:
        if self.state.get("starting"):
            return "本地克隆引擎正在启动，加载模型需要 1～4 分钟"
        if self.state.get("loading"):
            return "本地克隆引擎还在加载模型"
        if self.state.get("running"):
            return "本地克隆引擎尚未就绪"
        return "本地克隆引擎没有在运行"


class EngineFailed(Exception):
    """引擎返回了错误。"""


def _norm(text: str) -> str:
    return " ".join(text.split())


def _cache_path(key: str, sample_rate: int) -> Path:
    name = f"{key}.wav" if sample_rate == NATIVE_RATE else f"{key}_{sample_rate}.wav"
    return CACHE_DIR / name


def _wav_duration_ms(data: bytes) -> int:
    with wave.open(io.BytesIO(data)) as w:
        return round(w.getnframes() / w.getframerate() * 1000)


def _resample(data: bytes, rate: int) -> bytes:
    import imageio_ffmpeg

    src = CACHE_DIR / f"_resample_{uuid.uuid4().hex}.wav"
    dst = src.with_name(src.stem + ".out.wav")
    src.write_bytes(data)
    try:
        subprocess.run(
            [
                imageio_ffmpeg.get_ffmpeg_exe(), "-y", "-loglevel", "error",
                "-i", str(src), "-ar", str(rate), "-ac", "1", "-c:a", "pcm_s16le", str(dst),
            ],
            check=True,
            timeout=60,
        )
        return dst.read_bytes()
    finally:
        src.unlink(missing_ok=True)
        dst.unlink(missing_ok=True)


def wait_ready(timeout: float = WAIT_TIMEOUT) -> dict:
    """引擎未运行就拉起，然后等到它就绪。超时抛 EngineNotReady，加载失败抛 EngineFailed。"""
    engine_manager.ensure_running()
    deadline = time.time() + timeout
    while True:
        h = engine_manager.health()
        if h["ready"]:
            return h
        if h["error"]:
            raise EngineFailed(f"本地克隆引擎加载失败：{h['error'][:300]}")
        if time.time() > deadline:
            raise EngineNotReady(h)
        if not h["running"]:
            engine_manager.ensure_running()
        time.sleep(2)


def synthesize(text: str, speed: float, sample_rate: int, wait: bool) -> tuple[bytes, str, bool]:
    """返回 (WAV 字节, 缓存键, 是否命中缓存)。同一段文字并发请求只合成一次。"""
    key = hashlib.sha1(f"{speed:g}|{text}".encode("utf-8")).hexdigest()
    path = _cache_path(key, sample_rate)
    if path.exists():
        return path.read_bytes(), key, True
    with _locks_guard:
        lock = _locks.setdefault(key, threading.Lock())
    with lock:
        if path.exists():  # 排在后面的同文本请求：前面那个已经合成好了
            return path.read_bytes(), key, True
        native = _cache_path(key, NATIVE_RATE)
        if not native.exists():
            h = engine_manager.health()
            if not h["ready"]:
                if not wait:
                    engine_manager.ensure_running()
                    state = engine_manager.health()
                    state["starting"] = True
                    raise EngineNotReady(state)
                wait_ready()
            r = engine_manager.post("/tts", json={"text": text, "speed": speed})
            if r.status_code == 503:
                raise EngineNotReady(engine_manager.health())
            if r.status_code != 200 or not r.content.startswith(b"RIFF"):
                raise EngineFailed(f"本地克隆引擎返回 {r.status_code}: {r.text[:200]}")
            tmp = native.with_name(f"{native.stem}.{os.getpid()}.tmp")
            tmp.write_bytes(r.content)
            os.replace(tmp, native)
        data = native.read_bytes()
        if sample_rate != NATIVE_RATE:
            data = _resample(data, sample_rate)
            tmp = path.with_name(f"{path.stem}.{os.getpid()}.tmp")
            tmp.write_bytes(data)
            os.replace(tmp, path)
        return data, key, False


_locks_guard = threading.Lock()
_locks: dict[str, threading.Lock] = {}


def _engine_error_response(e: Exception) -> JSONResponse:
    if isinstance(e, EngineNotReady):
        return JSONResponse(
            status_code=503,
            content={
                "code": "ENGINE_LOADING",
                "message": f"{e.describe()}。稍后重试，或带上 wait=true 等它就绪。",
                "retry_after": 15,
                "engine": {k: e.state.get(k) for k in ("running", "ready", "loading", "starting")},
            },
            headers={"Retry-After": "15"},
        )
    return JSONResponse(status_code=502, content={"code": "ENGINE_ERROR", "message": str(e)[:300]})


def _keep_awake() -> None:
    """服务运行期间不让系统因为空闲而睡眠（合盖仍会睡）。只在 Windows 上生效。"""
    if os.name != "nt":
        return
    ES_CONTINUOUS = 0x80000000
    ES_SYSTEM_REQUIRED = 0x00000001
    while True:
        ctypes.windll.kernel32.SetThreadExecutionState(ES_CONTINUOUS | ES_SYSTEM_REQUIRED)
        time.sleep(60)


@asynccontextmanager
async def _lifespan(_app: FastAPI):
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    threading.Thread(target=_keep_awake, daemon=True).start()
    log.info("语音 API 已启动")
    yield


app = FastAPI(title="遇己语音 API", lifespan=_lifespan)
_bearer = HTTPBearer(auto_error=False, description="填 .env 里的 VOICE_API_TOKEN")


def _token_ok(credentials: HTTPAuthorizationCredentials | None) -> bool:
    return bool(
        credentials
        and credentials.credentials
        and secrets.compare_digest(credentials.credentials.encode(), _TOKEN.encode())
    )


def require_token(credentials: HTTPAuthorizationCredentials | None = Depends(_bearer)) -> None:
    if not _token_ok(credentials):
        raise HTTPException(
            status_code=401,
            detail="缺少或错误的令牌：请带请求头 Authorization: Bearer <VOICE_API_TOKEN>",
            headers={"WWW-Authenticate": "Bearer"},
        )


class TTSRequest(BaseModel):
    text: str
    speed: float = Field(1.0, ge=0.5, le=2.0)
    sample_rate: int = Field(NATIVE_RATE, ge=8000, le=48000)
    wait: bool = False  # 引擎未就绪时是否等它加载完


class WarmRequest(BaseModel):
    texts: list[str] = Field(min_length=1, max_length=30)
    speed: float = Field(1.0, ge=0.5, le=2.0)


@app.middleware("http")
async def _log_requests(request: Request, call_next):
    t0 = time.time()
    response = await call_next(request)
    client = request.client.host if request.client else "-"
    log.info(
        "%s %s %s %s %.0fms",
        client, request.method, request.url.path, response.status_code, (time.time() - t0) * 1000,
    )
    return response


@app.get("/v1/health")
def health(credentials: HTTPAuthorizationCredentials | None = Depends(_bearer)):
    h = engine_manager.health()
    return {
        "service": "yuji-voice-api",
        "ok": True,
        "auth": "none" if credentials is None else ("ok" if _token_ok(credentials) else "invalid"),
        "engine": {k: h.get(k) for k in ("running", "ready", "loading", "warm")},
        "error": h.get("error", ""),
    }


@app.post("/v1/tts")
def tts(req: TTSRequest, _=Depends(require_token)):
    # 普通 def：合成会阻塞到引擎返回，交给线程池执行，不占事件循环
    text = _norm(req.text)
    if not text:
        raise HTTPException(status_code=422, detail="text 不能为空")
    if len(text) > MAX_TEXT:
        raise HTTPException(status_code=413, detail=f"单次最多 {MAX_TEXT} 字，现在是 {len(text)} 字，请分段")
    try:
        data, key, hit = synthesize(text, req.speed, req.sample_rate, req.wait)
    except (EngineNotReady, EngineFailed) as e:
        return _engine_error_response(e)
    log.info("tts %d字 key=%s %s", len(text), key[:12], "缓存命中" if hit else "新合成")
    return Response(
        content=data,
        media_type="audio/wav",
        headers={
            "X-Cache": "HIT" if hit else "MISS",
            "X-Audio-Key": key,
            "X-Duration-Ms": str(_wav_duration_ms(data)),
            "Cache-Control": "no-store",
        },
    )


@app.get("/v1/audio/{key}")
def audio(key: str, _=Depends(require_token)):
    if not _KEY_RE.fullmatch(key):
        raise HTTPException(status_code=404, detail="没有这段音频")
    base, _, rate = key.partition("_")
    path = _cache_path(base, int(rate) if rate else NATIVE_RATE)
    if not path.exists():
        raise HTTPException(status_code=404, detail="没有这段音频（缓存可能已清理），请重新合成")
    return FileResponse(path, media_type="audio/wav")


@app.post("/v1/cache/warm")
def warm(req: WarmRequest, _=Depends(require_token)):
    results = []
    for raw in req.texts:
        text = _norm(raw)
        t0 = time.time()
        try:
            if not text:
                raise HTTPException(status_code=422, detail="text 不能为空")
            if len(text) > MAX_TEXT:
                raise HTTPException(status_code=413, detail=f"单次最多 {MAX_TEXT} 字")
            data, key, hit = synthesize(text, req.speed, NATIVE_RATE, wait=True)
            results.append({
                "text": text, "ok": True, "key": key, "cached": hit,
                "duration_ms": _wav_duration_ms(data), "elapsed_ms": round((time.time() - t0) * 1000),
            })
        except HTTPException as e:
            results.append({"text": text, "ok": False, "error": str(e.detail)})
        except (EngineNotReady, EngineFailed) as e:
            results.append({
                "text": text, "ok": False,
                "error": e.describe() if isinstance(e, EngineNotReady) else str(e)[:200],
            })
    return {"ok": True, "count": len(results), "results": results}


def set_console_title(port: int) -> None:
    """窗口标题用中文。.bat 文件里只能写 ASCII（cmd 解析含中文的批处理会出错），所以由这里设置。"""
    if os.name == "nt":
        ctypes.windll.kernel32.SetConsoleTitleW(f"遇己语音 API  -  端口 {port}")


def _lan_addresses(host: str) -> list[str]:
    if host not in ("0.0.0.0", "::", ""):
        return [host]
    try:
        ips = sorted({ip for ip in socket.gethostbyname_ex(socket.gethostname())[2] if ":" not in ip})
    except OSError:
        ips = []
    return ips or ["127.0.0.1"]


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="遇己语音 API")
    parser.add_argument("--host", default="0.0.0.0", help="监听地址，默认对所有网卡开放（局域网内调用）")
    parser.add_argument("--port", type=int, default=8330)
    args = parser.parse_args()
    set_console_title(args.port)
    print("=" * 60)
    print("  遇己语音 API")
    for ip in _lan_addresses(args.host):
        print(f"    地址   http://{ip}:{args.port}")
    print(f"    电脑名 http://{socket.gethostname()}:{args.port}")
    print("    令牌在 .env 的 VOICE_API_TOKEN；其他程序调用见 skills/duck-voice")
    print("=" * 60, flush=True)
    import uvicorn

    uvicorn.run(app, host=args.host, port=args.port, log_level="warning", access_log=False)
