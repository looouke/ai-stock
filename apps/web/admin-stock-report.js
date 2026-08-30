(function () {
  const isLocalDevelopment = ["localhost", "127.0.0.1"].includes(window.location.hostname)
    && ["3000", "4173", "4400"].includes(window.location.port);
  const API_BASE = isLocalDevelopment
    ? `http://${window.location.hostname}:8101/api/admin`
    : `${window.location.origin}/api/admin`;
  const jobId = new URLSearchParams(window.location.search).get("job_id") || "";
  let detail = null;
  const $ = (selector) => document.querySelector(selector);
  const escapeHtml = (value) => String(value ?? "").replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;").replace(/'/g, "&#39;");
  const request = async (path, options = {}) => {
    const response = await fetch(`${API_BASE}${path}`, { ...options, credentials: "include", headers: { "Content-Type": "application/json", ...(options.headers || {}) } });
    const data = await response.json();
    if (!response.ok) throw new Error(data.detail || "请求失败");
    return data;
  };
  const statusLabels = { queued: "排队中", running: "分析中", completed: "已完成", needs_review: "需复核", failed: "失败" };

  function renderMetric(label, value) { return `<div class="metric"><span>${escapeHtml(label)}</span><strong>${escapeHtml(value || "--")}</strong></div>`; }
  function renderProgress(progress, status) {
    const box = $("#reportPageProgress"); if (!box) return;
    const active = ["queued", "running"].includes(status);
    box.hidden = !active; if (!active) return;
    const percent = Math.max(5, Math.min(95, Number(progress?.percent || 5)));
    $("#reportPageProgressStage").textContent = progress?.stage || "处理中";
    $("#reportPageProgressPercent").textContent = `${percent}%`;
    $("#reportPageProgressBar").style.width = `${percent}%`;
    $("#reportPageProgressMessage").textContent = progress?.message || "任务正在后台进行，完成后会自动保存。";
    box.querySelector("[role=progressbar]")?.setAttribute("aria-valuenow", String(percent));
  }
  function canvasSetup(canvas) {
    const ratio = window.devicePixelRatio || 1; const width = canvas.clientWidth; const height = canvas.clientHeight;
    canvas.width = Math.max(1, Math.floor(width * ratio)); canvas.height = Math.max(1, Math.floor(height * ratio));
    const context = canvas.getContext("2d"); context.setTransform(ratio, 0, 0, ratio, 0, 0); return { context, width, height };
  }
  function drawKline(technical) {
    const canvas = $("#reportPageKline"); const status = $("#reportPageChartStatus"); const { context, width, height } = canvasSetup(canvas);
    const candles = technical?.available && Array.isArray(technical.candles) ? technical.candles : []; context.clearRect(0, 0, width, height);
    if (candles.length < 2) { status.textContent = technical?.reason || "暂无图表数据"; return; }
    status.textContent = `${technical.data_as_of || "--"}｜${technical.provider || "--"}`;
    const prices = candles.flatMap((item) => [Number(item.high), Number(item.low)]).filter(Number.isFinite); const minimum = Math.min(...prices); const maximum = Math.max(...prices); const range = maximum - minimum || 1;
    const left = 40, right = 10, top = 12, bottom = 28, chartWidth = width - left - right, chartHeight = height - top - bottom;
    context.strokeStyle = "#e2e9e9"; for (let index = 0; index < 4; index += 1) { const y = top + chartHeight * index / 3; context.beginPath(); context.moveTo(left, y); context.lineTo(width - right, y); context.stroke(); }
    const xFor = (index) => left + (index + .5) * chartWidth / candles.length; const yFor = (value) => top + (maximum - value) / range * chartHeight; const bodyWidth = Math.max(2, Math.min(8, chartWidth / candles.length * .6));
    candles.forEach((item, index) => { const open = Number(item.open), close = Number(item.close), high = Number(item.high), low = Number(item.low), x = xFor(index), color = close >= open ? "#d45959" : "#279487"; context.strokeStyle = color; context.fillStyle = color; context.beginPath(); context.moveTo(x, yFor(high)); context.lineTo(x, yFor(low)); context.stroke(); context.fillRect(x - bodyWidth / 2, yFor(Math.max(open, close)), bodyWidth, Math.max(1, Math.abs(yFor(open) - yFor(close)))); });
    [[5, "#189a8d"], [10, "#d18d27"], [20, "#516faa"]].forEach(([period, color]) => { context.strokeStyle = color; context.lineWidth = 1.2; context.beginPath(); candles.forEach((_, index) => { if (index + 1 < period) return; const value = candles.slice(index + 1 - period, index + 1).reduce((sum, item) => sum + Number(item.close), 0) / period; if (index === period - 1) context.moveTo(xFor(index), yFor(value)); else context.lineTo(xFor(index), yFor(value)); }); context.stroke(); });
    context.fillStyle = "#66747e"; context.font = "11px sans-serif"; context.fillText(maximum.toFixed(2), 2, top + 4); context.fillText(minimum.toFixed(2), 2, top + chartHeight);
  }
  function drawRadar(scores) {
    const canvas = $("#reportPageRadar"); const score = $("#reportPageScore"); const { context, width, height } = canvasSetup(canvas); context.clearRect(0, 0, width, height);
    const dimensions = Array.isArray(scores?.dimensions) ? scores.dimensions : []; score.textContent = scores?.available ? `${scores.score}/100` : "暂不评分"; if (!scores?.available || dimensions.length < 3) return;
    const centerX = width / 2, centerY = height / 2, radius = Math.min(width, height) * .31, step = Math.PI * 2 / dimensions.length;
    context.strokeStyle = "#dce7e6"; context.fillStyle = "#62727b"; context.font = "12px sans-serif";
    for (let ring = 1; ring <= 4; ring += 1) { context.beginPath(); dimensions.forEach((_, index) => { const angle = -Math.PI / 2 + index * step, x = centerX + Math.cos(angle) * radius * ring / 4, y = centerY + Math.sin(angle) * radius * ring / 4; if (!index) context.moveTo(x, y); else context.lineTo(x, y); }); context.closePath(); context.stroke(); }
    context.beginPath(); dimensions.forEach((item, index) => { const angle = -Math.PI / 2 + index * step, value = Math.max(0, Math.min(100, Number(item.score) || 0)), x = centerX + Math.cos(angle) * radius * value / 100, y = centerY + Math.sin(angle) * radius * value / 100; if (!index) context.moveTo(x, y); else context.lineTo(x, y); }); context.closePath(); context.fillStyle = "rgba(24, 154, 141, .22)"; context.fill(); context.strokeStyle = "#189a8d"; context.lineWidth = 1.5; context.stroke();
    dimensions.forEach((item, index) => { const angle = -Math.PI / 2 + index * step, x = centerX + Math.cos(angle) * (radius + 22), y = centerY + Math.sin(angle) * (radius + 22); context.fillStyle = "#53616b"; context.fillText(String(item.label || item.key || ""), x - 16, y + 4); });
  }
  function dataValue(value) {
    if (value === null || value === undefined || value === "" || (Array.isArray(value) && !value.length)) return "数据暂未接入";
    if (typeof value === "object") return Object.entries(value).filter(([key]) => !["candles", "latest_reports", "recent_ratings"].includes(key)).map(([key, item]) => `${key}: ${dataValue(item)}`).join("；");
    return String(value);
  }
  function renderVerifiedData(payload) {
    const modules = [
      ["行情快照", payload.market_snapshot, ["last_price", "change_percent", "open", "high", "low", "turnover_amount", "turnover_rate", "market_cap", "data_as_of", "provider"]],
      ["公司概况", payload.company_profile, ["industry", "business", "major_business", "controlling_shareholder", "data_as_of", "provider"]],
      ["财务与估值", payload.fundamentals, ["revenue_yoy", "profit_yoy", "gross_margin", "operating_margin", "net_margin", "roe", "roa", "data_as_of", "provider"]],
      ["估值指标", payload.fundamentals?.valuation, ["pe_ttm", "pe_forward", "pb", "ps_ttm", "peg", "ev_ebitda", "dividend_yield", "note"]],
      ["技术指标", payload.technical, ["ma5", "ma10", "ma20", "macd", "rsi", "kdj", "boll", "support", "resistance", "data_as_of", "provider"]],
      ["资金与筹码", payload.capital_flow, ["main_force_net_inflow_yi", "main_net_inflow", "margin", "block_trade", "block_trades", "shareholder_change", "note", "data_as_of", "provider"]],
      ["机构预期", payload.institutional_view, ["rating_changes_total", "coverage_count", "recent_ratings", "latest_reports", "consensus", "target_price_low", "target_price_high", "data_as_of", "provider"]],
    ];
    const html = modules.map(([title, module, keys]) => {
      const item = module && typeof module === "object" ? module : {};
      const rows = keys.filter((key) => item[key] !== null && item[key] !== undefined && item[key] !== "" && !(Array.isArray(item[key]) && !item[key].length)).map((key) => `<div class="admin-report-data-row"><span>${escapeHtml(key)}</span><strong>${escapeHtml(dataValue(item[key]))}</strong></div>`).join("");
      return `<article class="admin-report-data-card"><h3>${escapeHtml(title)}</h3><p class="helper-text">${escapeHtml(item.provider || "")}${item.data_as_of ? ` · ${escapeHtml(item.data_as_of)}` : ""}</p>${rows || `<p class="muted-text">${escapeHtml(item.reason || "数据暂未接入")}</p>`}</article>`;
    }).join("");
    $("#reportPageVerifiedData").innerHTML = html;
  }
  function render() {
    const payload = detail.payload || {}; const stock = payload.stock || {};
    renderProgress(detail.progress, detail.status);
    $("#reportPageTitle").textContent = payload.title || `${detail.stock_name || stock.stock_name || detail.stock_code} 个股报告`;
    $("#reportPageMeta").textContent = `${detail.user || "--"}｜请求于 ${String(detail.created_at || "--").replace("T", " ").slice(0, 19)}｜生成于 ${String(payload.generated_at || "--").replace("T", " ").slice(0, 19)}`;
    $("#reportPageStatus").textContent = statusLabels[detail.status] || detail.status || "--";
    $("#reportPageStatus").className = `status-badge stock-job-status-${detail.status || ""}`;
    const snapshot = payload.market_snapshot || {};
    $("#reportPageMetrics").innerHTML = [renderMetric("现价", snapshot.available ? snapshot.last_price : "数据未接入"), renderMetric("涨跌幅", snapshot.available ? `${snapshot.change_percent}%` : "--"), renderMetric("成交额", snapshot.available ? snapshot.turnover_amount : "--"), renderMetric("数据覆盖度", `${payload.scores?.coverage_percent ?? 0}%`)].join("");
    drawKline(payload.technical); drawRadar(payload.scores);
    const summary = $("#reportPageSummary"); summary.value = payload.summary || "暂无报告摘要。";
    const editable = ["needs_review", "failed"].includes(detail.status);
    summary.readOnly = !editable; $("#reportPageSave").hidden = !editable;
    $("#reportPageCompliance").textContent = detail.error || payload.compliance_note || "未发现额外审核说明。";
    const modules = payload.data_modules || {};
    const quality = payload.quality || {}; const diagnostics = payload.diagnostics || {};
    $("#reportPageQuality").innerHTML = `<span class="${quality.publishable === false ? "unavailable" : "available"}">发布质量 ${escapeHtml(quality.score ?? "--")} 分</span>` + Object.entries({ 行情: modules.market, 技术: modules.technical, 基本面: modules.fundamentals, 资金: modules.capital_flow, 机构: modules.institutional, 事件: modules.events }).map(([label, state]) => `<span class="${state === "available" ? "available" : "unavailable"}">${label} ${state === "available" ? "已接入" : state === "agent" ? "AI整理" : "待接入"}</span>`).join("");
    $("#reportPageDiagnostics").innerHTML = `<p>请求技能：${escapeHtml((diagnostics.skills_requested || []).join("、") || "未指定")}<br>数据提供方：${escapeHtml((diagnostics.providers_used || []).join("、") || "未记录")}<br>智能体耗时：${escapeHtml(diagnostics.stage_durations_ms?.agent_report ?? "--")} ms<br>兜底路径：${escapeHtml(diagnostics.fallback_path || "none")}</p>`;
    const rejected = quality.rejected_blocks || payload._audit_payload?.rejected_blocks || [];
    $("#reportPageRejected").innerHTML = rejected.map((item) => `<article><h3>${escapeHtml(item.title || "未命名区块")}</h3><p>${escapeHtml(item.reason || "未通过质量校验")}</p></article>`).join("") || '<p class="muted-text">没有被拦截的区块。</p>';
    $("#reportPageRawPayload").textContent = payload._audit_payload?.agent_raw_content || "没有保存智能体原始输出。";
    $("#reportPageSections").innerHTML = (payload.sections || []).map((item) => `<article><h3>${escapeHtml(item.title || "分析要点")}</h3><p>${escapeHtml(item.body || "")}</p></article>`).join("") || '<p class="muted-text">暂无研究章节。</p>';
    renderVerifiedData(payload);
    $("#reportPageEvents").innerHTML = (payload.event_timeline || []).map((item) => `<article class="stock-event ${escapeHtml(item.type || "watch")}"><time>${escapeHtml(item.date || "待定")}</time><div><h4>${escapeHtml(item.title || "观察事项")}</h4><p>${escapeHtml(item.summary || "")}</p></div></article>`).join("") || '<p class="muted-text">暂无已核验事件。</p>';
    $("#reportPageCatalysts").innerHTML = (payload.catalysts || []).map((item) => `<article class="catalyst-item ${escapeHtml(item.direction || "watch")}"><span>${escapeHtml(item.direction === "positive" ? "正向催化" : item.direction === "negative" ? "风险因素" : "待验证")}</span><h4>${escapeHtml(item.title || "研究线索")}</h4><p>${escapeHtml(item.date || "待定")}｜可信度 ${escapeHtml(item.confidence || "low")}</p></article>`).join("") || '<p class="muted-text">暂无催化剂与风险事项。</p>';
    $("#reportPageSources").innerHTML = (payload.sources || []).map((item) => `<a href="${escapeHtml(item.url || "#")}" target="_blank" rel="noreferrer"><strong>${escapeHtml(item.title || "公开来源")}</strong><span>${escapeHtml(item.source_name || "--")}｜${escapeHtml(item.published_at || "--")}</span></a>`).join("") || '<p class="muted-text">暂无可核验来源。</p>';
    $("#reportPageContent").hidden = false;
  }

  async function init() {
    const session = await fetch(`${API_BASE}/session`, { credentials: "include", cache: "no-store" });
    if (!session.ok) {
      window.location.replace(`./admin-login.html?next=${encodeURIComponent(`admin-stock-report.html${window.location.search}`)}`);
      return;
    }
    document.body.classList.remove("admin-pending");
    if (!jobId) throw new Error("缺少任务编号");
    detail = await request(`/stock-jobs/${encodeURIComponent(jobId)}`);
    render();
    if (["queued", "running"].includes(detail.status)) {
      const refresh = window.setInterval(async () => {
        try {
          detail = await request(`/stock-jobs/${encodeURIComponent(jobId)}`);
          render();
          if (!["queued", "running"].includes(detail.status)) window.clearInterval(refresh);
        } catch (error) { /* keep showing the last known progress */ }
      }, 2500);
    }
    $("#reportPageSave").addEventListener("click", async () => {
      const summary = $("#reportPageSummary").value.trim(); if (!summary) return;
      const state = $("#reportPageSaveStatus"); state.textContent = "保存中...";
      try { await request(`/stock-jobs/${encodeURIComponent(jobId)}`, { method: "PUT", body: JSON.stringify({ ...detail.payload, summary }) }); state.textContent = "已保存并重新合规校验。"; }
      catch (error) { state.textContent = error.message || "保存失败"; }
    });
  }
  init().catch((error) => { $("#reportPageError").hidden = false; $("#reportPageError").textContent = error.message || "报告读取失败。"; $("#reportPageStatus").textContent = "读取失败"; });
})();
