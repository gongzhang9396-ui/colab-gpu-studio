const state = {
  config: null,
  accounts: [],
  fleet: null,
  usage: {},
  sessions: [],
  loginStatus: { in_progress: false, account_id: null },
  gacha: {},
  gateway: {},
  proxy: {},
  presets: [],
  deployJobs: [],
  logs: [],
  activeView: "dashboard",
  sessionAccountFilter: "all",
  logCategory: "all",
  selectedPreset: "qwen4_strata_dflash2",
  presetFilter: "qwen4",
  activeDeployJobId: null,
  execTargetSession: null,
  pendingProxyFiles: [],
  ipNodes: [],
  ipNodeStats: null,
  ipCountryFilter: "ALL",
  ipAttrFilter: "ALL",
  ipSearchQuery: "",
  ipOnlyHealthy: true,
  ipSelectedTags: new Set(),
  ipAssignAccountId: "default",
};

const VIEW_TITLES = {
  dashboard: "总览仪表盘",
  gacha: "智能抽卡 / 温和蹲卡",
  sessions: "会话监控与自动保活",
  deploy: "一键云端部署",
  gateway: "本地固定 OpenAI API 网关",
  proxy: "机房与内置 Resin 代理池",
  accounts: "多账号与系统设置",
};

function $(id) { return document.getElementById(id); }

function esc(s) {
  return String(s ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

function toast(msg, kind = "info") {
  const el = document.createElement("div");
  el.className = `toast ${kind}`;
  el.textContent = msg;
  $("toastStack").appendChild(el);
  setTimeout(() => el.remove(), 3400);
}

async function copyText(txt, label = "内容") {
  try {
    await navigator.clipboard.writeText(txt);
    toast(`已复制${label}到剪贴板`, "success");
  } catch {
    const ta = document.createElement("textarea");
    ta.value = txt;
    document.body.appendChild(ta);
    ta.select();
    document.execCommand("copy");
    ta.remove();
    toast(`已复制${label}`, "success");
  }
}

async function api(path, opts = {}) {
  const res = await fetch(path, {
    headers: { "Content-Type": "application/json" },
    ...opts,
  });
  let data = {};
  try { data = await res.json(); } catch {}
  if (!res.ok) {
    throw new Error(data.detail || data.message || `HTTP ${res.status}`);
  }
  return data;
}

function fmtDuration(sec) {
  if (sec == null || isNaN(sec)) return "--";
  sec = Math.max(0, Math.floor(sec));
  const h = Math.floor(sec / 3600);
  const m = Math.floor((sec % 3600) / 60);
  const s = sec % 60;
  if (h > 0) return `${h}h ${String(m).padStart(2, "0")}m`;
  if (m > 0) return `${m}m ${String(s).padStart(2, "0")}s`;
  return `${s}s`;
}

function switchView(viewName) {
  state.activeView = viewName;
  document.querySelectorAll(".nav-item").forEach((b) => {
    b.classList.toggle("active", b.dataset.view === viewName);
  });
  document.querySelectorAll(".view").forEach((v) => {
    v.classList.toggle("active", v.id === `view-${viewName}`);
  });
  $("topbarTitle").textContent = VIEW_TITLES[viewName] || viewName;
  if (viewName === "dashboard") refreshModelStatus();
  if (viewName === "proxy" && state.proxy?.running && !state.ipNodes.length) {
    loadProxyNodes(false);
  }
}

window.switchView = switchView;

async function loadOverview(refresh = false, refreshAll = false) {
  try {
    const qs = refreshAll ? "refresh_all=true" : `refresh=${refresh ? "true" : "false"}`;
    const data = await api(`/api/overview?${qs}`);
    state.config = data.config;
    state.accounts = data.accounts || [];
    state.fleet = data.fleet || null;
    state.usage = data.usage || {};
    state.sessions = data.sessions || [];
    state.loginStatus = data.login_status || { in_progress: false, account_id: null };
    state.gacha = data.gacha || {};
    state.gateway = data.gateway || {};
    state.proxy = data.proxy || {};
    state.presets = data.presets || [];
    state.deployJobs = data.deploy_jobs || [];
    state.logs = data.logs || [];
    renderAll();
    refreshModelStatus();
  } catch (err) {
    toast(`加载数据失败: ${err.message}`, "error");
  }
}

function applyFleet(fleet) {
  if (!fleet) return;
  state.fleet = fleet;
  state.accounts = fleet.accounts || state.accounts;
  state.sessions = fleet.all_sessions || [];
  renderAll();
}

function renderAll() {
  renderAccountsSelectors();
  renderLoginStatusPill();
  renderUsageAndKpis();
  renderAccountsMatrix();
  renderPendingWinBanner();
  renderDashboardSessions();
  renderGachaView();
  renderSessionsView();
  renderDeployView();
  renderGatewayView();
  renderProxyView();
  renderAccountsView();
  renderLogs();
}

function renderLoginStatusPill() {
  const pill = $("loginPausePill");
  if (!pill) return;
  if (state.loginStatus?.in_progress) {
    pill.classList.remove("hidden");
  } else {
    pill.classList.add("hidden");
  }
}

function renderAccountsSelectors() {
  const activeId = state.config?.active_account_id || "default";
  const optsHtml = state.accounts
    .map((a) => `<option value="${esc(a.id)}" ${a.id === activeId ? "selected" : ""}>${esc(a.name)}${a.tier_tag ? ` [${esc(a.tier_tag)}]` : ""}</option>`)
    .join("");
  $("sidebarAccountSelect").innerHTML = optsHtml;
  const navAcc = $("navAccBadge");
  if (navAcc) navAcc.textContent = String(state.accounts.length);
}

function renderUsageAndKpis() {
  const f = state.fleet || {};
  const readyCnt = f.ready_accounts_count ?? state.accounts.filter((a) => a.has_token).length;
  const totalCnt = f.accounts_count ?? state.accounts.length;
  const totBal = f.total_balance != null ? Number(f.total_balance) : (state.usage?.balance != null ? Number(state.usage.balance) : null);
  const totRate = f.total_usage_rate != null ? Number(f.total_usage_rate) : Number(state.usage?.usage_rate || 0);

  const balStr = totBal != null ? `${totBal.toFixed(2)} CU` : "--";
  const rateStr = `${totRate.toFixed(2)} /hr`;
  $("sideBalance").textContent = balStr;
  $("sideRate").textContent = rateStr;
  $("kpiBalance").textContent = balStr;
  $("kpiBalanceSub").textContent = `已配置 ${totalCnt} 个账号 · 凭证就绪 ${readyCnt} 个`;
  $("kpiRate").textContent = rateStr;
  $("kpiHoursLeft").textContent =
    totRate > 0 && totBal != null
      ? `按当前总速率约可续航 ${(totBal / totRate).toFixed(1)} 小时`
      : "所有账号当前均未计费（安全）";

  const sessCount = state.sessions.length;
  const kaCount = state.sessions.filter((s) => s.keepalive?.enabled).length;
  $("kpiSessions").textContent = `${sessCount} 台`;
  $("kpiKeepaliveCount").textContent = `跨账号自动保活已开: ${kaCount} 台`;
  $("navSessBadge").textContent = String(sessCount);
  $("navSessBadge").className = `nav-badge ${sessCount > 0 ? "live" : ""}`;

  const gw = state.gateway || {};
  $("kpiGateway").textContent = gw.running ? `:${gw.port}` : "已停止";
  $("kpiGateway").className = `kpi-val ${gw.running ? "text-emerald" : "text-dim"}`;
  const enabledUps = (gw.upstreams || []).filter((x) => x.enabled).length;
  $("kpiGatewaySub").textContent = `启用上游: ${enabledUps} · 累计转发 ${gw.total_requests || 0}`;
  $("navGwBadge").textContent = gw.running ? `:${gw.port}` : "OFF";
  $("navGwBadge").className = `nav-badge ${gw.running ? "live" : ""}`;

  $("dashGwUrl").textContent = gw.local_base_url || "http://127.0.0.1:8888/v1";
  $("dashGwKey").textContent = gw.api_key || "";
  $("dashGwStrategy").textContent = gw.strategy === "round_robin" ? "均匀轮询" : "KV 缓存粘性 + 最空闲";
  $("dashGwUpstreams").textContent = `${enabledUps} 上游`;

  const g = state.gacha || {};
  const gBadge = $("navGachaBadge");
  if (g.running) {
    gBadge.textContent = "运行中";
    gBadge.className = "nav-badge amber";
  } else if (g.pending_win) {
    gBadge.textContent = "已中奖!";
    gBadge.className = "nav-badge live";
  } else {
    gBadge.textContent = "空闲";
    gBadge.className = "nav-badge";
  }

  $("dashGachaSummary").textContent = g.running
    ? `${g.current_action} ${g.next_run_in_sec != null ? `(下一轮倒计时 ${fmtDuration(g.next_run_in_sec)})` : ""}`
    : (g.last_result || "当前空闲，随时可启动多账号温和蹲卡");
}

function renderAccountsMatrix() {
  const tbody = $("dashAccountsMatrix");
  if (!tbody) return;
  const activeId = state.config?.active_account_id || "default";
  if (!state.accounts.length) {
    tbody.innerHTML = `<tr><td colspan="6" class="text-muted" style="text-align:center; padding:16px;">暂无账号</td></tr>`;
    return;
  }
  tbody.innerHTML = state.accounts
    .map((a) => {
      const bal = a.balance != null ? `<strong class="text-emerald">${Number(a.balance).toFixed(2)} CU</strong>` : `<span class="text-muted">未同步</span>`;
      const rate = a.usage_rate > 0 ? `<span class="text-amber">${Number(a.usage_rate).toFixed(2)} /hr</span>` : `<span class="text-dim">0.00 /hr</span>`;
      const authTag = a.has_token ? `<span class="tag emerald">已就绪</span>` : `<span class="tag amber">待登录</span>`;
      const sessTag = a.session_count > 0 ? `<span class="tag cyan">${a.session_count} 台在线</span>` : `<span class="tag">0 台</span>`;
      return `
      <tr>
        <td>
          <strong>${esc(a.name)}</strong>
          ${a.tier_tag ? `<span class="tag violet" style="margin-left:5px;">${esc(a.tier_tag)}</span>` : ""}
          ${a.id === activeId ? `<span class="tag emerald" style="margin-left:4px;">默认</span>` : ""}
          <div class="text-muted" style="font-size:11px;">${esc(a.email || a.id)} ${a.updated_at ? `· ${esc(a.updated_at.slice(11))}` : ""}</div>
        </td>
        <td>${authTag}</td>
        <td class="mono">${bal}</td>
        <td class="mono">${rate}</td>
        <td>${sessTag}</td>
        <td style="display:flex; gap:6px; flex-wrap:wrap;">
          ${a.has_token
            ? `<button class="btn btn-sm" onclick="refreshOneAccount('${esc(a.id)}')">🔄</button>
               <button class="btn btn-sm btn-primary" onclick="gachaWithSingleAccount('${esc(a.id)}')">🎯 抽卡</button>
               ${a.session_count > 0 ? `<button class="btn btn-sm btn-danger" onclick="stopAccountAll('${esc(a.id)}', '${esc(a.name)}')">释放</button>` : ""}`
            : `<button class="btn btn-sm btn-amber" onclick="loginAccount('${esc(a.id)}')">🔑 登录授权</button>`}
        </td>
      </tr>`;
    })
    .join("");
}

function renderPendingWinBanner() {
  const pw = state.gacha?.pending_win;
  const banner = $("winBanner");
  if (!pw) {
    banner.classList.add("hidden");
    return;
  }
  banner.classList.remove("hidden");
  $("winBannerTitle").textContent = `🎉 [${pw.account_name || pw.account_id}] 抽中显卡：${pw.real_gpu} ${pw.dc_display || ""}（会话 ${pw.session_name}）`;
  const rem = pw.remaining_sec != null ? `剩余确认倒计时 ${fmtDuration(pw.remaining_sec)}，超时将自动释放防空烧！` : "请确认是否保留";
  $("winBannerDetail").textContent = `实时费率 ${pw.usage_rate ?? "?"} CU/hr · 余额 ${pw.balance ?? "?"} CU · ${rem}`;
}

function renderDashboardSessions() {
  renderModelMonitor();
  const el = $("dashSessionsList");
  if (!state.sessions.length) {
    el.innerHTML = `<div class="empty-box">当前暂无运行中的 Colab GPU 会话（0 计费）<br/><br/><button class="btn btn-primary btn-sm" onclick="switchView('gacha')">🎯 去抽一张 G4 / A100 / H100 / L4</button></div>`;
    return;
  }
  el.innerHTML = state.sessions
    .map((s) => {
      const vramPct = s.vram_total_mb ? Math.round((s.vram_used_mb / s.vram_total_mb) * 100) : 0;
      const lifeCls = s.uptime_pct_24h > 92 ? "rose" : s.uptime_pct_24h > 82 ? "amber" : "";
      return `
      <div class="session-card" style="padding:12px 14px;">
        <div class="session-top">
          <div>
            <div class="session-name" style="font-size:14.5px; flex-wrap:wrap;">
              <span class="tag violet">${esc(s.account_name || s.account_id)}</span>
              <span>${esc(s.name)}</span>
              <span class="tag cyan">${esc(s.gpu_name)}</span>
              ${s.dc_display ? `<span class="tag amber" title="${esc(s.dc_ip ? '云端IP: ' + s.dc_ip : '')}">${esc(s.dc_display)}</span>` : ""}
              ${s.keepalive?.enabled ? `<span class="tag emerald">保活中 #${s.keepalive.count}</span>` : `<span class="tag">未开保活</span>`}
            </div>
            <div class="card-sub mono" style="margin-top:4px;">
              显存: ${s.vram_used_mb ?? "?"}/${s.vram_total_mb ?? "?"} MiB (${vramPct}%) · GPU: ${s.gpu_util_pct ?? "?"}% · 距 24h 上限约 ${fmtDuration(s.remaining_24h_sec)}
            </div>
          </div>
          <div style="display:flex; gap:6px;">
            <button class="btn btn-sm" onclick="probeSession('${esc(s.name)}', '${esc(s.account_id)}')">🔍 探测</button>
            <button class="btn btn-sm btn-danger" onclick="stopSession('${esc(s.name)}', '${esc(s.account_id)}')">释放</button>
          </div>
        </div>
        <div class="bar-wrap">
          <div class="bar-track"><div class="bar-fill ${lifeCls}" style="width:${s.uptime_pct_24h}%"></div></div>
        </div>
      </div>`;
    })
    .join("");
}

function renderGachaView() {
  const gCfg = state.config?.gacha || {};
  const targets = gCfg.targets || [];
  $("gachaTargetList").innerHTML = targets
    .map(
      (t, idx) => `
      <div class="target-item ${t.enabled ? "enabled" : ""}">
        <div class="target-left">
          <span class="priority-num">${idx + 1}</span>
          <input type="checkbox" ${t.enabled ? "checked" : ""} onchange="toggleTarget(${idx}, this.checked)" style="width:16px;height:16px;accent-color:var(--emerald);" />
          <div>
            <div style="font-weight:600;">${esc(t.label)}</div>
            <div class="text-muted" style="font-size:11.5px;">CLI: --gpu ${esc(t.tier)}${t.high_mem ? " --high-mem" : ""}</div>
          </div>
        </div>
        <div style="display:flex; gap:4px;">
          <button class="btn btn-sm" onclick="moveTarget(${idx}, -1)" ${idx === 0 ? "disabled" : ""}>↑</button>
          <button class="btn btn-sm" onclick="moveTarget(${idx}, 1)" ${idx === targets.length - 1 ? "disabled" : ""}>↓</button>
        </div>
      </div>`
    )
    .join("");

  const poolBox = $("gachaAccountPool");
  if (poolBox) {
    const selectedIds = new Set((gCfg.account_ids && gCfg.account_ids.length) ? gCfg.account_ids : [gCfg.account_id || "default"]);
    const accPoolMap = {};
    (state.proxy?.account_pool_summary || []).forEach((x) => { accPoolMap[x.account_id] = x; });
    poolBox.innerHTML = state.accounts
      .map((a) => {
        const checked = selectedIds.has(a.id);
        const balTxt = a.balance != null ? `${Number(a.balance).toFixed(0)} CU` : (a.has_token ? "已登录" : "未登录");
        const pInfo = accPoolMap[a.id];
        const exitTxt = pInfo && state.config?.proxy?.mode === "resin" ? pInfo.summary_label : "";
        return `
        <label class="acc-pool-item ${checked ? "checked" : ""} ${a.has_token ? "" : "disabled"}">
          <input type="checkbox" value="${esc(a.id)}" ${checked && a.has_token ? "checked" : ""} ${a.has_token ? "" : "disabled"} onchange="toggleGachaPoolAccount('${esc(a.id)}', this.checked)" />
          <div style="overflow:hidden;">
            <div style="font-weight:600; font-size:12.5px; white-space:nowrap; overflow:hidden; text-overflow:ellipsis;">${esc(a.name)}</div>
            <div class="text-muted mono" style="font-size:11px;">${esc(a.tier_tag || "Pro")} · ${balTxt}</div>
            ${exitTxt ? `<div class="text-cyan" style="font-size:10.5px; margin-top:2px; white-space:nowrap; overflow:hidden; text-overflow:ellipsis;" title="${esc(exitTxt)}">${esc(exitTxt)}</div>` : ""}
          </div>
        </label>`;
      })
      .join("");
  }

  if (document.activeElement?.tagName !== "INPUT" && document.activeElement?.tagName !== "SELECT") {
    $("gachaSessionName").value = gCfg.session_name || "gpu-studio";
    $("gachaInterval").value = gCfg.interval_minutes ?? 8;
    $("gachaAutoStop").value = gCfg.auto_stop_unconfirmed_minutes ?? 15;
    $("gachaAutoDeploy").value = gCfg.auto_deploy_preset || "";
    if ($("gachaDcFilter")) $("gachaDcFilter").value = gCfg.dc_continent_filter || "ANY";
    $("gachaKeepaliveMin").value = gCfg.keepalive_interval_minutes ?? 12;
    $("gachaWebhook").value = gCfg.webhook_url || "";
    $("gachaSound").checked = gCfg.sound_alert !== false;
    $("gachaAutoKeepalive").checked = gCfg.auto_enable_keepalive !== false;
    $("gachaAutoOpen").checked = Boolean(gCfg.auto_open_browser);
  }
  renderGachaExitSummary();

  const g = state.gacha || {};
  $("btnGachaStart").disabled = Boolean(g.running);
  $("btnGachaOnce").disabled = Boolean(g.running);
  $("btnGachaStop").disabled = !g.running;
  $("gachaLiveLine").textContent = `${g.current_action || "空闲"} ${g.last_attempt_at ? `· 最近尝试 ${g.last_attempt_at}` : ""}`;
  $("gachaCountdownTag").textContent = g.running
    ? (g.next_run_in_sec != null ? `下轮倒计时 ${fmtDuration(g.next_run_in_sec)}` : `第 #${g.round} 轮探测中...`)
    : (g.last_result || "空闲");

  const hist = (g.history || []).slice().reverse();
  $("gachaHistoryBody").innerHTML = hist.length
    ? hist
        .map((h) => {
          const badge =
            h.outcome === "won"
              ? `<span class="tag emerald">中奖</span>`
              : h.outcome === "downgraded"
              ? `<span class="tag amber">降级已拒</span>`
              : `<span class="tag">暂无货</span>`;
          return `<tr><td class="mono text-dim">${esc(h.ts)}</td><td class="mono">#${h.round}</td><td>${esc(h.label)}</td><td>${badge}</td><td class="text-dim">${esc(h.detail)}</td></tr>`;
        })
        .join("")
    : `<tr><td colspan="5" class="text-muted" style="text-align:center; padding:18px;">暂无抽卡记录</td></tr>`;
}

function computeClientLimits(ctxSize) {
  const total = Number(ctxSize || 0);
  if (!total || total <= 0) {
    return { total: null, kLabel: "待探测", maxIn: null, maxOut: null };
  }
  const kLabel = total >= 1048576 ? `${(total / 1048576).toFixed(0)}M` : `${Math.round(total / 1024)}K`;
  const maxOut = Math.min(Math.floor(total / 2), 524288);
  const maxIn = total - maxOut;
  return { total, kLabel, maxIn, maxOut };
}

function renderSessionsView() {
  const filterBar = $("sessionAccountFilters");
  if (filterBar) {
    const chips = [
      `<button class="filter-chip ${state.sessionAccountFilter === "all" ? "active" : ""}" onclick="setSessionFilter('all')">全部账号 (${state.sessions.length})</button>`,
      ...state.accounts.map((a) => {
        const cnt = state.sessions.filter((s) => s.account_id === a.id).length;
        return `<button class="filter-chip ${state.sessionAccountFilter === a.id ? "active" : ""}" onclick="setSessionFilter('${esc(a.id)}')">${esc(a.name)} (${cnt})</button>`;
      }),
    ];
    filterBar.innerHTML = chips.join("");
  }

  const list = state.sessionAccountFilter === "all"
    ? state.sessions
    : state.sessions.filter((s) => s.account_id === state.sessionAccountFilter);

  const el = $("sessionsContainer");
  if (!list.length) {
    el.innerHTML = `<div class="empty-box">${state.sessionAccountFilter === "all" ? "所有账号下当前均无运行中的 Colab GPU 会话。" : "该账号下当前没有运行中的 GPU 会话。"}<br/><br/><button class="btn btn-primary" onclick="switchView('gacha')">🎯 前往多账号智能抽卡</button></div>`;
    return;
  }
  el.innerHTML = list
    .map((s) => {
      const vramPct = s.vram_total_mb ? Math.min(100, Math.round((s.vram_used_mb / s.vram_total_mb) * 100)) : 0;
      const lifeCls = s.uptime_pct_24h > 92 ? "rose" : s.uptime_pct_24h > 82 ? "amber" : "";
      const ka = s.keepalive || {};
      return `
      <div class="session-card">
        <div class="session-top">
          <div>
            <div class="session-name" style="flex-wrap:wrap;">
              <span class="tag violet">${esc(s.account_name || s.account_id)}</span>
              <span>${esc(s.name)}</span>
              <span class="tag cyan">${esc(s.gpu_name)}</span>
              ${s.dc_display ? `<span class="tag amber" title="${esc(s.dc_ip ? '云端IP: ' + s.dc_ip : s.dc_zone)}">${esc(s.dc_display)}</span>` : ""}
              <span class="tag">${esc(s.shape)}</span>
              ${s.llama_ok ? `<span class="tag emerald">API 在线</span>` : ""}
              ${s.cf_alive ? `<span class="tag emerald">隧道在线</span>` : ""}
            </div>
            <div class="card-sub mono" style="margin-top:4px;">Endpoint: ${esc(s.endpoint)}${s.dc_ip ? ` · 云端IP: ${esc(s.dc_ip)}` : ""} · 上次探测: ${esc(s.last_probe_at || "未探测")}</div>
          </div>
          <div style="display:flex; gap:7px; flex-wrap:wrap;">
            <button class="btn btn-sm" onclick="probeSession('${esc(s.name)}', '${esc(s.account_id)}')">🔍 刷新显存</button>
            <button class="btn btn-sm" onclick="openColabUrl('${esc(s.name)}', '${esc(s.account_id)}')">🌐 浏览器直连</button>
            <button class="btn btn-sm" onclick="openExecModal('${esc(s.name)}', '${esc(s.account_id)}')">💻 远程命令</button>
            <button class="btn btn-sm btn-success" onclick="jumpDeploy('${esc(s.account_id)}::${esc(s.name)}')">🚀 部署服务</button>
            <button class="btn btn-sm btn-danger" onclick="stopSession('${esc(s.name)}', '${esc(s.account_id)}')">🛑 停机释放</button>
          </div>
        </div>

        <div class="session-metrics">
          <div class="bar-wrap">
            <div class="bar-meta"><span>显存 VRAM</span><span class="mono">${s.vram_used_mb ?? "?"} / ${s.vram_total_mb ?? "?"} MiB (${vramPct}%)</span></div>
            <div class="bar-track"><div class="bar-fill" style="width:${vramPct}%"></div></div>
          </div>
          <div class="bar-wrap">
            <div class="bar-meta"><span>GPU 利用率 / 温度 / 内存</span><span class="mono">${s.gpu_util_pct ?? "?"}% · ${s.gpu_temp_c ?? "?"}°C · RAM ${s.ram_used_gb ?? "?"}/${s.ram_total_gb ?? "?"}G</span></div>
            <div class="bar-track"><div class="bar-fill" style="width:${s.gpu_util_pct || 0}%"></div></div>
          </div>
          <div class="bar-wrap">
            <div class="bar-meta"><span>24h 硬上限倒计时</span><span class="mono">已跑 ${fmtDuration(s.uptime_sec)} · 余 ${fmtDuration(s.remaining_24h_sec)}</span></div>
            <div class="bar-track"><div class="bar-fill ${lifeCls}" style="width:${s.uptime_pct_24h}%"></div></div>
          </div>
        </div>

        ${
          s.tunnel_url
            ? (() => {
                const isLlm = s.service_type === "llama_server" || s.llama_ok;
                const lim = computeClientLimits(s.ctx_size);
                const visTxt = s.vision === true ? "开启 (支持读图)" : s.vision === false ? "关闭 (纯文本)" : "待探测";
                return `<div class="endpoint-box">
                <div class="endpoint-row">
                  <span>公网地址: <strong class="text-cyan">${esc(s.openai_base_url || s.tunnel_url)}</strong></span>
                  <div style="display:flex; gap:6px; flex-wrap:wrap;">
                    ${isLlm && s.tunnel_url ? `<button class="btn btn-sm btn-primary" onclick="window.open('${esc(s.tunnel_url)}', '_blank')">💬 网页聊天</button>` : ""}
                    <button class="btn btn-sm" onclick="copyText('${esc(s.openai_base_url || s.tunnel_url)}', '公网地址')">复制地址</button>
                    ${s.api_key ? `<button class="btn btn-sm" onclick="copyText('${esc(s.api_key)}', 'API Key')">复制 Key</button>` : ""}
                  </div>
                </div>
                ${
                  isLlm
                    ? `<div class="endpoint-row" style="padding-top:4px; border-top:1px dashed rgba(148,163,184,0.16); font-size:11.5px; flex-wrap:wrap; gap:6px;">
                        <span>
                          模型 ID: <strong class="text-emerald">${esc(s.model_alias || "Qwen4-35B-A3B-Uncensored")}</strong>
                          · 上下文: <strong>${lim.total ? `${lim.total} (${lim.kLabel})` : "点「刷新显存」读取"}</strong>
                          ${lim.maxIn ? ` · 建议最大输入 <strong>${lim.maxIn}</strong> / 最大输出 <strong>${lim.maxOut}</strong>` : ""}
                          · 视觉: <strong>${visTxt}</strong> · ${esc(s.quant || "量化待探测")}
                        </span>
                        <div style="display:flex; gap:5px;">
                          <button class="btn btn-sm" onclick="copyText('${esc(s.model_alias || "Qwen4-35B-A3B-Uncensored")}', '模型 ID')">复制模型 ID</button>
                          ${lim.total ? `<button class="btn btn-sm" onclick="copyText('${lim.total}', '上下文长度')">复制上下文</button>` : ""}
                        </div>
                      </div>`
                    : ""
                }
              </div>`;
              })()
            : ""
        }

        <div class="session-controls">
          <div style="display:flex; align-items:center; gap:12px; flex-wrap:wrap;">
            <label class="check-row">
              <input type="checkbox" ${ka.enabled ? "checked" : ""} onchange="toggleKeepalive('${esc(s.name)}', '${esc(s.account_id)}', this.checked)" />
              <strong>本地后台自动保活</strong>
            </label>
            <span class="text-dim" style="font-size:12px;">
              每 <input type="number" min="3" max="45" value="${ka.interval_minutes || 12}" style="width:58px; padding:3px 6px; display:inline-block;" onchange="changeKaInterval('${esc(s.name)}', '${esc(s.account_id)}', this.value, ${ka.enabled ? "true" : "false"})" /> 分钟
            </span>
            <span class="mono text-dim" style="font-size:12px;">
              已完成 #${ka.count || 0} 次 · 最近: ${esc(ka.last_ok_at || "尚未执行")} ${ka.last_status ? `(${esc(ka.last_status)})` : ""}
            </span>
          </div>
          <button class="btn btn-sm" onclick="triggerKeepaliveNow('${esc(s.name)}', '${esc(s.account_id)}')">💓 立即心跳一次</button>
        </div>
      </div>`;
    })
    .join("");
}

const ADAPTIVE_QWEN_UI_META = {
  qwen35_35b_moe: {
    alias: "Qwen3.5-35B-A3B",
    hasVision: true,
    hasMode: true,
    task: "截图问答",
    tip: "读截图、整理图文资料。使用 Qwen3.5，和 Qwen4 的权重不同。",
    quants: [
      ["auto", "自动按显卡匹配（L4→UD-IQ4_NL 16.6G · 40G→Q6_K · 80G+→Q8_0）"],
      ["UD-IQ4_NL", "UD-IQ4_NL (16.6 GB · L4 24GB 黄金首选)"],
      ["UD-IQ4_XS", "UD-IQ4_XS (16.3 GB · L4 省显存跑更长上下文)"],
      ["Q4_K_M", "Q4_K_M (20.5 GB · L4 紧凑版，建议关视觉或降 64K)"],
      ["Q6_K", "Q6_K (26.9 GB · 需 40GB+ 显卡)"],
      ["Q8_0", "Q8_0 (34.4 GB · 需 80GB+ 显卡)"],
    ],
  },
  qwen3_coder_30b: {
    alias: "Qwen3-Coder-30B-A3B",
    hasVision: false,
    hasMode: false,
    task: "日常编程",
    tip: "适合写函数、补测试。比 Coder-Next 更省显存，不能直接读截图。",
    quants: [
      ["auto", "自动按显卡匹配（L4→Q4_K_M 17.3G · 40G→Q6_K · 80G+→Q8_0）"],
      ["Q4_K_M", "Q4_K_M (17.3 GB · L4 24GB 黄金平衡)"],
      ["Q5_K_M", "Q5_K_M (20.2 GB · L4 24GB 高精度 64K)"],
      ["Q6_K", "Q6_K (23.4 GB · 需 40GB+ 显卡)"],
      ["Q8_0", "Q8_0 (30.3 GB · 需 80GB+ 显卡)"],
    ],
  },
  qwen35_27b_dense: {
    alias: "Qwen3.5-27B",
    hasVision: true,
    hasMode: true,
    task: "图文写作",
    tip: "适合看图写稿、润色。每个 token 都要用到全部 27B 参数。",
    quants: [
      ["auto", "自动按显卡匹配（L4→Q4_K_M 15.6G · 40G→Q6_K · 80G+→Q8_0）"],
      ["Q4_K_M", "Q4_K_M (15.6 GB · L4 24GB 黄金首选)"],
      ["Q5_K_M", "Q5_K_M (18.3 GB · L4 24GB 高精度版)"],
      ["Q6_K", "Q6_K (20.9 GB · 适合 40GB+ 或 L4 关视觉)"],
      ["Q8_0", "Q8_0 (26.6 GB · 需 40GB/80GB 显卡)"],
    ],
  },
  qwen3_thinking_30b: {
    alias: "Qwen3-30B-A3B-Thinking",
    hasVision: false,
    hasMode: false,
    task: "多步推理",
    tip: "适合数学、逻辑题。思考过程会占用输出预算，可能需要等得更久。",
    quants: [
      ["auto", "自动按显卡匹配（L4→Q4_K_M 17.3G · 40G→Q6_K · 80G+→Q8_0）"],
      ["Q4_K_M", "Q4_K_M (17.3 GB · L4 24GB 推荐)"],
      ["Q5_K_M", "Q5_K_M (20.2 GB · L4 24GB 高精度)"],
      ["Q6_K", "Q6_K (23.4 GB · 需 40GB+ 显卡)"],
      ["Q8_0", "Q8_0 (30.3 GB · 需 80GB+ 显卡)"],
    ],
  },
  qwen3_14b_fast: {
    alias: "Qwen3-14B-Q8",
    hasVision: false,
    hasMode: false,
    task: "批量翻译",
    tip: "适合同时处理多条字幕或摘要。模型较小，复杂代码优先看编程方案。",
    quants: [
      ["auto", "自动按显卡匹配（Q8_0 14.6G）"],
      ["Q8_0", "Q8_0 (14.6 GB)"],
      ["Q6_K", "Q6_K (11.3 GB · 超大并发/上下文)"],
      ["Q4_K_M", "Q4_K_M (8.4 GB · 极致省显存)"],
    ],
  },
  qwen3_coder_next: {
    alias: "Qwen3-Coder-Next-80B",
    hasVision: false,
    hasMode: false,
    task: "跨文件编程",
    tip: "换成代码专用模型，适合改仓库、调用工具。只收文本，需核对客户端模型名。",
    quants: [
      ["auto", "自动按显卡匹配（80G+→Q4_K_M 45.2G · 40G→UD-IQ3_S · L4→UD-IQ1_M）"],
      ["Q4_K_M", "Q4_K_M (45.2 GB · 80G/96G 黄金配置)"],
      ["MXFP4_MOE", "MXFP4_MOE (44.7 GB · Blackwell/80G+)"],
      ["UD-IQ3_S", "UD-IQ3_S (27.7 GB · 40GB 显卡)"],
      ["UD-IQ1_M", "UD-IQ1_M (20.2 GB · L4 24GB 极限尝鲜)"],
    ],
  },
};

const GENERIC_GGUF_QUICK_PICKS = [
  { label: "Qwen3-32B (Q4_K_M 18.4G · L4)", repo: "unsloth/Qwen3-32B-GGUF", alias: "Qwen3-32B", files: "Qwen3-32B-Q4_K_M.gguf", mmproj: "", ctx: 65536, slots: 2 },
  { label: "Qwen2.5-Coder-32B (Q4_K_M 18.5G · L4)", repo: "unsloth/Qwen2.5-Coder-32B-Instruct-GGUF", alias: "Qwen2.5-Coder-32B", files: "Qwen2.5-Coder-32B-Instruct-Q4_K_M.gguf", mmproj: "", ctx: 65536, slots: 2 },
  { label: "Qwen3.5-35B-A3B (IQ4_NL + 视觉 · L4)", repo: "unsloth/Qwen3.5-35B-A3B-GGUF", alias: "Qwen3.5-35B-A3B", files: "Qwen3.5-35B-A3B-UD-IQ4_NL.gguf", mmproj: "mmproj-BF16.gguf", ctx: 131072, slots: 2 },
  { label: "Qwen3-14B (Q8_0 14.6G · 4路并发)", repo: "unsloth/Qwen3-14B-GGUF", alias: "Qwen3-14B-Q8", files: "Qwen3-14B-Q8_0.gguf", mmproj: "", ctx: 131072, slots: 4 },
];

window.setPresetFilter = (cat) => {
  state.presetFilter = cat;
  document.querySelectorAll("#presetFilterBar .filter-chip").forEach((b) => {
    b.classList.toggle("active", b.dataset.pcat === cat);
  });
  renderDeployView(false);
};

window.applyQuickGguf = (idx) => {
  const item = GENERIC_GGUF_QUICK_PICKS[idx];
  if (!item) return;
  if ($("dpGgufRepo")) $("dpGgufRepo").value = item.repo;
  if ($("dpGgufAlias")) $("dpGgufAlias").value = item.alias;
  if ($("dpGgufFiles")) $("dpGgufFiles").value = item.files;
  if ($("dpGgufMmproj")) $("dpGgufMmproj").value = item.mmproj;
  if ($("dpGgufCtx")) $("dpGgufCtx").value = item.ctx;
  if ($("dpGgufSlots")) $("dpGgufSlots").value = item.slots;
  toast(`已填入模板: ${item.alias}`, "success");
};

window.syncQwen4L4QuantOptions = () => {
  const v = $("dpQwenVariant")?.value || "sc117_abliterated";
  const qEl = $("dpQwenL4Quant");
  if (!qEl) return;
  if (v === "sc117_abliterated") {
    qEl.innerHTML = `
      <option value="auto" selected>自动最优（SC117→UD-IQ4_XS 4-bit 19.1G）</option>
      <option value="UD-Q3_K_XL">UD-Q3_K_XL (18.0G GPU · 留更多显存给长上下文/视觉)</option>`;
  } else if (v === "uncensored") {
    qEl.innerHTML = `
      <option value="auto" selected>自动最优（AtomicChat→AD-IQ3_S 18.2G · 稳妥推荐）</option>
      <option value="AD-IQ4_XS">AD-IQ4_XS 4-bit (21.1G GPU · 极限画质，建议关视觉)</option>
      <option value="AD-IQ2_XS">AD-IQ2_XS (11.8G GPU · 极速省显存，可开 128K+ 视觉)</option>`;
  } else {
    qEl.innerHTML = `
      <option value="auto" selected>自动最优（Unsloth→UD-IQ4_XS 4-bit 19.1G）</option>
      <option value="UD-IQ3_S">UD-IQ3_S (17.0G GPU · 留更多显存给长上下文)</option>`;
  }
};

function renderDeployView(forceParams = false) {
  const sel = $("deploySessionSelect");
  const curVal = sel.value;
  if (!state.sessions.length) {
    sel.innerHTML = `<option value="">-- 当前无在线 GPU，请先去抽卡 --</option>`;
  } else {
    sel.innerHTML = state.sessions
      .map((s) => {
        const val = `${s.account_id}::${s.name}`;
        return `<option value="${esc(val)}" ${val === curVal ? "selected" : ""}>[${esc(s.account_name || s.account_id)}] ${esc(s.name)} (${esc(s.gpu_name)})</option>`;
      })
      .join("");
  }

  if (forceParams || !$("deployParamsBox").innerHTML.trim() || $("deployParamsBox").dataset.preset !== state.selectedPreset) {
    renderDeployParams();
  }
  syncLatestDeployJob();
}

function syncLatestDeployJob() {
  const s = targetSession();
  renderPresetGrid(s);
  renderPlan();
  const latest = s && state.deployJobs.find(j => j.account_id === s.account_id && j.session_name === s.name &&
    (!j.machine_endpoint || j.machine_endpoint === s.endpoint));
  const changed = state.activeDeployJobId !== (latest?.id || null);
  state.activeDeployJobId = latest?.id || null;
  $("btnStartDeploy").disabled = !s || latest?.status === "running" || !$("presetGrid").querySelector(".selected:not(:disabled)");
  if (!latest) {
    $("deployJobMeta").textContent = "当前机器暂无部署记录";
    $("deployTerminal").textContent = "等待发起部署任务...";
    $("deployEndpointCard").innerHTML = "";
    $("btnCancelDeploy").disabled = true;
    $("deployStatusTag").textContent = "空闲";
    $("deployStatusTag").className = "tag";
    return;
  }
  $("deployJobMeta").textContent = `任务 ${latest.id} · 会话 ${latest.session_name} · 预设 ${latest.preset_id}`;
  if (changed || latest.status !== "running") {
    $("deployTerminal").textContent = (latest.logs || []).join("\n") + "\n";
    $("deployTerminal").scrollTop = $("deployTerminal").scrollHeight;
  }
  renderDeployResult(latest);
}

function renderDeployParams() {
  const box = $("deployParamsBox");
  const p = state.selectedPreset;
  box.dataset.preset = p;
  if (p === "qwen4_strata_dflash2") {
    box.innerHTML = `
      <div class="text-dim" style="font-size:12px; margin-bottom:10px; line-height:1.55;">
        <strong>Strata · 单路加速</strong>　DFlash2 先生成一段草稿，主模型验证后再输出。可预测的代码和结构化文本往往更容易加速。
      </div>
      <div class="form-row">
        <div class="form-group">
          <label>权重来源</label>
          <select id="dpStrataSource">
            <option value="sc117_abliterated" selected>SC117 修改版</option>
            <option value="official">原版权重量化 (ISTA-DASLab / Unsloth)</option>
          </select>
        </div>
        <div class="form-group">
          <label>量化精度（仅列主分片大小）</label>
          <select id="dpStrataPack">
            <option value="auto" selected>按显存自动选择</option>
            <option value="GSQ-RCO-IQ3_XXS">GSQ-RCO-IQ3_XXS（15.5 GB · L4 默认）</option>
            <option value="GSQ-RCO-IQ2_S">GSQ-RCO-IQ2_S（13.4 GB · 优先节省显存）</option>
            <option value="UD-IQ4_XS">UD-IQ4_XS（20.5 GB · 更紧凑的 4 位方案）</option>
            <option value="UD-Q4_K_XL">UD-Q4_K_XL（24.7 GB · 速度优先）</option>
            <option value="UD-Q5_K_XL">UD-Q5_K_XL（27.8 GB · 中间档）</option>
            <option value="UD-Q6_K_XL">UD-Q6_K_XL（30.5 GB · 较高精度）</option>
            <option value="UD-Q8_K_XL">UD-Q8_K_XL（40.5 GB · 适合 80G / 96G）</option>
          </select>
        </div>
      </div>
      <div class="form-row">
        <div class="form-group">
          <label>投机解码加速引擎</label>
          <select id="dpStrataDrafting">
            <option value="dflash2" selected>DFlash2（单路）</option>
            <option value="mtp">MTP 原生草稿层（备选 · 适合需要多并发时）</option>
            <option value="auto">自动由 Strata 决定</option>
            <option value="off">关闭投机解码</option>
          </select>
        </div>
        <div class="form-group">
          <label>上下文长度</label>
          <select id="dpStrataCtx">
            <option value="auto" selected>按显存和量化自动选择</option>
            <option value="1m">🔥 1M 满血百万上下文 (1048576 · int8仅11.6G / q4_0仅6.9G)</option>
            <option value="512k">512K (524288 · int8仅5.8G)</option>
            <option value="256k">256K (262144 · int8仅2.9G)</option>
            <option value="128k">128K (131072 · int8仅1.5G)</option>
            <option value="64k">64K (65536)</option>
            <option value="32k">32K (32768)</option>
          </select>
        </div>
      </div>
      <div class="form-row">
        <div class="form-group">
          <label>KV Cache 显存格式</label>
          <select id="dpStrataKv">
            <option value="auto" selected>按上下文和显存自动选择</option>
            <option value="int8">int8（Strata 黄金默认 · 几乎无损）</option>
            <option value="q4_0">q4_0（显存减半 · L4 冲 128K/256K 神器）</option>
            <option value="k8v4">k8v4（K8 / V4 折中）</option>
            <option value="fp8">fp8（CUDA 原生 FP8）</option>
            <option value="fp16">fp16（无压缩 · 仅大卡）</option>
          </select>
        </div>
        <div class="form-group">
          <label>视觉读图 (mmproj-BF16)</label>
          <select id="dpStrataVision">
            <option value="auto" selected>按显存自动开关</option>
            <option value="on">开启视觉读图（支持传截图/图片分析）</option>
            <option value="cpu">开启视觉读图（强制 CPU 侧解码 · 不占显存）</option>
            <option value="off">关闭视觉读图（纯文本最快）</option>
          </select>
        </div>
      </div>
      <div class="form-row">
        <div class="form-group">
          <label>默认推理思考深度 (Reasoning Effort)</label>
          <select id="dpStrataEffort">
            <option value="high" selected>High（Qwen4 官方默认 · 综合最强）</option>
            <option value="low">Low（轻度思考 · 回复更迅捷）</option>
            <option value="xhigh">X-High（超深度思考 · 难题/复杂代码）</option>
            <option value="off">Off（关闭思考链 · 直出答案）</option>
          </select>
        </div>
        <div class="form-group">
          <label>自定义 API Key（留空自动生成并同步至本地固定网关）</label>
          <input type="text" id="dpStrataKey" placeholder="留空自动生成" />
        </div>
      </div>
    `;
  } else if (p === "qwen4_basalt") {
    box.innerHTML = `<div class="form-group"><label>云端 API Key（留空自动生成并同步到网关）</label>
      <input id="dpBasaltKey" type="password" autocomplete="off" placeholder="自动生成" /></div>`;
  } else if (p === "qwen4_pro") {
    box.innerHTML = `
      <div class="text-dim" style="font-size:12px; margin-bottom:10px;">
        只使用与目标显存匹配的设置。多个任务共享上下文，单个任务可用的长度会随其他任务变化。
      </div>
      <div class="form-row">
        <div class="form-group">
          <label>Qwen4 权重来源（默认无审查版）</label>
          <select id="dpQwenVariant" onchange="syncQwen4L4QuantOptions()">
            <option value="sc117_abliterated" selected>SC117 修改版</option>
            <option value="uncensored">AtomicChat 修改版</option>
            <option value="official">原版权重量化（Unsloth）</option>
          </select>
        </div>
        <div class="form-group">
          <label>L4 24GB 量化精度（仅 24G 卡生效，大卡自动上 Q6/Q8）</label>
          <select id="dpQwenL4Quant">
            <option value="auto" selected>自动最优（SC117→UD-IQ4_XS 4-bit 19.1G）</option>
            <option value="UD-Q3_K_XL">UD-Q3_K_XL (18.0G GPU · 留更多显存给长上下文/视觉)</option>
          </select>
        </div>
      </div>
      <div class="form-row">
        <div class="form-group">
          <label>L4 24GB 上下文长度</label>
          <select id="dpQwen24">
            <option value="65536" selected>64K 上下文 · 1 路（L4 推荐 · 稳定防 OOM）</option>
            <option value="131072">128K 上下文 · 1 路（建议关闭视觉或选 IQ3/IQ2）</option>
            <option value="32768">32K 上下文 · 1 路（极致稳妥）</option>
          </select>
        </div>
        <div class="form-group">
          <label>采样 / 防复读模式</label>
          <select id="dpQwenMode">
            <option value="balanced_antiloop">防复读稳定模式（推荐 · 重排 DRY + 8K 思考兜底）</option>
            <option value="max_speed">极限速度模式（GPU 端采样 + 16K 思考兜底）</option>
          </select>
        </div>
      </div>
      <div class="form-row">
        <div class="form-group">
          <label>80GB 卡上下文 / 并发（A100 / H100）</label>
          <select id="dpQwen80">
            <option value="524288:2">512K 统一共享池 · 2 路并发（实测最优）</option>
            <option value="262144:2">256K 统一共享池 · 2 路并发</option>
            <option value="131072:2">128K 统一共享池 · 2 路并发</option>
          </select>
        </div>
        <div class="form-group">
          <label>96GB 卡上下文 / 并发（G4 Blackwell）</label>
          <select id="dpQwen96">
            <option value="524288:4">512K 统一共享池 · 4 路并发（96GB 专属）</option>
            <option value="1048576:2">1M 满血上下文 · 2 路并发（96GB 专属）</option>
          </select>
        </div>
      </div>
      <div class="form-group">
        <label>自定义 API Key（留空自动随机生成并同步至本地网关）</label>
        <input type="text" id="dpQwenKey" placeholder="留空自动生成" />
      </div>
      <div style="display:flex; gap:18px; flex-wrap:wrap;">
        <label class="check-row"><input type="checkbox" id="dpQwenMtp" checked /> 启用 Unsloth MTP 无损投机加速（80G/96G 生效）</label>
        <label class="check-row"><input type="checkbox" id="dpQwenVision" checked /> 加载视觉读图 mmproj（L4 取消可多省 ~1GB 显存）</label>
      </div>
    `;
  } else if (ADAPTIVE_QWEN_UI_META[p]) {
    const m = ADAPTIVE_QWEN_UI_META[p];
    const quantOpts = m.quants.map(([v, lbl]) => `<option value="${esc(v)}">${esc(lbl)}</option>`).join("");
    box.innerHTML = `
      <div class="text-dim" style="font-size:12px; margin-bottom:10px;">${esc(m.tip)}</div>
      <div class="form-row">
        <div class="form-group">
          <label>量化精度（默认按当前 GPU 显存自动选最优）</label>
          <select id="dpAqQuant">${quantOpts}</select>
        </div>
        <div class="form-group">
          <label>模型别名 (alias)</label>
          <input type="text" id="dpAqAlias" value="${esc(m.alias)}" />
        </div>
      </div>
      <div class="form-row">
        <div class="form-group">
          <label>上下文长度 (ctx_size)</label>
          <select id="dpAqCtx">
            <option value="0" selected>自动按显卡匹配（推荐 · 自动防 OOM 回退）</option>
            <option value="65536">64K (65536)</option>
            <option value="131072">128K (131072)</option>
            <option value="262144">256K (262144)</option>
          </select>
        </div>
        <div class="form-group">
          <label>并发槽位数 (-np)</label>
          <select id="dpAqSlots">
            <option value="0" selected>自动按显卡匹配</option>
            <option value="1">1 路（单任务最长上下文）</option>
            <option value="2">2 路共享池</option>
            <option value="4">4 路高并发（适合批量任务）</option>
          </select>
        </div>
      </div>
      <div class="form-row">
        ${m.hasMode ? `
        <div class="form-group">
          <label>采样 / 防复读模式</label>
          <select id="dpAqMode">
            <option value="balanced_antiloop">防复读稳定模式（推荐 · 重排 DRY + 8K 思考兜底）</option>
            <option value="max_speed">极限速度模式（16K 思考兜底）</option>
          </select>
        </div>` : `<div class="form-group"><label>预设采样配置</label><input type="text" value="已按官方最佳实践预调优" disabled /></div>`}
        <div class="form-group">
          <label>自定义 API Key（留空自动生成并同步网关）</label>
          <input type="text" id="dpAqKey" placeholder="留空自动随机生成" />
        </div>
      </div>
      ${m.hasVision ? `<label class="check-row"><input type="checkbox" id="dpAqVision" checked /> 加载原生视觉读图 mmproj-BF16（支持传截图/图片分析）</label>` : ""}
    `;
  } else if (p === "generic_gguf") {
    const qpBtns = GENERIC_GGUF_QUICK_PICKS
      .map((item, idx) => `<button type="button" class="filter-chip" onclick="applyQuickGguf(${idx})">⚡ ${esc(item.label)}</button>`)
      .join("");
    box.innerHTML = `
      <div style="margin-bottom:10px;">
        <div style="font-size:12px; color:var(--text-dim); margin-bottom:6px;">快捷填入已验证的 HuggingFace 模板（点击一键填充）：</div>
        <div class="chip-bar">${qpBtns}</div>
      </div>
      <div class="form-row">
        <div class="form-group"><label>HuggingFace 仓库</label><input type="text" id="dpGgufRepo" placeholder="unsloth/Qwen3-32B-GGUF" /></div>
        <div class="form-group"><label>模型别名 (alias)</label><input type="text" id="dpGgufAlias" placeholder="Qwen3-32B" /></div>
      </div>
      <div class="form-group"><label>GGUF 文件名（多 shard 用换行或逗号分隔，支持子目录路径）</label><textarea class="code-area" style="min-height:60px;" id="dpGgufFiles" placeholder="Qwen3-32B-Q4_K_M.gguf"></textarea></div>
      <div class="form-row">
        <div class="form-group"><label>视觉 mmproj 文件名（选填，同仓库下）</label><input type="text" id="dpGgufMmproj" placeholder="例如: mmproj-BF16.gguf（留空则纯文本）" /></div>
        <div class="form-group"><label>额外 llama-server 参数（选填）</label><input type="text" id="dpGgufExtra" placeholder="例如: --temp 0.6 --top-p 0.95" /></div>
      </div>
      <div class="form-row">
        <div class="form-group"><label>上下文长度 (ctx_size)</label><input type="number" id="dpGgufCtx" value="65536" /></div>
        <div class="form-group"><label>并发槽位数 (-np)</label><input type="number" id="dpGgufSlots" value="2" /></div>
      </div>`;
  } else if (p === "custom_script") {
    box.innerHTML = `
      <div class="form-group">
        <label>自定义 Bash 部署脚本（将在云端 VM 以 bash 执行并实时回传日志）</label>
        <textarea class="code-area" id="dpCustomScript">#!/usr/bin/env bash\nset -e\nnvidia-smi\nfree -h\necho "Custom deployment complete!"</textarea>
      </div>`;
  } else {
    box.innerHTML = `<div class="text-dim" style="font-size:12.5px;">该预设无需额外参数，点击「一键开始部署」即可在云端全自动安装并生成公网访问链接。</div>`;
  }
}

function renderGatewayView() {
  const gw = state.gateway || {};
  $("gwRunBadge").textContent = gw.running ? "监听运行中" : "已停止";
  $("gwRunBadge").className = `tag ${gw.running ? "emerald" : "rose"}`;
  $("gwBaseUrl").textContent = gw.local_base_url || "http://127.0.0.1:8888/v1";
  $("gwApiKeyDisp").textContent = gw.api_key || "";
  $("gwTotalReq").textContent = String(gw.total_requests || 0);
  $("gwActiveStreams").textContent = String(gw.active_streams || 0);
  $("gwFailedReq").textContent = String(gw.failed_requests || 0);

  if (document.activeElement?.tagName !== "INPUT" && document.activeElement?.tagName !== "SELECT") {
    $("gwPortInput").value = gw.port || 8888;
    $("gwStrategySelect").value = gw.strategy || "sticky_least_busy";
    $("gwKeyInput").value = gw.api_key || "";
    $("gwDefaultModel").value = gw.default_model || "Qwen4-35B-A3B-Uncensored";
    $("gwEnabledCheck").checked = gw.enabled !== false;
  }

  const g = gw.client_guide || {};
  const guideBox = $("gwClientGuideBox");
  if (guideBox) {
    const lim = computeClientLimits(g.ctx_size);
    const modelId = g.model_id || gw.default_model || "Qwen4-35B-A3B-Uncensored";
    const visTag = g.vision === true
      ? `<span class="tag emerald">视觉读图: 开启 (支持传图)</span>`
      : g.vision === false
        ? `<span class="tag">视觉读图: 关闭 (未加载 mmproj)</span>`
        : `<span class="tag amber">视觉读图: 点下方「测速」自动读取</span>`;
    guideBox.innerHTML = `
      <div class="grid-2" style="margin-bottom:0; gap:10px;">
        <div class="endpoint-box" style="margin-top:0;">
          <div class="endpoint-row">
            <span>接口类型 (Provider): <strong class="text-main">OpenAI Compatible</strong></span>
          </div>
          <div class="endpoint-row">
            <span>Base URL: <strong class="text-cyan">${esc(g.base_url || gw.local_base_url || "http://127.0.0.1:8888/v1")}</strong></span>
            <button class="btn btn-sm" onclick="copyText('${esc(g.base_url || gw.local_base_url || "http://127.0.0.1:8888/v1")}', 'Base URL')">复制</button>
          </div>
          <div class="endpoint-row">
            <span>API Key: <strong class="text-emerald">${esc(g.api_key || gw.api_key || "")}</strong></span>
            <button class="btn btn-sm" onclick="copyText('${esc(g.api_key || gw.api_key || "")}', 'API Key')">复制</button>
          </div>
          <div class="endpoint-row">
            <span>模型 ID (Model ID): <strong class="text-emerald">${esc(modelId)}</strong></span>
            <button class="btn btn-sm btn-primary" onclick="copyText('${esc(modelId)}', '模型 ID')">复制</button>
          </div>
        </div>
        <div class="endpoint-box" style="margin-top:0;">
          <div class="endpoint-row">
            <span>总上下文窗口 (Context Window): <strong class="text-cyan">${lim.total ? `${lim.total} (${lim.kLabel})` : "未知 · 请点下方「测速」读取"}</strong></span>
            ${lim.total ? `<button class="btn btn-sm" onclick="copyText('${lim.total}', '总上下文窗口')">复制</button>` : ""}
          </div>
          <div class="endpoint-row">
            <span>建议输入预算: <strong>${lim.maxIn ?? "待探测"}</strong></span>
            ${lim.maxIn ? `<button class="btn btn-sm" onclick="copyText('${lim.maxIn}', '最大输入')">复制</button>` : ""}
          </div>
          <div class="endpoint-row">
            <span>建议输出预算: <strong>${lim.maxOut ?? "待探测"}</strong> <span class="text-dim">(与输入共享窗口，实际限制由引擎决定)</span></span>
            ${lim.maxOut ? `<button class="btn btn-sm" onclick="copyText('${lim.maxOut}', '输出预算')">复制</button>` : ""}
          </div>
          <div style="display:flex; gap:6px; flex-wrap:wrap; margin-top:2px;">
            <span class="tag">工具调用与思考能力需按模型验证</span>
            ${visTag}
          </div>
        </div>
      </div>`;
  }

  const staleTag = $("gwStaleWarnTag");
  if (staleTag) {
    const sc = g.stale_warning_count || 0;
    staleTag.classList.toggle("hidden", sc <= 0);
    if (sc > 0) staleTag.textContent = `⚠️ 发现 ${sc} 个疑似失效旧上游，建议点击右侧一键清理`;
  }

  const ups = gw.upstreams || [];
  $("upstreamsBody").innerHTML = ups.length
    ? ups
        .map((u) => {
          const st = u.stats || {};
          const lat = st.last_latency_ms != null ? `${st.last_latency_ms}ms` : "--";
          const lim = computeClientLimits(u.ctx_size);
          const okBadge = u.stale_reason
            ? `<span class="tag amber" title="${esc(u.stale_reason)}">疑似失效</span>`
            : u.enabled
              ? st.last_error
                ? `<span class="tag rose">异常</span>`
                : `<span class="tag emerald">启用</span>`
              : `<span class="tag">停用</span>`;
          const ctxSummary = lim.total
            ? `上下文 ${lim.total} (${lim.kLabel}) · 视觉:${u.vision == null ? "待探测" : u.vision ? "开" : "关"}`
            : `点「测速」自动读取上下文`;
          return `
          <tr>
            <td>${okBadge}</td>
            <td>
              <strong>${esc(u.name)}</strong>
              <div class="text-emerald mono" style="font-size:11px;">${esc(u.model_alias || "")}</div>
              <div class="text-muted mono" style="font-size:10.5px;">${esc(ctxSummary)}</div>
              ${u.stale_reason ? `<div class="text-amber" style="font-size:11px;">⚠️ ${esc(u.stale_reason)}（建议删除以免降速）</div>` : ""}
            </td>
            <td class="mono">${esc(u.base_url)}</td>
            <td class="mono">${st.requests || 0} 次 · ${lat}${st.last_error ? `<div class="text-rose" style="font-size:11px;">${esc(st.last_error)}</div>` : ""}</td>
            <td style="display:flex; gap:6px; flex-wrap:wrap;">
              <button class="btn btn-sm" onclick="testUpstream('${esc(u.id)}')">测速</button>
              <button class="btn btn-sm" onclick="toggleUpstream('${esc(u.id)}', ${u.enabled ? "false" : "true"})">${u.enabled ? "停用" : "启用"}</button>
              <button class="btn btn-sm btn-danger" onclick="deleteUpstream('${esc(u.id)}')">删除</button>
            </td>
          </tr>`;
        })
        .join("")
    : `<tr><td colspan="5" class="text-muted" style="text-align:center; padding:18px;">暂无上游节点。部署 Qwen4/GGUF 后会自动注册到这里，也可以在右侧手动添加。</td></tr>`;
}

function renderGachaExitSummary() {
  const el = $("gachaExitSummary");
  if (!el) return;
  const px = state.proxy || {};
  const pcfg = state.config?.proxy || {};
  const mode = pcfg.mode || px.mode || "system";
  if (mode === "resin") {
    const regs = (pcfg.selected_regions || px.selected_regions || []).join(" → ") || "Default";
    el.textContent = px.running
      ? `Resin 地区池 [${regs}]（健康节点 ${px.healthy_nodes || 0}）`
      : `Resin 模式（内核未启动，请先在代理池页启动）`;
  } else if (mode === "custom") {
    const cnt = (pcfg.custom_proxies || []).filter((x) => x.enabled !== false).length;
    el.textContent = `自定义代理池 (${cnt} 个出口)`;
  } else {
    el.textContent = "跟随本机系统代理";
  }
}

function renderProxyView() {
  const px = state.proxy || {};
  const pcfg = state.config?.proxy || {};
  const mode = pcfg.mode || px.mode || "system";
  const badge = $("navProxyBadge");
  if (badge) {
    if (mode === "resin" && px.running) {
      badge.textContent = `${px.healthy_nodes || 0}节点`;
      badge.className = "nav-badge live";
    } else if (mode === "resin") {
      badge.textContent = "Resin";
      badge.className = "nav-badge amber";
    } else if (mode === "custom") {
      badge.textContent = "自定义";
      badge.className = "nav-badge";
    } else {
      badge.textContent = "系统";
      badge.className = "nav-badge";
    }
  }

  const stTag = $("resinStatusTag");
  if (!stTag) return;
  if (px.running) {
    stTag.textContent = `运行中 · ${px.healthy_nodes || 0}/${px.total_nodes || 0} 健康`;
    stTag.className = "tag emerald";
  } else if (px.binary_ready) {
    stTag.textContent = "已内置 · 未启动";
    stTag.className = "tag amber";
  } else {
    stTag.textContent = "缺少 bin/resin.exe";
    stTag.className = "tag rose";
  }
  $("btnResinStart").disabled = Boolean(px.running);
  $("btnResinStop").disabled = !px.running;
  $("resinSummaryLine").textContent = `${px.resin_url || "http://127.0.0.1:2260"} · 总节点 ${px.total_nodes || 0} / 健康 ${px.healthy_nodes || 0} · 后台密码: ${px.resin_admin_token || "未配置"}`;

  if (document.activeElement?.tagName !== "INPUT" && document.activeElement?.tagName !== "SELECT") {
    $("proxyModeSelect").value = mode;
    $("proxyAutoStartResin").checked = pcfg.auto_start_resin !== false;
    $("proxyApplyAllTraffic").checked = Boolean(pcfg.apply_to_all_traffic);
  }

  const selected = new Set(pcfg.selected_regions || px.selected_regions || ["US", "SG", "JP"]);
  const presets = px.region_presets || [];
  $("resinRegionsGrid").innerHTML = presets
    .map((r) => {
      const checked = selected.has(r.name);
      const cntTag = r.routable_nodes > 0
        ? `<span class="tag emerald">${r.routable_nodes} 可用</span>`
        : `<span class="tag">0 节点</span>`;
      return `
      <div class="acc-pool-item ${checked ? "checked" : ""}" style="justify-content:space-between;">
        <label style="display:flex; align-items:center; gap:8px; cursor:pointer; flex:1; overflow:hidden;">
          <input type="checkbox" ${checked ? "checked" : ""} onchange="toggleResinRegion('${esc(r.name)}', this.checked)" />
          <div style="overflow:hidden;">
            <div style="font-weight:600; font-size:12.5px; white-space:nowrap; overflow:hidden; text-overflow:ellipsis;">${esc(r.label)}</div>
            <div style="margin-top:2px;">${cntTag}</div>
          </div>
        </label>
        <button class="btn btn-sm" onclick="probeEgress('resin:${esc(r.name)}')" title="测试该大区真实出口 IP">测IP</button>
      </div>`;
    })
    .join("");

  const subs = px.subscriptions || [];
  $("resinSubsBody").innerHTML = subs.length
    ? subs
        .map((s) => `
        <tr>
          <td><strong>${esc(s.name)}</strong></td>
          <td class="mono text-dim" style="max-width:260px; overflow:hidden; text-overflow:ellipsis; white-space:nowrap;">${esc(s.source_type === "local" ? "本地配置文件 / 节点" : (s.url || ""))}</td>
          <td class="mono"><strong class="text-emerald">${s.healthy_node_count ?? 0}</strong> / ${s.node_count ?? 0}</td>
          <td>${s.last_error ? `<span class="tag rose" title="${esc(s.last_error)}">异常</span>` : `<span class="tag emerald">正常</span>`}</td>
          <td style="display:flex; gap:6px;">
            <button class="btn btn-sm" onclick="refreshResinSub('${esc(s.id)}')">🔄 刷新</button>
            <button class="btn btn-sm btn-danger" onclick="deleteResinSub('${esc(s.id)}')">删除</button>
          </td>
        </tr>`)
        .join("")
    : `<tr><td colspan="5" class="text-muted" style="text-align:center; padding:16px;">尚未导入节点。可在上方直接拖入 Clash 配置文件（如 SakuraCat、.yaml）或粘贴机场订阅链接，Resin 会自动清洗并按大区分池！</td></tr>`;

  const customs = pcfg.custom_proxies || px.custom_proxies || [];
  $("customProxiesBody").innerHTML = customs.length
    ? customs
        .map((c) => `
        <tr>
          <td><strong>${esc(c.name)}</strong></td>
          <td class="mono">${esc(c.url)}</td>
          <td style="display:flex; gap:6px;">
            <button class="btn btn-sm" onclick="probeEgress('custom:${esc(c.url)}')">测IP</button>
            <button class="btn btn-sm btn-danger" onclick="deleteCustomProxy('${esc(c.id)}')">删除</button>
          </td>
        </tr>`)
        .join("")
    : `<tr><td colspan="3" class="text-muted" style="text-align:center; padding:14px;">暂无自定义代理</td></tr>`;

  renderAccountBindingsTable();
  renderIpNodesTable();
}

const EU_COUNTRIES = new Set(["DE", "NL", "GB", "UK", "FR", "BE", "CH", "FI", "PL", "IE", "IT", "ES", "SE", "NO", "AT"]);
const MAJOR_COUNTRIES = new Set(["US", "SG", "JP", "TW", "HK", ...EU_COUNTRIES]);

function renderAccountBindingsTable() {
  const body = $("accountBindingsBody");
  const sel = $("ipAssignAccountSelect");
  const rows = state.proxy?.account_pool_summary || [];
  if (sel) {
    const cur = state.ipAssignAccountId || state.config?.active_account_id || "default";
    sel.innerHTML = (rows.length ? rows : state.accounts.map((a) => ({ account_id: a.id, account_name: a.name, tier_tag: a.tier_tag })))
      .map((a) => `<option value="${esc(a.account_id)}" ${a.account_id === cur ? "selected" : ""}>${esc(a.account_name)}${a.tier_tag ? ` [${esc(a.tier_tag)}]` : ""}</option>`)
      .join("");
    if (!rows.some((r) => r.account_id === cur) && rows.length) {
      state.ipAssignAccountId = rows[0].account_id;
    }
  }
  if (!body) return;
  if (!rows.length) {
    body.innerHTML = `<tr><td colspan="4" class="text-muted" style="text-align:center; padding:14px;">暂无账号</td></tr>`;
    return;
  }
  body.innerHTML = rows
    .map((r) => {
      const quickVal = r.mode === "regions" && r.regions?.length ? `reg:${r.regions[0]}` : r.mode === "system" ? "system" : r.mode === "global" ? "global" : "";
      const tagCls = r.mode === "nodes" ? "emerald" : r.mode === "regions" ? "cyan" : r.mode === "system" ? "amber" : "";
      return `
      <tr>
        <td>
          <strong>${esc(r.account_name)}</strong>
          ${r.tier_tag ? `<span class="tag violet" style="margin-left:5px;">${esc(r.tier_tag)}</span>` : ""}
        </td>
        <td>
          <span class="tag ${tagCls}">${esc(r.summary_label)}</span>
          ${r.mode === "nodes" && r.node_tags?.length ? `<div class="text-muted mono" style="font-size:10.5px; margin-top:3px; max-width:280px; overflow:hidden; text-overflow:ellipsis; white-space:nowrap;" title="${esc(r.node_tags.join(', '))}">${esc(r.node_tags.slice(0, 3).map((t) => t.split('/').pop()).join(' · '))}${r.node_tags.length > 3 ? ` 等 ${r.node_tags.length} 个` : ""}</div>` : ""}
        </td>
        <td>
          <select style="background:var(--bg-input); color:var(--text-main); border:1px solid var(--border); border-radius:6px; padding:4px 8px; font-size:12px;" onchange="quickAssignAccountRegion('${esc(r.account_id)}', this.value)">
            ${r.mode === "nodes" ? `<option value="" selected>保持当前自选节点池</option>` : ""}
            <option value="global" ${quickVal === "global" ? "selected" : ""}>🌍 跟随全局大区</option>
            <option value="reg:US" ${quickVal === "reg:US" ? "selected" : ""}>🇺🇸 固定美国大区</option>
            <option value="reg:SG" ${quickVal === "reg:SG" ? "selected" : ""}>🇸🇬 固定新加坡大区</option>
            <option value="reg:JP" ${quickVal === "reg:JP" ? "selected" : ""}>🇯🇵 固定日本大区</option>
            <option value="reg:TW" ${quickVal === "reg:TW" ? "selected" : ""}>🇹🇼 固定台湾大区</option>
            <option value="reg:EU" ${quickVal === "reg:EU" ? "selected" : ""}>🇪🇺 固定欧洲大区</option>
            <option value="reg:ASIA" ${quickVal === "reg:ASIA" ? "selected" : ""}>🌏 固定亚洲大区</option>
            <option value="system" ${quickVal === "system" ? "selected" : ""}>💻 直连本机网络</option>
          </select>
        </td>
        <td style="display:flex; gap:6px; flex-wrap:wrap;">
          <button class="btn btn-sm btn-primary" onclick="loadAccountNodesIntoPicker('${esc(r.account_id)}')">🎛️ 勾选节点</button>
          <button class="btn btn-sm" onclick="probeEgress('account:${esc(r.account_id)}')">🔍 测该号真实 IP</button>
        </td>
      </tr>`;
    })
    .join("");
}

function getFilteredIpNodes() {
  const cc = state.ipCountryFilter || "ALL";
  const attr = state.ipAttrFilter || "ALL";
  const q = (state.ipSearchQuery || "").trim().toLowerCase();
  const onlyH = state.ipOnlyHealthy !== false;
  return (state.ipNodes || []).filter((n) => {
    if (onlyH && !n.healthy) return false;
    const nodeCc = (n.quality?.country_code || n.region || "").toUpperCase();
    if (cc !== "ALL") {
      if (cc === "EU") {
        if (!EU_COUNTRIES.has(nodeCc)) return false;
      } else if (cc === "OTHER") {
        if (MAJOR_COUNTRIES.has(nodeCc)) return false;
      } else if (nodeCc !== cc) {
        return false;
      }
    }
    const qual = n.quality;
    if (attr !== "ALL") {
      if (!qual) return false;
      if (attr === "RESIDENTIAL" && !qual.is_residential) return false;
      if (attr === "NATIVE" && !qual.is_native) return false;
      if (attr === "NO_BROADCAST" && qual.is_broadcast) return false;
      if (attr === "IDC" && qual.ip_type !== "datacenter") return false;
      if (attr === "BROADCAST" && !qual.is_broadcast) return false;
    }
    if (q) {
      const hay = `${n.display_tag} ${n.egress_ip} ${nodeCc} ${qual?.city || ""} ${qual?.isp || ""} ${qual?.asn || ""} ${qual?.ip_type_label || ""} ${qual?.native_label || ""}`.toLowerCase();
      if (!hay.includes(q)) return false;
    }
    return true;
  });
}

function renderIpNodesTable() {
  const statsBar = $("ipQualityStatsBar");
  const body = $("ipNodesBody");
  const cntLbl = $("ipSelectedCountLabel");
  if (cntLbl) cntLbl.textContent = `已勾选 ${state.ipSelectedTags.size} 个节点`;
  if (statsBar) {
    const st = state.ipNodeStats;
    if (st) {
      statsBar.innerHTML = `
        <span class="tag emerald">健康节点: ${st.healthy} / ${st.total}</span>
        <span class="tag cyan">已体检: ${st.scanned}</span>
        <span class="tag emerald">🏠 住宅家宽/移动: ${(st.residential || 0) + (st.mobile || 0)}</span>
        <span class="tag">🏢 机房 IDC: ${st.datacenter || 0}</span>
        <span class="tag emerald">✨ 原生 IP: ${st.native || 0}</span>
        <span class="tag rose">📡 疑似广播: ${st.broadcast || 0}</span>
      `;
    } else {
      statsBar.innerHTML = `<span class="text-dim" style="font-size:12px;">点击右上角「🔬 一键检测全部节点 IP 质量」，即可自动识别全部健康节点的家宽 / 机房 / 原生 / 广播属性。</span>`;
    }
  }
  if (!body) return;
  const rows = getFilteredIpNodes();
  if (!state.ipNodes.length) {
    body.innerHTML = `<tr><td colspan="7" class="text-muted" style="text-align:center; padding:18px;">点击上方「🔬 一键检测全部节点 IP 质量」加载并扫描 Resin 节点池</td></tr>`;
    return;
  }
  if (!rows.length) {
    body.innerHTML = `<tr><td colspan="7" class="text-muted" style="text-align:center; padding:18px;">当前筛选条件下暂无匹配节点，可切换地区/质量标签或先点击「一键检测全部节点 IP 质量」。</td></tr>`;
    return;
  }
  body.innerHTML = rows
    .map((n) => {
      const checked = state.ipSelectedTags.has(n.display_tag);
      const q = n.quality;
      const cc = (q?.country_code || n.region || "?").toUpperCase();
      const city = q?.city ? ` ${q.city}` : "";
      let attrHtml = `<span class="text-muted" style="font-size:11px;">未体检</span>`;
      if (q) {
        const typeCls = q.is_residential ? "emerald" : q.ip_type === "proxy_vpn" ? "amber" : "";
        const natCls = q.is_native ? "emerald" : q.is_broadcast ? "rose" : "cyan";
        attrHtml = `
          <div style="display:flex; gap:4px; flex-wrap:wrap;" title="${esc(q.detail_note || "")}">
            <span class="tag ${typeCls}">${esc(q.ip_type_label)}</span>
            <span class="tag ${natCls}">${esc(q.native_label)}</span>
          </div>`;
      }
      const accTags = (n.assigned_accounts || []).length
        ? n.assigned_accounts.map((a) => `<span class="tag violet">${esc(a.name)}</span>`).join(" ")
        : `<span class="text-muted" style="font-size:11px;">未分配</span>`;
      const latTxt = n.latency_ms != null ? `${n.latency_ms}ms` : "--";
      return `
      <tr style="${!n.healthy ? "opacity:0.45;" : ""}">
        <td><input type="checkbox" data-tag="${esc(n.display_tag)}" ${checked ? "checked" : ""} onchange="toggleIpNodeSelection(this.dataset.tag, this.checked)" /></td>
        <td>
          <strong style="font-size:12px;">${esc(n.node_name)}</strong>
          <div class="text-muted mono" style="font-size:10.5px;">${esc(n.subscription_name)}${n.healthy ? "" : " · 熔断/不可达"}</div>
        </td>
        <td class="mono" style="font-size:11.5px;">
          <div>${esc(n.egress_ip || "--")}</div>
          <div class="text-dim">${esc(cc)}${esc(city)}</div>
        </td>
        <td>${attrHtml}</td>
        <td style="font-size:11.5px; max-width:190px; overflow:hidden; text-overflow:ellipsis; white-space:nowrap;" title="${esc(q ? `${q.isp} | ${q.asn}` : "")}">
          <div>${esc(q?.isp || "--")}</div>
          <div class="text-muted mono" style="font-size:10.5px;">${esc(q?.asn || "")}</div>
        </td>
        <td class="mono">${latTxt}</td>
        <td>${accTags}</td>
      </tr>`;
    })
    .join("");
}

function renderAccountsView() {
  const activeId = state.config?.active_account_id || "default";
  const loggingId = state.loginStatus?.in_progress ? state.loginStatus.account_id : null;
  $("accountsList").innerHTML = state.accounts
    .map(
      (a) => `
      <div class="session-card" style="padding:12px 14px; margin-bottom:10px;">
        <div class="session-top">
          <div>
            <div style="font-weight:700; display:flex; gap:6px; align-items:center; flex-wrap:wrap;">
              <span>${esc(a.name)}</span>
              ${a.tier_tag ? `<span class="tag violet">${esc(a.tier_tag)}</span>` : ""}
              ${a.id === activeId ? `<span class="tag emerald">默认活跃</span>` : ""}
              <span class="tag cyan">${esc(a.auth_mode)}</span>
              ${loggingId === a.id
                ? `<span class="tag amber">🔑 正在授权登录中...</span>`
                : (a.has_token ? `<span class="tag emerald">凭证就绪</span>` : `<span class="tag amber">待登录</span>`)}
            </div>
            <div class="text-dim mono" style="font-size:12px; margin-top:4px;">
              ${esc(a.email || a.id)} · 余额: <strong class="text-emerald">${a.balance != null ? `${Number(a.balance).toFixed(2)} CU` : "--"}</strong> · 速率: ${Number(a.usage_rate || 0).toFixed(2)}/hr · 在线 ${a.session_count || 0} 台
            </div>
          </div>
          <div style="display:flex; gap:6px; flex-wrap:wrap;">
            ${a.id !== activeId ? `<button class="btn btn-sm btn-primary" onclick="activateAccount('${esc(a.id)}')">设为默认</button>` : ""}
            ${a.has_token ? `<button class="btn btn-sm" onclick="refreshOneAccount('${esc(a.id)}')">🔄 刷余额</button>` : ""}
            ${a.auth_mode === "oauth2" ? `<button class="btn btn-sm btn-success" onclick="loginAccount('${esc(a.id)}')">🔑 一键安全登录</button>` : ""}
            ${a.auth_mode === "oauth2" ? `<button class="btn btn-sm" onclick="captureAccountToken('${esc(a.id)}')" title="正常自动保存，仅异常时手动兜底">💾 手动捕获</button>` : ""}
            ${a.session_count > 0 ? `<button class="btn btn-sm btn-danger" onclick="stopAccountAll('${esc(a.id)}', '${esc(a.name)}')">🛑 释放该号</button>` : ""}
            ${a.id !== "default" ? `<button class="btn btn-sm btn-danger" onclick="deleteAccount('${esc(a.id)}')">删除</button>` : ""}
          </div>
        </div>
      </div>`
    )
    .join("");

  if (document.activeElement?.tagName !== "INPUT") {
    $("settingColabExe").value = state.config?.colab_exe || "";
    $("settingMinTray").checked = state.config?.minimize_to_tray !== false;
  }
}

function renderLogs() {
  const cat = state.logCategory;
  const filtered = cat === "all" ? state.logs : state.logs.filter((l) => l.category === cat);
  const body = $("logBody");
  body.innerHTML = filtered
    .slice(-150)
    .map(
      (l) => `
      <div class="log-line ${esc(l.level)}">
        <span class="log-ts">${esc(l.ts.slice(11))}</span>
        <span class="log-cat">[${esc(l.category)}]</span>
        <span class="log-msg">${esc(l.message)}</span>
      </div>`
    )
    .join("");
  body.scrollTop = body.scrollHeight;
}

// ---- Actions ----
window.toggleTarget = async (idx, checked) => {
  const targets = JSON.parse(JSON.stringify(state.config.gacha.targets));
  targets[idx].enabled = checked;
  state.config.gacha.targets = targets;
  await api("/api/config", { method: "POST", body: JSON.stringify({ patch: { gacha: { targets } } }) });
  renderGachaView();
};

window.moveTarget = async (idx, delta) => {
  const targets = JSON.parse(JSON.stringify(state.config.gacha.targets));
  const ni = idx + delta;
  if (ni < 0 || ni >= targets.length) return;
  [targets[idx], targets[ni]] = [targets[ni], targets[idx]];
  state.config.gacha.targets = targets;
  await api("/api/config", { method: "POST", body: JSON.stringify({ patch: { gacha: { targets } } }) });
  renderGachaView();
};

window.setSessionFilter = (aid) => {
  state.sessionAccountFilter = aid;
  renderSessionsView();
};

window.toggleGachaPoolAccount = async (aid, checked) => {
  const cur = new Set((state.config?.gacha?.account_ids && state.config.gacha.account_ids.length)
    ? state.config.gacha.account_ids
    : [state.config?.gacha?.account_id || "default"]);
  if (checked) cur.add(aid);
  else cur.delete(aid);
  if (cur.size === 0) {
    toast("至少保留 1 个参与抽卡的账号！", "error");
    renderGachaView();
    return;
  }
  const arr = Array.from(cur);
  state.config.gacha.account_ids = arr;
  state.config.gacha.account_id = arr[0];
  await api("/api/config", { method: "POST", body: JSON.stringify({ patch: { gacha: { account_ids: arr, account_id: arr[0] } } }) });
  renderGachaView();
};

window.gachaWithSingleAccount = async (aid) => {
  state.config.gacha.account_ids = [aid];
  state.config.gacha.account_id = aid;
  await api("/api/config", { method: "POST", body: JSON.stringify({ patch: { gacha: { account_ids: [aid], account_id: aid } } }) });
  switchView("gacha");
  renderGachaView();
  toast("已切换抽卡账号池，可直接点击开始蹲卡或单抽", "success");
};

async function saveGachaConfig() {
  const poolInputs = Array.from(document.querySelectorAll('#gachaAccountPool input[type="checkbox"]:checked')).map((el) => el.value);
  const accIds = poolInputs.length ? poolInputs : [state.config?.active_account_id || "default"];
  const patch = {
    gacha: {
      account_id: accIds[0],
      account_ids: accIds,
      session_name: $("gachaSessionName").value.trim() || "gpu-studio",
      interval_minutes: Math.max(3, Number($("gachaInterval").value) || 8),
      auto_stop_unconfirmed_minutes: Math.max(0, Number($("gachaAutoStop").value) || 0),
      auto_deploy_preset: $("gachaAutoDeploy").value,
      dc_continent_filter: $("gachaDcFilter")?.value || "ANY",
      keepalive_interval_minutes: Math.max(5, Number($("gachaKeepaliveMin").value) || 12),
      webhook_url: $("gachaWebhook").value.trim(),
      sound_alert: $("gachaSound").checked,
      auto_enable_keepalive: $("gachaAutoKeepalive").checked,
      auto_open_browser: $("gachaAutoOpen").checked,
    },
  };
  const res = await api("/api/config", { method: "POST", body: JSON.stringify({ patch }) });
  state.config = res.config;
  toast("多账号抽卡策略配置已保存", "success");
}

async function startGacha() {
  await saveGachaConfig();
  const res = await api("/api/gacha/start", { method: "POST" });
  if (!res.ok) return toast(res.message, "error");
  state.gacha = res.status;
  renderAll();
  toast("已启动温和定时蹲卡！", "success");
}

async function stopGacha() {
  const res = await api("/api/gacha/stop", { method: "POST" });
  state.gacha = res.status;
  renderAll();
  toast("已停止抽卡巡检");
}

async function probeOnceGacha() {
  await saveGachaConfig();
  const res = await api("/api/gacha/once", { method: "POST" });
  if (!res.ok) return toast(res.message, "error");
  toast("已发起单次抽卡巡检", "success");
}

async function confirmWin(keep, autoDeployQwen = false) {
  const pw = state.gacha?.pending_win;
  const res = await api(`/api/gacha/confirm?keep=${keep ? "true" : "false"}`, { method: "POST" });
  if (res.ok) {
    toast(keep ? "已确认保留该 GPU 会话！" : "已释放该 GPU 会话", "success");
    await loadOverview(true);
    if (keep && autoDeployQwen && pw) {
      const target = `${pw.account_id}::${pw.session_name}`;
      jumpDeploy(target);
      selectPreset("qwen4_strata_dflash2");
      if ($("deploySessionSelect").value !== target || $("btnStartDeploy").disabled) {
        return toast("目标会话不可用或正在部署，已保留机器，未开始新任务", "error");
      }
      await startDeploy();
    }
  }
}

window.probeSession = async (name, aid) => {
  toast(`正在探测 [${name}] 显存与状态...`);
  try {
    const res = await api(`/api/sessions/${encodeURIComponent(name)}/probe?account_id=${encodeURIComponent(aid)}`, { method: "POST" });
    if (res.ok) toast(`探测 [${name}] 完成`, "success");
    else toast(`探测失败: ${res.error}`, "error");
    await loadOverview(false);
  } catch (e) { toast(e.message, "error"); }
};

window.openColabUrl = async (name, aid) => {
  const res = await api(`/api/sessions/${encodeURIComponent(name)}/browser-url?account_id=${encodeURIComponent(aid)}&open_browser=true`, { method: "POST" });
  if (res.ok) toast("已在默认浏览器打开 Colab 会话", "success");
  else toast(`获取直连地址失败: ${res.error}`, "error");
};

window.stopSession = async (name, aid) => {
  if (!confirm(`确认立即停机并释放 [${name}]？（释放后将停止计费，云端 /content 数据会清空）`)) return;
  toast(`正在释放 [${name}]...`);
  const res = await api(`/api/sessions/${encodeURIComponent(name)}/stop?account_id=${encodeURIComponent(aid)}`, { method: "POST" });
  toast(`已释放 [${name}]，当前费率 ${res.usage?.usage_rate ?? 0} CU/hr`, "success");
  await loadOverview(false);
};

async function emergencyStopAll(allAccounts = true) {
  if (!confirm("🛑 确定执行一键全部释放？将停止所有抽卡任务并释放全部运行中的 Colab GPU 以确保 0.00 CU/hr 计费。")) return;
  try { await api("/api/gacha/stop", { method: "POST" }); } catch {}
  toast("正在执行紧急全部释放并核对计费归零...");
  await api(`/api/sessions/stop-all?all_accounts=${allAccounts ? "true" : "false"}`, { method: "POST" });
  await loadOverview(true);
  toast("已全部释放并核对计费归零！", "success");
}

window.toggleKeepalive = async (name, aid, enabled) => {
  const s = state.sessions.find((x) => x.name === name && x.account_id === aid);
  const mins = s?.keepalive?.interval_minutes || 12;
  await api("/api/keepalive/configure", {
    method: "POST",
    body: JSON.stringify({ account_id: aid, session_name: name, enabled, interval_minutes: mins, auto_heal: true }),
  });
  toast(enabled ? `已开启 [${name}] 自动保活` : `已关闭 [${name}] 自动保活`, "success");
  await loadOverview(false);
};

window.changeKaInterval = async (name, aid, val, enabled) => {
  await api("/api/keepalive/configure", {
    method: "POST",
    body: JSON.stringify({ account_id: aid, session_name: name, enabled, interval_minutes: Number(val) || 12, auto_heal: true }),
  });
  toast(`已更新保活间隔为 ${val} 分钟`);
};

window.triggerKeepaliveNow = async (name, aid) => {
  toast(`正在向 [${name}] 发送心跳探测...`);
  const res = await api(`/api/keepalive/trigger?session_name=${encodeURIComponent(name)}&account_id=${encodeURIComponent(aid)}`, { method: "POST" });
  if (res.ok) toast(`[${name}] 心跳成功 (#${res.count})`, "success");
  else toast(`心跳异常: ${res.error}`, "error");
  await loadOverview(false);
};

window.jumpDeploy = (val) => {
  switchView("deploy");
  setPresetFilter(state.selectedPreset.startsWith("qwen4_") ? "qwen4" : "all");
  $("deploySessionSelect").value = val;
  syncLatestDeployJob();
  document.querySelector(".content-scroll").scrollTop = 0;
};

window.selectPreset = (id) => {
  state.selectedPreset = id;
  renderDeployView(true);
};

async function startDeploy() {
  try {
    const rawTarget = $("deploySessionSelect").value;
    if (!rawTarget) return toast("请先选择一个在线 Colab 会话！", "error");
    let accountId = state.config?.active_account_id || "default";
    let sessionName = rawTarget;
    if (rawTarget.includes("::")) {
      const idx = rawTarget.indexOf("::");
      accountId = rawTarget.slice(0, idx);
      sessionName = rawTarget.slice(idx + 2);
    }
    const p = state.selectedPreset;
    let params = {};
    if (p === "qwen4_strata_dflash2") {
      params = {
        weight_source: $("dpStrataSource")?.value || "sc117_abliterated",
        pack: $("dpStrataPack")?.value || "auto",
        drafting: $("dpStrataDrafting")?.value || "dflash2",
        context: $("dpStrataCtx")?.value || "auto",
        kv: $("dpStrataKv")?.value || "auto",
        vision: $("dpStrataVision")?.value || "auto",
        effort: $("dpStrataEffort")?.value || "high",
        api_key: $("dpStrataKey")?.value.trim() || "",
      };
    } else if (p === "qwen4_basalt") {
      params = { api_key: $("dpBasaltKey").value.trim() };
    } else if (p === "qwen4_pro") {
      const [ctx80, sl80] = ($("dpQwen80").value || "524288:2").split(":").map(Number);
      const [ctx96, sl96] = ($("dpQwen96").value || "524288:4").split(":").map(Number);
      params = {
        variant: $("dpQwenVariant")?.value || "sc117_abliterated",
        l4_quant: $("dpQwenL4Quant")?.value || "auto",
        mode: $("dpQwenMode").value,
        api_key: $("dpQwenKey").value.trim(),
        ctx_24g: Number($("dpQwen24")?.value || 65536),
        ctx_80g: ctx80,
        slots_80g: sl80,
        ctx_96g: ctx96,
        slots_96g: sl96,
        enable_mtp: $("dpQwenMtp").checked,
        enable_vision: $("dpQwenVision")?.checked !== false,
      };
    } else if (ADAPTIVE_QWEN_UI_META[p]) {
      params = {
        quant: $("dpAqQuant")?.value || "auto",
        model_alias: $("dpAqAlias")?.value.trim() || ADAPTIVE_QWEN_UI_META[p].alias,
        ctx_size: Number($("dpAqCtx")?.value || 0),
        slots: Number($("dpAqSlots")?.value || 0),
        mode: $("dpAqMode")?.value || "balanced_antiloop",
        api_key: $("dpAqKey")?.value.trim() || "",
        enable_vision: $("dpAqVision") ? $("dpAqVision").checked : false,
      };
    } else if (p === "generic_gguf") {
      params = {
        hf_repo: $("dpGgufRepo").value.trim(),
        model_alias: $("dpGgufAlias").value.trim(),
        gguf_files: $("dpGgufFiles").value.trim(),
        mmproj_file: $("dpGgufMmproj")?.value.trim() || "",
        extra_flags: $("dpGgufExtra")?.value.trim() || "",
        ctx_size: Number($("dpGgufCtx").value) || 65536,
        slots: Number($("dpGgufSlots").value) || 2,
      };
    } else if (p === "custom_script") {
      params = { script: $("dpCustomScript").value };
    }

    $("deployTerminal").textContent = `正在推送部署脚本到 [${accountId}] ${sessionName}...\n`;
    $("deployEndpointCard").innerHTML = "";
    const res = await api("/api/deploy/start", {
      method: "POST",
      body: JSON.stringify({ account_id: accountId, session_name: sessionName, preset_id: p, params }),
    });
    if (!res.ok) {
      $("deployTerminal").textContent += `[ERROR] ${res.message}\n`;
      return toast(res.message, "error");
    }
    if (res.job && !state.deployJobs.some(j => j.id === res.job.id)) state.deployJobs.unshift(res.job);
    syncLatestDeployJob();
    toast("云端部署已启动，下方终端实时回传日志", "success");
  } catch (err) {
    $("deployStatusTag").textContent = "启动失败";
    $("deployStatusTag").className = "tag rose";
    $("deployTerminal").textContent += `[ERROR] 启动部署失败: ${err.message}\n`;
    toast(`启动部署失败: ${err.message}`, "error");
  }
}

async function cancelDeploy() {
  if (!state.activeDeployJobId) return;
  await api(`/api/deploy/jobs/${state.activeDeployJobId}/cancel`, { method: "POST" });
  toast("已发送中止信号");
}

function renderDeployResult(job) {
  $("deployEndpointCard").innerHTML = "";
  const uncertain = job.error === "退出码 124";
  $("deployStatusTag").textContent = uncertain ? "监控中断，请探测机器" : ({ succeeded: "部署完成", failed: "失败", running: "部署中", cancelled: "已中止" }[job.status] || job.status);
  $("deployStatusTag").className = `tag ${job.status === "succeeded" ? "emerald" : job.status === "failed" ? "rose" : "amber"}`;
  $("btnCancelDeploy").disabled = job.status !== "running";
  if (job.endpoint) {
    const ep = job.endpoint;
    const url = ep.openai_base_url || ep.tunnel_url || "";
    const chatUrl = ep.tunnel_url || "";
    const isLlm = ep.service_type === "llama_server";
    const lim = computeClientLimits(ep.ctx_size);
    const modelId = ep.model_alias || "Qwen4-35B-A3B-Uncensored";
    $("deployEndpointCard").innerHTML = `
      <div class="endpoint-box" style="border-color: rgba(16,185,129,0.45);">
        <div class="text-emerald" style="font-weight:700;">部署记录 · ${esc(isLlm ? modelId : ep.service_type)} ${ep.quant ? "· " + esc(ep.quant) : ""}</div>
        ${deploymentInfo(ep)}
        <div class="endpoint-row"><span>公网地址: <strong class="text-cyan">${esc(url)}</strong></span><div style="display:flex; gap:6px;">${isLlm && chatUrl ? `<button class="btn btn-sm btn-primary" onclick="window.open('${esc(chatUrl)}', '_blank')">💬 打开网页聊天</button>` : ""}<button class="btn btn-sm" onclick="copyText('${esc(url)}', '公网地址')">复制</button></div></div>
        ${ep.api_key ? `<div class="endpoint-row"><span>API Key: <strong>${esc(ep.api_key)}</strong></span><button class="btn btn-sm" onclick="copyText('${esc(ep.api_key)}', 'API Key')">复制</button></div>` : ""}
        ${
          isLlm
            ? `<div style="padding-top:6px; margin-top:4px; border-top:1px dashed rgba(148,163,184,0.2); display:flex; flex-direction:column; gap:4px; font-size:11.8px;">
                <div class="endpoint-row">
                  <span>客户端模型 ID: <strong class="text-emerald">${esc(modelId)}</strong></span>
                  <button class="btn btn-sm" onclick="copyText('${esc(modelId)}', '模型 ID')">复制模型 ID</button>
                </div>
                <div class="endpoint-row">
                  <span>总上下文: <strong class="text-cyan">${lim.total ? `${lim.total} (${lim.kLabel})` : "待探测"}</strong> · 输入预算 <strong>${lim.maxIn ?? "--"}</strong> / 输出预算 <strong>${lim.total ? lim.maxOut : "--"}</strong> · 视觉: <strong>${ep.vision == null ? "待探测" : ep.vision ? "开启" : "关闭"}</strong></span>
                  ${lim.total ? `<button class="btn btn-sm" onclick="copyText('${lim.total}', '总上下文')">复制上下文</button>` : ""}
                </div>
                <div class="text-dim">固定本地网关: <strong>${esc(state.gateway?.local_base_url)}</strong> · 实际运行状态请查看总览</div>
              </div>`
            : ""
        }
      </div>`;
  }
}

// Gateway actions
async function saveGwConfig() {
  const patch = {
    gateway: {
      enabled: $("gwEnabledCheck").checked,
      port: Number($("gwPortInput").value) || 8888,
      strategy: $("gwStrategySelect").value,
      api_key: $("gwKeyInput").value.trim(),
      default_model: $("gwDefaultModel").value.trim() || "Qwen4-35B-A3B-Uncensored",
    },
  };
  const res = await api("/api/config", { method: "POST", body: JSON.stringify({ patch }) });
  state.config = res.config;
  state.gateway = res.gateway;
  renderAll();
  toast("本地网关配置已应用", "success");
}

async function addManualUpstream() {
  const name = $("addUpName").value.trim();
  const base_url = $("addUpUrl").value.trim();
  if (!base_url) return toast("请输入上游 Base URL", "error");
  const res = await api("/api/gateway/upstreams", {
    method: "POST",
    body: JSON.stringify({
      name: name || base_url,
      base_url,
      api_key: $("addUpKey").value.trim(),
      model_alias: $("addUpModel").value.trim(),
    }),
  });
  state.gateway = res.gateway;
  $("addUpName").value = "";
  $("addUpUrl").value = "";
  $("addUpKey").value = "";
  renderAll();
  toast("上游节点已加入池中", "success");
}

window.testUpstream = async (uid) => {
  toast("正在探测上游连通性、延迟与实测上下文...");
  const res = await api(`/api/gateway/upstreams/${encodeURIComponent(uid)}/test`, { method: "POST" });
  if (res.ok) {
    const ctxTxt = res.ctx_size ? ` · 上下文 ${res.ctx_size}` : "";
    toast(`节点健康！HTTP ${res.status_code} · 延迟 ${res.latency_ms}ms${ctxTxt}`, "success");
  } else {
    toast(`探测失败: ${res.error || res.status_code}`, "error");
  }
  const gw = await api("/api/gateway/status");
  state.gateway = gw;
  renderGatewayView();
};

async function pruneUpstreams() {
  toast("正在测活全部上游并清理失效旧隧道...");
  const res = await api("/api/gateway/upstreams/prune", { method: "POST" });
  if (res.gateway) state.gateway = res.gateway;
  renderAll();
  const rm = res.removed || [];
  toast(rm.length ? `已清理 ${rm.length} 个失效上游: ${rm.join(", ")}` : "全部上游均健康，无需清理！", "success");
}

function copyClientGuideAll() {
  const gw = state.gateway || {};
  const g = gw.client_guide || {};
  const lim = computeClientLimits(g.ctx_size);
  const txt = [
    `Provider: OpenAI Compatible`,
    `Base URL: ${g.base_url || gw.local_base_url || "http://127.0.0.1:8888/v1"}`,
    `API Key: ${g.api_key || gw.api_key || ""}`,
    `Model ID: ${g.model_id || gw.default_model || "Qwen4-35B-A3B-Uncensored"}`,
    ...(lim.total ? [`Context Window: ${lim.total}`, `Max Input: ${lim.maxIn}`, `Max Output: ${lim.maxOut}`] : []),
    ...(g.vision == null ? [] : [`Vision: ${g.vision ? "Enabled" : "Disabled"}`]),
  ].join("\n");
  copyText(txt, "客户端完整配置摘要");
}

window.toggleUpstream = async (uid, enabled) => {
  const res = await api(`/api/gateway/upstreams/${encodeURIComponent(uid)}/toggle?enabled=${enabled}`, { method: "POST" });
  state.gateway = res.gateway;
  renderAll();
};

window.deleteUpstream = async (uid) => {
  const res = await api(`/api/gateway/upstreams/${encodeURIComponent(uid)}`, { method: "DELETE" });
  state.gateway = res.gateway;
  renderAll();
  toast("已移除上游节点");
};

// Embedded Resin Proxy Pool & Region Actions
async function saveProxyConfig() {
  const mode = $("proxyModeSelect").value;
  const patch = {
    proxy: {
      mode,
      auto_start_resin: $("proxyAutoStartResin").checked,
      apply_to_all_traffic: $("proxyApplyAllTraffic").checked,
    },
  };
  const res = await api("/api/config", { method: "POST", body: JSON.stringify({ patch }) });
  state.config = res.config;
  if (mode === "resin" && !state.proxy?.running) {
    toast("正在启动内置 Resin 代理池引擎...");
    const sr = await api("/api/proxy/resin/start", { method: "POST" });
    if (sr.proxy) state.proxy = sr.proxy;
  }
  renderProxyView();
  renderGachaExitSummary();
  toast("出口路由配置已保存！", "success");
}

window.toggleResinRegion = async (regName, checked) => {
  const cur = new Set(state.config?.proxy?.selected_regions || ["US", "SG", "JP"]);
  if (checked) cur.add(regName);
  else cur.delete(regName);
  const arr = Array.from(cur);
  if (!arr.length) {
    toast("至少勾选 1 个抽卡大区！", "error");
    renderProxyView();
    return;
  }
  state.config.proxy = { ...(state.config.proxy || {}), selected_regions: arr };
  await api("/api/config", { method: "POST", body: JSON.stringify({ patch: { proxy: { selected_regions: arr } } }) });
  renderProxyView();
  renderGachaExitSummary();
};

async function startResin() {
  toast("正在启动内置 Resin 代理池内核...");
  const res = await api("/api/proxy/resin/start", { method: "POST" });
  if (res.proxy) state.proxy = res.proxy;
  renderProxyView();
  renderGachaExitSummary();
  if (res.ok) toast("内置 Resin 内核已启动！", "success");
  else toast(`启动失败: ${res.message}`, "error");
}

async function stopResin() {
  const res = await api("/api/proxy/resin/stop", { method: "POST" });
  if (res.proxy) state.proxy = res.proxy;
  renderProxyView();
  renderGachaExitSummary();
  toast("内置 Resin 内核已停止");
}

async function refreshProxyStatus() {
  state.proxy = await api("/api/proxy/status");
  renderProxyView();
  renderGachaExitSummary();
  toast("已刷新代理池节点统计", "success");
}

async function initResinRegions() {
  const res = await api("/api/proxy/resin/init-regions", { method: "POST" });
  if (res.proxy) state.proxy = res.proxy;
  renderProxyView();
  toast("已同步 US/SG/JP/TW/HK/EU/ASIA 大区规则！", "success");
}

async function readProxyFileText(file) {
  const buf = await file.arrayBuffer();
  try {
    return new TextDecoder("utf-8", { fatal: true }).decode(buf);
  } catch {
    try {
      return new TextDecoder("gb18030").decode(buf);
    } catch {
      return new TextDecoder("utf-8").decode(buf);
    }
  }
}

function renderSelectedProxyFiles() {
  const box = $("resinSelectedFiles");
  if (!box) return;
  const files = state.pendingProxyFiles || [];
  if (!files.length) {
    box.classList.add("hidden");
    box.innerHTML = "";
    return;
  }
  box.classList.remove("hidden");
  box.innerHTML = files
    .map((f, idx) => `
      <div class="selected-file-row">
        <div style="overflow:hidden; text-overflow:ellipsis; white-space:nowrap;">
          <strong>📄 ${esc(f.filename)}</strong>
          <span class="text-dim mono" style="margin-left:6px;">${(f.size / 1024).toFixed(1)} KB</span>
        </div>
        <button class="btn btn-sm" onclick="removeSelectedProxyFile(${idx})" title="移除">✕</button>
      </div>`)
    .join("");
}

window.removeSelectedProxyFile = (idx) => {
  state.pendingProxyFiles.splice(idx, 1);
  renderSelectedProxyFiles();
};

async function handleSelectedProxyFiles(fileList) {
  const arr = Array.from(fileList || []);
  if (!arr.length) return;
  for (const file of arr) {
    if (file.size > 15 * 1024 * 1024) {
      toast(`文件 ${file.name} 超过 15MB，已跳过`, "error");
      continue;
    }
    const content = await readProxyFileText(file);
    const existingIdx = state.pendingProxyFiles.findIndex((x) => x.filename === file.name);
    const entry = { filename: file.name, size: file.size, content };
    if (existingIdx >= 0) state.pendingProxyFiles[existingIdx] = entry;
    else state.pendingProxyFiles.push(entry);
  }
  if (state.pendingProxyFiles.length === 1 && !$("resinSubName").value.trim()) {
    const fn = state.pendingProxyFiles[0].filename;
    $("resinSubName").value = fn.replace(/\.(ya?ml|txt|json|conf|cfg)$/i, "");
  }
  renderSelectedProxyFiles();
  toast(`已就绪 ${state.pendingProxyFiles.length} 个配置文件，点击「导入到内置 Resin 代理池」即可清洗入库`, "success");
}

function renderImportReportLines(lines) {
  const box = $("resinImportReport");
  if (!box) return;
  if (!lines || !lines.length) {
    box.classList.add("hidden");
    box.innerHTML = "";
    return;
  }
  box.classList.remove("hidden");
  box.innerHTML = lines.map((ln) => `<div style="font-size:12px;">${ln}</div>`).join("");
}

function scheduleProxyAutoRefresh() {
  [2500, 6500, 14000].forEach((delay) => {
    setTimeout(async () => {
      try {
        state.proxy = await api("/api/proxy/status");
        renderProxyView();
        renderGachaExitSummary();
      } catch {}
    }, delay);
  });
}

async function addResinSub() {
  const source_type = $("resinSubType").value;
  const filter_info_nodes = $("resinFilterInfoNodes")?.checked !== false;
  const customName = $("resinSubName").value.trim();

  if (source_type === "file") {
    const files = state.pendingProxyFiles || [];
    if (!files.length) return toast("请先拖拽或选择至少 1 个本地配置文件（如 SakuraCat 或 .yaml）", "error");
    toast(`正在解析清洗并导入 ${files.length} 个配置文件...`);
    const payloadFiles = files.map((f) => ({
      filename: f.filename,
      name: files.length === 1 && customName ? customName : "",
      content: f.content,
    }));
    const res = await api("/api/proxy/subscriptions/upload", {
      method: "POST",
      body: JSON.stringify({ files: payloadFiles, filter_info_nodes }),
    });
    if (res.proxy) state.proxy = res.proxy;
    const reportLines = (res.results || []).map((r) => {
      const rep = r.import_report || {};
      const icon = r.ok ? "✅" : "❌";
      const unsup = rep.unsupported_types && Object.keys(rep.unsupported_types).length
        ? ` · 跳过不支持协议: ${Object.entries(rep.unsupported_types).map(([k, v]) => `${k}×${v}`).join(", ")}`
        : "";
      const infoSkip = rep.skipped_info ? ` · 过滤提示行 ${rep.skipped_info} 条` : "";
      const shrink = rep.raw_bytes && rep.clean_bytes && rep.raw_bytes > rep.clean_bytes
        ? ` · 体积 ${(rep.raw_bytes / 1024).toFixed(1)}KB→${(rep.clean_bytes / 1024).toFixed(1)}KB`
        : "";
      return r.ok
        ? `${icon} <strong>${esc(r.name)}</strong> (${esc(r.filename)}): 提取 <strong>${rep.kept ?? r.node_count}</strong> 个节点 · Resin 去重入库 <strong>${r.node_count}</strong> 个${infoSkip}${unsup}${shrink}`
        : `${icon} <strong>${esc(r.filename)}</strong>: ${esc(r.message || "导入失败")}`;
    });
    renderImportReportLines(reportLines);
    if (!res.ok) return toast(res.message || "导入失败", "error");
    state.pendingProxyFiles = [];
    if ($("resinSubFileInput")) $("resinSubFileInput").value = "";
    $("resinSubName").value = "";
    renderSelectedProxyFiles();
    if (state.config?.proxy?.mode === "system") {
      const cr = await api("/api/config", { method: "POST", body: JSON.stringify({ patch: { proxy: { mode: "resin" } } }) });
      state.config = cr.config;
    }
    renderProxyView();
    renderGachaExitSummary();
    scheduleProxyAutoRefresh();
    toast(`${res.message}！Resin 正在后台并发测速，几秒后各大区健康节点数会自动亮起`, "success");
    return;
  }

  const name = customName || "机场订阅";
  const url = $("resinSubUrl").value.trim();
  const content = $("resinSubContent").value.trim();
  if (source_type === "remote" && !url) return toast("请输入订阅链接 URL", "error");
  if (source_type === "local" && !content) return toast("请粘贴节点内容", "error");
  toast("正在导入订阅并触发节点测速...");
  const res = await api("/api/proxy/subscriptions", {
    method: "POST",
    body: JSON.stringify({ name, source_type, url, content, filter_info_nodes }),
  });
  if (res.proxy) state.proxy = res.proxy;
  if (res.import_report && res.import_report.format !== "raw") {
    const rep = res.import_report;
    renderImportReportLines([`${res.ok ? "✅" : "❌"} ${esc(res.message || "")}（提取 ${rep.kept ?? 0} 个节点，过滤提示行 ${rep.skipped_info ?? 0} 条，跳过不支持协议 ${rep.skipped_unsupported ?? 0} 个）`]);
  }
  if (!res.ok) return toast(res.message || "导入失败", "error");
  $("resinSubUrl").value = "";
  $("resinSubContent").value = "";
  $("resinSubName").value = "";
  // Auto-switch mode to resin for convenience!
  if (state.config?.proxy?.mode === "system") {
    const cr = await api("/api/config", { method: "POST", body: JSON.stringify({ patch: { proxy: { mode: "resin" } } }) });
    state.config = cr.config;
  }
  renderProxyView();
  renderGachaExitSummary();
  scheduleProxyAutoRefresh();
  toast("订阅已导入！Resin 正在并发测速，几秒后各大区健康节点数将自动刷新", "success");
}

window.refreshResinSub = async (sid) => {
  toast("正在触发订阅刷新与测速...");
  const res = await api(`/api/proxy/subscriptions/${encodeURIComponent(sid)}/refresh`, { method: "POST" });
  if (res.proxy) state.proxy = res.proxy;
  renderProxyView();
  toast(res.ok ? "已触发刷新" : (res.message || "刷新失败"), res.ok ? "success" : "error");
};

window.deleteResinSub = async (sid) => {
  if (!confirm("确认删除该机场订阅？")) return;
  const res = await api(`/api/proxy/subscriptions/${encodeURIComponent(sid)}`, { method: "DELETE" });
  if (res.proxy) state.proxy = res.proxy;
  renderProxyView();
  toast("已删除订阅");
};

async function addCustomProxy() {
  const name = $("customPxName").value.trim();
  const url = $("customPxUrl").value.trim();
  if (!url) return toast("请输入代理 URL", "error");
  const res = await api("/api/proxy/custom", { method: "POST", body: JSON.stringify({ name: name || url, url }) });
  if (res.proxy) state.proxy = res.proxy;
  state.config.proxy = { ...(state.config.proxy || {}), custom_proxies: res.proxy.custom_proxies };
  $("customPxName").value = "";
  $("customPxUrl").value = "";
  renderProxyView();
  renderGachaExitSummary();
  toast("已添加自定义代理", "success");
}

window.deleteCustomProxy = async (pid) => {
  const res = await api(`/api/proxy/custom/${encodeURIComponent(pid)}`, { method: "DELETE" });
  if (res.proxy) state.proxy = res.proxy;
  state.config.proxy = { ...(state.config.proxy || {}), custom_proxies: res.proxy.custom_proxies };
  renderProxyView();
  renderGachaExitSummary();
};

async function loadProxyNodes(scanMissing = false) {
  try {
    const res = await api(`/api/proxy/nodes?scan_missing=${scanMissing ? "true" : "false"}`);
    state.ipNodes = res.nodes || [];
    state.ipNodeStats = res.stats || null;
    renderIpNodesTable();
  } catch (e) {
    toast(`读取节点列表失败: ${e.message}`, "error");
  }
}

async function scanIpQuality(force = false) {
  toast(force ? "正在强制重新批量体检全部健康节点 IP 质量..." : "正在批量检测全部健康节点的 IP 属性（家宽/机房/原生/广播）...");
  try {
    const res = await api("/api/proxy/nodes/scan", {
      method: "POST",
      body: JSON.stringify({ force }),
    });
    state.ipNodes = res.nodes || [];
    state.ipNodeStats = res.stats || null;
    if (res.proxy) state.proxy = res.proxy;
    renderProxyView();
    const st = res.stats || {};
    toast(`IP 质量体检完成！共扫描 ${st.scanned || 0} 个节点：🏠家宽 ${(st.residential || 0) + (st.mobile || 0)} · ✨原生 ${st.native || 0} · 🏢机房 ${st.datacenter || 0} · 📡广播 ${st.broadcast || 0}`, "success");
  } catch (e) {
    toast(`IP 质量检测失败: ${e.message}`, "error");
  }
}

window.setIpCountryFilter = (cc) => {
  state.ipCountryFilter = cc;
  document.querySelectorAll("#ipCountryFilterBar .filter-chip").forEach((b) => {
    b.classList.toggle("active", b.dataset.cc === cc);
  });
  renderIpNodesTable();
};

window.setIpAttrFilter = (attr) => {
  state.ipAttrFilter = attr;
  document.querySelectorAll("#ipAttrFilterBar .filter-chip").forEach((b) => {
    b.classList.toggle("active", b.dataset.attr === attr);
  });
  renderIpNodesTable();
};

window.toggleIpNodeSelection = (tag, checked) => {
  if (checked) state.ipSelectedTags.add(tag);
  else state.ipSelectedTags.delete(tag);
  const cntLbl = $("ipSelectedCountLabel");
  if (cntLbl) cntLbl.textContent = `已勾选 ${state.ipSelectedTags.size} 个节点`;
};

window.loadAccountNodesIntoPicker = async (aid) => {
  state.ipAssignAccountId = aid;
  if ($("ipAssignAccountSelect")) $("ipAssignAccountSelect").value = aid;
  const b = (state.proxy?.account_bindings || {})[aid] || {};
  state.ipSelectedTags = new Set(b.mode === "nodes" ? (b.node_tags || []) : []);
  if (!state.ipNodes.length) {
    await loadProxyNodes(false);
  } else {
    renderIpNodesTable();
  }
  $("ipNodesBody")?.scrollIntoView({ behavior: "smooth", block: "nearest" });
  const acc = state.accounts.find((x) => x.id === aid);
  toast(`已选中目标账号 [${acc?.name || aid}]（已回显 ${state.ipSelectedTags.size} 个已绑节点），勾选满意节点后点「绑定已选节点」即可`, "success");
};

window.quickAssignAccountRegion = async (aid, val) => {
  if (!val) return;
  let payload = { account_id: aid, mode: "global", regions: [], node_tags: [] };
  if (val.startsWith("reg:")) {
    payload = { account_id: aid, mode: "regions", regions: [val.slice(4)], node_tags: [] };
  } else if (val === "system") {
    payload = { account_id: aid, mode: "system", regions: [], node_tags: [] };
  }
  try {
    const res = await api("/api/proxy/account-binding", { method: "POST", body: JSON.stringify(payload) });
    if (res.proxy) state.proxy = res.proxy;
    if (res.config) state.config = res.config;
    renderProxyView();
    renderGachaView();
    toast("已更新该账号的独立 IP 出口分工！", "success");
  } catch (e) {
    toast(e.message, "error");
  }
};

async function bindSelectedNodesToAccount() {
  const aid = $("ipAssignAccountSelect")?.value || state.ipAssignAccountId || "default";
  const tags = Array.from(state.ipSelectedTags);
  if (!tags.length) return toast("请先在下方表格勾选至少 1 个优质节点！", "error");
  try {
    const res = await api("/api/proxy/account-binding", {
      method: "POST",
      body: JSON.stringify({ account_id: aid, mode: "nodes", node_tags: tags }),
    });
    if (!res.ok) return toast(res.message || "绑定失败", "error");
    if (res.proxy) state.proxy = res.proxy;
    if (res.config) state.config = res.config;
    await loadProxyNodes(false);
    renderProxyView();
    renderGachaView();
    const acc = state.accounts.find((x) => x.id === aid);
    toast(`🎯 已成功将 ${tags.length} 个精选节点绑定给 [${acc?.name || aid}] 专属池（当前可用 ${res.sync?.routable_node_count ?? tags.length} 个）！`, "success");
  } catch (e) {
    toast(e.message, "error");
  }
}

window.probeEgress = async (target = "system") => {
  const out1 = $("proxyProbeOutput");
  const out2 = $("gachaEgressResult");
  const msg = `正在探测出口 [${target}] 的真实公网 IP、国家与 IP 属性...`;
  if (out1) out1.textContent = msg;
  if (out2) out2.textContent = msg;
  try {
    const aid = state.config?.active_account_id || "default";
    const r = await api("/api/proxy/probe-egress", {
      method: "POST",
      body: JSON.stringify({ target, account_id: aid }),
    });
    const qualTxt = [r.ip_type_label, r.native_label].filter(Boolean).join(" · ");
    const txt = r.ok
      ? `✅ [${target}] 真实出口 IP: ${r.ip} · 地区: ${r.country} ${r.city}${qualTxt ? ` · ${qualTxt}` : ""} · 延迟 ${r.latency_ms}ms (${r.org || ""})`
      : `❌ [${target}] 探测失败: ${r.error}`;
    if (out1) out1.textContent = txt;
    if (out2) out2.textContent = txt;
    toast(r.ok ? `出口: ${r.country} ${r.city} ${qualTxt} (${r.latency_ms}ms)` : `探测失败: ${r.error}`, r.ok ? "success" : "error");
  } catch (e) {
    toast(e.message, "error");
  }
};

// Account actions
window.refreshOneAccount = async (aid) => {
  toast("正在同步该账号余额与会话...");
  try {
    const res = await api(`/api/accounts/${encodeURIComponent(aid)}/refresh`, { method: "POST" });
    applyFleet(res.fleet);
    toast("账号余额与会话已刷新", "success");
  } catch (e) { toast(e.message, "error"); }
};

window.stopAccountAll = async (aid, name) => {
  if (!confirm(`确认释放账号 [${name}] 下全部运行中的 GPU？`)) return;
  toast(`正在释放 [${name}] 全部机器...`);
  await api(`/api/sessions/stop-all?account_id=${encodeURIComponent(aid)}&all_accounts=false`, { method: "POST" });
  await loadOverview(false, false);
  toast(`已释放 [${name}] 全部机器`, "success");
};

window.activateAccount = async (aid) => {
  toast("正在切换默认账号并同步状态...");
  const res = await api(`/api/accounts/${encodeURIComponent(aid)}/activate`, { method: "POST" });
  state.config.active_account_id = aid;
  state.usage = res.usage;
  await loadOverview(false, false);
  toast("默认账号切换完成", "success");
};

window.loginAccount = async (aid) => {
  try {
    const res = await api(`/api/accounts/${encodeURIComponent(aid)}/login`, { method: "POST" });
    toast(res.message || "已打开安全登录终端", "success");
  } catch (e) { toast(e.message, "error"); }
};

window.captureAccountToken = async (aid) => {
  try {
    const res = await api(`/api/accounts/${encodeURIComponent(aid)}/capture-token`, { method: "POST" });
    applyFleet(res.fleet);
    toast("已将当前 OAuth 登录绑定到此账号槽位并刷新余额！", "success");
  } catch (e) { toast(e.message, "error"); }
};

window.deleteAccount = async (aid) => {
  if (!confirm("确认删除该账号槽位？")) return;
  await api(`/api/accounts/${encodeURIComponent(aid)}`, { method: "DELETE" });
  await loadOverview(false);
  toast("账号槽位已删除");
};

async function createAccount() {
  const name = $("newAccName").value.trim();
  if (!name) return toast("请填写账号名称", "error");
  const res = await api("/api/accounts", {
    method: "POST",
    body: JSON.stringify({
      name,
      email: $("newAccEmail").value.trim(),
      tier_tag: ($("newAccTier")?.value || "Pro").trim(),
      auth_mode: $("newAccAuthMode").value,
      adc_credentials_path: $("newAccAdcPath").value.trim(),
      use_public_api: $("newAccPublicApi").checked,
    }),
  });
  $("newAccName").value = "";
  $("newAccEmail").value = "";
  if (res.fleet) applyFleet(res.fleet);
  else await loadOverview(false);
  toast("账号槽位创建成功！点击「🔑 一键安全登录」即可自动绑定", "success");
}

async function saveGeneralSettings() {
  await api("/api/config", {
    method: "POST",
    body: JSON.stringify({
      patch: {
        colab_exe: $("settingColabExe").value.trim(),
        minimize_to_tray: $("settingMinTray").checked,
      },
    }),
  });
  toast("应用基础设置已保存", "success");
}

// Quick Remote Exec Modal
window.openExecModal = (name, aid) => {
  state.execTargetSession = { name, aid };
  $("execModalSession").textContent = name;
  $("execOutputBox").textContent = "等待执行...";
  $("execModal").classList.remove("hidden");
};
window.closeExecModal = () => $("execModal").classList.add("hidden");

async function runRemoteExec() {
  if (!state.execTargetSession) return;
  const code = $("execCodeInput").value.trim();
  if (!code) return;
  $("execOutputBox").textContent = "执行中，请稍候...";
  const res = await api("/api/sessions/exec", {
    method: "POST",
    body: JSON.stringify({
      account_id: state.execTargetSession.aid,
      session_name: state.execTargetSession.name,
      mode: $("execModeSelect").value,
      code,
    }),
  });
  $("execOutputBox").textContent = `[耗时 ${res.duration_sec}s | Exit=${res.exit_code}]\n${res.output || "(无输出)"}`;
}

// SSE Event Stream
function connectSSE() {
  const es = new EventSource("/api/events");
  es.onopen = () => {
    $("sseDot").className = "dot green";
    $("sseText").textContent = "实时通道已连接";
  };
  es.onerror = () => {
    $("sseDot").className = "dot amber";
    $("sseText").textContent = "重连中...";
  };
  es.onmessage = (ev) => {
    try {
      const msg = JSON.parse(ev.data);
      if (msg.type === "log") {
        state.logs.push(msg.data);
        if (state.logs.length > 400) state.logs = state.logs.slice(-400);
        renderLogs();
      } else if (msg.type === "fleet_updated") {
        applyFleet(msg.data);
      } else if (msg.type === "login_status") {
        state.loginStatus = msg.data || { in_progress: false, account_id: null };
        renderLoginStatusPill();
        renderAccountsView();
      } else if (msg.type === "usage_updated") {
        if (msg.data.account_id === state.config?.active_account_id) {
          state.usage = msg.data;
        }
        const a = state.accounts.find((x) => x.id === msg.data.account_id);
        if (a && msg.data.ok) {
          a.balance = msg.data.balance;
          a.usage_rate = msg.data.usage_rate;
          a.updated_at = msg.data.updated_at;
        }
        renderUsageAndKpis();
        renderAccountsMatrix();
        renderAccountsView();
      } else if (msg.type === "sessions_updated") {
        const aid = msg.data.account_id;
        const others = state.sessions.filter((s) => s.account_id !== aid);
        state.sessions = [...others, ...(msg.data.sessions || [])];
        renderUsageAndKpis();
        renderAccountsMatrix();
        renderDashboardSessions();
        renderSessionsView();
        renderDeployView();
      } else if (msg.type === "gacha_status") {
        state.gacha = msg.data;
        renderUsageAndKpis();
        renderPendingWinBanner();
        renderGachaView();
      } else if (msg.type === "gacha_won") {
        toast(`🎉 抽中显卡 ${msg.data.real_gpu}！`, "success");
      } else if (msg.type === "gateway_updated") {
        state.gateway = msg.data;
        renderModelMonitor();
        refreshModelStatus();
        renderUsageAndKpis();
        renderGatewayView();
      } else if (msg.type === "proxy_updated") {
        state.proxy = msg.data;
        renderProxyView();
        renderGachaExitSummary();
      } else if (msg.type === "deploy_log") {
        const job = state.deployJobs.find(j => j.id === msg.data.job_id);
        if (job) job.logs = [...(job.logs || []), msg.data.line].slice(-500);
        if (msg.data.job_id === state.activeDeployJobId) {
          const term = $("deployTerminal");
          term.textContent += msg.data.line + "\n";
          term.scrollTop = term.scrollHeight;
        }
      } else if (msg.type === "deploy_update") {
        state.deployJobs = [msg.data, ...state.deployJobs.filter(j => j.id !== msg.data.id)].slice(0, 20);
        syncLatestDeployJob();
      }
    } catch {}
  };
}

// Local 1-second smooth countdown ticker
setInterval(() => {
  let dirty = false;
  if (state.gacha?.running && state.gacha.next_run_in_sec > 0) {
    state.gacha.next_run_in_sec -= 1;
    dirty = true;
  }
  if (state.gacha?.pending_win && state.gacha.pending_win.remaining_sec > 0) {
    state.gacha.pending_win.remaining_sec -= 1;
    renderPendingWinBanner();
  }
  if (dirty) {
    renderUsageAndKpis();
    if (state.activeView === "gacha") {
      $("gachaCountdownTag").textContent = `下轮倒计时 ${fmtDuration(state.gacha.next_run_in_sec)}`;
    }
  }
}, 1000);

// Bind UI Events
document.addEventListener("DOMContentLoaded", () => {
  document.querySelectorAll(".nav-item").forEach((b) => {
    b.addEventListener("click", () => switchView(b.dataset.view));
  });
  document.querySelectorAll(".log-chip").forEach((c) => {
    c.addEventListener("click", () => {
      document.querySelectorAll(".log-chip").forEach((x) => x.classList.remove("active"));
      c.classList.add("active");
      state.logCategory = c.dataset.cat;
      renderLogs();
    });
  });

  $("logDrawerToggle").addEventListener("click", () => {
    const d = $("logDrawer");
    d.classList.toggle("collapsed");
    $("logCollapseLabel").textContent = d.classList.contains("collapsed") ? "▲ 展开" : "▼ 收起";
  });

  $("sidebarAccountSelect").addEventListener("change", (e) => activateAccount(e.target.value));
  $("btnRefreshAll").addEventListener("click", () => { toast("正在同步全部已登录账号余额与会话..."); loadOverview(false, true); });
  $("btnDashRefreshAllAcc")?.addEventListener("click", () => { toast("正在同步全部账号余额与会话..."); loadOverview(false, true); });
  $("btnQuickGacha").addEventListener("click", () => switchView("gacha"));
  $("btnGlobalEmergencyStop").addEventListener("click", () => emergencyStopAll(true));
  $("btnSessionsRefresh").addEventListener("click", () => { toast("正在刷新全部账号在线机器..."); loadOverview(false, true); });
  $("btnSessionsStopAll").addEventListener("click", () => emergencyStopAll(true));

  $("btnPoolSelectAll")?.addEventListener("click", async () => {
    const ready = state.accounts.filter((a) => a.has_token).map((a) => a.id);
    if (!ready.length) return toast("暂无已登录账号", "error");
    state.config.gacha.account_ids = ready;
    state.config.gacha.account_id = ready[0];
    await api("/api/config", { method: "POST", body: JSON.stringify({ patch: { gacha: { account_ids: ready, account_id: ready[0] } } }) });
    renderGachaView();
    toast(`已全选 ${ready.length} 个已登录账号参与轮询抽卡`, "success");
  });
  $("btnPoolSelectActive")?.addEventListener("click", async () => {
    const aid = state.config?.active_account_id || "default";
    state.config.gacha.account_ids = [aid];
    state.config.gacha.account_id = aid;
    await api("/api/config", { method: "POST", body: JSON.stringify({ patch: { gacha: { account_ids: [aid], account_id: aid } } }) });
    renderGachaView();
  });

  $("btnSaveGachaCfg").addEventListener("click", saveGachaConfig);
  $("btnGachaStart").addEventListener("click", startGacha);
  $("btnGachaStop").addEventListener("click", stopGacha);
  $("btnGachaOnce").addEventListener("click", probeOnceGacha);
  $("btnDashStartGacha").addEventListener("click", startGacha);
  $("btnDashStopGacha").addEventListener("click", stopGacha);
  $("btnDashProbeOnce").addEventListener("click", probeOnceGacha);

  $("btnWinConfirmKeep").addEventListener("click", () => confirmWin(true, false));
  $("btnWinDeployQwen").addEventListener("click", () => confirmWin(true, true));
  $("btnWinDiscard").addEventListener("click", () => confirmWin(false, false));

  $("btnStartDeploy").addEventListener("click", startDeploy);
  $("btnCancelDeploy").addEventListener("click", cancelDeploy);

  $("btnCopyDashUrl").addEventListener("click", () => copyText($("dashGwUrl").textContent, "网关 Base URL"));
  $("btnCopyDashKey").addEventListener("click", () => copyText($("dashGwKey").textContent, "网关 API Key"));
  $("btnCopyGwUrl").addEventListener("click", () => copyText($("gwBaseUrl").textContent, "网关 Base URL"));
  $("btnCopyGwKey").addEventListener("click", () => copyText($("gwApiKeyDisp").textContent, "网关 API Key"));
  $("btnSaveGwCfg").addEventListener("click", saveGwConfig);
  $("btnAddUpstream").addEventListener("click", addManualUpstream);
  $("btnPruneUpstreams")?.addEventListener("click", pruneUpstreams);
  $("btnCopyClientAll")?.addEventListener("click", copyClientGuideAll);

  $("btnCreateAccount").addEventListener("click", createAccount);
  $("btnSaveGeneralSettings").addEventListener("click", saveGeneralSettings);

  $("btnResinStart")?.addEventListener("click", startResin);
  $("btnResinStop")?.addEventListener("click", stopResin);
  $("btnResinRefresh")?.addEventListener("click", refreshProxyStatus);
  $("btnResinInitRegions")?.addEventListener("click", initResinRegions);
  $("btnSaveProxyCfg")?.addEventListener("click", saveProxyConfig);
  $("btnAddResinSub")?.addEventListener("click", addResinSub);
  $("btnAddCustomProxy")?.addEventListener("click", addCustomProxy);
  $("btnProbeSystemEgress")?.addEventListener("click", () => probeEgress("system"));
  $("btnGachaProbeIp")?.addEventListener("click", () => {
    const mode = state.config?.proxy?.mode || "system";
    if (mode === "resin") {
      const firstAcc = (state.config?.gacha?.account_ids || [])[0] || state.config?.active_account_id || "default";
      probeEgress(`account:${firstAcc}`);
    } else if (mode === "custom") {
      const firstPx = (state.config?.proxy?.custom_proxies || []).find((x) => x.enabled !== false);
      probeEgress(firstPx ? `custom:${firstPx.url}` : "system");
    } else {
      probeEgress("system");
    }
  });
  $("btnScanIpQuality")?.addEventListener("click", () => scanIpQuality(false));
  $("btnRescanIpQuality")?.addEventListener("click", () => scanIpQuality(true));
  $("btnRefreshNodesOnly")?.addEventListener("click", () => loadProxyNodes(false));
  $("ipNodeSearchInput")?.addEventListener("input", (e) => {
    state.ipSearchQuery = e.target.value || "";
    renderIpNodesTable();
  });
  $("ipOnlyHealthyCheck")?.addEventListener("change", (e) => {
    state.ipOnlyHealthy = e.target.checked;
    renderIpNodesTable();
  });
  $("ipAssignAccountSelect")?.addEventListener("change", (e) => {
    state.ipAssignAccountId = e.target.value;
    const b = (state.proxy?.account_bindings || {})[e.target.value] || {};
    state.ipSelectedTags = new Set(b.mode === "nodes" ? (b.node_tags || []) : []);
    renderIpNodesTable();
  });
  $("btnIpSelectFiltered")?.addEventListener("click", () => {
    getFilteredIpNodes().forEach((n) => state.ipSelectedTags.add(n.display_tag));
    renderIpNodesTable();
  });
  $("btnIpClearSelection")?.addEventListener("click", () => {
    state.ipSelectedTags.clear();
    renderIpNodesTable();
  });
  $("btnIpBindToAccount")?.addEventListener("click", bindSelectedNodesToAccount);
  $("btnOpenResinWeb")?.addEventListener("click", () => {
    const url = state.proxy?.resin_url || "http://127.0.0.1:2260";
    window.open(url, "_blank");
    toast(`已打开 Resin 后台（管理员密码: ${state.proxy?.resin_admin_token || "未配置"}）`);
  });
  $("resinSubType")?.addEventListener("change", (e) => {
    const v = e.target.value;
    $("resinSubFileWrap")?.classList.toggle("hidden", v !== "file");
    $("resinSubUrlWrap")?.classList.toggle("hidden", v !== "remote");
    $("resinSubContentWrap")?.classList.toggle("hidden", v !== "local");
  });

  const dropZone = $("resinDropZone");
  const fileInput = $("resinSubFileInput");
  if (dropZone && fileInput) {
    fileInput.addEventListener("click", (e) => e.stopPropagation());
    dropZone.addEventListener("click", (e) => {
      if (e.target !== fileInput) fileInput.click();
    });
    fileInput.addEventListener("change", (e) => {
      if (e.target.files?.length) handleSelectedProxyFiles(e.target.files);
    });
    ["dragenter", "dragover"].forEach((ev) => {
      dropZone.addEventListener(ev, (e) => {
        e.preventDefault();
        e.stopPropagation();
        dropZone.classList.add("dragover");
      });
    });
    ["dragleave", "drop"].forEach((ev) => {
      dropZone.addEventListener(ev, (e) => {
        e.preventDefault();
        e.stopPropagation();
        dropZone.classList.remove("dragover");
      });
    });
    dropZone.addEventListener("drop", (e) => {
      if (e.dataTransfer?.files?.length) handleSelectedProxyFiles(e.dataTransfer.files);
    });
  }

  $("execQuickSnippet").addEventListener("change", (e) => {
    if (e.target.value) $("execCodeInput").value = e.target.value;
  });
  $("btnRunRemoteExec").addEventListener("click", runRemoteExec);

  loadOverview(false);
  connectSSE();

  document.addEventListener("keydown", (e) => {
    if (e.key === "F5" || ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "r")) {
      e.preventDefault();
      window.location.reload();
    }
  });
});
