# -*- coding: utf-8 -*-
"""穷举智谱各端点/模型组合，找出 Coding Plan Key 可用的语音能力。"""
import os
import sys

import requests

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "backend"))
import api  # noqa: E402  (loads ZHIPU_API_KEY etc.)

KEY = api.ZHIPU_API_KEY
BASES = [
    ("标准", "https://open.bigmodel.cn/api/paas/v4"),
    ("Coding", "https://open.bigmodel.cn/api/coding/paas/v4"),
]
H = {"Authorization": f"Bearer {KEY}"}


def show(tag, r, maxlen=260):
    ct = r.headers.get("content-type", "")
    if "audio" in ct or "octet-stream" in ct:
        print(f"[{tag}] {r.status_code} {ct} bytes={len(r.content)}")
    else:
        body = r.text[:maxlen].replace("\n", " ")
        print(f"[{tag}] {r.status_code} {body}")


sample = open("voice/sample.wav", "rb").read()

print("=" * 30, "1) TTS 模型 x 端点", "=" * 30)
for name, base in BASES:
    for model in ["glm-tts", "cogtts", "glm-tts-clone"]:
        try:
            r = requests.post(
                f"{base}/audio/speech",
                headers=H,
                json={"model": model, "input": "你好，这是测试。", "voice": "tongtong"},
                timeout=90,
            )
            show(f"TTS {name} {model}", r)
        except Exception as e:
            print(f"[TTS {name} {model}] EXC {e}")

print("=" * 30, "2) ASR x 端点", "=" * 30)
for name, base in BASES:
    try:
        r = requests.post(
            f"{base}/audio/transcriptions",
            headers=H,
            files={"file": ("a.wav", sample, "audio/wav")},
            data={"model": "glm-asr-2512"},
            timeout=90,
        )
        show(f"ASR {name}", r)
    except Exception as e:
        print(f"[ASR {name}] EXC {e}")

print("=" * 30, "3) 文件上传: 端点 x purpose x 参数顺序", "=" * 30)
for name, base in BASES:
    for purpose in ["voice-clone-input", "file-extract", "batch"]:
        for order in ["file_first", "purpose_first"]:
            try:
                if order == "file_first":
                    r = requests.post(
                        f"{base}/files",
                        headers=H,
                        files={"file": ("sample.wav", sample, "audio/wav")},
                        data={"purpose": purpose},
                        timeout=90,
                    )
                else:
                    r = requests.post(
                        f"{base}/files",
                        headers=H,
                        data={"purpose": purpose},
                        files={"file": ("sample.wav", sample, "audio/wav")},
                        timeout=90,
                    )
                show(f"UPLOAD {name} {purpose} {order}", r)
            except Exception as e:
                print(f"[UPLOAD {name} {purpose} {order}] EXC {e}")

print("=" * 30, "4) voice/clone 直接调用(伪file_id) x 端点", "=" * 30)
for name, base in BASES:
    try:
        r = requests.post(
            f"{base}/voice/clone",
            headers=H,
            json={"model": "glm-tts-clone", "voice_name": "probe_test", "input": "你好", "file_id": "probe-invalid-id"},
            timeout=90,
        )
        show(f"CLONE {name}", r)
    except Exception as e:
        print(f"[CLONE {name}] EXC {e}")

print("=" * 30, "5) 其他可能的音色端点", "=" * 30)
for name, base in BASES:
    for path in ["/voice/clone", "/voices", "/voice/list"]:
        try:
            r = requests.get(f"{base}{path}", headers=H, timeout=60)
            show(f"GET {name} {path}", r)
        except Exception as e:
            print(f"[GET {name} {path}] EXC {e}")

print("=" * 30, "6) 对话端点对照", "=" * 30)
for name, base in BASES:
    try:
        r = requests.post(
            f"{base}/chat/completions",
            headers=H,
            json={"model": "glm-4.7", "messages": [{"role": "user", "content": "hi"}], "max_tokens": 4},
            timeout=60,
        )
        show(f"CHAT {name} glm-4.7", r, 160)
    except Exception as e:
        print(f"[CHAT {name}] EXC {e}")
