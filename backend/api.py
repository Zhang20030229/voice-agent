import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

ZHIPU_API_KEY = os.environ.get("ZHIPU_API_KEY", "")
BASE_URL = "https://open.bigmodel.cn/api/paas/v4"
ANTHROPIC_BASE_URL = "https://open.bigmodel.cn/api/anthropic"
CHAT_MODEL = os.environ.get("CHAT_MODEL", "glm-4.7")
VOICE_ID = os.environ.get("VOICE_ID", "")


def save_voice_id(voice_id: str) -> None:
    """Persist VOICE_ID into the .env file."""
    global VOICE_ID
    VOICE_ID = voice_id
    env_path = ROOT / ".env"
    lines = []
    found = False
    if env_path.exists():
        for line in env_path.read_text(encoding="utf-8-sig").splitlines():
            if line.startswith("VOICE_ID="):
                lines.append(f"VOICE_ID={voice_id}")
                found = True
            else:
                lines.append(line)
    if not found:
        lines.append(f"VOICE_ID={voice_id}")
    env_path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def load_env(env_path: str) -> None:
    global ZHIPU_API_KEY, CHAT_MODEL
    if not os.path.exists(env_path):
        return
    with open(env_path, "r", encoding="utf-8-sig") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            os.environ[k.strip()] = v.strip()
    ZHIPU_API_KEY = os.environ.get("ZHIPU_API_KEY", ZHIPU_API_KEY)
    CHAT_MODEL = os.environ.get("CHAT_MODEL", CHAT_MODEL)
    globals()["VOICE_ID"] = os.environ.get("VOICE_ID", globals()["VOICE_ID"])


load_env(str(ROOT / ".env"))
