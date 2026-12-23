import json
import requests

BASE = "http://127.0.0.1:8320"

r = requests.post(
    f"{BASE}/api/chat",
    json={"session_id": "test1", "message": "今天有点累，就想找人随便聊聊。"},
    stream=True,
    timeout=120,
)
print("chat", r.status_code)
full = ""
for line in r.iter_lines(decode_unicode=True):
    if not line or not line.startswith("data:"):
        continue
    data = line[5:].strip()
    try:
        evt = json.loads(data)
    except json.JSONDecodeError:
        continue
    if "delta" in evt:
        full += evt["delta"]
    elif "text" in evt and evt.get("text"):
        full = evt["text"]
    elif "message" in evt:
        print("ERROR EVT:", evt)
with open("e2e_chat_result.txt", "w", encoding="utf-8") as f:
    f.write(full)
print("reply_len", len(full))

r2 = requests.post(f"{BASE}/api/tts", json={"text": "你好呀"}, timeout=60)
print("tts", r2.status_code, r2.text[:200])

r3 = requests.get(f"{BASE}/")
print("index", r3.status_code, len(r3.content), "app.js" in r3.text)
