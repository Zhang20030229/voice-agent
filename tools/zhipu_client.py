import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "backend"))
import api  # noqa: E402  (loads ZHIPU_API_KEY etc.)


def transcribe(wav_path: str) -> str:
    import requests

    with open(wav_path, "rb") as f:
        r = requests.post(
            f"{api.BASE_URL}/audio/transcriptions",
            headers={"Authorization": f"Bearer {api.ZHIPU_API_KEY}"},
            files={"file": (os.path.basename(wav_path), f, "audio/wav")},
            data={"model": "glm-asr-2512"},
            timeout=120,
        )
    if r.status_code != 200:
        raise RuntimeError(f"{r.status_code}: {r.text}")
    return r.json()["text"]


if __name__ == "__main__":
    import time

    for p in sys.argv[1:]:
        try:
            print(f"--- {p}")
            print(transcribe(p))
            time.sleep(2)
        except Exception as e:
            print(f"ERROR: {e}")
