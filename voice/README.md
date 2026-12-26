# voice/ —— 你的声音样本

这里放本地声音克隆用的样本。声音属于个人数据，本目录除本文件外都已被 `.gitignore` 忽略，不会被提交。

| 文件 | 由谁生成 | 说明 |
|---|---|---|
| `sample.wav` | 你自己放入 | 10~15 秒干净人声（不要带背景音乐），文件名必须是 `sample.wav` |
| `clone_prompt.wav` | 本地引擎首次启动时自动生成 | 从 `sample.wav` 截取的 9.5 秒克隆提示音频 |
| `prompt_text.txt` | 本地引擎首次启动时自动生成 | 提示音频的文字稿（本地 Whisper 转写） |

- 没放入 `sample.wav` 时对话照常可用，但本地克隆引擎无法加载，语音回复会退回浏览器系统声音
- 想换声音：替换 `sample.wav`，删掉 `clone_prompt.wav` 和 `prompt_text.txt`，然后重启本地引擎
