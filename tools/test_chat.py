import sys
import os

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "backend"))
import api
import requests

payload = {
    "model": api.CHAT_MODEL,
    "messages": [
        {"role": "user", "content": "你好，请用一句话自我介绍。"}
    ],
}
r = requests.post(
    f"{api.BASE_URL}/chat/completions",
    headers={"Authorization": f"Bearer {api.ZHIPU_API_KEY}"},
    json=payload,
    timeout=60,
)
print(r.status_code)
print(r.text[:800])
