# 遇己 · 声音分身对话智能体

用你自己的声音和你实时聊天的语音智能体。

## 功能

- 💬 **流式对话**：智谱 GLM-4.7（Coding Plan 的 Anthropic 兼容端点），人设"遇己"——你的数字声音分身
- 🔊 **语音回复（核心）**：本地 **CosyVoice2-0.5B GPU 零样本声音克隆**，用你自己的声音样本说话，完全免费、离线可用
- 🎙️ **语音输入**：浏览器在线识别优先；不可用时自动走本地 Whisper（GPU，识别 0.4 秒）
- ⚙️ 设置面板：试听克隆效果 / 听原始样本 / 换克隆样本 / 云端克隆（智谱，可选）

## 快速开始

```bat
双击 start.bat
```

首次使用请先完成下面的「从零安装」。

会同时启动两个服务：

| 服务 | 端口 | 说明 |
|---|---|---|
| 主应用（对话+前端） | 8320 | `python -m uvicorn backend.app:app` |
| 本地克隆引擎 | 8321 | `python -X utf8 engine\local_tts_server.py`，首次加载约 30 秒 |
| 语音 API（给其他程序调用） | 8330 | 双击 `start_api.bat`，见下文「语音 API」 |

浏览器自动打开 http://127.0.0.1:8320 （语音功能请用 Edge / Chrome）。只想让别的程序调用你的声音、不需要聊天网页时，运行 `start_api.bat` 即可。

## 从零安装（新机器 / 新环境）

已验证的环境：Windows + Python 3.11 + NVIDIA 显卡（RTX 4050 6GB）+ torch 2.3.1+cu121，其他配置未测试。

在项目目录下依次执行（示例为 cmd；用 PowerShell 时 `.venv` 下的程序要写成 `.\.venv\Scripts\python.exe`）：

```bat
:: 1) 虚拟环境（用 Python 3.11 创建）
python -m venv .venv

:: 2) 先装 CUDA 版 torch / torchaudio —— 必须在第 3 步之前
.venv\Scripts\python.exe -m pip install torch==2.3.1 torchaudio==2.3.1 --index-url https://download.pytorch.org/whl/cu121

:: 3) 其余依赖
.venv\Scripts\python.exe -m pip install -r requirements.txt

:: 4) 配置：复制模板为 .env，填入 ZHIPU_API_KEY
copy .env.example .env

:: 5) 下载 CosyVoice2 权重（约 5GB，只需一次）到 engine\models\CosyVoice2-0.5B
.venv\Scripts\python.exe engine\download_model.py

:: 6) 放入你自己的声音样本：voice\sample.wav（10~15 秒干净人声，见 voice\README.md）
```

然后双击 `start.bat`（目录下有 `.venv` 时会自动使用它）。Whisper base 模型会在第一次用到本地语音识别时自动下载。没有 `voice\sample.wav` 时对话照常可用，但本地克隆引擎无法加载，语音回复会退回浏览器系统声音。

> 第 2、3 步的顺序不能反：先执行第 3 步的话，pip 会装上 CPU 版 torch，之后第 2 步会因为“版本已满足”被跳过。已经装反时，在第 2 步的命令末尾加上 `--force-reinstall` 重新执行。

## 声音克隆说明

- **本地克隆（零费用）**：把你自己的声音样本保存为 `voice/sample.wav`（10~15 秒干净人声）。本地引擎首次启动时会自动截取中段 9.5 秒生成克隆提示音频，并用本地 Whisper 转写成提示文本（`voice/clone_prompt.wav` + `voice/prompt_text.txt`）。声音样本属于个人数据，已被 `.gitignore` 忽略，不会提交
- 每句回复实时克隆合成：预热后约 10 秒生成 4~8 秒语音（RTX 4050 实测）
- 想换声音（本地）：替换 `voice/sample.wav`，删除 `voice/clone_prompt.wav` 和 `voice/prompt_text.txt`，重启本地引擎后自动重新生成
- 想换声音（云端）：设置 →「换一段样本」上传新音频（会重新自动转写并克隆）

## 语音 API（给其他程序 / Agent 调用）

把本地克隆引擎包成 HTTP 接口，让局域网里其他设备上的程序也能用你的声音说话。双击 `start_api.bat`，或：

```bat
python backend\voice_api.py
```

监听 `0.0.0.0:8330`，启动时会列出本机可用的地址。首次启动会在 `.env` 里自动生成访问令牌 `VOICE_API_TOKEN`；除 `/v1/health` 外，请求都要带请求头 `Authorization: Bearer <VOICE_API_TOKEN>`。

| 接口 | 说明 |
|---|---|
| `GET /v1/health` | 服务与引擎状态，不需要令牌；`auth` 字段为 `ok` / `invalid` / `none`，可用来校验令牌 |
| `POST /v1/tts` | `{"text": "要说的话", "speed": 1.0, "sample_rate": 24000, "wait": true}` → 返回 WAV（单声道 16 位，`sample_rate` 可指定 8000～48000） |
| `GET /v1/audio/{key}` | 按响应头 `X-Audio-Key` 重新下载一段已合成的音频 |
| `POST /v1/cache/warm` | `{"texts": ["第一句", "第二句"]}` 预先合成常用台词 |

- **缓存**：按「文字 + 语速」缓存在 `audio_cache/voice_api/`，重复的句子直接返回（响应头 `X-Cache: HIT`，新合成为 `MISS`）。
- **引擎没在运行时会自动拉起**，首次加载模型要 1～4 分钟。`wait=true` 等到就绪再合成，一次调用就够；`wait=false` 立刻返回 `503 ENGINE_LOADING` 和重试间隔。
- **单次最多 200 字**，超出返回 413，请自行分段。
- 聊天网页和语音 API 共用同一个引擎进程，不会各起一个把显存占满。服务运行期间阻止电脑空闲睡眠（合盖仍会睡）。
- 请求日志（来源 IP、耗时、是否命中缓存）在 `audio_cache/voice_api.log`。

```bat
curl -H "Authorization: Bearer <VOICE_API_TOKEN>" -H "Content-Type: application/json" -d "{\"text\":\"你好呀\",\"wait\":true}" -o hello.wav http://127.0.0.1:8330/v1/tts
```

现成的客户端在 [`skills/duck-voice`](skills/duck-voice/)：让 XGO-Duck 机器人用这个声音说话，只用 Python 标准库，复制到另一台电脑的 `%USERPROFILE%\.agents\skills\` 下即可使用。

> **安全**：令牌等于「用你的声音说话」的权限。只在可信的局域网里用；不要把 8330 端口转发或映射到公网，不要把令牌提交到仓库或贴到聊天记录里。想作废令牌：改掉 `.env` 里的 `VOICE_API_TOKEN`，重启服务，并把新值填到调用方。

## 关于智谱 API（实测结论）

当前 `.env` 配置的是 Coding Plan 团队 Key，实测各接口：

| 接口 | 状态 |
|---|---|
| GLM-4.7 / 4.6 / 4.5v 对话（Anthropic 兼容端点或 coding 端点） | ✅ 套餐内可用 |
| glm-4-flash（标准端点，备用） | ✅ 可用 |
| glm-tts / cogtts / glm-tts-clone 音色克隆 | ❌ 1113 余额不足（独立计费，不在套餐内） |
| glm-asr 语音识别 | ❌ 1113 余额不足 |
| 文件上传 /voice/files | ❌ 团队组织限制（服务端 getProject 报错） |

因此语音克隆与合成改用**本地 CosyVoice2**，不再依赖智谱语音接口；云端克隆按钮保留，充值/换个人 Key 后仍可一键启用（`VOICE_ID` 优先于本地引擎）。

换 Key：编辑 `.env` 的 `ZHIPU_API_KEY` 后重启。

## 环境（已部署完成）

- Python 3.11 + torch 2.3.1+cu121（CUDA 可用，RTX 4050 6GB）
- CosyVoice2-0.5B 权重：`engine/models/CosyVoice2-0.5B`（来自 ModelScope，约 5GB）
- Whisper base：本地语音识别（首次运行自动下载）

## 目录结构

```
voice-agent/
├── .env                     # API Key / 模型 / 音色 ID / 语音 API 令牌
├── .env.example             # 配置模板（复制为 .env 后填写）
├── start.bat                # 一键启动（引擎+主应用+浏览器）
├── start_api.bat            # 只启动语音 API（8330）
├── backend/
│   ├── api.py               # 配置加载与持久化
│   ├── app.py               # FastAPI：对话SSE / TTS三级降级 / ASR / 云端克隆
│   ├── engine_manager.py    # 本地引擎的状态检查与启动（主应用和语音 API 共用，带跨进程锁）
│   ├── voice_api.py         # 语音 API（8330：/v1/health /v1/tts /v1/audio /v1/cache/warm）
│   └── static/              # 前端聊天界面
├── engine/
│   ├── local_tts_server.py  # 本地克隆引擎（8321：/tts /asr /health）
│   ├── CosyVoice/           # 开源引擎（含 Matcha-TTS）
│   ├── models/CosyVoice2-0.5B/
│   └── download_model.py    # 模型下载脚本
├── voice/                   # 自备声音样本（个人数据，不入库，见 voice/README.md）
│   └── sample.wav           # 你的干净人声，10~15 秒；引擎据此自动生成克隆提示音频
├── tools/                   # 排查与测试脚本
├── skills/duck-voice/       # 给其他电脑上的 Agent 用的技能：调用语音 API 让 XGO-Duck 说话
└── audio_cache/
```

## TTS 三级链路

1. 智谱云端克隆音色（配置了 `VOICE_ID` 且有余额时，最优音质）
2. **本地 CosyVoice2 GPU 克隆（当前生效）**
3. 浏览器中文语音（兜底，保证任何情况下都能说话）

## 安全提示

`.env` 里存有你的 API Key 和语音 API 的令牌，`voice/` 里是你的声音样本，都已被 `.gitignore` 忽略。请勿分享 `.env` 和 `voice/`，也不要把它们上传到公开仓库。
