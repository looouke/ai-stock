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
  function render() {
    const payload = detail.payload || {}; const stock = payload.stock || {};
    $("#reportPageTitle").textContent = payload.title || `${detail.stock_name || stock.stock_name || detail.stock_code} 个股报告`;
    $("#reportPageMeta").textContent = `${detail.user || "--"}｜请求于 ${String(detail.created_at || "--").replace("T", " ").slice(0, 19)}｜生成于 ${String(payload.generated_at || "--").replace("T", " ").slice(0, 19)}`;
    $("#reportPageStatus").textContent = statusLabels[detail.status] || detail.status || "--";
    $("#reportPageStatus").className = `status-badge stock-job-status-${detail.status || ""}`;
    const snapshot = payload.market_snapshot || {};
    $("#reportPageMetrics").innerHTML = [renderMetric("现价", snapshot.available ? snapshot.last_price : "数据未接入"), renderMetric("涨跌幅", snapshot.available ? `${snapshot.change_percent}%` : "--"), renderMetric("成交额", snapshot.available ? snapshot.turnover_amount : "--"), renderMetric("数据覆盖度", `${payload.scores?.coverage_percent ?? 0}%`)].join("");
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
