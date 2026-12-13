// Model identity comes from the active VM, never the selected deployment form.
function machineKey(s) {
  return JSON.stringify([s.account_id, s.name, s.endpoint, s.openai_base_url, s.model_alias]);
}

function sessionNode(s) {
  return state.gateway?.upstreams?.find(u => u.account_id === s.account_id && u.session_name === s.name);
}

function deploymentInfo(s) {
  const d = s.deployment;
  if (!d?.launched) return "";
  const labels = { context: "上下文", kv: "KV 缓存", vision: "视觉", drafting: "加速", slots: "并发" };
  const changes = Object.entries(labels).filter(([k]) => d.planned[k] !== d.launched[k])
    .map(([k, name]) => `${name} ${d.planned[k]} → ${d.launched[k]}`);
  return `<div class="model-note">启动参数 · KV ${esc(d.launched.kv)}${d.launched.kv_location === "gpu" ? "（常驻显存）" : ""}${d.effort ? " · 思考 " + esc(d.effort) : ""} · 视觉 ${esc(d.launched.vision)} · 加速 ${esc(d.launched.drafting)}</div>
    ${changes.length ? `<div class="model-warn">启动时已调整 · ${esc(changes.join(" / "))}</div>` : ""}`;
}

const liveModels = new Map();
const speedTests = new Map();
let readingModels = false;
function renderModelMonitor() {
  const box = $("modelMonitor");
  const sessions = state.sessions.filter(s => s.service_type === "llama_server" || s.model_alias);
  for (const key of liveModels.keys()) {
    if (!sessions.some(s => machineKey(s) === key)) liveModels.delete(key);
  }
  for (const key of speedTests.keys()) {
    if (!sessions.some(s => machineKey(s) === key)) speedTests.delete(key);
  }
  box.innerHTML = sessions.map(s => {
    const node = sessionNode(s);
    const record = state.gateway?.running && node?.enabled && !node.stale_reason ? liveModels.get(machineKey(s)) : null;
    const route = !node ? "未接入网关" : !node.enabled ? "网关已停用" : node.stale_reason || (!state.gateway.running ? "网关未运行" : "网关已启用");
    const live = record?.data;
    const test = speedTests.get(machineKey(s));
    const syncing = test?.running || (test?.finished && record?.started < test.finished);
    const t = syncing ? {} : live?.last_timings || {};
    const gpu = live?.machine?.gpu;
    const ctx = live?.context?.max_positions ?? s.ctx_size;
    const vision = live?.vision?.enabled ?? s.vision;
    const busy = live?.activity?.in_flight;
    const stat = (name, value, color = "") => `<div><small>${name}</small><strong class="${color}">${esc(value ?? "—")}</strong></div>`;
    const timing = syncing ? "等待新数据…" : t.at ? new Date(t.at * 1000).toLocaleString("zh-CN", {hour12:false}) : "暂无时间";
    const details = s.quant || [s.engine, s.drafting].filter(Boolean).join(" · ") || "未上报量化与引擎";
    const badge = live?.loaded ? (busy ? "生成中" : "已加载") : live ? "未加载" : record?.error || "待核验";
    return `<section class="card model-panel">
      <div class="card-head">
        <div><div class="model-row"><span class="model-name">${esc(live?.model || s.model_alias || "模型待探测")}</span>
          <span class="tag ${live?.loaded ? "emerald" : "amber"}">${esc(badge)}</span><span class="tag">${esc(route)}</span></div>
          <div class="model-note">${esc(s.account_name || s.account_id)} / ${esc(s.name)} · <b>${esc(s.hardware)} · ${esc(gpu?.name || s.gpu_name)}</b>
            ${s.previous_gpu ? `<span class="text-amber"> · 已换机，上次为 ${esc(s.previous_gpu)}</span>` : ""}</div></div>
        <div class="model-row">
        ${live?.loaded ? `<button class="btn btn-sm" data-speed="${state.sessions.indexOf(s)}" title="发送固定 Python 编程题，生成至多 512 tokens" ${test?.running || busy ? "disabled" : ""}>${test?.running ? "测速中…" : "编程测速 · 512"}</button>` : ""}
        <button class="btn btn-sm" data-probe="${state.sessions.indexOf(s)}">探测机器</button>
        <button class="btn btn-primary btn-sm" data-plan="${state.sessions.indexOf(s)}">对比部署方案</button></div>
      </div>
      <div class="model-row"><b class="text-cyan">${esc(details)}</b>
        ${live ? " · 引擎版本 " + esc(live.engine) : ""} · 上下文 ${esc(computeClientLimits(ctx).kLabel)}
        · 并发 ${esc(live?.concurrency?.serving ?? s.slots ?? "未知")} · 视觉 ${vision == null ? "未知" : vision ? "开" : "关"}</div>
      ${deploymentInfo(s)}
      ${test ? `<div class="model-note"><b>本地网关测速</b>　${esc(test.text)}</div>` : ""}
      ${live ? `<div class="model-facts">
        ${stat("最近生成 · tok/s", t.predicted_per_second?.toFixed(1), "text-emerald")}
        ${stat("输出 · tokens", t.predicted_n)}
        ${stat("提示处理 · ms", t.prompt_ms?.toFixed(0))}
        ${stat("草稿接受率", t.draft_n && t.draft_n_accepted != null ? (100 * t.draft_n_accepted / t.draft_n).toFixed(1) + "%" : null)}
        ${stat("显存占用 · GiB", gpu?.used_mib != null ? (gpu.used_mib / 1024).toFixed(1) : null)}
        ${stat("GPU 利用率", gpu?.util_pct != null ? gpu.util_pct + "%" : null)}
      </div><div class="card-sub">上次请求 ${esc(timing)} · 解码速度不含首字等待和网络时间。每 10 秒读取状态，空闲时保留上次结果。</div>`
      : `<div class="model-note">最近机器探测 ${esc(s.last_probe_at || "未知")} · ${esc(record?.note || "运行参数来自部署或探测记录。启用 Strata 或 Basalt 上游可查看生成速度。")}</div>`}
    </section>`;
  }).join("");
}

async function refreshModelStatus() {
  if (readingModels || document.hidden || state.activeView !== "dashboard") return;
  const gw = state.gateway;
  if (!gw?.running) return;
  readingModels = true;
  try {
    await Promise.all(state.sessions.map(async s => {
      const u = sessionNode(s);
      if (!u?.enabled || u.stale_reason || !(s.engine === "basalt" || s.engine === "strata" || s.quant?.startsWith("Strata"))) return;
      const key = machineKey(s);
      if (!gw.targeted_status && gw.upstreams.filter(n => n.enabled).length !== 1) {
        liveModels.set(key, {error: "需重启 Studio", note: "多台机器需要新版网关逐台读取状态。"});
        return;
      }
      let result;
      try {
        const started = performance.now();
        const res = await fetch(gw.local_base_url + "/status", {
          headers: {Authorization: "Bearer " + gw.api_key, "X-Studio-Upstream": u.id},
          signal: AbortSignal.timeout(8000), cache: "no-store"
        });
        if (!res.ok) throw new Error("HTTP " + res.status);
        const data = await res.json();
        if (data.service !== (s.engine || "strata") || data.model !== s.model_alias ||
            (s.vram_total_mb && data.machine?.gpu?.total_mib && s.vram_total_mb !== data.machine.gpu.total_mib)) {
          result = {error: "配置不一致", note: "上游返回的模型或显存与记录不符，请重新探测机器。"};
        } else {
          result = {data, started};
        }
      } catch (err) {
        result = {error: "状态读取失败", note: "仅显示缓存配置 · " + err.message};
      }
      const current = sessionNode(s);
      if (current?.enabled && current.base_url === u.base_url && !current.stale_reason) liveModels.set(key, result);
    }));
    renderModelMonitor();
  } finally {
    readingModels = false;
  }
}

async function measureCodeSpeed(s) {
  const key = machineKey(s);
  const u = sessionNode(s);
  const gw = state.gateway;
  if (!u?.enabled || u.stale_reason || speedTests.get(key)?.running) return;
  if (!gw.targeted_status && gw.upstreams.filter(n => n.enabled).length !== 1) {
    return toast("多台机器请重启 Studio 后指定上游测速", "error");
  }
  speedTests.set(key, { running: true, text: "正在通过本地网关生成 Python 代码…" });
  renderModelMonitor();
  try {
    const start = performance.now();
    const res = await fetch(gw.local_base_url + "/chat/completions", {
      method: "POST",
      headers: {Authorization: "Bearer " + gw.api_key, "X-Studio-Upstream": u.id, "Content-Type": "application/json"},
      body: JSON.stringify({
        model: s.model_alias, stream: true, stream_options: {include_usage: true},
        max_tokens: 512, temperature: 0.2, reasoning_effort: "high",
        messages: [{role: "user", content: "Write a complete Python LRU cache with TTL support, using only the standard library. Include type hints, docstrings, and a full unittest suite with at least ten tests."}]
      }),
      signal: AbortSignal.timeout(60000)
    });
    if (!res.ok) throw new Error("HTTP " + res.status);
    const reader = res.body.pipeThrough(new TextDecoderStream()).getReader();
    let first, tokens, buffer = "";
    while (true) {
      const {value, done} = await reader.read();
      if (done) break;
      const lines = (buffer + value).split("\n");
      buffer = lines.pop();
      for (const line of lines) {
        if (!line.startsWith("data:")) continue;
        const data = line.slice(5).trim();
        if (!data || data === "[DONE]") continue;
        const chunk = JSON.parse(data);
        const delta = chunk.choices?.[0]?.delta;
        if (!first && (delta?.content || delta?.reasoning_content || delta?.reasoning)) first = performance.now();
        if (chunk.usage?.completion_tokens) tokens = chunk.usage.completion_tokens;
      }
    }
    if (!first || !tokens) throw new Error("未收到完整的流式用量信息");
    const seconds = (performance.now() - start) / 1000;
    speedTests.set(key, {finished: performance.now(), text: `${new Date().toLocaleTimeString()} · 首字（含思考）${((first - start) / 1000).toFixed(2)} 秒 · ${tokens} tokens / ${seconds.toFixed(2)} 秒 · 含等待 ${(tokens / seconds).toFixed(1)} tok/s`});
  } catch (err) {
    speedTests.set(key, {text: "测速失败 · " + err.message});
  }
  renderModelMonitor();
  refreshModelStatus();
}

function targetSession() {
  return state.sessions.find(s => `${s.account_id}::${s.name}` === $("deploySessionSelect").value);
}

const codingPresets = ["qwen4_strata_dflash2", "qwen4_basalt", "qwen4_pro", "qwen3_coder_next", "qwen3_coder_30b"];
const presetCopy = {
  qwen4_strata_dflash2: ["长会话", "Qwen4 · Strata", "适合长代码库和连续对话。DFlash2 加速单路生成，可调量化和上下文。"],
  qwen4_basalt: ["G4 编程", "Qwen4 · Basalt", "适合 zcode 单人开发。使用 Blackwell 专用权重，首次另需下载 34.4 GB。"],
  qwen4_pro: ["多任务", "Qwen4 · llama.cpp", "多路共享上下文，同时跑多个任务。也可选 AtomicChat 修改版。"],
  generic_gguf: ["自选模型", "Hugging Face GGUF", "指定仓库和文件，自己分配上下文与并发。"],
  comfyui_studio: ["图像生成", "ComfyUI", "运行图像和视频工作流，不提供聊天模型。"],
  media_worker: ["音视频处理", "Whisper + FFmpeg", "用于语音转写和视频转码，不提供聊天模型。"],
  custom_script: ["自行搭建", "Bash 脚本", "在所选云端机器上执行你的安装或启动命令。"]
};

function strataTier(mb) {
  return mb && state.presets.find(p => p.id === "qwen4_strata_dflash2")?.tiers?.find(t => mb >= t.min_mb);
}

function isG4(s) {
  return s?.vram_total_mb >= 85000 && (s.hardware === "G4" || /RTX PRO 6000.*Blackwell/i.test(s.gpu_name));
}

function presetDefaults(id, mb) {
  if (!mb) return "待探测显存";
  if (id === "qwen4_basalt") return "SC117 · NVFP4 · 256K · 1 路 · 可读图";
  if (id === "qwen4_strata_dflash2") {
    const t = strataTier(mb);
    return t ? `SC117 · ${t.pack} · ${t.configs[t.pack].context.toUpperCase()} · 1 路 · ${{on:"可读图", cpu:"CPU 读图", off:"关闭视觉"}[t.vision]}`
      : "SC117 · 旧服务自动档，重启 Studio 可查看新配置";
  }
  if (id === "qwen4_pro") {
    if (mb >= 70000) return `SC117 · UD-Q8_K_XL · 512K 共享 · ${mb >= 85000 ? 4 : 2} 路 · 可读图`;
    return mb >= 38000 ? "Q6 · 128K 共享 · 2 路 · 部分放在内存" : "IQ4_XS · 64K · 1 路 · 部分放在内存";
  }
  const tier = mb >= 70000 ? 2 : mb >= 38000 ? 1 : 0;
  if (id === "qwen3_coder_next") return ["IQ1_M · 64K · 1 路", "IQ3_S · 128K · 2 路", "Q4_K_M · 256K · 2 路"][tier] + " · 纯文本";
  if (id === "qwen3_14b_fast") return "Q8 · " + ["128K · 4 路", "192K · 6 路", "256K · 8 路"][tier] + " · 纯文本";
  const small = id === "qwen35_35b_moe" ? "IQ4_NL · 128K" : id === "qwen35_27b_dense" ? "Q4 · 64K" : "Q4 · 128K";
  return [small + " · 2 路", "Q6 · 128K · 2 路", "Q8 · 256K · 4 路"][tier] +
    (ADAPTIVE_QWEN_UI_META[id].hasVision ? " · 可读图" : " · 纯文本");
}

function renderPresetGrid(s) {
  const mb = s?.vram_total_mb;
  $("presetHardware").textContent = [s?.hardware, mb && Math.round(mb / 1024) + " GiB"].filter(Boolean).join(" · ") || "待探测";
  const model = s?.model_alias?.match(/^qwen4-35b-a3b-ud-q\d_k_xl$/i) && s.quant?.startsWith("Strata") ? "Qwen4-35B-A3B" : s?.model_alias;
  const record = model && [model, s.quant?.replace("SC117-Uncensored", "SC117"), s.ctx_size && computeClientLimits(s.ctx_size).kLabel,
    s.slots && s.slots + " 路", s.vision == null ? "" : s.vision ? "视觉开" : "视觉关"].filter(Boolean).join(" · ");
  $("presetMachine").innerHTML = record
    ? `<span class="text-emerald">机器记录　${esc(s.last_probe_at)}</span><br><b title="${esc(s.model_alias)}">${esc(record)}</b>`
    : s ? "暂无已确认的模型记录" : "请选择在线机器后查看默认配置";
  const cat = state.presetFilter;
  const upgraded = state.presets.some(p => p.id === "qwen4_basalt");
  $("gachaAutoDeploy").querySelector('[value="qwen4_basalt"]').disabled = !upgraded;
  $("presetAdvice").textContent = cat !== "qwen4" ? "" : !upgraded
    ? "当前 Studio 后端仍是旧版。退出托盘并重开后可选 Basalt 和新版自动档。"
    : "Qwen4-35B-A3B · 默认 SC117 无审查版。" + (isG4(s)
      ? "单人编程优先 Basalt，超过 256K 的长会话选 Strata，并发任务选 llama.cpp。"
      : "单人用 Strata，多任务看 llama.cpp 的并发数。");
  const presets = state.presets.filter(p => {
    if (cat === "qwen4") return p.id.startsWith("qwen4_");
    if (cat === "code") return codingPresets.includes(p.id);
    if (cat === "l4") return p.l4_recommended;
    return cat === "all" || p.category === cat;
  });
  if (cat === "code" || mb >= 70000) {
    const order = p => codingPresets.includes(p.id) ? codingPresets.indexOf(p.id) : codingPresets.length;
    presets.sort((a, b) => order(a) - order(b));
  }
  let selection = "";
  $("presetGrid").innerHTML = presets.map(p => {
    const m = ADAPTIVE_QWEN_UI_META[p.id];
    const [task, name, desc] = m ? [m.task, m.alias, m.tip] : presetCopy[p.id] || [p.badge, p.name, p.description];
    const selected = p.id === state.selectedPreset;
    if (selected) selection = name;
    const unsupported = p.id === "qwen4_basalt" && !isG4(s);
    const defaults = m || p.id.startsWith("qwen4_") ? presetDefaults(p.id, mb) : "";
    const speed = isG4(s) && upgraded && {qwen4_strata_dflash2:"Q6 · 383.8", qwen4_basalt:"NVFP4 · 551.8"}[p.id];
    return `<button type="button" class="preset-card ${selected ? "selected" : ""}" data-preset="${esc(p.id)}" aria-pressed="${selected}" ${unsupported ? "disabled" : ""}>
      <span class="model-row"><span class="tag cyan">${esc(task)}</span><strong>${esc(name)}</strong>
        ${selected ? '<span class="text-cyan">✓ 已选</span>' : ""}</span>
      ${unsupported ? '<span class="preset-defaults text-amber">仅限已探测的 G4 Blackwell 96GB</span>' : defaults ? `<span class="preset-defaults">默认　${esc(defaults)}</span>` : ""}
      ${speed ? `<span class="preset-speed">G4 历史实测 · Python · ${speed} tok/s</span>` : ""}
      <span class="preset-desc">${esc(desc)}</span></button>`;
  }).join("");
  $("presetSelection").textContent = selection ? "方案预览　" + selection : "请先在筛选结果中选择方案";
  $("deployParamsBox").hidden = !selection;
}

function renderPlan() {
  const box = $("modelPlan");
  const s = targetSession();
  const strata = state.selectedPreset === "qwen4_strata_dflash2";
  const llama = state.selectedPreset === "qwen4_pro";
  const basalt = state.selectedPreset === "qwen4_basalt";
  box.hidden = $("deployParamsBox").hidden || !(strata || llama || basalt);
  if (box.hidden) return;
  if (basalt) {
    box.innerHTML = `<div class="model-note"><b>SC117 无审查 · NVFP4 · DFlash2 · 256K · int8 · 视觉开 · High</b></div>
      ${!isG4(s) ? '<div class="model-warn">请先选择并探测 G4。其他显卡可切回 Strata。</div>' : ""}
      <div class="model-note">Basalt 0.7.3 使用独立权重包，支持 OpenAI 和 Anthropic。部署后模型 ID 为 <b>qwen4-sc117-nvfp4</b>。</div>
      <div class="model-note"><b class="text-emerald">G4 实测 551.8 tok/s</b>　Python 编程短提示，三轮各 512 tokens 的解码中位数。测试窗口 256K，Strata 使用 1M。速度不代表复杂任务完成率。</div>`;
    return;
  }
  const vram = s?.vram_total_mb;
  const selected = strata ? $("dpStrataPack").value : null;
  const tier = strataTier(vram);
  const choice = selected === "auto" ? tier?.pack || "按实测显存选择" : selected;
  const source = $(strata ? "dpStrataSource" : "dpQwenVariant").value;
  const title = [strata ? "Strata" : "llama.cpp", {sc117_abliterated:"SC117",official:"原版权重",uncensored:"AtomicChat"}[source]];
  const currentPack = s?.deployment?.pack || s?.quant?.match(/UD-[A-Z0-9_]+|GSQ-RCO-[A-Z0-9_]+/)?.[0];
  const currentStrata = /^qwen4-35b-a3b/i.test(s?.model_alias) && (s.engine === "strata" || s.quant?.startsWith("Strata"));
  let change = "";
  if (currentStrata && llama) {
    change = "更换引擎　Strata → llama.cpp。部署后需核对客户端使用的模型名。";
  } else if (currentStrata && currentPack && (selected !== "auto" || tier)) {
    change = currentPack === choice ? "量化与机器记录相同。只想保持当前精度，无需重新部署。" :
      `量化变更　${currentPack} → ${choice}。部署后需核对客户端使用的模型名。`;
  }
  if (strata) {
    const defaults = tier?.configs?.[choice];
    const resolve = (id, fallback) => $(id).value === "auto" ? fallback || "自动" : $(id).value;
    const ctx = resolve("dpStrataCtx", defaults?.context);
    const kv = resolve("dpStrataKv", ctx === "1m" ? defaults?.kv_1m : defaults?.kv);
    const vision = resolve("dpStrataVision", tier?.vision);
    title.push(choice, $("dpStrataDrafting").value.toUpperCase(), ctx.toUpperCase(),
      "KV " + kv + (tier?.kv_location === "gpu" ? "（常驻显存）" : ""), "视觉" + ({on:"开",off:"关",cpu:"CPU"}[vision] || vision), "思考 " + $("dpStrataEffort").value);
  } else {
    const small = vram < 38000;
    const multi = vram >= 70000;
    for (const [id, active] of Object.entries({dpQwen24:small, dpQwenL4Quant:small,
      dpQwen80:multi && vram < 85000, dpQwen96:vram >= 85000, dpQwenMtp:multi})) {
      $(id).closest(".form-group, .check-row").hidden = Boolean(vram && !active);
    }
    if (multi) {
      const [ctx, slots] = $(vram >= 85000 ? "dpQwen96" : "dpQwen80").value.split(":");
      title.push(source === "sc117_abliterated" ? "UD-Q8_K_XL" : "Q8_0", $("dpQwenMtp").checked ? "MTP" : "关闭 MTP",
        computeClientLimits(ctx).kLabel + " 共享", slots + " 路");
    } else if (vram) {
      const low = $("dpQwenL4Quant").value;
      const quant = low === "auto" ? source === "uncensored" ? "AD-IQ3_S" : "UD-IQ4_XS" : low;
      title.push(small ? quant : "Q6", small ? computeClientLimits($("dpQwen24").value).kLabel + " · 1 路" : "128K · 2 路", "CPU PLE", "关闭 MTP");
    }
    title.push($("dpQwenVision").checked ? "视觉开" : "视觉关");
  }
  const sample = strata && source === "sc117_abliterated";
  const showSpeed = sample && isG4(s) && $("dpStrataDrafting").value === "dflash2";
  const smallCard = vram && vram < 36000;
  const options = smallCard ? [
    ["GSQ-RCO-IQ2_S", "IQ2 · 省显存", "量化损失较大"],
    ["GSQ-RCO-IQ3_XXS", "IQ3 · 默认", "128K · 纯文本"],
    ["UD-IQ4_XS", "IQ4 · 更高精度", "64K · 压缩缓存"]
  ] : [
    ["UD-Q4_K_XL", "Q4 · 速度优先", "日常补全、短改动", 416.8],
    ["UD-Q6_K_XL", "Q6 · 兼顾精度", "复杂改动可先试这档", 383.8],
    ["UD-Q8_K_XL", "Q8 · 保留更多细节", "占用更大，建议 80G 以上", 323.2]
  ];
  const warning = vram && (vram < 36000 && choice?.startsWith("UD-Q") || vram < 65000 && choice === "UD-Q8_K_XL");
  const open = box.querySelector(".plan-guide")?.open;
  const showSample = box.querySelector(".plan-sample")?.open;
  box.innerHTML = `<div class="model-note"><b>预计　${esc(title.join(" · "))}</b></div>
    ${change ? `<div class="model-note"><span class="text-cyan">${esc(change)}</span></div>` : ""}
    ${strata ? `<div class="model-note">${smallCard ? "24G 优先看 IQ3。选择更大权重会减少上下文和视觉可用的显存。" : "Q4 / Q6 / Q8 是同一模型的量化精度。位数越高，权重通常越接近原值，解码可能更慢。"}</div>
      ${showSpeed ? '<div class="card-sub">G4 历史参考 · Python 短代码解码 · 非实时速度</div>' : ""}
      <div class="choices">${options.map(([key, label, desc, speed]) =>
      `<button class="preset-card ${key === choice ? "selected" : ""}" type="button" data-pack="${key}" aria-pressed="${key === choice}"><strong>${label}</strong>${showSpeed ? `<b class="text-emerald">${speed} tok/s</b>` : ""}<span class="preset-desc">${desc}</span></button>`).join("")}</div>
      ${warning ? '<div class="model-warn">当前显存紧张，可能发生内存卸载、配置回退或启动失败。</div>' : ""}
      <div class="card-sub">点击只更改量化选择。下方可以单独调整上下文、视觉和缓存。启动失败时可能自动降低参数。</div>` : ""}
    ${sample ? `<details class="model-note plan-sample" ${showSample ? "open" : ""}>
      <summary>G4 实测参考 · 2026-12-12 · 查看三档速度与答题对比</summary>
      <div style="overflow-x:auto"><table class="table">
        <thead><tr><th>量化</th><th>中文写作</th><th>Python 编程</th><th>技术分析</th><th>答对</th><th>格式也符合</th></tr></thead>
        <tbody>
          <tr><td>Q4</td><td>323.7</td><td>416.8</td><td>342.7</td><td>8 / 8</td><td>5 / 8</td></tr>
          <tr><td>Q6</td><td>319.5</td><td>383.8</td><td>314.1</td><td>8 / 8</td><td>3 / 8</td></tr>
          <tr><td>Q8</td><td>293.8</td><td>323.2</td><td>297.3</td><td>8 / 8</td><td>4 / 8</td></tr>
        </tbody>
      </table></div>
      <p>RTX PRO 6000 96 GB · SC117 UD 系列 · Strata 0.1.77 · DFlash2 单路 · 1M / int8 · 视觉开 · High。短提示各生成 512 tokens，取三轮引擎解码中位数（tok/s），不含网络与首字等待。</p>
      <p>答题覆盖代码、SQL、逻辑、算术与结构化输出。格式分要求直接返回指定结果，多余的解释和 Markdown 都扣分。8 道小题仅供参考。</p>
    </details>` : ""}
    <details class="model-note plan-guide" ${open ? "open" : ""}><summary>引擎、权重和上下文分别影响什么？</summary>
      <p><b>引擎</b>　Strata 的 DFlash2 预设优先单路生成。llama.cpp 支持多路共享上下文，适合同时运行多个任务。多人总吞吐和单人速度要分开比较。</p>
      <p><b>权重</b>　SC117 和 AtomicChat 修改了模型行为，原版权重量化保留原模型的训练取向。Q4、Q6、Q8 表示存储精度，升档通常会增加显存需求。</p>
      <p><b>加速</b>　DFlash2 用独立草稿模型预测，MTP 用模型的预测层。主模型接受的草稿越多，越有机会提速。思考深度还会影响回答的总长度。</p>
      <p><b>上下文</b>　1M 是输入与生成共享的窗口。长提示会增加读入时间。压缩 KV 缓存能节省显存，可能影响长文准确度。视觉开启后才可传图。</p>
    </details>`;
}

document.addEventListener("DOMContentLoaded", () => {
  $("presetGrid").addEventListener("click", e => {
    const id = e.target.closest("[data-preset]")?.dataset.preset;
    if (id && id !== state.selectedPreset) selectPreset(id);
  });
  $("modelMonitor").addEventListener("click", e => {
    const button = e.target.closest("button");
    if (!button) return;
    const s = state.sessions[button.dataset.plan ?? button.dataset.probe ?? button.dataset.speed];
    if (!s) return;
    if (button.dataset.plan != null) {
      if (s.engine === "basalt") selectPreset("qwen4_basalt");
      else if (s.quant?.startsWith("Strata") && state.selectedPreset !== "qwen4_strata_dflash2") selectPreset("qwen4_strata_dflash2");
      else if (s.engine === "llama.cpp" && /^qwen4/i.test(s.model_alias)) selectPreset("qwen4_pro");
      jumpDeploy(`${s.account_id}::${s.name}`);
    }
    else if (button.dataset.speed != null) measureCodeSpeed(s);
    else probeSession(s.name, s.account_id);
  });
  $("modelPlan").addEventListener("click", e => {
    const pack = e.target.closest("[data-pack]")?.dataset.pack;
    if (pack) {
      $("dpStrataPack").value = pack;
      renderPlan();
    }
  });
  $("deployParamsBox").addEventListener("change", renderPlan);
  $("deploySessionSelect").addEventListener("change", syncLatestDeployJob);
  document.addEventListener("visibilitychange", refreshModelStatus);
  setInterval(refreshModelStatus, 10000);
});
