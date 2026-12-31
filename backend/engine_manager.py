# -*- coding: utf-8 -*-
"""本地克隆引擎（engine/local_tts_server.py，端口 8321）的状态检查与启动。

主应用（backend/app.py）和语音 API（backend/voice_api.py）共用：两个进程启动时都会调用
ensure_running()，用 engine/.engine.lock 做跨进程互斥，避免同时各拉起一个引擎把显存占满。
"""
import ctypes
import os
import subprocess
import sys
import threading
import time

import requests

try:
    from . import api
except ImportError:
    import api

LOCAL_TTS = "http://127.0.0.1:8321"
DOWN = {"running": False, "ready": False, "loading": False, "error": "", "warm": False}
_LOCK_FILE = api.ROOT / "engine" / ".engine.lock"
_THREAD_LOCK = threading.Lock()
# 连接超时单独设短：引擎开着时连接只要十几毫秒；而有的机器上连接没在监听的本机端口
# 要等 2 秒才被拒绝（过滤驱动丢包而不是拒绝），不设短的话引擎没开时每次状态检查都会卡满超时
CONNECT_TIMEOUT = 0.4
# 访问本机引擎不走代理、也不读环境变量里的代理设置：回环地址用不着代理，开了反而可能绕远路
_session = requests.Session()
_session.trust_env = False


def health(timeout: float = 2.0) -> dict:
    """引擎的 /health；连不上时返回 DOWN（running=False）。"""
    try:
        r = _session.get(f"{LOCAL_TTS}/health", timeout=(CONNECT_TIMEOUT, timeout))
        if r.status_code == 200:
            return {"running": True, **r.json()}
    except requests.RequestException:
        pass
    return dict(DOWN)


def post(path: str, **kwargs) -> requests.Response:
    """向引擎发 POST，同样不走代理。kwargs 原样传给 requests。"""
    kwargs.setdefault("timeout", (CONNECT_TIMEOUT, 600))
    return _session.post(f"{LOCAL_TTS}{path}", **kwargs)


def _pid_alive(pid: int) -> bool:
    if os.name != "nt":
        try:
            os.kill(pid, 0)
        except OSError:
            return False
        return True
    PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
    handle = ctypes.windll.kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not handle:
        return False
    ctypes.windll.kernel32.CloseHandle(handle)
    return True


def _lock_is_live() -> bool:
    """锁文件是否表示「另一个进程刚拉起了引擎，它还在启动」。"""
    try:
        st = _LOCK_FILE.stat()
    except OSError:
        return False
    if time.time() - st.st_mtime < 5:  # 刚创建、还没来得及写 pid
        return True
    try:
        pid = int(_LOCK_FILE.read_text().strip() or 0)
    except (OSError, ValueError):
        return False
    return pid > 0 and _pid_alive(pid)


def _release_when_up(proc: subprocess.Popen) -> None:
    """引擎开始监听或进程退出后删掉锁文件，之后别的进程可以再次拉起。"""
    while proc.poll() is None and not health(1.0)["running"]:
        time.sleep(1)
    _LOCK_FILE.unlink(missing_ok=True)


def ensure_running() -> bool:
    """引擎在运行（或已被本进程/别的进程拉起）时返回 True；脚本不存在或拉起失败返回 False。"""
    with _THREAD_LOCK:
        if health()["running"]:
            return True
        script = api.ROOT / "engine" / "local_tts_server.py"
        if not script.exists():
            return False
        _LOCK_FILE.parent.mkdir(parents=True, exist_ok=True)
        for _ in range(2):
            try:
                fd = os.open(str(_LOCK_FILE), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                break
            except FileExistsError:
                if _lock_is_live():
                    return True  # 另一个进程正在拉起，交给它
                _LOCK_FILE.unlink(missing_ok=True)  # 上次没清理干净的残留锁
        else:
            return False
        try:
            os.write(fd, str(os.getpid()).encode())
            os.close(fd)
            flags = 0
            if os.name == "nt":
                flags = subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.DETACHED_PROCESS
            logf = open(api.ROOT / "engine" / "engine.log", "ab")
            proc = subprocess.Popen(
                [sys.executable, "-X", "utf8", str(script)],
                cwd=str(api.ROOT),
                stdout=logf,
                stderr=subprocess.STDOUT,
                creationflags=flags,
            )
            print(f"[engine_manager] 已启动本地克隆引擎 pid={proc.pid}", flush=True)
            # 改记引擎自己的进程号：拉起它的进程退出了，锁照样有效，别的进程不会重复拉起第二个引擎
            _LOCK_FILE.write_text(str(proc.pid))
        except Exception as e:
            print(f"[engine_manager] 启动本地引擎失败: {e}", flush=True)
            _LOCK_FILE.unlink(missing_ok=True)
            return False
        threading.Thread(target=_release_when_up, args=(proc,), daemon=True).start()
        return True
