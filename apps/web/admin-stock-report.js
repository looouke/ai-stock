(function () {
  const API_BASE = "http://127.0.0.1:8100/api/admin";
  const jobId = new URLSearchParams(window.location.search).get("job_id") || "";
  let detail = null;
  const $ = (selector) => document.querySelector(selector);
  const escapeHtml = (value) => String(value ?? "").replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;").replace(/'/g, "&#39;");
  const request = async (path, options = {}) => {
    const response = await fetch(`${API_BASE}${path}`, { ...options, headers: { "Content-Type": "application/json", "X-Admin-Token": sessionStorage.getItem("admin-token") || "dev-admin", ...(options.headers || {}) } });
    const data = await response.json();
    if (!response.ok) throw new Error(data.detail || "请求失败");
    return data;
  };
  const statusLabels = { queued: "排队中", running: "分析中", completed: "已完成", needs_review: "需复核", failed: "失败" };

  function renderMetric(label, value) { return `<div class="metric"><span>${escapeHtml(label)}</span><strong>${escapeHtml(value || "--")}</strong></div>`; }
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
  function render() {
    const payload = detail.payload || {}; const stock = payload.stock || {};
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
    $("#reportPageQuality").innerHTML = Object.entries({ 行情: modules.market, 技术: modules.technical, 基本面: modules.fundamentals, 资金: modules.capital_flow, 机构: modules.institutional, 事件: modules.events }).map(([label, state]) => `<span class="${state === "available" ? "available" : "unavailable"}">${label} ${state === "available" ? "已接入" : state === "agent" ? "AI整理" : "待接入"}</span>`).join("");
    $("#reportPageSections").innerHTML = (payload.sections || []).map((item) => `<article><h3>${escapeHtml(item.title || "分析要点")}</h3><p>${escapeHtml(item.body || "")}</p></article>`).join("") || '<p class="muted-text">暂无研究章节。</p>';
    $("#reportPageEvents").innerHTML = (payload.event_timeline || []).map((item) => `<article class="stock-event ${escapeHtml(item.type || "watch")}"><time>${escapeHtml(item.date || "待定")}</time><div><h4>${escapeHtml(item.title || "观察事项")}</h4><p>${escapeHtml(item.summary || "")}</p></div></article>`).join("") || '<p class="muted-text">暂无已核验事件。</p>';
    $("#reportPageCatalysts").innerHTML = (payload.catalysts || []).map((item) => `<article class="catalyst-item ${escapeHtml(item.direction || "watch")}"><span>${escapeHtml(item.direction === "positive" ? "正向催化" : item.direction === "negative" ? "风险因素" : "待验证")}</span><h4>${escapeHtml(item.title || "研究线索")}</h4><p>${escapeHtml(item.date || "待定")}｜可信度 ${escapeHtml(item.confidence || "low")}</p></article>`).join("") || '<p class="muted-text">暂无催化剂与风险事项。</p>';
    $("#reportPageSources").innerHTML = (payload.sources || []).map((item) => `<a href="${escapeHtml(item.url || "#")}" target="_blank" rel="noreferrer"><strong>${escapeHtml(item.title || "公开来源")}</strong><span>${escapeHtml(item.source_name || "--")}｜${escapeHtml(item.published_at || "--")}</span></a>`).join("") || '<p class="muted-text">暂无可核验来源。</p>';
    $("#reportPageContent").hidden = false;
  }

  async function init() {
    if (!jobId) throw new Error("缺少任务编号");
    detail = await request(`/stock-jobs/${encodeURIComponent(jobId)}`);
    if (!detail.payload) throw new Error(detail.error || "该任务暂无可展示的报告内容。");
    render();
    $("#reportPageSave").addEventListener("click", async () => {
      const summary = $("#reportPageSummary").value.trim(); if (!summary) return;
      const state = $("#reportPageSaveStatus"); state.textContent = "保存中...";
      try { await request(`/stock-jobs/${encodeURIComponent(jobId)}`, { method: "PUT", body: JSON.stringify({ ...detail.payload, summary }) }); state.textContent = "已保存并重新合规校验。"; }
      catch (error) { state.textContent = error.message || "保存失败"; }
    });
  }
  init().catch((error) => { $("#reportPageError").hidden = false; $("#reportPageError").textContent = error.message || "报告读取失败。"; $("#reportPageStatus").textContent = "读取失败"; });
})();
