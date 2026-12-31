#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""让 XGO-Duck 用「遇己」的克隆声音说话。

向遇己语音 API（跑在有 NVIDIA 显卡的那台电脑上，见仓库 backend/voice_api.py）合成 WAV，
再决定在哪里播放：
    --play pc     在运行本脚本的电脑上播放（默认）
    --play duck   上传给鸭子，用它自己的 USB 喇叭播放
    --play none   只合成，不播放

  python say.py --status                                检查语音服务连不连得上、令牌对不对
  python say.py "要说的话"                               合成并在本机播放
  python say.py "要说的话" --play duck --ip 10.0.0.5     让鸭子说（说完才返回）
  python say.py "要说的话" --play none --out hello.wav   只保存音频文件
  python say.py stop-duck --ip 10.0.0.5                 让鸭子立刻停止播放
  python say.py --warm "第一句" "第二句"                 提前合成常用台词

配置取自环境变量 VOICE_API_URL / VOICE_API_TOKEN，或脚本同目录的 voice_api_config.json。
只用 Python 标准库。标准输出固定是一行 JSON，进度提示走标准错误。
"""
import argparse
import json
import os
from http.client import HTTPException
import shutil
import struct
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request

DUCK_PORT = 9527
# 鸭子的媒体接口只接受带这个请求头的请求，网页控制台也是这么发的
DUCK_HEADERS = {"X-Device-Test": "1"}
TTS_TIMEOUT = 900  # 引擎冷启动要加载模型，wait=true 时服务端最多等 10 分钟


# ---------------------------------------------------------------- output
def note(msg):
    print(msg, file=sys.stderr, flush=True)


def emit(obj, code=None):
    """输出一行 JSON 并退出。没指定退出码时，ok 不为真按失败退出，调用方看退出码就知道成败。"""
    print(json.dumps(obj, ensure_ascii=False))
    sys.exit(code if code is not None else (0 if obj.get("ok") else 1))


# ---------------------------------------------------------------- config
def load_config():
    url = os.environ.get("VOICE_API_URL", "").strip()
    token = os.environ.get("VOICE_API_TOKEN", "").strip()
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "voice_api_config.json")
    if (not url or not token) and os.path.exists(path):
        try:
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
            url = url or str(data.get("url", "")).strip()
            token = token or str(data.get("token", "")).strip()
        except (OSError, ValueError) as e:
            emit({"ok": False, "error": f"配置文件读不了：{path}（{e}）"})
    if not url or not token:
        emit({
            "ok": False, "error": "没有配置语音服务的地址或令牌",
            "hint": "设置环境变量 VOICE_API_URL、VOICE_API_TOKEN，"
                    "或在脚本同目录放 voice_api_config.json（参考 voice_api_config.example.json）",
        })
    return url.rstrip("/"), token


# ---------------------------------------------------------------- http
def fetch(method, url, headers=None, data=None, timeout=30):
    """返回 (状态码, 响应头, 响应体字节)。4xx/5xx 不抛异常，照样返回；连不上则抛 OSError。"""
    req = urllib.request.Request(url, data=data, headers=headers or {}, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, r.headers, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.headers, e.read()


def api_call(method, url, token, path, payload=None, timeout=30):
    headers = {"Authorization": f"Bearer {token}"}
    body = None
    if payload is not None:
        headers["Content-Type"] = "application/json"
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    return fetch(method, url + path, headers, body, timeout)


def check_status(url, token):
    """问 /v1/health：既验证连得上，也验证令牌。"""
    try:
        status, _, body = api_call("GET", url, token, "/v1/health", timeout=10)
    except (OSError, HTTPException) as e:  # 连接被拒、超时、域名解析失败都算
        return {
            "ok": False, "reachable": False, "url": url, "error": f"连不上语音服务：{e}",
            "hint": "确认两台电脑在同一个 Wi-Fi；笔记本上运行了 start_api.bat；笔记本防火墙放行了端口",
        }
    if status != 200:
        return {"ok": False, "reachable": True, "url": url, "error": f"HTTP {status}: {body[:200]!r}"}
    data = json.loads(body.decode("utf-8"))
    data.update(reachable=True, url=url)
    data["ok"] = data.get("auth") == "ok"
    if not data["ok"]:
        data["error"] = "令牌不对" if data.get("auth") == "invalid" else "没有配置令牌"
    return data


# ---------------------------------------------------------------- audio
def wav_info(data):
    """返回 (时长毫秒, 采样率, 声道数, 位深)。不是 WAV 时抛 ValueError。"""
    if data[:4] != b"RIFF" or data[8:12] != b"WAVE":
        raise ValueError("拿到的不是 WAV 音频")
    pos, fmt, size = 12, None, 0
    while pos + 8 <= len(data):
        cid, clen = struct.unpack_from("<4sI", data, pos)
        if cid == b"fmt ":
            fmt = struct.unpack_from("<HHIIHH", data, pos + 8)
        elif cid == b"data":
            size = clen
            break
        pos += 8 + clen + (clen & 1)
    if not fmt or not size:
        raise ValueError("WAV 头不完整")
    _audio_format, channels, rate, _byte_rate, _block_align, bits = fmt
    return round(size / (rate * channels * bits // 8) * 1000), rate, channels, bits


def synthesize(url, token, text, speed):
    note(f"合成中：{text[:30]}{'…' if len(text) > 30 else ''}"
         "（引擎没加载过的话，第一次要等 1～4 分钟）")
    t0 = time.time()
    try:
        status, headers, body = api_call(
            "POST", url, token, "/v1/tts", {"text": text, "speed": speed, "wait": True}, TTS_TIMEOUT
        )
    except (OSError, HTTPException) as e:
        emit({"ok": False, "error": f"连不上语音服务：{e}", "hint": "先运行 python say.py --status 检查连接"})
    if status != 200:
        try:
            detail = json.loads(body.decode("utf-8"))
        except ValueError:
            detail = {"message": body[:200].decode("utf-8", "replace")}
        emit({
            "ok": False, "http": status, "code": detail.get("code"),
            "error": detail.get("message") or detail.get("detail") or f"HTTP {status}",
        })
    if headers.get("Content-Type", "").startswith("audio/wav"):
        return body, headers.get("X-Audio-Key", ""), headers.get("X-Cache") == "HIT", round((time.time() - t0) * 1000)
    emit({"ok": False, "error": f"语音服务返回了意外的内容：{headers.get('Content-Type')}", "http": status})


def play_pc(path):
    """在运行本脚本的电脑上播放，阻塞到播完。返回用的播放方式。"""
    if sys.platform == "win32":
        import winsound

        winsound.PlaySound(str(path), winsound.SND_FILENAME)
        return "winsound"
    candidates = [["afplay", str(path)]] if sys.platform == "darwin" else []
    candidates += [["aplay", "-q", str(path)], ["paplay", str(path)]]
    for cmd in candidates:
        if shutil.which(cmd[0]):
            subprocess.run(cmd, check=False)
            return cmd[0]
    note(f"这台电脑没有可用的命令行播放器，音频保存在 {path}")
    return "none"


# ---------------------------------------------------------------- duck
def duck_ip(args):
    ip = getattr(args, "ip", None) or os.environ.get("XGODUCK_IP", "").strip()
    if not ip:
        emit({
            "ok": False, "error": "不知道鸭子的地址",
            "hint": "加 --ip <鸭子的IP>，或设置环境变量 XGODUCK_IP"
                    "（鸭子开机时 LED 会滚动显示 IP，也可以用 duck.py find 扫描）",
        })
    return ip


class DuckUnreachable(Exception):
    """连不上鸭子：地址不对、鸭子没开机，或者这台电脑和鸭子不在同一个网络。"""


def duck(method, ip, path, body=None, raw=None, timeout=30):
    """向鸭子发请求。连不上时抛 DuckUnreachable，由调用方统一变成一行 JSON。"""
    headers = dict(DUCK_HEADERS)
    if raw is not None:
        headers["Content-Type"] = "audio/wav"
        data = raw
    elif body is not None:
        headers["Content-Type"] = "application/json"
        data = json.dumps(body).encode("utf-8")
    else:
        data = None
    try:
        return fetch(method, f"http://{ip}:{DUCK_PORT}{path}", headers, data, timeout)
    except (OSError, HTTPException) as e:
        raise DuckUnreachable(f"连不上鸭子 {ip}:{DUCK_PORT}（{e}）") from e


def duck_call(func, *args):
    """执行一个和鸭子打交道的函数；连不上时输出一行 JSON 并以失败退出。"""
    try:
        return func(*args)
    except DuckUnreachable as e:
        emit({
            "ok": False, "error": str(e),
            "hint": "确认鸭子开着机、--ip 填的是鸭子自己的地址，并且这台电脑和鸭子在同一个 Wi-Fi",
        })


def duck_error(body):
    try:
        parsed = json.loads(body.decode("utf-8"))
        return str(parsed.get("error") or parsed.get("detail") or body[:200])
    except ValueError:
        return body[:200].decode("utf-8", "replace")


def duck_hint(message):
    m = message.lower()
    if "usb audio" in m or "unavailable" in m or "host mode" in m:
        return "鸭子没检测到 USB 喇叭：在鸭子的 USB-C 扩展坞上接一个 USB 喇叭（主板自己不会发声），" \
               "或者先用 --play pc 从电脑出声"
    if "busy" in m:
        return "鸭子正在播放或录音：先执行 python say.py stop-duck --ip <鸭子的IP>"
    return None


def fail_duck(status, body, step):
    message = duck_error(body)
    note(f"鸭子{step}失败：HTTP {status} {message}")
    return {"ok": False, "error": f"鸭子{step}失败：HTTP {status} {message}", "http": status, "hint": duck_hint(message)}


def _is_busy(body):
    m = body.decode("utf-8", "replace").lower()
    return "busy" in m or "stop playback or recording" in m


def _retry_if_busy(ip, step):
    """鸭子在上一次播放（或录音）没收尾时会拒绝上传和播放：停掉再试一次。返回 (状态码, 响应体)。"""
    status, _, body = step()
    if status == 400 and _is_busy(body):
        duck("POST", ip, "/api/media/audio/stop", {})
        time.sleep(0.5)
        status, _, body = step()
    return status, body


def play_duck(ip, wav, volume, wait, duration_ms):
    """上传 -> 播放 ->（可选）轮询到播完。失败时返回带 ok=False 的字典。"""
    play_body = {"source": "upload"}
    if volume is not None:
        play_body["volume"] = volume
    status, body = _retry_if_busy(ip, lambda: duck("POST", ip, "/api/media/upload", raw=wav))
    if status != 200:
        return fail_duck(status, body, "上传")
    status, body = _retry_if_busy(ip, lambda: duck("POST", ip, "/api/media/audio/play", play_body))
    if status != 200:
        return fail_duck(status, body, "播放")
    result = {"played": "duck", "waited": bool(wait)}
    if not wait:
        return result
    # 播放接口立即返回。轮询状态直到播完，调用方就可以在说完之后再做动作。
    seen, duck_error_text = False, ""
    deadline = time.time() + duration_ms / 1000 + 15
    while time.time() < deadline:
        try:
            s, _, b = duck("GET", ip, "/api/media/status", timeout=5)
        except DuckUnreachable:  # 轮询时偶尔一次没应答不算失败，到截止时间再说
            s, b = 0, b""
        if s == 200:
            try:
                parsed = json.loads(b.decode("utf-8"))
            except ValueError:
                parsed = {}
            audio = parsed.get("audio") or {}
            duck_error_text = audio.get("error") or duck_error_text
            if audio.get("state") == "playing":
                seen = True
            elif seen:
                break
        time.sleep(0.25)
    result["finished"] = seen
    if duck_error_text:
        result["duck_error"] = duck_error_text
    return result


def stop_duck(ip):
    status, _, body = duck("POST", ip, "/api/media/audio/stop", {})
    if status != 200:
        return fail_duck(status, body, "停止")
    return {"ok": True, "stopped": True, "ip": ip}


# ---------------------------------------------------------------- main
def main():
    for stream in (sys.stdout, sys.stderr):  # Windows 控制台默认不是 UTF-8，中文 JSON 会写不出去
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(
        description="让 XGO-Duck 用「遇己」的克隆声音说话", formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("text", nargs="?", help="要让鸭子说的话；写 stop-duck 则是让鸭子闭嘴")
    parser.add_argument("--play", choices=["pc", "duck", "none"], default="pc", help="在哪里播放（默认 pc）")
    parser.add_argument("--ip", help="鸭子的 IP，--play duck 和 stop-duck 用；也可用环境变量 XGODUCK_IP")
    parser.add_argument("--speed", type=float, default=1.0, help="语速 0.5～2.0，默认 1.0")
    parser.add_argument("--volume", type=int, default=None, help="鸭子播放音量 0-100，不填保持鸭子当前音量")
    parser.add_argument("--out", help="把 WAV 另存到这个路径")
    parser.add_argument("--no-wait", action="store_true", help="--play duck 时不等鸭子说完就返回")
    parser.add_argument("--warm", nargs="+", metavar="台词", help="预先合成这些台词，不播放")
    parser.add_argument("--status", action="store_true", help="检查语音服务连不连得上、令牌对不对")
    args = parser.parse_args()

    url, token = load_config()
    if args.status:
        result = check_status(url, token)
        emit(result, 0 if result["ok"] else 1)
    if args.warm:
        note(f"预热 {len(args.warm)} 句台词…")
        try:
            status, _, body = api_call(
                "POST", url, token, "/v1/cache/warm", {"texts": args.warm, "speed": args.speed}, TTS_TIMEOUT
            )
        except (OSError, HTTPException) as e:
            emit({"ok": False, "error": f"连不上语音服务：{e}", "hint": "先运行 python say.py --status 检查连接"})
        try:
            result = json.loads(body.decode("utf-8"))
        except ValueError:
            result = {"ok": False, "error": body[:200].decode("utf-8", "replace"), "http": status}
        all_ok = status == 200 and result.get("ok") and all(r.get("ok") for r in result.get("results", []))
        emit(result, 0 if all_ok else 1)
    if args.text is None:
        parser.print_help(sys.stderr)
        sys.exit(2)

    text = args.text.strip()
    if text == "stop-duck":
        emit(duck_call(stop_duck, duck_ip(args)))
    if not text:
        emit({"ok": False, "error": "要说的话是空的"})
    if not 0.5 <= args.speed <= 2.0:
        emit({"ok": False, "error": "--speed 要在 0.5～2.0 之间"})

    wav, key, cached, elapsed_ms = synthesize(url, token, text, args.speed)
    duration_ms = wav_info(wav)[0]
    result = {
        "ok": True, "text": text, "key": key, "cached": cached,
        "duration_ms": duration_ms, "elapsed_ms": elapsed_ms, "play": args.play,
    }
    if args.out:
        with open(args.out, "wb") as f:
            f.write(wav)
        result["out"] = os.path.abspath(args.out)

    if args.play == "pc":
        path = result.get("out")
        if not path:
            fd, path = tempfile.mkstemp(suffix=".wav")
            os.close(fd)
        try:
            with open(path, "wb") as f:
                f.write(wav)
            result["player"] = play_pc(path)
        finally:
            if not args.out:
                os.remove(path)
    elif args.play == "duck":
        result.update(duck_call(play_duck, duck_ip(args), wav, args.volume, not args.no_wait, duration_ms))
        emit(result, 0 if result.get("ok", True) else 1)
    emit(result)


if __name__ == "__main__":
    main()
