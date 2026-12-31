---
name: duck-voice
description: 让 XGO-Duck 机器人鸭子用用户本人的克隆声音说话（「遇己」的声音）。只要用户说「让鸭子说…」「鸭子说」「让鸭子出声 / 讲话 / 打招呼 / 喊一句」「用我的声音说…」，或者要在鸭子动作的同时配上语音，就用这个技能——即使用户没提「声音」两个字，只要是要让这只鸭子开口，也算。
---

# 让鸭子用「遇己」的声音说话

语音合成跑在用户的笔记本上（遇己语音 API，CosyVoice2 克隆，需要有 NVIDIA 显卡）。本技能只负责调用它，
再把拿到的 WAV 播出来。脚本 `scripts/say.py` 只用 Python 标准库，这台电脑不需要装任何依赖。

## 第一次使用

把 `scripts/voice_api_config.example.json` 复制成 `scripts/voice_api_config.json`，填上服务地址和令牌，
然后自检一次：

```bash
python scripts/say.py --status
```

`"ok": true` 才能用。地址也可以用环境变量 `VOICE_API_URL`、`VOICE_API_TOKEN` 给。
令牌等于「用用户的声音说话」的权限：不要写进会提交的文件、不要发到聊天里。

## 常用命令

```bash
S=~/.agents/skills/duck-voice/scripts/say.py

python $S "你好呀，我是遇己"                      # 合成，在这台电脑上播放（默认 --play pc）
python $S "你好呀" --play duck --ip 10.0.0.5       # 让鸭子自己的喇叭说，说完才返回
python $S "你好呀" --play duck --ip 10.0.0.5 --no-wait   # 不等说完就返回，可以同时让鸭子做动作
python $S "你好呀" --play none --out hello.wav    # 只拿音频文件
python $S stop-duck --ip 10.0.0.5                 # 让鸭子立刻闭嘴
python $S --warm "你好呀" "收到" "再见"            # 提前合成常用台词
```

标准输出固定是一行 JSON（`key`、`duration_ms`、`cached`、`play`、`elapsed_ms`），进度提示走标准错误。
成功时退出码是 0；失败时是 1，输出的那一行 JSON 里有 `error` 和 `hint`，照着 `hint` 处理即可。

## 要等多久

- **引擎没加载时，第一次调用要等 1～4 分钟**（模型加载），脚本会一直等，不要重复发起。
- 引擎热着的时候，一句新话 4～9 秒；说过的句子直接命中缓存，秒回。
- 所以开场白、口令这类常用台词，会话一开始就先用 `--warm` 合成好。
- 笔记本重启或睡眠之后引擎需要重新加载，第一次又会慢。

## 声音从哪里出来

- `--play pc`：从运行脚本的这台电脑播放。鸭子没接喇叭时用这个，同时可以用 `duck.py mouth` 让鸭子张嘴配合。
- `--play duck`：上传给鸭子，用它自己的 USB 喇叭播放，鸭子的嘴会跟着声音动。
  鸭子主板自己不会发声，需要在它的 USB-C 扩展坞上接 USB 喇叭，并且板子上的 XGO Duck AI App 不低于 0.3.4。
  没接喇叭时脚本会明确提示，这时改用 `--play pc`。
  上一次播放还没收尾时鸭子会拒绝新请求，脚本会先停掉再播，不用自己处理。
  `--volume 0-100` 可以顺手设音量，不填保持鸭子当前音量。

## 连不上时

`--status` 会给出原因，常见的三种：

1. **连不上**：两台电脑不在同一个 Wi-Fi，或者笔记本上的服务没启动（笔记本上运行 `start_api.bat`），
   或者笔记本防火墙没放行端口。
2. **令牌不对**：重新复制笔记本上 `.env` 里的 `VOICE_API_TOKEN`。
3. **引擎没就绪**（`engine.ready` 为 false）：合成时脚本默认会等它加载完，直接调用即可，不要重复发起。

笔记本合盖会睡眠，睡眠期间服务不可用。
