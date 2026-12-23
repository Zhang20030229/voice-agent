import requests

BASE = "http://127.0.0.1:8320"
r = requests.post(f"{BASE}/api/voice/clone", timeout=300)
print("clone", r.status_code)
print(r.text[:500])
