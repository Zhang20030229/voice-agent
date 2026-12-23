/* 遇己 · 声音分身 前端逻辑 */

const $ = (id) => document.getElementById(id);
const chatEl = $("chat");
const inputEl = $("input");
const player = $("player");
const logo = $("logoOrb");
const API_BASE = location.pathname.replace(/\/[^/]*$/, "/");

function apiUrl(path) {
  return `${API_BASE}${path.replace(/^\//, "")}`;
}

/* ---------------- iOS 视口高度同步 ----------------
   iPhone 上 100vh 不随地址栏/键盘收缩，会导致输入栏溢出屏幕；
   这里用 visualViewport 实时高度写入 CSS 变量 --app-h。 */
function syncViewportHeight() {
  const vv = window.visualViewport;
  const h = vv && Math.abs(vv.scale - 1) < 0.01 ? vv.height : window.innerHeight;
  document.documentElement.style.setProperty("--app-h", `${h}px`);
}

function scrollChatToBottom() {
  chatEl.scrollTop = chatEl.scrollHeight;
}

syncViewportHeight();
window.addEventListener("resize", syncViewportHeight);
window.addEventListener("orientationchange", () => {
  syncViewportHeight();
  setTimeout(scrollChatToBottom, 250);
});
if (window.visualViewport) {
  // 键盘弹出/收起时保持输入栏可见并滚动到最新消息
  window.visualViewport.addEventListener("resize", () => {
    syncViewportHeight();
    scrollChatToBottom();
  });
}

const state = {
  sessionId: crypto.randomUUID ? crypto.randomUUID().slice(0, 12) : String(Date.now()),
  voiceReady: false,
  autoSpeak: localStorage.getItem("optAutoSpeak") !== "0",
  autoSend: localStorage.getItem("optAutoSend") !== "0",
  sending: false,
  recognizing: false,
  recognition: null,
  sampleFile: null,
};

/* ---------------- 初始化 ---------------- */

function addMsg(role, text) {
  const wrap = document.createElement("div");
  wrap.className = `msg ${role}`;
  const av = document.createElement("div");
  av.className = "avatar";
  av.textContent = role === "ai" ? "己" : "我";
  const col = document.createElement("div");
  col.style.display = "flex";
  col.style.flexDirection = "column";
  col.style.minWidth = "0";
  const bubble = document.createElement("div");
  bubble.className = "bubble";
  bubble.textContent = text;
  col.appendChild(bubble);

  if (role === "ai" && text) {
    const tools = document.createElement("div");
    tools.className = "msg-tools";
    const play = document.createElement("button");
    play.className = "tool-btn";
    play.title = "用我的声音重听";
    play.textContent = "🔊 重听";
    play.onclick = () => speak(text);
    tools.appendChild(play);
    col.appendChild(tools);
  }

  wrap.appendChild(av);
  wrap.appendChild(col);
  chatEl.appendChild(wrap);
  chatEl.scrollTop = chatEl.scrollHeight;
  return bubble;
}

function addTip(text) {
  const tip = document.createElement("div");
  tip.className = "system-tip";
  tip.textContent = text;
  chatEl.appendChild(tip);
  chatEl.scrollTop = chatEl.scrollHeight;
  return tip;
}

async function refreshVoiceStatus(silent = true) {
  const badge = $("voiceBadge");
  const pill = $("voiceState");
  try {
    const r = await fetch(apiUrl("/api/voice/status"));
    const d = await r.json();
    state.voiceReady = d.ready || d.local_ready;
    if (d.local_ready) {
      badge.textContent = "本地克隆音色已就绪 · 正在用你的声音说话";
      badge.className = "sub ok";
      pill.textContent = "本地克隆 · 已就绪";
      pill.className = "pill ok";
      $("cloneHint").textContent = "本地 CosyVoice2 引擎已用你的声音样本（来自视频）做零样本克隆，无需任何 API 费用。";
    } else if (d.ready) {
      badge.textContent = "音色已就绪 · 正在用你的声音说话";
      badge.className = "sub ok";
      pill.textContent = "已克隆";
      pill.className = "pill ok";
      $("cloneHint").textContent = `音色 ID：${d.voice_id}（来自你的视频声音样本）`;
    } else {
      badge.textContent = d.local_loading ? "本地声音克隆引擎加载中…" : "尚未克隆音色 · 语音回复将用系统声音";
      badge.className = "sub warn";
      pill.textContent = d.local_loading ? "加载中…" : "未克隆";
      pill.className = "pill";
      if (!silent) {
        if (!d.local_loading) addTip("提示：请用 start.bat 启动（会同时拉起本地声音克隆引擎）；或点右上角 ⚙ →「克隆我的声音」走智谱云端克隆。");
      }
    }
  } catch (e) {
    badge.textContent = "无法连接服务，请确认后端已启动";
    badge.className = "sub warn";
  }
}

/* ---------------- 对话 ---------------- */

async function send(text) {
  text = (text || inputEl.value).trim();
  if (!text || state.sending) return;
  inputEl.value = "";
  inputEl.style.height = "auto";
  addMsg("user", text);
  state.sending = true;
  $("btnSend").disabled = true;

  const bubble = addMsg("ai", "");
  const dots = document.createElement("span");
  dots.className = "typing-dots";
  dots.innerHTML = "<i></i><i></i><i></i>";
  bubble.appendChild(dots);

  let full = "";
  try {
    const resp = await fetch(apiUrl("/api/chat"), {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ session_id: state.sessionId, message: text }),
    });
    if (!resp.ok || !resp.body) throw new Error(`HTTP ${resp.status}`);

    const reader = resp.body.getReader();
    const decoder = new TextDecoder();
    let buf = "";
    while (true) {
      const { done, value } = await reader.read();
      if (done) break;
      buf += decoder.decode(value, { stream: true });
      let idx;
      while ((idx = buf.indexOf("\n\n")) >= 0) {
        const frame = buf.slice(0, idx);
        buf = buf.slice(idx + 2);
        let event = "message", data = "";
        for (const line of frame.split("\n")) {
          if (line.startsWith("event:")) event = line.slice(6).trim();
          else if (line.startsWith("data:")) data += line.slice(5).trim();
        }
        if (!data) continue;
        let payload;
        try { payload = JSON.parse(data); } catch { continue; }
        if (event === "delta" && payload.text) {
          if (dots.parentNode) dots.remove();
          full += payload.text;
          bubble.textContent = full;
          chatEl.scrollTop = chatEl.scrollHeight;
        } else if (event === "error") {
          throw new Error(payload.message || "服务出错");
        }
      }
    }
  } catch (e) {
    if (dots.parentNode) dots.remove();
    bubble.textContent = full || `出错了：${e.message}`;
  } finally {
    state.sending = false;
    $("btnSend").disabled = false;
    inputEl.focus();
  }

  if (full && state.autoSpeak) speak(full);
}

/* ---------------- 语音合成（克隆音色 + 浏览器降级） ---------------- */

async function speak(text) {
  text = String(text).trim();
  if (!text) return;
  stopSpeak();
  const isRetry = state.speakRetryText === text;
  state.speakRetryText = text;
  if (!isRetry) state.speakRetryCount = 0;
  const attempt = text + "|" + Date.now();
  state.speakAttempt = attempt;
  try {
    const r = await fetch(apiUrl("/api/tts"), {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ text }),
    });
    if (r.ok) {
      const ct = r.headers.get("content-type") || "";
      if (ct.startsWith("audio")) {
        const blob = await r.blob();
        await playBlob(blob);
        refreshVoiceStatus(true);
        return;
      }
    }
    const err = await r.json().catch(() => ({}));
    if (err.code === "ENGINE_LOADING") {
      addTip("本地声音克隆引擎还在加载（首次约 30-60 秒），加载好后会自动用你的声音重播这条消息…");
      const stamp = state.speakAttempt;
      state.speakRetryCount = (state.speakRetryCount || 0) + 1;
      if (state.speakRetryCount > 4) {
        addTip("克隆引擎加载超时，这条先用系统声音朗读。");
        browserSpeak(text);
        return;
      }
      setTimeout(async () => {
        if (state.speakAttempt !== stamp) return;
        const t = text;
        state.speakAttempt = null;
        await speak(t);
      }, 15000);
      return;
    }
    if (err.code === "1113") {
      addTip("智谱语音接口余额不足（1113）：已自动改用本地克隆引擎/系统声音。");
    } else if (err.message) {
      addTip(`语音合成失败：${err.message}`);
    }
  } catch (e) {
    /* fallthrough */
  }
  browserSpeak(text);
}

function playBlob(blob) {
  return new Promise((resolve) => {
    player.src = URL.createObjectURL(blob);
    logo.classList.add("speaking");
    player.onended = () => {
      logo.classList.remove("speaking");
      URL.revokeObjectURL(player.src);
      resolve();
    };
    player.onerror = () => {
      logo.classList.remove("speaking");
      resolve();
    };
    player.play().catch(() => {
      logo.classList.remove("speaking");
      resolve();
    });
  });
}

function stopSpeak() {
  player.pause();
  player.onended = null;
  logo.classList.remove("speaking");
  if ("speechSynthesis" in window) speechSynthesis.cancel();
}

function pickZhVoice() {
  const vs = speechSynthesis.getVoices();
  return (
    vs.find((v) => /zh[-_]CN/i.test(v.lang) && /xiaoxiao|yunxi|yunyang|huihui|yaoyao/i.test(v.name)) ||
    vs.find((v) => /zh[-_]CN/i.test(v.lang)) ||
    vs.find((v) => /^zh/i.test(v.lang)) ||
    null
  );
}

function browserSpeak(text) {
  if (!("speechSynthesis" in window)) return;
  speechSynthesis.cancel();
  const clean = text.replace(/[*#`>_-]/g, "");
  const chunks = clean.match(/[^。！？!?~\n]{1,60}[。！？!?~\n]?/g) || [clean];
  let i = 0;
  const next = () => {
    if (i >= chunks.length) {
      logo.classList.remove("speaking");
      return;
    }
    const u = new SpeechSynthesisUtterance(chunks[i++].trim());
    const v = pickZhVoice();
    if (v) u.voice = v;
    u.lang = "zh-CN";
    u.rate = 1.05;
    u.onend = next;
    u.onerror = next;
    speechSynthesis.speak(u);
  };
  logo.classList.add("speaking");
  next();
}

/* ---------------- 语音识别（浏览器优先） ---------------- */

const SR = window.SpeechRecognition || window.webkitSpeechRecognition;

function setupRecognition() {
  if (!SR) return null;
  const rec = new SR();
  rec.lang = "zh-CN";
  rec.continuous = false;
  rec.interimResults = true;
  rec.maxAlternatives = 1;
  let finalText = "";
  rec.onresult = (e) => {
    let interim = "";
    for (let i = e.resultIndex; i < e.results.length; i++) {
      const t = e.results[i][0].transcript;
      if (e.results[i].isFinal) finalText += t;
      else interim += t;
    }
    inputEl.value = finalText + interim;
    inputEl.style.height = "auto";
    inputEl.style.height = inputEl.scrollHeight + "px";
  };
  rec.onend = () => {
    state.recognizing = false;
    $("btnMic").classList.remove("rec");
    logo.classList.remove("listening");
    if (finalText.trim() && state.autoSend && !state.sending) {
      const t = finalText.trim();
      finalText = "";
      send(t);
    } else {
      finalText = "";
    }
  };
  rec.onerror = (e) => {
    state.recognizing = false;
    $("btnMic").classList.remove("rec");
    logo.classList.remove("listening");
    if (e.error === "not-allowed") addTip("麦克风权限被拒绝，请在浏览器地址栏允许麦克风后重试。");
    else if (e.error === "network") addTip("浏览器语音识别网络异常，可改用打字，或刷新重试。");
  };
  return rec;
}

async function recordFallback() {
  // 无 SpeechRecognition 时：录音 → 后端 ASR（需智谱语音资源）
  try {
    const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
    const rec = new MediaRecorder(stream);
    const parts = [];
    rec.ondataavailable = (e) => parts.push(e.data);
    const stopped = new Promise((res) => (rec.onstop = res));
    rec.start();
    state.recognition = { stop: () => rec.stop() };
    $("btnMic").classList.add("rec");
    logo.classList.add("listening");
    await stopped;
    stream.getTracks().forEach((t) => t.stop());
    $("btnMic").classList.remove("rec");
    logo.classList.remove("listening");
    state.recognition = null;
    const blob = new Blob(parts, { type: rec.mimeType });
    const fd = new FormData();
    fd.append("file", blob, "record.webm");
    const r = await fetch(apiUrl("/api/asr"), { method: "POST", body: fd });
    const d = await r.json();
    if (r.ok && d.text) {
      inputEl.value = d.text;
      if (state.autoSend) send(d.text);
    } else {
      addTip(`语音识别失败：${d.error?.message || d.message || "接口暂不可用"}（当前浏览器不支持在线识别，建议用 Edge/Chrome）`);
    }
  } catch (e) {
    state.recognition = null;
    $("btnMic").classList.remove("rec");
    logo.classList.remove("listening");
  }
}

function toggleMic() {
  if (state.recognizing && state.recognition) {
    state.recognition.stop();
    return;
  }
  state.recognizing = true;
  if (SR) {
    if (!state.recognition) state.recognition = setupRecognition();
    try {
      state.recognition.start();
      $("btnMic").classList.add("rec");
      logo.classList.add("listening");
      inputEl.placeholder = "正在听你说话…";
      setTimeout(() => (inputEl.placeholder = "和「另一个自己」说点什么…"), 1);
    } catch (e) {
      state.recognition = null;
      state.recognizing = false;
    }
  } else {
    state.recognizing = false;
    recordFallback();
  }
}

/* ---------------- 设置 ---------------- */

function bindSettings() {
  $("optAutoSpeak").checked = state.autoSpeak;
  $("optAutoSend").checked = state.autoSend;
  $("optAutoSpeak").onchange = (e) => {
    state.autoSpeak = e.target.checked;
    localStorage.setItem("optAutoSpeak", e.target.checked ? "1" : "0");
  };
  $("optAutoSend").onchange = (e) => {
    state.autoSend = e.target.checked;
    localStorage.setItem("optAutoSend", e.target.checked ? "1" : "0");
  };

  $("btnSettings").onclick = () => $("settingsMask").classList.remove("hidden");
  $("btnCloseSettings").onclick = () => $("settingsMask").classList.add("hidden");
  $("settingsMask").onclick = (e) => {
    if (e.target === $("settingsMask")) $("settingsMask").classList.add("hidden");
  };

  $("btnReset").onclick = () => {
    fetch(apiUrl("/api/reset"), {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ session_id: state.sessionId }),
    });
    chatEl.innerHTML = "";
    greet();
  };

  $("btnHearSample").onclick = () => {
    player.src = apiUrl("/api/voice/sample");
    logo.classList.add("speaking");
    player.onended = () => logo.classList.remove("speaking");
    player.play();
  };

  $("btnHearClone").onclick = () => {
    player.src = apiUrl("/api/voice/demo");
    logo.classList.add("speaking");
    player.onended = () => logo.classList.remove("speaking");
    player.play();
  };

  $("fileSample").onchange = (e) => {
    const f = e.target.files[0];
    if (f) {
      state.sampleFile = f;
      $("fileName").textContent = `已选择：${f.name}`;
    }
  };

  $("btnClone").onclick = cloneVoice;
}

async function cloneVoice() {
  const btn = $("btnClone");
  const hint = $("cloneHint");
  btn.disabled = true;
  hint.textContent = "正在上传声音样本并克隆音色，请稍候…";
  try {
    const fd = new FormData();
    if (state.sampleFile) fd.append("sample", state.sampleFile);
    fd.append("voice_name", "yuji_me_" + Date.now());
    const r = await fetch(apiUrl("/api/voice/clone"), { method: "POST", body: fd });
    const d = await r.json().catch(() => ({}));
    if (r.ok) {
      hint.textContent = d.message || "克隆成功！";
      await refreshVoiceStatus(true);
      if (d.preview_file_id) {
        player.src = apiUrl(`/api/voice/preview?file_id=${encodeURIComponent(d.preview_file_id)}`);
        logo.classList.add("speaking");
        player.onended = () => logo.classList.remove("speaking");
        player.play();
      }
    } else {
      const msg = d.error?.message || d.message || `HTTP ${r.status}`;
      hint.textContent = `克隆失败：${msg}`;
      if (String(d.error?.code) === "1113" || String(d.code) === "1113") {
        hint.textContent = "克隆失败：智谱账户余额不足或未开通语音资源包（错误 1113）。请到 open.bigmodel.cn 充值/领取资源包后重试；当前对话不受影响，语音回复暂用系统声音。";
      } else if (/getProjectId|CustomerOrganization/i.test(msg)) {
        hint.textContent = "克隆失败：当前 Coding Plan 团队 Key 所属组织无法使用文件上传/语音服务。请在 open.bigmodel.cn 使用个人 Key（需开通语音资源）后，把新 Key 填入 .env 再试。";
      }
    }
  } catch (e) {
    hint.textContent = `克隆失败：${e.message}`;
  } finally {
    btn.disabled = false;
  }
}

/* ---------------- 输入框 ---------------- */

function bindInput() {
  inputEl.addEventListener("focus", () => {
    // iOS 键盘弹出动效期间再滚动一次，确保最新消息可见
    setTimeout(scrollChatToBottom, 300);
  });
  inputEl.addEventListener("input", () => {
    inputEl.style.height = "auto";
    inputEl.style.height = Math.min(inputEl.scrollHeight, 120) + "px";
  });
  inputEl.addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.shiftKey && !e.isComposing) {
      e.preventDefault();
      send();
    }
  });
  $("btnSend").onclick = () => send();
  $("btnMic").onclick = toggleMic;
}

/* ---------------- 启动 ---------------- */

function greet() {
  addMsg("ai", "嘿，我在。今天想聊点什么？随便说，我都接得住。");
}

async function boot() {
  bindSettings();
  bindInput();
  greet();
  if ("speechSynthesis" in window) speechSynthesis.getVoices();
  await refreshVoiceStatus(false);
  // 引擎可能晚于页面启动（自动拉起/加载中），持续刷新状态
  setInterval(async () => {
    if (!state.voiceReady || state.recognizing) await refreshVoiceStatus(true);
  }, 8000);
}

boot();
