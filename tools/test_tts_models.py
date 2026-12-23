import sys
import os

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "backend"))
import api
import requests

for model in ["cogtts", "glm-tts"]:
    r = requests.post(
        f"{api.BASE_URL}/audio/speech",
        headers={"Authorization": f"Bearer {api.ZHIPU_API_KEY}"},
        json={
            "model": model,
            "input": "你好，这是一段测试语音。",
            "voice": "tongtong",
            "response_format": "wav",
        },
        timeout=120,
    )
    ct = r.headers.get("content-type", "")
    print(model, r.status_code, ct, len(r.content))
    if r.status_code != 200 or "json" in ct:
        print(r.text[:300])
    else:
        out = f"voice/tts_test_{model}.wav"
        with open(out, "wb") as f:
            f.write(r.content)
        print("saved", out)
