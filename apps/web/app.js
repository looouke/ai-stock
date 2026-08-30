(function () {
  // Development keeps the API process separate; deployed sites use OpenResty
  // to proxy the same-origin /api path so LAN clients never call their own localhost.
  const isLocalDevelopment = ["localhost", "127.0.0.1"].includes(window.location.hostname)
    && ["3000", "4173", "4400"].includes(window.location.port);
  const API_BASE = isLocalDevelopment
    ? `http://${window.location.hostname}:8101/api`
    : `${window.location.origin}/api`;
  const CALENDAR_API_BASE = `${API_BASE}/calendar`;
  const MARKET_API_BASE = `${API_BASE}/market`;
  const AUTH_API_BASE = `${API_BASE}/auth`;
  const STOCK_ANALYSIS_API_BASE = `${API_BASE}/stock-analysis`;
  const MEMBERSHIP_API_BASE = `${API_BASE}/membership`;
  const MARKET_ACTIVITY_API_BASE = `${MEMBERSHIP_API_BASE}/market-activity`;

  const eventCache = new Map();
  const summaryCache = new Map();
  let activeChartMarket = "sh";
  let activeChartPeriod = "intraday";
  let activeChartIndicator = "macd";
  let stockPersonalizationEnabled = false;
  let stockAnalysisUser = null;
  let askHistoryKey = "financeAskHistory:guest";
  let activeStockJobId = "";
  let activeMasterReviewId = "";

  const STOCK_JOB_SESSION_KEY = "activeStockAnalysisJob";
  const MASTER_REVIEW_SESSION_KEY = "activeStockMasterReview";

  function taskProgressHtml(progress, fallbackMessage) {
    const percent = Math.max(0, Math.min(100, Number(progress?.percent ?? 5)));
    const stageNames = { queued: "等待任务", loading_data: "整理数据", collecting_evidence: "补充研究证据", generating_report: "生成研究报告", validating_report: "校验报告", saving_report: "保存报告", loading_evidence: "读取基础报告", applying_framework: "应用投资框架", generating_review: "生成大师点评", normalizing_review: "整理点评", completed: "已完成", needs_review: "等待复核", failed: "未完成" };
    const stage = escapeHtml(stageNames[progress?.stage] || progress?.stage || "处理中");
    const message = escapeHtml(progress?.message || fallbackMessage || "任务正在后台继续进行");
    return `<div class="task-progress"><div class="task-progress-head"><strong>${stage}</strong><span>${percent}%</span></div><div class="task-progress-track" role="progressbar" aria-valuemin="0" aria-valuemax="100" aria-valuenow="${percent}"><span style="width:${percent}%"></span></div><p>${message}</p></div>`;
  }

  function renderStockJobProgress(job) {
    const box = document.getElementById("stockJobProgress");
    if (!box) return;
    const active = ["queued", "running"].includes(job?.status);
    box.hidden = !active;
    if (!active) return;
    const progress = job.progress || { stage: job.status, percent: job.status === "queued" ? 5 : 15, message: "任务正在后台持续进行" };
    const percent = Math.max(0, Math.min(100, Number(progress.percent || 5)));
    const stage = document.getElementById("stockJobProgressStage");
    const value = document.getElementById("stockJobProgressPercent");
    const bar = document.getElementById("stockJobProgressBar");
    const message = document.getElementById("stockJobProgressMessage");
    const stageNames = { queued: "等待任务", loading_data: "整理数据", collecting_evidence: "补充研究证据", generating_report: "生成研究报告", validating_report: "校验报告", saving_report: "保存报告", completed: "已完成", needs_review: "等待复核", failed: "未完成" };
    if (stage) stage.textContent = stageNames[progress.stage] || progress.stage || "处理中";
    if (value) value.textContent = `${percent}%`;
    if (bar) bar.style.width = `${percent}%`;
    if (message) message.textContent = progress.message || "任务正在后台持续进行，离开或刷新后仍可自动恢复。";
    box.querySelector("[role=progressbar]")?.setAttribute("aria-valuenow", String(percent));
  }

  function escapeHtml(value) {
    return String(value ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function toDateKey(date) {
    const year = date.getFullYear();
    const month = String(date.getMonth() + 1).padStart(2, "0");
    const day = String(date.getDate()).padStart(2, "0");
    return `${year}-${month}-${day}`;
  }

  function parseDateKey(dateKey) {
    const date = new Date(`${dateKey}T00:00:00`);
    return Number.isNaN(date.getTime()) ? null : date;
  }

  function monthTitle(date) {
    return `${date.getFullYear()}年${date.getMonth() + 1}月财经日程表`;
  }

  function monthKicker(date) {
    return date.toLocaleDateString("en-US", { month: "long", year: "numeric" });
  }

  function calendarBadge(date) {
    const day = date.getDate();
    if (day === 1) return "月初";
    if (day === 15) return "中旬";
    if (day >= 28) return "月末";
    return "";
  }

  function formatDateTitle(dateKey) {
    const date = new Date(`${dateKey}T00:00:00`);
    if (Number.isNaN(date.getTime())) return `${dateKey} 重要财经新闻`;
    return `${date.getFullYear()}年${date.getMonth() + 1}月${date.getDate()}日 重要财经新闻`;
  }

  function weekdayText(date) {
    return `周${"日一二三四五六"[date.getDay()]}`;
  }

  async function fetchJson(url, options = {}) {
    const response = await fetch(url, { ...options, cache: "no-store", credentials: "include" });
    if (!response.ok) throw new Error(`Request failed: ${response.status}`);
    return response.json();
  }

  async function initSiteNavigation() {
    const nav = document.querySelector(".topbar .nav");
    if (!nav) return;
    const existing = nav.querySelector("[data-site-log-link]");
    try {
      const data = await fetchJson(`${API_BASE}/admin/site-navigation`);
      const url = String(data?.log_url || "").trim();
      if (!/^https?:\/\//i.test(url)) {
        existing?.remove();
        return;
      }
      const link = existing || document.createElement("a");
      link.dataset.siteLogLink = "true";
      link.href = url;
      link.textContent = "日志";
      link.target = "_blank";
      link.rel = "noopener noreferrer";
      if (!existing) nav.append(link);
    } catch (error) {
      // The rest of the public navigation remains usable if the API is down.
      existing?.remove();
    }
  }

  async function initSiteNotices() {
    const section = document.getElementById("siteNotices");
    const list = document.getElementById("siteNoticeList");
    if (!section || !list) return;
    try {
      const data = await fetchJson(`${API_BASE}/admin/notices`);
      const items = Array.isArray(data?.items) ? data.items : [];
      section.hidden = items.length === 0;
      if (!items.length) return;
      const item = items[0];
      const summary = String(item.summary || "").trim();
      const body = String(item.body || "").trim();
      const preview = summary || item.title || body.slice(0, 80) || "查看网站最新公告";
      const publishedAt = String(item.published_at || "").replace("T", " ").slice(0, 16);
      list.innerHTML = `<button class="site-notice-trigger" type="button" aria-expanded="false"><span>公告：</span><strong>${escapeHtml(preview)}</strong><b aria-hidden="true">›</b></button><section class="site-notice-detail" hidden><header><h2>${escapeHtml(item.title || "网站公告")}</h2>${publishedAt ? `<time>${escapeHtml(publishedAt)}</time>` : ""}</header><div>${escapeHtml(body || summary).replace(/\n/g, "<br>")}</div></section>`;
      const trigger = list.querySelector(".site-notice-trigger");
      const detail = list.querySelector(".site-notice-detail");
      trigger?.addEventListener("click", () => {
        const expanded = trigger.getAttribute("aria-expanded") === "true";
        trigger.setAttribute("aria-expanded", String(!expanded));
        if (detail) detail.hidden = expanded;
      });
    } catch (error) {
      section.hidden = true;
    }
  }

  function normalizeEvent(event) {
    return {
      time: event.time || "--:--",
      title: event.title || "重要财经事件",
      summary: event.summary || "暂无摘要。",
      importance: Number(event.importance || 3),
      confidence: event.confidence || "medium",
      source_count: Number(event.source_count || 1),
      source_quality: event.source_quality || "aggregated",
      source_name: event.source_name || event.sourceName || "公开信息",
      source_url: event.source_url || event.sourceUrl || "",
      tags: Array.isArray(event.tags) ? event.tags : [],
    };
  }

  async function getCalendarEvents(dateKey) {
    if (eventCache.has(dateKey)) return eventCache.get(dateKey);
    try {
      const data = await fetchJson(`${CALENDAR_API_BASE}/events?date=${encodeURIComponent(dateKey)}`);
      const events = (data.events || []).map(normalizeEvent);
      eventCache.set(dateKey, events);
      return events;
    } catch (error) {
      const events = [];
      eventCache.set(dateKey, events);
      return events;
    }
  }

  async function getCalendarSummary(dateKey) {
    if (summaryCache.has(dateKey)) return summaryCache.get(dateKey);
    try {
      const summary = await fetchJson(`${CALENDAR_API_BASE}/summary?date=${encodeURIComponent(dateKey)}`);
      summaryCache.set(dateKey, summary);
      return summary;
    } catch (error) {
      const summary = { date: dateKey, headline: "正在整理近期重要财经事项。", bullets: [] };
      summaryCache.set(dateKey, summary);
      return summary;
    }
  }

  function renderEventList(container, events) {
    if (!events.length) {
      container.innerHTML = '<div class="loading-line">暂无已上架财经日历事件。</div>';
      return;
    }

    container.innerHTML = events.map((event) => {
      const confidenceText = { high: "高可信", medium: "中可信", low: "低可信" }[event.confidence] || "中可信";
      const sourceQualityText = {
        official: "官方来源",
        professional: "专业媒体",
        aggregated: "聚合来源",
        unverified: "待核验来源"
      }[event.source_quality] || "聚合来源";
      const tags = [`重要性 ${event.importance}`, confidenceText, sourceQualityText, `${event.source_count} 个来源`, event.source_name, ...event.tags].filter(Boolean);
      const meta = tags.map((tag) => `<span>${escapeHtml(tag)}</span>`).join("");
      const title = event.source_url
        ? `<a href="${escapeHtml(event.source_url)}" target="_blank" rel="noreferrer">${escapeHtml(event.title)}</a>`
        : escapeHtml(event.title);

      return `
        <article class="news-item">
          <div class="news-time">${escapeHtml(event.time)}</div>
          <div>
            <h3>${title}</h3>
            <p>${escapeHtml(event.summary)}</p>
            <div class="news-meta">${meta}</div>
          </div>
        </article>
      `;
    }).join("");
  }

  async function renderCalendarNews(dateKey) {
    const title = document.getElementById("calendarNewsTitle");
    const count = document.getElementById("calendarNewsCount");
    const list = document.getElementById("calendarNewsList");
    if (!list) return;

    list.innerHTML = '<div class="loading-line">正在读取财经日历数据...</div>';
    const events = await getCalendarEvents(dateKey);
    if (title) title.textContent = formatDateTitle(dateKey);
    if (count) count.textContent = `${events.length} 条`;
    renderEventList(list, events);
  }

  async function renderHomeCalendarNews(dateKey) {
    const container = document.getElementById("homeCalendarNews");
    if (!container) return;

    container.innerHTML = '<div class="loading-line compact">读取中...</div>';
    const events = await getCalendarEvents(dateKey);
    container.innerHTML = events.slice(0, 3).map((event) => (
      `<a href="./calendar.html?date=${encodeURIComponent(dateKey)}">${escapeHtml(event.time)}｜${escapeHtml(event.title)}</a>`
    )).join("") || '<span class="muted-text">暂无已上架事件</span>';
  }

  function shortText(value, maxLength = 86) {
    const text = String(value || "").replace(/\s+/g, " ").trim();
    if (text.length <= maxLength) return text;
    return `${text.slice(0, maxLength).replace(/[，。；、\s]+$/g, "")}...`;
  }

  async function renderHomeCalendarBrief(dateKeys) {
    const brief = document.querySelector(".calendar-brief");
    if (!brief) return;

    const keys = Array.isArray(dateKeys) ? dateKeys : [dateKeys];
    const groups = await Promise.all(keys.map((key) => getCalendarEvents(key)));
    const events = groups.flat()
      .sort((a, b) => (b.importance || 0) - (a.importance || 0))
      .slice(0, 3);
    const bullets = events.map((event) => {
      const summary = shortText(event.summary, 92);
      return summary ? `${event.title}：${summary}` : event.title;
    });
    brief.innerHTML = `
      <strong>近期要闻摘要</strong>
      ${bullets.map((item) => `<p>${escapeHtml(item)}</p>`).join("") || "<p>暂无已上架要闻摘要。</p>"}
    `;
  }

  function initCalendarPage() {
    const grid = document.querySelector(".calendar-grid");
    if (!grid) return;

    const params = new URLSearchParams(window.location.search);
    const today = new Date();
    const initialDate = params.get("date") || toDateKey(today);
    const selectedDate = parseDateKey(initialDate) || today;
    const selectedKey = toDateKey(selectedDate);
    const monthDate = new Date(selectedDate.getFullYear(), selectedDate.getMonth(), 1);
    const monthStart = new Date(monthDate);
    const startOffset = (monthStart.getDay() + 6) % 7;
    monthStart.setDate(monthStart.getDate() - startOffset);
    const monthEnd = new Date(selectedDate.getFullYear(), selectedDate.getMonth() + 1, 0);
    const visibleDays = Math.ceil((startOffset + monthEnd.getDate()) / 7) * 7;
    const weekdays = ["周一", "周二", "周三", "周四", "周五", "周六", "周日"];
    const todayKey = toDateKey(today);

    const kicker = document.querySelector(".calendar-head .section-kicker");
    const heading = document.querySelector(".calendar-head h2");
    if (kicker) kicker.textContent = monthKicker(monthDate);
    if (heading) heading.textContent = monthTitle(monthDate);

    const cells = [];
    for (let index = 0; index < visibleDays; index += 1) {
      const date = new Date(monthStart);
      date.setDate(monthStart.getDate() + index);
      const dateKey = toDateKey(date);
      const isMuted = date.getMonth() !== selectedDate.getMonth();
      const badge = calendarBadge(date);
      cells.push(`
        <button class="calendar-day${isMuted ? " muted" : ""}${dateKey === selectedKey ? " active" : ""}${dateKey === todayKey ? " today" : ""}" type="button" data-calendar-day="${dateKey}">
          <span>${date.getDate()}</span>${badge ? `<em>${escapeHtml(badge)}</em>` : ""}
        </button>
      `);
    }

    grid.innerHTML = weekdays.map((day) => `<div class="weekday">${day}</div>`).join("") + cells.join("");
    const buttons = Array.from(document.querySelectorAll("[data-calendar-day]"));

    buttons.forEach((button) => {
      button.addEventListener("click", () => {
        buttons.forEach((item) => item.classList.remove("active"));
        button.classList.add("active");
        renderCalendarNews(button.dataset.calendarDay);
      });
    });

    renderCalendarNews(selectedKey);
  }

  function initHomeCalendar() {
    const buttons = Array.from(document.querySelectorAll("[data-home-calendar-day]"));
    if (!buttons.length) return;

    const today = new Date();
    const days = [];
    buttons.forEach((button, index) => {
      const date = new Date(today);
      date.setDate(today.getDate() + index);
      days.push(date);
      const dateKey = toDateKey(date);
      button.dataset.homeCalendarDay = dateKey;
      button.innerHTML = `${date.getDate()}<span>${weekdayText(date)}</span>`;
      button.classList.toggle("active", index === 0);
      button.addEventListener("click", () => {
        buttons.forEach((item) => item.classList.remove("active"));
        button.classList.add("active");
        renderHomeCalendarNews(dateKey);
      });
      button.setAttribute("aria-label", index === 0 ? "今日关键事件" : `${date.getMonth() + 1}月${date.getDate()}日关键事件`);
    });

    renderHomeCalendarNews(buttons[0].dataset.homeCalendarDay);
    renderHomeCalendarBrief(days.map(toDateKey));
  }

  function initStockEntry() {
    const form = document.getElementById("heroStockForm");
    if (!form) return;

    form.addEventListener("submit", (event) => {
      event.preventDefault();
      const code = document.getElementById("heroStockCode")?.value.trim() || "";
      const target = code ? `./stock.html?stock=${encodeURIComponent(code)}` : "./stock.html";
      window.location.href = target;
    });
  }

  async function authRequest(path, options = {}) {
    let response;
    try {
      response = await fetch(`${AUTH_API_BASE}${path}`, {
        ...options,
        credentials: "include",
        headers: { "Content-Type": "application/json", ...(options.headers || {}) }
      });
    } catch (cause) {
      const error = new Error("无法连接网站 API 服务，请确认 8101 端口已启动后重试。");
      error.status = 0;
      error.cause = cause;
      throw error;
    }
    const data = await response.json().catch(() => ({}));
    if (!response.ok) {
      const error = new Error(data.detail || "请求失败");
      error.status = response.status;
      throw error;
    }
    return data;
  }

  async function membershipRequest(path, options = {}) {
    const requestOptions = { ...options, credentials: "include", headers: { "Content-Type": "application/json", ...(options.headers || {}) } };
    let response;
    try { response = await fetch(`${MEMBERSHIP_API_BASE}${path}`, requestOptions); }
    catch (firstError) {
      await new Promise((resolve) => window.setTimeout(resolve, 450));
      try { response = await fetch(`${MEMBERSHIP_API_BASE}${path}`, requestOptions); }
      catch (secondError) { const error = new Error("会员服务暂时无法连接，请确认网站 API 服务已启动后重试。"); error.status = 0; throw error; }
    }
    const data = await response.json().catch(() => ({}));
    if (!response.ok) {
      const error = new Error(data.detail || "请求失败");
      error.status = response.status;
      throw error;
    }
    return data;
  }

  async function questionRequest(question) {
    const requestOptions = {
      method: "POST",
      credentials: "include",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ question })
    };
    let response;
    try {
      response = await fetch(`${API_BASE}/questions`, requestOptions);
    } catch (firstError) {
      await new Promise((resolve) => window.setTimeout(resolve, 450));
      try {
        response = await fetch(`${API_BASE}/questions`, requestOptions);
      } catch (secondError) {
        const error = new Error("财经问答服务暂时无法连接，请确认网站 API 服务已启动后重试。");
        error.status = 0;
        throw error;
      }
    }
    const data = await response.json().catch(() => ({}));
    if (!response.ok) {
      const error = new Error(data.detail || (response.status === 401 ? "登录状态已失效，请重新登录后再提问。" : "财经问答暂时无法生成，请稍后重试。"));
      error.status = response.status;
      throw error;
    }
    return data;
  }

  function renderQuestionAnswer(target, content, state = "answer", compact = false) {
    if (!target) return;
    target.hidden = false;
    target.className = compact
      ? `ask-history-answer-slot ask-answer ask-history-answer-panel answer-state-${state}`
      : `ask-answer member-ask-answer answer-state-${state}`;
    if (state === "loading") {
      target.innerHTML = '<div class="answer-loading"><span></span><p>智能体正在检索并整理公开信息...</p></div>';
      return;
    }
    if (state === "error") {
      target.innerHTML = `<div class="answer-error"><strong>本次问答未完成</strong><p>${escapeHtml(String(content || "请稍后重试。"))}</p></div>`;
      return;
    }
    const text = String(content || "").replace(/\r/g, "").trim();
    if (!text) { target.hidden = true; return; }
    const normalized = text
      .replace(/([。；])\s*(?=\d{1,2}[.、]\s*)/g, "$1\n")
      .replace(/([。；])\s*(?=[一二三四五六七八九十]+[、.]\s*)/g, "$1\n");
    const lines = normalized.split(/\n+/).map((line) => line.trim()).filter(Boolean);
    const isListItem = (line) => /^(?:\d{1,2}[.、]|[一二三四五六七八九十]+[、.]|[-•*])\s*/.test(line);
    const stripListMarker = (line) => line.replace(/^(?:\d{1,2}[.、]|[一二三四五六七八九十]+[、.]|[-•*])\s*/, "");
    const cleanTitle = (value) => value.replace(/^#+\s*/, "").replace(/^\*\*|\*\*$/g, "").trim();
    const headingInfo = (line) => {
      const markdown = line.match(/^#{1,6}\s+(.+)$/);
      if (markdown) return { title: cleanTitle(markdown[1]), body: "" };
      const labeled = line.match(/^(?:\*\*)?([一-龥A-Za-z0-9]{2,18})(?:\*\*)?[:：](.+)$/);
      const known = /^(?:核心结论|结论|要点|分析|背景|影响|关注|风险(?:提示)?|催化|待验证|情景|观察|逻辑|估值|技术面|基本面|消息面|建议|对策|来源)$/;
      if (labeled && known.test(cleanTitle(labeled[1]))) return { title: cleanTitle(labeled[1]), body: labeled[2].trim() };
      return null;
    };
    const formatInline = (value) => escapeHtml(value)
      .replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>")
      .replace(/`([^`]+)`/g, "<code>$1</code>");
    const openingHeading = headingInfo(lines[0] || "");
    const leadFromConclusion = openingHeading && /^(?:核心结论|结论)$/.test(openingHeading.title) && openingHeading.body;
    const firstIndex = leadFromConclusion ? 0 : lines.findIndex((line) => !isListItem(line) && !headingInfo(line));
    const first = leadFromConclusion || (firstIndex >= 0 ? lines[firstIndex] : lines[0]);
    const groups = [];
    let current = { title: "", paragraphs: [], items: [], ordered: false };
    const flush = () => { if (current.title || current.paragraphs.length || current.items.length) groups.push(current); current = { title: "", paragraphs: [], items: [], ordered: false }; };
    lines.forEach((line, index) => {
      if (index === firstIndex) return;
      const heading = headingInfo(line);
      if (heading) {
        flush();
        current.title = heading.title;
        if (heading.body) {
          if (/^(?:要点|风险提示)$/.test(heading.title)) current.items.push(...heading.body.split(/[；;]\s*/).filter(Boolean));
          else current.paragraphs.push(heading.body);
        }
      } else if (isListItem(line)) {
        current.items.push(stripListMarker(line));
        current.ordered = current.ordered || /^\d{1,2}[.、]/.test(line);
      } else current.paragraphs.push(line);
    });
    flush();
    const groupHtml = groups.map((group) => {
      const tone = /风险|待验证|不确定/.test(group.title) ? " answer-group--risk" : /结论|要点|关注|观察/.test(group.title) ? " answer-group--focus" : "";
      const listTag = group.ordered ? "ol" : "ul";
      return `<section class="answer-group${tone}">${group.title ? `<h4>${formatInline(group.title)}</h4>` : ""}${group.paragraphs.map((item) => `<p>${formatInline(item)}</p>`).join("")}${group.items.length ? `<${listTag}>${group.items.map((item) => `<li>${formatInline(item)}</li>`).join("")}</${listTag}>` : ""}</section>`;
    }).join("");
    target.innerHTML = `<header class="answer-header"><span>研究答复</span></header><div class="answer-lead"><span>核心判断</span><p>${formatInline(first)}</p></div><div class="answer-content">${groupHtml || `<section class="answer-group"><p>${formatInline(text)}</p></section>`}</div><footer>基于公开信息的研究辅助，仅供参考，不构成投资建议。</footer>`;
  }

  function setAuthMessage(id, text, kind = "") {
    const node = document.getElementById(id);
    if (!node) return;
    node.textContent = text;
    node.className = `auth-message ${kind}`.trim();
  }

  function readAskHistory() {
    try {
      const value = JSON.parse(localStorage.getItem(askHistoryKey) || "[]");
      return Array.isArray(value) ? value.filter((item) => item && item.question && item.answer).slice(0, 20) : [];
    } catch (error) { return []; }
  }

  function saveAskHistory(question, answer) {
    const items = readAskHistory().filter((item) => item.question !== question);
    items.unshift({ id: `${Date.now()}-${Math.random().toString(36).slice(2, 8)}`, question: String(question).slice(0, 500), answer: String(answer).slice(0, 12000), created_at: new Date().toISOString() });
    try { localStorage.setItem(askHistoryKey, JSON.stringify(items.slice(0, 20))); } catch (error) { /* local storage may be disabled */ }
    renderAskHistory();
  }

  function renderAskHistory() {
    const target = document.getElementById("askHistory");
    if (!target) return;
    const items = readAskHistory();
    target.hidden = !items.length;
    if (!items.length) { target.innerHTML = ""; return; }
    target.innerHTML = `<header class="ask-history-head"><div><h3>最近问答</h3><p>点击问题查看回答</p></div><button type="button" class="link-button" data-clear-ask-history>清空历史</button></header><nav class="ask-history-list" aria-label="最近问题">${items.map((item) => `<div class="ask-history-item"><button type="button" class="ask-history-link" data-open-ask="${escapeHtml(item.id)}" aria-expanded="false"><span>${escapeHtml(item.question)}</span><b aria-hidden="true">›</b></button><div class="ask-history-item-meta"><time>${escapeHtml(new Date(item.created_at).toLocaleString("zh-CN", { month: "numeric", day: "numeric", hour: "2-digit", minute: "2-digit" }))}</time><button type="button" class="ask-history-delete" data-delete-ask="${escapeHtml(item.id)}" aria-label="删除这条问答">删除</button></div><section class="ask-history-answer-slot" hidden></section></div>`).join("")}</nav>`;
  }

  function initAskHistory() {
    const target = document.getElementById("askHistory");
    if (!target || target.dataset.bound) return;
    target.dataset.bound = "true";
    target.addEventListener("click", (event) => {
      const deleteButton = event.target.closest("[data-delete-ask]");
      if (deleteButton) {
        const items = readAskHistory().filter((item) => item.id !== deleteButton.dataset.deleteAsk);
        localStorage.setItem(askHistoryKey, JSON.stringify(items));
        renderAskHistory();
        return;
      }
      const openButton = event.target.closest("[data-open-ask]");
      if (openButton) {
        const item = readAskHistory().find((entry) => entry.id === openButton.dataset.openAsk);
        const row = openButton.closest(".ask-history-item");
        const slot = row?.querySelector(".ask-history-answer-slot");
        const wasOpen = openButton.getAttribute("aria-expanded") === "true";
        target.querySelectorAll("[data-open-ask][aria-expanded='true']").forEach((button) => {
          button.setAttribute("aria-expanded", "false");
          const previous = button.closest(".ask-history-item")?.querySelector(".ask-history-answer-slot");
          if (previous) { previous.hidden = true; previous.innerHTML = ""; }
        });
        if (item && slot && !wasOpen) {
          openButton.setAttribute("aria-expanded", "true");
          slot.hidden = false;
          renderQuestionAnswer(slot, item.answer, "answer", true);
        }
        return;
      }
      if (event.target.closest("[data-clear-ask-history]") && window.confirm("确定清空最近问答吗？")) {
        localStorage.removeItem(askHistoryKey);
        renderAskHistory();
      }
    });
    renderAskHistory();
  }

  async function initHeaderAccount() {
    const header = document.querySelector(".topbar-right");
    if (!header || document.querySelector(".account-menu")) return;
    try {
      const data = await authRequest("/me");
      const user = data.user || {};
      const login = header.querySelector('.ghost-button[href="./login.html"]');
      const register = header.querySelector('.solid-button[href="./register.html"]');
      login?.remove();
      register?.remove();
      const email = String(user.email || "会员");
      const status = user.member_status === "paid" ? "付费会员" : "会员";
      const adminEntry = user.is_admin === true
        ? '<a href="./admin.html" role="menuitem">网站管理后台</a>'
        : "";
      const account = document.createElement("div");
      account.className = "account-menu";
      account.innerHTML = `<button class="account-menu-trigger" type="button" aria-expanded="false" aria-haspopup="menu" aria-label="打开账户菜单"><span class="account-avatar">${escapeHtml(email.slice(0, 1).toUpperCase())}</span><span class="account-copy"><strong>${escapeHtml(status)}</strong><small>${escapeHtml(email)}</small></span></button><div class="account-menu-popover" role="menu" hidden><a href="./member.html" role="menuitem">个人中心</a>${adminEntry}<button type="button" role="menuitem" data-account-logout>退出登录</button></div>`;
      const trigger = account.querySelector(".account-menu-trigger");
      const popover = account.querySelector(".account-menu-popover");
      const closeMenu = () => { popover.hidden = true; trigger.setAttribute("aria-expanded", "false"); };
      trigger.addEventListener("click", (event) => {
        event.stopPropagation();
        const nextOpen = popover.hidden;
        closeMenu();
        if (nextOpen) { popover.hidden = false; trigger.setAttribute("aria-expanded", "true"); }
      });
      document.addEventListener("click", (event) => { if (!account.contains(event.target)) closeMenu(); });
      document.addEventListener("keydown", (event) => { if (event.key === "Escape") closeMenu(); });
      account.querySelector("[data-account-logout]")?.addEventListener("click", async () => {
        const logout = account.querySelector("[data-account-logout]");
        logout.disabled = true;
        try { await authRequest("/logout", { method: "POST" }); window.location.href = "./index.html"; }
        catch (error) { logout.textContent = "退出失败，请重试"; logout.disabled = false; }
      });
      header.append(account);
    } catch (error) {
      // Unauthenticated visitors retain the static login and register actions.
    }
  }

  function initAuthPages() {
    const registerForm = document.getElementById("registerForm");
    const loginForm = document.getElementById("loginForm");
    const requestedNext = new URLSearchParams(window.location.search).get("next") || "";
    const next = requestedNext && !/(^|\/)(login|register)\.html/i.test(requestedNext) && !/^[a-z][a-z\d+.-]*:/i.test(requestedNext)
      ? requestedNext
      : "./member.html";
    if (registerForm || loginForm) {
      authRequest("/me").then(() => { window.location.replace(next); }).catch(() => {});
    }
    const referralInput = document.getElementById("registerReferral");
    const referralFromLink = new URLSearchParams(window.location.search).get("ref") || "";
    if (referralInput && referralFromLink) referralInput.value = referralFromLink.toUpperCase().replace(/[^A-Z0-9]/g, "");
    registerForm?.addEventListener("submit", async (event) => {
      event.preventDefault();
      const email = document.getElementById("registerEmail")?.value.trim() || "";
      const password = document.getElementById("registerPassword")?.value || "";
      const confirm = document.getElementById("registerConfirm")?.value || "";
      const referralCode = referralInput?.value.trim() || "";
      if (password !== confirm) return setAuthMessage("registerMessage", "两次密码输入不一致", "error");
      try {
        await authRequest("/register", { method: "POST", body: JSON.stringify({ email, password, referral_code: referralCode }) });
        window.location.href = next;
      } catch (error) { setAuthMessage("registerMessage", error.message, "error"); }
    });
    loginForm?.addEventListener("submit", async (event) => {
      event.preventDefault();
      const email = document.getElementById("loginEmail")?.value.trim() || "";
      const password = document.getElementById("loginPassword")?.value || "";
      try {
        await authRequest("/login", { method: "POST", body: JSON.stringify({ email, password }) });
        window.location.href = next;
      } catch (error) { setAuthMessage("loginMessage", error.message, "error"); }
    });
  }

  let activeStockChartPeriod = "day";
  let activeStockCode = "";
  let activeStockTechnical = null;
  let activeStockChartIndicator = "macd";

  function formatStockNumber(value, suffix = "") {
    const number = Number(value);
    if (!Number.isFinite(number)) return "--";
    return `${number.toLocaleString("zh-CN", { maximumFractionDigits: 2 })}${suffix}`;
  }

  function formatStockAmount(value) {
    const number = Number(value);
    if (!Number.isFinite(number) || number <= 0) return "--";
    if (number >= 100000000) return `${(number / 100000000).toFixed(2)} 亿`;
    if (number >= 10000) return `${(number / 10000).toFixed(2)} 万`;
    return formatStockNumber(number);
  }

  function resizeCanvas(canvas) {
    if (!canvas) return null;
    const ratio = window.devicePixelRatio || 1;
    const width = Math.max(1, Math.floor(canvas.clientWidth * ratio));
    const height = Math.max(1, Math.floor(canvas.clientHeight * ratio));
    if (canvas.width !== width || canvas.height !== height) { canvas.width = width; canvas.height = height; }
    const context = canvas.getContext("2d");
    context.setTransform(ratio, 0, 0, ratio, 0, 0);
    return { context, width: canvas.clientWidth, height: canvas.clientHeight };
  }

  function drawStockChart(technical) {
    const canvas = document.getElementById("stockChartCanvas");
    const status = document.getElementById("stockChartStatus");
    const setup = resizeCanvas(canvas);
    if (!setup) return;
    const { context, width, height } = setup;
    context.clearRect(0, 0, width, height);
    const candles = technical?.available && Array.isArray(technical.candles) ? technical.candles : [];
    if (candles.length < 2) {
      if (status) status.textContent = technical?.reason || "日 K 数据暂未接入";
      context.fillStyle = "#6d7884"; context.font = "14px sans-serif"; context.fillText("真实行情数据暂不可用", 22, 34);
      return;
    }
    if (status) status.textContent = `${technical.data_as_of || "--"}｜${technical.provider || "公开行情"}｜日 K`;
    const priceValues = candles.flatMap((item) => [Number(item.high), Number(item.low)]).filter(Number.isFinite);
    const min = Math.min(...priceValues); const max = Math.max(...priceValues); const range = max - min || 1;
    const left = 44; const right = 12; const top = 14; const bottom = 82; const chartWidth = width - left - right; const chartHeight = height - top - bottom;
    context.strokeStyle = "#e4eaeb"; context.lineWidth = 1;
    for (let index = 0; index < 4; index += 1) { const y = top + chartHeight * index / 3; context.beginPath(); context.moveTo(left, y); context.lineTo(width - right, y); context.stroke(); }
    const xFor = (index) => left + (index + 0.5) * chartWidth / candles.length;
    const yFor = (value) => top + (max - value) / range * chartHeight;
    const bodyWidth = Math.max(2, Math.min(8, chartWidth / candles.length * 0.62));
    candles.forEach((item, index) => {
      const open = Number(item.open); const close = Number(item.close); const high = Number(item.high); const low = Number(item.low);
      const x = xFor(index); const color = close >= open ? "#d45959" : "#279487";
      context.strokeStyle = color; context.fillStyle = color; context.beginPath(); context.moveTo(x, yFor(high)); context.lineTo(x, yFor(low)); context.stroke();
      const y = yFor(Math.max(open, close)); const bodyHeight = Math.max(1, Math.abs(yFor(open) - yFor(close))); context.fillRect(x - bodyWidth / 2, y, bodyWidth, bodyHeight);
    });
    const maxVolume = Math.max(...candles.map((item) => Number(item.volume || 0)), 1);
    const volumeTop = top + chartHeight + 10; const volumeHeight = 22;
    candles.forEach((item, index) => { const x = xFor(index); const up = Number(item.close) >= Number(item.open); const bar = Number(item.volume || 0) / maxVolume * volumeHeight; context.fillStyle = up ? "rgba(212,89,89,.48)" : "rgba(39,148,135,.48)"; context.fillRect(x - bodyWidth / 2, volumeTop + volumeHeight - bar, bodyWidth, bar); });
    const ma = technical.ma || {};
    [["5", "#189a8d"], ["10", "#d18d27"], ["20", "#516faa"]].forEach(([period, color]) => {
      const points = candles.map((item, index) => {
        if (index + 1 < Number(period)) return null;
        const values = candles.slice(index + 1 - Number(period), index + 1).map((entry) => Number(entry.close));
        return values.reduce((sum, value) => sum + value, 0) / values.length;
      });
      context.strokeStyle = color; context.lineWidth = 1.25; context.beginPath();
      points.forEach((value, index) => { if (!Number.isFinite(value)) return; const x = xFor(index); const y = yFor(value); if (index === Number(period) - 1) context.moveTo(x, y); else context.lineTo(x, y); }); context.stroke();
    });
    context.fillStyle = "#687581"; context.font = "11px sans-serif"; context.fillText(max.toFixed(2), 3, top + 4); context.fillText(min.toFixed(2), 3, top + chartHeight);
    const maText = document.getElementById("stockMaText"); const macdText = document.getElementById("stockMacdText"); const rsiText = document.getElementById("stockRsiText");
    if (maText) maText.textContent = `MA5 ${ma["5"] ?? "--"} / MA10 ${ma["10"] ?? "--"} / MA20 ${ma["20"] ?? "--"}`;
    if (macdText) macdText.textContent = `MACD DIF ${technical.macd?.dif ?? "--"} DEA ${technical.macd?.dea ?? "--"}`;
    if (rsiText) rsiText.textContent = `RSI6 ${technical.rsi?.rsi6 ?? "--"} / RSI12 ${technical.rsi?.rsi12 ?? "--"}`;
    const kdjText = document.getElementById("stockKdjText"); const bollText = document.getElementById("stockBollText");
    if (kdjText) kdjText.textContent = `KDJ ${technical.kdj?.k ?? "--"}/${technical.kdj?.d ?? "--"}/${technical.kdj?.j ?? "--"}`;
    if (bollText) bollText.textContent = `BOLL ${technical.boll?.lower ?? "--"} - ${technical.boll?.upper ?? "--"}；支撑 ${technical.support ?? "--"} / 压力 ${technical.resistance ?? "--"}`;
    const indicator = activeStockChartIndicator === "rsi" ? `RSI6 ${technical.rsi?.rsi6 ?? "--"} / RSI12 ${technical.rsi?.rsi12 ?? "--"}` : activeStockChartIndicator === "kdj" ? `KDJ K ${technical.kdj?.k ?? "--"} D ${technical.kdj?.d ?? "--"} J ${technical.kdj?.j ?? "--"}` : `MACD DIF ${technical.macd?.dif ?? "--"} DEA ${technical.macd?.dea ?? "--"} 柱 ${technical.macd?.histogram ?? "--"}`;
    context.fillStyle = "#52606b"; context.font = "11px sans-serif"; context.fillText(`${activeStockChartIndicator.toUpperCase()}｜${indicator}`, left, height - 8);
    const interpretation = document.getElementById("stockTechnicalInterpretation");
    if (interpretation) interpretation.textContent = buildTechnicalInterpretation(technical);
  }

  function buildTechnicalInterpretation(technical) {
    if (!technical?.available) return "技术指标数据暂未接入。";
    const ma = technical.ma || {}, macd = technical.macd || {}, kdj = technical.kdj || {}, rsi = technical.rsi || {}, boll = technical.boll || {};
    const number = (value) => Number(value);
    const valid = (value) => Number.isFinite(number(value));
    const price = technical.last_price ?? technical.close ?? null;
    let score = 0;
    const parts = [];
    if (valid(ma["5"]) && valid(ma["10"]) && valid(ma["20"])) {
      if (number(ma["5"]) > number(ma["10"]) && number(ma["10"]) > number(ma["20"])) { score += 2; parts.push("MA5/10/20 多头排列"); }
      else if (number(ma["5"]) < number(ma["10"]) && number(ma["10"]) < number(ma["20"])) { score -= 2; parts.push("MA5/10/20 空头排列"); }
      else parts.push("均线交错，趋势尚未一致");
    }
    if (valid(macd.dif) && valid(macd.dea)) { if (number(macd.dif) > number(macd.dea)) { score += 1; parts.push("MACD DIF 位于 DEA 上方，呈偏多头/金叉结构"); } else if (number(macd.dif) < number(macd.dea)) { score -= 1; parts.push("MACD DIF 位于 DEA 下方，呈偏空头/死叉结构"); } }
    const hist = macd.histogram ?? macd.hist; if (valid(hist)) parts.push(number(hist) > 0 ? "MACD 柱值为正，动能偏强" : number(hist) < 0 ? "MACD 柱值为负，动能偏弱" : "MACD 柱值接近零轴");
    if (valid(kdj.k) && valid(kdj.d)) { if (number(kdj.k) > number(kdj.d)) { score += 1; parts.push("KDJ K 位于 D 上方，短周期偏强"); } else if (number(kdj.k) < number(kdj.d)) { score -= 1; parts.push("KDJ K 位于 D 下方，短周期偏弱"); } }
    const rsiValue = number(rsi.rsi6); if (Number.isFinite(rsiValue)) { if (rsiValue >= 80) { score -= 1; parts.push(`RSI6 ${rsiValue.toFixed(1)}，处于超买区，需防范回撤`); } else if (rsiValue <= 20) { score += 1; parts.push(`RSI6 ${rsiValue.toFixed(1)}，处于超卖区，关注止跌确认`); } else if (rsiValue >= 70) parts.push(`RSI6 ${rsiValue.toFixed(1)}，偏高`); else if (rsiValue <= 30) parts.push(`RSI6 ${rsiValue.toFixed(1)}，偏低`); }
    const mid = boll.mid ?? boll.middle; if (valid(price) && valid(mid)) parts.push(number(price) > number(mid) ? "价格位于 BOLL 中轨上方" : "价格位于 BOLL 中轨下方");
    const ratio = technical.volume_ratio_5 ?? technical.volume_ratio; if (valid(ratio)) parts.push(number(ratio) > 1.2 ? "量比放大" : number(ratio) < .8 ? "量比偏低，量能缩减" : "量比接近常态");
    const view = score >= 2 ? "偏积极" : score <= -2 ? "偏谨慎" : "中性";
    return `技术判断：${view}。${parts.join("；")}。支撑 ${technical.support ?? "--"}，压力 ${technical.resistance ?? "--"}；仅作技术观察。`;
  }

  function drawStockIntraday(chart) {
    const canvas = document.getElementById("stockChartCanvas"); const status = document.getElementById("stockChartStatus"); const setup = resizeCanvas(canvas); if (!setup) return;
    const { context, width, height } = setup; context.clearRect(0, 0, width, height);
    const points = chart?.available && Array.isArray(chart.points) ? chart.points : [];
    if (points.length < 2) { if (status) status.textContent = chart?.reason || "分时数据暂不可用"; context.fillStyle = "#6d7884"; context.font = "14px sans-serif"; context.fillText("真实分时数据暂不可用", 22, 34); return; }
    if (status) status.textContent = `${chart.data_as_of || "--"}｜${chart.provider || "公开行情"}｜分时`;
    const values = points.map((item) => Number(item.price)).filter(Number.isFinite); const min = Math.min(...values); const max = Math.max(...values); const range = max - min || 1;
    const left = 44; const right = 12; const top = 14; const bottom = 32; const chartWidth = width - left - right; const chartHeight = height - top - bottom;
    context.strokeStyle = "#e4eaeb"; for (let index = 0; index < 4; index += 1) { const y = top + chartHeight * index / 3; context.beginPath(); context.moveTo(left, y); context.lineTo(width - right, y); context.stroke(); }
    context.strokeStyle = "#189a8d"; context.lineWidth = 1.5; context.beginPath(); points.forEach((item, index) => { const x = left + index * chartWidth / (points.length - 1); const y = top + (max - Number(item.price)) / range * chartHeight; if (!index) context.moveTo(x, y); else context.lineTo(x, y); }); context.stroke();
    context.fillStyle = "#687581"; context.font = "11px sans-serif"; context.fillText(max.toFixed(2), 3, top + 4); context.fillText(min.toFixed(2), 3, top + chartHeight); context.fillText(points[0].time || "", left, height - 8); context.fillText(points.at(-1)?.time || "", width - right - 34, height - 8);
  }

  async function loadStockChart(period) {
    if (!activeStockCode) return;
    activeStockChartPeriod = period;
    document.querySelectorAll("[data-stock-chart-period]").forEach((button) => button.classList.toggle("active", button.dataset.stockChartPeriod === period));
    if (period === "day") { drawStockChart(activeStockTechnical); return; }
    try { drawStockIntraday(await fetchJson(`${STOCK_ANALYSIS_API_BASE}/data/${encodeURIComponent(activeStockCode)}?period=intraday`)); }
    catch (error) { drawStockIntraday({ available: false, reason: "分时数据暂不可用，请稍后刷新。" }); }
  }

  function renderResearchScores(scores) {
    const canvas = document.getElementById("stockRadarCanvas"); const score = document.getElementById("researchHealthScore"); const hint = document.getElementById("researchScoreHint"); const list = document.getElementById("researchDimensionList");
    const dimensions = Array.isArray(scores?.dimensions) ? scores.dimensions : [];
    if (score) score.textContent = scores?.available ? `${scores.score}/100` : "暂不评分";
    if (hint) hint.textContent = scores?.available ? `数据覆盖度 ${scores.coverage_percent || 0}%｜${scores.as_of || "--"}` : (scores?.reason || "等待真实数据接入后评分。");
    if (list) list.innerHTML = dimensions.length ? dimensions.map((item) => `<span><b>${escapeHtml(item.label || item.key || "维度")}</b>${escapeHtml(String(item.score ?? "--"))}</span>`).join("") : "<span>基本面 待接入</span><span>技术面 可用</span><span>资金面 待接入</span><span>估值 待接入</span><span>事件 垂直研究</span><span>风险 待接入</span>";
    const setup = resizeCanvas(canvas); if (!setup) return; const { context, width, height } = setup; context.clearRect(0, 0, width, height);
    if (!scores?.available || dimensions.length < 3) return;
    const centerX = width / 2; const centerY = height / 2; const radius = Math.min(width, height) * 0.32; const angle = Math.PI * 2 / dimensions.length;
    context.strokeStyle = "#dce7e6"; context.fillStyle = "#60717a"; context.font = "12px sans-serif";
    for (let ring = 1; ring <= 4; ring += 1) { context.beginPath(); dimensions.forEach((_, index) => { const a = -Math.PI / 2 + index * angle; const x = centerX + Math.cos(a) * radius * ring / 4; const y = centerY + Math.sin(a) * radius * ring / 4; if (!index) context.moveTo(x, y); else context.lineTo(x, y); }); context.closePath(); context.stroke(); }
    context.beginPath(); dimensions.forEach((item, index) => { const a = -Math.PI / 2 + index * angle; const value = Math.max(0, Math.min(100, Number(item.score) || 0)); const x = centerX + Math.cos(a) * radius * value / 100; const y = centerY + Math.sin(a) * radius * value / 100; if (!index) context.moveTo(x, y); else context.lineTo(x, y); }); context.closePath(); context.fillStyle = "rgba(24, 154, 141, .22)"; context.fill(); context.strokeStyle = "#189a8d"; context.stroke();
  }

  function renderStockEvents(items) {
    const timeline = document.getElementById("stockEventTimeline"); if (!timeline) return;
    const section = timeline.closest("section");
    if (section) section.hidden = !(Array.isArray(items) && items.length);
    timeline.innerHTML = Array.isArray(items) && items.length ? items.map((item) => `<article class="stock-event ${escapeHtml(item.type || "watch")}"><time>${escapeHtml(item.date || "待定")}</time><div><h4>${escapeHtml(item.title || "观察事项")}</h4><p>${escapeHtml(item.summary || "")}</p>${item.source_url ? `<a href="${escapeHtml(item.source_url)}" target="_blank" rel="noreferrer">查看依据</a>` : ""}</div></article>`).join("") : '<p class="muted-text">暂无经过来源核验的公司事件。</p>';
  }

  function renderStockObservationCalendar(items) {
    const target = document.getElementById("stockObservationCalendar"); if (!target) return;
    const today = new Date(); today.setHours(0, 0, 0, 0);
    const end = new Date(today); end.setDate(end.getDate() + 30);
    const upcoming = (Array.isArray(items) ? items : []).filter((item) => {
      const date = new Date(`${item.date || ""}T00:00:00`);
      return !Number.isNaN(date.getTime()) && date >= today && date <= end;
    }).slice(0, 8);
    const section = target.closest("section");
    if (section) section.hidden = !upcoming.length;
    target.innerHTML = upcoming.length ? upcoming.map((item) => `<article><time>${escapeHtml(item.date)}</time><span>${escapeHtml(item.type === "disclosure" ? "信息披露" : item.type === "positive" ? "正向催化" : item.type === "negative" ? "风险观察" : "待验证")}</span><strong>${escapeHtml(item.title || "观察事项")}</strong></article>`).join("") : '<p class="muted-text">暂无已核验的未来 30 天公司事件；待后续公告和授权事件数据接入。</p>';
  }

  function renderCatalysts(items) {
    const target = document.getElementById("stockCatalystTable"); if (!target) return;
    const section = target.closest("section");
    if (section) section.hidden = !(Array.isArray(items) && items.length);
    target.innerHTML = Array.isArray(items) && items.length ? items.map((item) => `<article class="catalyst-item ${escapeHtml(item.direction || "watch")}"><span>${escapeHtml(item.direction === "positive" ? "正向催化" : item.direction === "negative" ? "风险因素" : "待验证")}</span><h4>${escapeHtml(item.title || "研究线索")}</h4><p>${escapeHtml(item.date || "待定")}｜可信度 ${escapeHtml(item.confidence || "low")}</p>${item.source_url ? `<a href="${escapeHtml(item.source_url)}" target="_blank" rel="noreferrer">查看来源</a>` : ""}</article>`).join("") : '<p class="muted-text">暂无催化剂与风险事项。</p>';
  }

  function renderDataModules(modules) {
    const target = document.getElementById("dataModuleStatus"); if (!target) return;
    const labels = { market: "行情", technical: "技术", fundamentals: "财务估值", capital_flow: "资金筹码", institutional: "机构预期", events: "事件研究" };
    target.innerHTML = Object.entries(labels).map(([key, label]) => `<span class="${modules?.[key] === "available" ? "available" : "unavailable"}">${label} ${modules?.[key] === "available" ? "已接入" : modules?.[key] === "agent" ? "AI整理" : "待接入"}</span>`).join("");
  }

  function researchValue(value, formatter = formatStockNumber) {
    if (value === null || value === undefined || value === "") return "--";
    return formatter(value);
  }

  function renderStockResearchDetailsLegacy(report) {
    const section = document.getElementById("stockResearchDetails");
    const grid = document.getElementById("stockResearchDetailGrid");
    const asOf = document.getElementById("stockResearchDataAsOf");
    const risks = document.getElementById("stockRiskFactors");
    if (!section || !grid || !asOf || !risks) return;

    const fundamentals = report.fundamentals || {};
    const valuation = fundamentals.valuation || {};
    const company = report.company_profile || {};
    const capitalFlow = report.capital_flow || {};
    const institutional = report.institutional_view || {};
    const riskFactors = Array.isArray(report.risk_factors) ? report.risk_factors.filter(Boolean) : [];
    const cards = [];
    const dataTimes = [];
    if (company.available) {
      dataTimes.push(company.data_as_of);
      cards.push({ title: "公司基本面", source: company.provider, rows: [["行业", company.industry], ["市场/交易所", [company.market, company.exchange].filter(Boolean).join(" / ")], ["董事长", company.chairman], ["主营", company.major_business]] });
    }

    if (fundamentals.available) {
      dataTimes.push(fundamentals.data_as_of);
      cards.push({ title: "基本面与估值", source: fundamentals.provider, rows: [
        ["营收同比", researchValue(fundamentals.revenue_yoy, (value) => formatStockNumber(value, "%"))],
        ["利润同比", researchValue(fundamentals.profit_yoy, (value) => formatStockNumber(value, "%"))],
        ["净资产收益率", researchValue(fundamentals.roe, (value) => formatStockNumber(value, "%"))],
        ["经营现金流同比", researchValue(fundamentals.operating_cashflow_yoy, (value) => formatStockNumber(value, "%"))],
        ["市盈率 TTM", researchValue(fundamentals.pe_ttm)],
        ["市净率", researchValue(fundamentals.pb)]
      ] });
    }
    if (valuation.available) {
      dataTimes.push(valuation.data_as_of);
      cards.push({ title: "估值快照", source: valuation.provider, rows: [
        ["市盈率 TTM", researchValue(valuation.pe_ttm)],
        ["市净率", researchValue(valuation.pb)],
        ["市销率 TTM", researchValue(valuation.ps_ttm)],
        ["股息率", researchValue(valuation.dividend_yield, (value) => formatStockNumber(value, "%"))],
        ["总市值", researchValue(valuation.total_mv, formatStockAmount)]
      ] });
    }
    if (capitalFlow.available) {
      dataTimes.push(capitalFlow.data_as_of);
      cards.push({ title: "资金与筹码", source: capitalFlow.provider, rows: [
        ["主力净流入", researchValue(capitalFlow.main_net_inflow, formatStockAmount)],
        ["融资余额变化", researchValue(capitalFlow.margin_change_percent, (value) => formatStockNumber(value, "%"))],
        ["机构持仓变化", researchValue(capitalFlow.institutional_holding_change, (value) => formatStockNumber(value, "%"))]
      ] });
    }
    if (institutional.available) {
      dataTimes.push(institutional.data_as_of);
      const ratingParts = [["买入", institutional.buy_count], ["增持", institutional.overweight_count], ["中性", institutional.neutral_count]].filter(([, value]) => value !== null && value !== undefined).map(([label, value]) => `${label} ${value}`).join(" / ");
      const targetRange = institutional.target_price_low !== null && institutional.target_price_low !== undefined && institutional.target_price_high !== null && institutional.target_price_high !== undefined
        ? `${formatStockNumber(institutional.target_price_low)} - ${formatStockNumber(institutional.target_price_high)}` : "--";
      cards.push({ title: "机构预期", source: institutional.provider, rows: [
        ["覆盖机构", researchValue(institutional.coverage_count, (value) => `${value} 家`)],
        ["评级分布", ratingParts || "--"],
        ["目标价区间", targetRange]
      ] });
    }

    section.hidden = !cards.length && !riskFactors.length;
    if (section.hidden) return;
    asOf.textContent = dataTimes.filter(Boolean).length ? `数据时点：${dataTimes.filter(Boolean).join(" / ")}` : "";
    grid.innerHTML = cards.map((card) => `<article class="stock-research-detail-card"><header><h4>${escapeHtml(card.title)}</h4>${card.source ? `<span>${escapeHtml(card.source)}</span>` : ""}</header><dl>${card.rows.map(([label, value]) => `<div><dt>${escapeHtml(label)}</dt><dd>${escapeHtml(String(value))}</dd></div>`).join("")}</dl></article>`).join("");
    risks.hidden = !riskFactors.length;
    risks.innerHTML = riskFactors.length ? `<h4>风险要点</h4><ul>${riskFactors.map((item) => `<li>${escapeHtml(typeof item === "string" ? item : item.title || item.summary || "风险待核验")}</li>`).join("")}</ul>` : "";
  }

  function renderStockResearchDetails(report) {
    const section = document.getElementById("stockResearchDetails");
    const grid = document.getElementById("stockResearchDetailGrid");
    const asOf = document.getElementById("stockResearchDataAsOf");
    const risks = document.getElementById("stockRiskFactors");
    if (!section || !grid || !asOf || !risks) return;
    const missing = new Set(report.missing_modules || report.scores?.missing_modules || []);
    const dataTimes = [];
    const cards = [];
    const value = (item, formatter = formatStockNumber) => item === null || item === undefined || item === "" ? "--" : formatter(item);
    const pct = (item) => value(item, (number) => formatStockNumber(number, "%"));
    const add = (title, module, source, rows, note = "") => {
      if (module && missing.has(module)) return;
      if (source?.data_as_of) dataTimes.push(source.data_as_of);
      cards.push({ title, source: source?.provider, rows, note });
    };
    const market = report.market_snapshot || {};
    if (market.available) add("行情快照", "market", market, [
      ["昨收", value(market.prev_close || market.last_close)], ["开 / 高 / 低", [market.open, market.high, market.low].map(value).join(" / ")],
      ["成交量", value(market.volume_shares, formatStockAmount)], ["成交额", value(market.turnover_amount || market.turnover_amount_yuan, formatStockAmount)],
      ["换手 / 振幅", `${pct(market.turnover_rate || market.turnover_rate_pct)} / ${pct(market.amplitude_percent || market.amplitude_pct)}`],
      ["总市值", value(market.market_cap || market.total_mktcap_yuan, formatStockAmount)]
    ]);
    const company = report.company_profile || {};
    if (company.available) add("公司概况", "company", company, [["行业", value(company.industry, String)], ["市场 / 交易所", [company.market, company.exchange].filter(Boolean).join(" / ") || "--"], ["主营", value(company.major_business, String)]]);
    const fundamentals = report.fundamentals || {};
    const profitability = fundamentals.profitability || fundamentals.profitability_ttm || {};
    const growth = fundamentals.growth || fundamentals.growth_ttm || {};
    if (fundamentals.available) add("财务指标", "fundamentals", fundamentals, [
      ["营收 / 利润同比", `${pct(fundamentals.revenue_yoy)} / ${pct(fundamentals.profit_yoy)}`],
      ["毛利 / 营业 / 净利率", `${pct(fundamentals.gross_margin ?? profitability.gross_margin_pct)} / ${pct(fundamentals.operating_margin ?? profitability.operating_margin_pct)} / ${pct(fundamentals.net_margin ?? profitability.net_margin_pct)}`],
      ["ROE / ROA / ROIC", `${pct(fundamentals.roe ?? profitability.roe_pct)} / ${pct(fundamentals.roa ?? profitability.roa_pct)} / ${pct(fundamentals.roic ?? profitability.roic_pct)}`],
      ["EPS 三年增长", pct(fundamentals.eps_growth ?? growth.eps_growth_3y_pct)], ["权益比率", pct(fundamentals.equity_ratio || fundamentals.strength?.equity_ratio_pct)]
    ]);
    const valuation = fundamentals.valuation || {};
    if (valuation.available) add("估值快照", "fundamentals", valuation, [["PE(TTM) / PB", `${value(valuation.pe_ttm)} / ${value(valuation.pb)}`], ["PS / PEG", `${value(valuation.ps_ttm)} / ${value(valuation.peg)}`], ["EV/EBITDA", value(valuation.ev_ebitda)], ["股息率", pct(valuation.dividend_yield)]], valuation.note || "");
    const technical = report.technical || {};
    if (technical.available) {
      const ma = technical.ma || {}, macd = technical.macd || {}, rsi = technical.rsi || {}, kdj = technical.kdj || {}, boll = technical.boll || {};
      add("技术与量价", "technical", technical, [["MA5 / 10 / 20", `${value(ma["5"])} / ${value(ma["10"])} / ${value(ma["20"])}`], ["MACD DIF / DEA / 柱", `${value(macd.dif)} / ${value(macd.dea)} / ${value(macd.histogram ?? macd.hist)}`], ["RSI6 / 12", `${value(rsi.rsi6)} / ${value(rsi.rsi12)}`], ["KDJ", `${value(kdj.k)} / ${value(kdj.d)} / ${value(kdj.j)}`], ["BOLL 上 / 中 / 下", `${value(boll.upper)} / ${value(boll.mid ?? boll.middle)} / ${value(boll.lower)}`], ["5 日量比", value(technical.volume_ratio_5 ?? technical.volume_ratio)], ["支撑 / 压力", `${value(technical.support)} / ${value(technical.resistance)}`]], buildTechnicalInterpretation(technical));
    }
    const capital = report.capital_flow || {};
    if (capital.available) {
      const trade = Array.isArray(capital.block_trades) ? capital.block_trades[0] || {} : {};
      const holder = capital.shareholder_change || {};
      add("资金与筹码", "capital_flow", capital, [["主力净流入", value(capital.main_net_inflow, formatStockAmount)], ["最近大宗交易", trade.date ? `${trade.date} / ${value(trade.amount_yuan, formatStockAmount)}` : "--"], ["大宗折价", pct(trade.discount_pct)], ["股东变动", holder.action || holder.note || "--"]], capital.note || "");
    }
    const institutional = report.institutional_view || {};
    if (institutional.available) {
      const ratings = institutional.rating_summary || {};
      const latest = Array.isArray(institutional.latest_reports) ? institutional.latest_reports[0] || {} : {};
      add("机构预期", "institutional", institutional, [["覆盖机构", value(institutional.coverage_count ?? ratings.count, (item) => `${item} 家`)], ["买入/强推 / 增持 / 持有", `${value(institutional.buy_count ?? ratings["买入/强推"])} / ${value(institutional.overweight_count ?? ratings["增持"])} / ${value(institutional.neutral_count ?? ratings["持有"])}`], ["目标价区间", institutional.target_price_low != null ? `${value(institutional.target_price_low)} - ${value(institutional.target_price_high)}` : "--"], ["最新研报", latest.institution ? `${latest.institution} · ${latest.rating || "未标注"}` : "--"]], institutional.consensus_note || "目标价来自机构观点，不是网站预测。");
    }
    const warnings = Array.isArray(report.quality_warnings) ? report.quality_warnings.filter(Boolean) : [];
    const factors = [...(Array.isArray(report.risk_factors) ? report.risk_factors : []), ...warnings].filter(Boolean);
    section.hidden = !cards.length && !factors.length;
    if (section.hidden) return;
    asOf.textContent = dataTimes.length ? `数据时点：${[...new Set(dataTimes)].join(" / ")}` : "";
    grid.innerHTML = cards.map((card) => `<article class="stock-research-detail-card"><header><h4>${escapeHtml(card.title)}</h4>${card.source ? `<span>${escapeHtml(card.source)}</span>` : ""}</header><dl>${card.rows.map(([label, item]) => `<div><dt>${escapeHtml(label)}</dt><dd>${escapeHtml(String(item))}</dd></div>`).join("")}</dl>${card.note ? `<p class="stock-detail-note">${escapeHtml(card.note)}</p>` : ""}</article>`).join("");
    risks.hidden = !factors.length;
    risks.innerHTML = factors.length ? `<h4>风险与数据提示</h4><ul>${factors.map((item) => `<li>${escapeHtml(typeof item === "string" ? item : item.title || item.summary || "待核验")}</li>`).join("")}</ul>` : "";
  }

  function renderStockSources(sources) {
    const section = document.getElementById("stockSourcesSection"); const target = document.getElementById("stockSources");
    if (!section || !target) return;
    const items = Array.isArray(sources) ? sources.filter((item) => item && item.url) : [];
    section.hidden = !items.length;
    target.innerHTML = items.map((item) => `<a class="stock-source-row" href="${escapeHtml(item.url)}" target="_blank" rel="noreferrer"><span>${escapeHtml(item.source_name || "公开来源")}</span><strong>${escapeHtml(item.title || "来源页面")}</strong><time>${escapeHtml(item.published_at || "日期未提供")}</time></a>`).join("");
  }

  function providerFactRows(report) {
    const mcp = report.data_provenance?.mcp || report.mcp_research || {};
    const raw = mcp.raw_fields || {};
    const labels = { industry: "所属行业", major_business: "主营业务", controller: "控股股东", shareholders: "股东信息", rating_summary: "评级分布", latest_reports: "近期研报", block_trades: "大宗交易", shareholder_change: "股东变动", margin: "两融信息", proxies_from_news: "间接资金证据", announcements: "公司公告", news: "新闻事件", business_highlights: "业务亮点" };
    const compact = (value) => {
      if (value === null || value === undefined || value === "") return "";
      if (typeof value === "string" || typeof value === "number" || typeof value === "boolean") return String(value).slice(0, 180);
      if (Array.isArray(value)) return value.slice(0, 3).map((item) => typeof item === "object" ? (item.title || item.name || item.summary || JSON.stringify(item)) : item).join("；").slice(0, 260);
      if (typeof value === "object") return Object.entries(value).slice(0, 5).map(([key, item]) => `${labels[key] || key}：${compact(item)}`).join("；").slice(0, 300);
      return "";
    };
    const rows = [];
    const add = (label, value) => { const text = compact(value); if (text) rows.push([label, text]); };
    const market = report.market_snapshot || {};
    add("开盘 / 最高 / 最低", [market.open, market.high, market.low].filter((item) => item !== null && item !== undefined).join(" / "));
    add("换手率 / 市值", [market.turnover_rate, market.market_cap].filter((item) => item !== null && item !== undefined).join(" / "));
    const company = report.company_profile || {};
    add("所属行业", company.industry);
    add("主营与亮点", company.major_business || company.business_highlights);
    const fundamentals = report.fundamentals || {};
    const profitability = fundamentals.profitability || fundamentals.profitability_ttm || {};
    add("营收 / 利润同比", [fundamentals.revenue_yoy, fundamentals.profit_yoy].filter((item) => item !== null && item !== undefined).join(" / "));
    add("毛利率 / ROE", [fundamentals.gross_margin ?? profitability.gross_margin_pct, fundamentals.roe ?? profitability.roe_pct].filter((item) => item !== null && item !== undefined).join(" / "));
    const valuation = fundamentals.valuation || report.valuation || {};
    add("PE / PB / PS", [valuation.pe_ttm ?? valuation.pe, valuation.pb, valuation.ps_ttm ?? valuation.ps].filter((item) => item !== null && item !== undefined).join(" / "));
    const capital = report.capital_flow || {};
    add("主力净流入", capital.main_net_inflow);
    add("资金与筹码说明", capital.note);
    const institutional = report.institutional_view || {};
    add("机构覆盖 / 目标价区间", [institutional.coverage_count, institutional.target_price_low != null ? `${institutional.target_price_low}-${institutional.target_price_high}` : ""].filter(Boolean).join(" / "));
    return [...rows, ...Object.entries(raw).map(([key, value]) => [labels[key] || key, compact(value)]).filter(([, value]) => value)];
  }

  function renderResearchSections(report) {
    const target = document.getElementById("stockReportSections");
    if (!target) return;
    const blocks = Array.isArray(report.blocks) && report.blocks.length
      ? report.blocks
      : (Array.isArray(report.report_blocks) && report.report_blocks.length ? report.report_blocks : (report.sections || []).map((item) => ({ ...item, type: "narrative", content: item.body })));
    const sourceNames = new Set((report.sources || []).map((item) => item.title).filter(Boolean));
    const scalar = (value) => value === null || value === undefined || value === "" ? "--" : String(value);
    const markdownHtml = (value) => {
      const tables = [];
      const source = String(value || "").replace(/(?:^|\n)(\|[^\n]+\|\n\|[\s:|-]+\|\n(?:\|[^\n]+\|(?:\n|$))+)/g, (match, tableText) => {
        const rows = tableText.trim().split("\n").filter((line, index) => index !== 1).map((line) => line.trim().replace(/^\||\|$/g, "").split("|").map((cell) => escapeHtml(cell.trim())));
        if (rows.length < 2 || !rows[0].length) return match;
        const [head, ...body] = rows;
        const html = `<div class="research-table-wrap"><table><thead><tr>${head.map((cell) => `<th>${cell}</th>`).join("")}</tr></thead><tbody>${body.map((row) => `<tr>${head.map((_, index) => `<td>${row[index] || ""}</td>`).join("")}</tr>`).join("")}</tbody></table></div>`;
        const token = `@@RESEARCH_TABLE_${tables.length}@@`;
        tables.push([token, html]);
        return `\n${token}\n`;
      });
      let html = escapeHtml(source)
      .replace(/^####\s+(.+)$/gm, '<h6>$1</h6>')
      .replace(/^###\s+(.+)$/gm, '<h5>$1</h5>')
      .replace(/^##\s+(.+)$/gm, '<h4>$1</h4>')
      .replace(/^#\s+(.+)$/gm, '<h3>$1</h3>')
      .replace(/^>\s?(.+)$/gm, '<blockquote>$1</blockquote>')
      .replace(/^(?:[-*]|\d+\.)\s+(.+)$/gm, '<li>$1</li>')
      .replace(/(<li>.*?<\/li>(?:\n|$))+/gs, '<ul>$&</ul>')
      .replace(/\*\*(.+?)\*\*/g, '<strong>$1</strong>')
      .replace(/`([^`]+)`/g, '<code>$1</code>')
      .replace(/\n{2,}/g, '</p><p>')
      .replace(/\n/g, '<br>');
      tables.forEach(([token, table]) => { html = html.replace(token, `</p>${table}<p>`); });
      return html;
    };
    // V3 reports make the agent's cleaned final memo the primary reading
    // surface. The legacy digest remains a compatible fallback for history.
    const researchReport = report.research_report && typeof report.research_report === "object"
      ? report.research_report
      : (report.research_digest && typeof report.research_digest === "object" ? report.research_digest : null);
    const researchText = String(researchReport?.content || "").trim();
    if (researchText) {
      const refs = Array.isArray(researchReport.evidence_refs)
        ? researchReport.evidence_refs.filter((item) => sourceNames.has(item))
        : [];
      const badge = report.report_mode === "v3_agent_final_raw" ? "智能体最终回答" : (researchReport.confidence === "partial" ? "部分恢复研究" : "AI 研究综述");
      const subtitle = report.report_mode === "v3_agent_final_raw" ? "按智能体最终回答原文展示" : "基于公开信息形成的研究解读";
      target.innerHTML = `<article class="report-card stock-research-report"><header><div><h3>${escapeHtml(researchReport.title || "智能体研究综述")}</h3><p>${escapeHtml(subtitle)}</p></div><span>${escapeHtml(badge)}</span></header><div class="research-markdown research-report-content"><p>${markdownHtml(researchText)}</p></div>${refs.length ? `<footer><a href="#stockSourcesSection">依据：${escapeHtml(refs.join(" / "))}</a></footer>` : ""}</article>`;
      return;
    }
    const objectRowsHtml = (value) => `<dl class="research-metrics">${Object.entries(value).slice(0, 32).map(([label, item]) => `<div><dt>${escapeHtml(label)}</dt><dd>${escapeHtml(typeof item === "object" ? JSON.stringify(item) : scalar(item))}</dd></div>`).join("")}</dl>`;
    const contentHtml = (block) => {
      const content = block.content ?? block.body ?? "";
      if (block.type === "metrics" && content && typeof content === "object" && !Array.isArray(content)) {
        return `<dl class="research-metrics">${Object.entries(content).slice(0, 16).map(([label, value]) => `<div><dt>${escapeHtml(label)}</dt><dd>${escapeHtml(scalar(value))}</dd></div>`).join("")}</dl>`;
      }
      if ((block.type === "table" || block.type === "comparison") && Array.isArray(content)) {
        return `<div class="research-list">${content.slice(0, 30).map((item) => typeof item === "object" ? `<div>${Object.entries(item).slice(0, 12).map(([key, value]) => `<span>${escapeHtml(key)}：${escapeHtml(scalar(value))}</span>`).join("")}</div>` : `<div>${escapeHtml(scalar(item))}</div>`).join("")}</div>`;
      }
      if (block.type === "timeline" && Array.isArray(content)) {
        const noisyEvidence = /hermes|untrusted_tool|sentimentscore|sentimentanalysis|\\\\"|其他用户也在关注|现在的股价是多少|股票论坛|股吧|相关搜索|资产负债表与现金流量/i;
        const evidenceItems = content.filter((item) => typeof item !== "object" || item === null || (!noisyEvidence.test(`${item.title || ""} ${item.summary || ""}`) && String(item.title || "").trim().length >= 6));
        return `<div class="research-timeline">${evidenceItems.slice(0, 30).map((item) => {
          if (!item || typeof item !== "object") return `<div class="research-timeline-item"><p>${escapeHtml(scalar(item))}</p></div>`;
          const level = String(item.evidence_level || item.confidence || "").toLowerCase();
          const direct = level === "direct" || Boolean(item.source_url);
          const badge = direct ? "直接来源" : "搜索线索，待核验";
          const url = item.url || item.source_url || "";
          const date = item.date || item.published_at || "时间待确认";
          const source = item.source_name || item.provider || "";
          const query = item.query ? `检索：${item.query}` : "";
          const linkedTitle = direct && /^https?:\/\//i.test(String(url)) ? `<a class="research-news-link" href="${escapeHtml(url)}" target="_blank" rel="noreferrer">${escapeHtml(item.title || "新闻线索")}</a>` : escapeHtml(item.title || "研究线索");
          return `<article class="research-timeline-item ${direct ? "direct" : "indirect"}"><div class="research-timeline-meta"><time>${escapeHtml(date)}</time><span class="research-evidence-badge">${escapeHtml(badge)}</span>${source ? `<span>${escapeHtml(source)}</span>` : ""}</div><h4>${linkedTitle}</h4>${!direct && item.summary ? `<p>${escapeHtml(item.summary)}</p>` : ""}<footer>${query ? `<span>${escapeHtml(query)}</span>` : ""}${direct && /^https?:\/\//i.test(String(url)) ? `<a href="${escapeHtml(url)}" target="_blank" rel="noreferrer">打开新闻</a>` : ""}</footer></article>`;
        }).join("")}</div>`;
      }
      if (["timeline", "risk", "watchlist"].includes(block.type) && Array.isArray(content)) {
        return `<ul class="research-bullets">${content.slice(0, 12).map((item) => `<li>${escapeHtml(typeof item === "object" ? (item.title || item.summary || JSON.stringify(item)) : scalar(item))}</li>`).join("")}</ul>`;
      }
      if (content && typeof content === "object") return objectRowsHtml(content);
      const body = typeof content === "string" ? content : (block.body || JSON.stringify(content));
      return `<div class="research-markdown"><p>${markdownHtml(body)}</p></div>`;
    };
    const itemGroupsHtml = (block) => {
      const groups = [["fact_items", "已核验事实", "fact"], ["analysis_items", "AI 判断", "analysis"], ["pending_items", "待验证事项", "pending"]];
      return groups.map(([key, label, kind]) => Array.isArray(block[key]) && block[key].length
        ? `<section class="research-item-group ${kind}"><strong>${label}</strong><ul>${block[key].slice(0, 8).map((item) => `<li>${escapeHtml(typeof item === "object" ? (item.title || item.summary || JSON.stringify(item)) : item)}</li>`).join("")}</ul></section>`
        : "").join("");
    };
    const visibleBlocks = blocks.filter((block) => {
      if (!block || !(block.content || block.body)) return false;
      if (report.technical?.available && /^(?:技术与量价|技术面与量价|技术面)$/.test(String(block.title || "").trim())) return false;
      const body = String(block.body || block.content || "");
      if (/搜索研究线索|<hermes_tool_evidence>|<untrusted_tool_result|sentimentscore|sentimentanalysis/i.test(`${block.title || ""} ${body}`)) return false;
      const fallbackPlaceholder = /(?:\u7b49\u5f85\u667a\u80fd\u4f53 MCP|\u516c\u53f8\u6982\u51b5\u5c06\u7531\u667a\u80fd\u4f53 MCP|\u5f53\u524d\u6ca1\u6709\u53ef\u76f4\u63a5\u5c55\u793a\u7684\u4e8b\u4ef6\u65f6\u95f4\u7ebf|\u673a\u6784\u8bc4\u7ea7\u3001\u4e00\u81f4\u9884\u671f\u548c\u76ee\u6807\u4ef7\u9700\u8981\u6388\u6743\u6570\u636e\u6e90|\u6682\u672a\u8fd4\u56de\u53ef\u6838\u9a8c\u5b57\u6bb5)/.test(body);
      // Review status concerns publication evidence, not readability.
      if (false && report.report_mode === "verified_data_fallback" && fallbackPlaceholder) return false;
      return true;
      // Internal collection placeholders are not research content. Keep the
      // user-facing fallback focused on actual facts and useful limitations.
      return !(report.report_mode === "verified_data_fallback" && /等待智能体 MCP|机构评级、一致预期和目标价需要授权数据源|当前没有可直接展示的事件时间线/.test(body));
    });
    const digest = report.research_digest && typeof report.research_digest === "object" ? report.research_digest : null;
    const digestText = String(digest?.content || "").trim();
    const normalizedDigest = digestText.replace(/\W/g, "").slice(0, 1200);
    const researchBlocks = visibleBlocks.filter((block) => block.confidence !== "verified" && String(block.body || block.content || "").trim().length >= 120);
    const digestDuplicatesBlock = visibleBlocks.some((block) => {
      const body = String(block.body || block.content || "").replace(/\W/g, "");
      return body.length >= 180 && (normalizedDigest.includes(body.slice(0, 180)) || body.includes(normalizedDigest.slice(0, 180)));
    });
    const showDigest = Boolean(digestText) && !digestDuplicatesBlock && (researchBlocks.length < 2 || report.report_mode === "partial");
    const sectionsHtml = visibleBlocks.map((block) => {
      const refs = Array.isArray(block.evidence_refs) ? block.evidence_refs.filter((item) => sourceNames.has(item)) : [];
      const confidence = { verified: "已核验数据", supported: "有来源研究", unverified: "待核验线索" }[block.confidence] || "研究内容";
      return `<article class="report-card research-block research-block-${escapeHtml(block.type || "narrative")}"><header><h3>${escapeHtml(block.title || "研究要点")}</h3><span>${escapeHtml(confidence)}</span></header>${contentHtml(block)}${itemGroupsHtml(block)}${refs.length ? `<footer><a href="#stockSourcesSection">依据：${escapeHtml(refs.join(" / "))}</a></footer>` : ""}</article>`;
    }).join("");
    const digestRefs = showDigest && Array.isArray(digest.evidence_refs) ? digest.evidence_refs.filter((item) => sourceNames.has(item)) : [];
    const digestBadge = digest?.confidence === "partial" ? "部分恢复研究" : "AI 研究综述";
    const digestHtml = showDigest ? `<article class="report-card research-block research-digest"><header><h3>${escapeHtml(digest.title || "研究综述")}</h3><span>${escapeHtml(digestBadge)}</span></header><div class="research-markdown"><p>${markdownHtml(digestText)}</p></div>${digestRefs.length ? `<footer><a href="#stockSourcesSection">依据：${escapeHtml(digestRefs.join(" / "))}</a></footer>` : ""}</article>` : "";
    target.innerHTML = `${sectionsHtml}${digestHtml}` || '<p class="muted-text">当前证据不足，暂无通过质量校验的研究区块。</p>';
  }

  function renderStockCoreSummary(report) {
    const summaryRow = document.querySelector(".stock-summary-row");
    const isRawAgentReport = report.report_mode === "v3_agent_final_raw";
    if (summaryRow) summaryRow.hidden = isRawAgentReport;
    if (isRawAgentReport) return;
    const core = report.core_summary || {};
    const overall = document.getElementById("stockOverallView");
    const risk = document.getElementById("stockRiskLevel");
    if (overall) { overall.textContent = core.overall_view || "证据不足"; overall.dataset.view = core.overall_view || "证据不足"; }
    if (risk) risk.textContent = `风险 ${core.risk_level || "证据不足"}`;
    const dimensions = document.getElementById("stockCoreDimensions");
    const items = [["消息面", core.news_view], ["技术面", core.technical_view], ["基本面", core.fundamental_view]].filter(([, value]) => String(value || "").trim());
    if (dimensions) {
      dimensions.hidden = !items.length;
      dimensions.innerHTML = items.map(([label, value]) => `<article><span>${label}</span><p>${escapeHtml(value)}</p></article>`).join("");
    }
    const guidance = document.getElementById("stockCoreGuidance");
    const guidanceItems = Array.isArray(core.conditional_guidance) ? core.conditional_guidance.filter(Boolean) : [];
    if (guidance) {
      guidance.hidden = !guidanceItems.length;
      guidance.innerHTML = guidanceItems.length ? `<strong>条件观察</strong><ul>${guidanceItems.map((item) => `<li>${escapeHtml(item)}</li>`).join("")}</ul>` : "";
    }
  }

  function buildStockCoreSummary(report) {
    const stock = report?.stock || {};
    const name = stock.stock_name || stock.stock_code || "该股票";
    const market = report?.market_snapshot || {};
    const technical = report?.technical || {};
    const fundamentals = report?.fundamentals || {};
    const valuation = fundamentals.valuation || report?.valuation || {};
    const facts = [];
    const value = (item, suffix = "") => item === null || item === undefined || item === "" ? "未返回" : `${item}${suffix}`;
    const price = market.last_price ?? market.current_price ?? market.last_close ?? market.last ?? market.price;
    const change = market.change_percent ?? market.change_pct;
    if (price !== null && price !== undefined && price !== "") facts.push(`现价 ${value(price)}，涨跌幅 ${value(change, "%")}，成交额 ${value(market.turnover_amount ?? market.turnover_amount_yuan ?? market.amount_yuan)}`);
    const technicalFacts = [];
    for (const [key, label] of [["ma5", "MA5"], ["ma10", "MA10"], ["ma20", "MA20"], ["macd", "MACD"], ["rsi", "RSI"], ["kdj", "KDJ"], ["boll", "BOLL"]]) {
      const item = technical[key];
      if (item !== null && item !== undefined && item !== "" && !(Array.isArray(item) && !item.length)) technicalFacts.push(`${label} ${typeof item === "object" ? (item.signal || item.status || item.value || JSON.stringify(item)) : item}`);
    }
    if (technicalFacts.length) facts.push(`技术观察：${technicalFacts.slice(0, 5).join("、")}${technical.support != null || technical.resistance != null ? `；支撑 ${value(technical.support)}，压力 ${value(technical.resistance)}` : ""}`);
    const financeFacts = [];
    for (const [key, label, suffix] of [["revenue_yoy", "营收同比", "%"], ["profit_yoy", "利润同比", "%"], ["gross_margin", "毛利率", "%"], ["roe", "ROE", "%"], ["net_margin", "净利率", "%"], ["pe_ttm", "PE(TTM)", ""], ["pb", "PB", ""]]) {
      const item = fundamentals[key] ?? valuation[key];
      if (item !== null && item !== undefined && item !== "") financeFacts.push(`${label} ${value(item, suffix)}`);
    }
    if (financeFacts.length) facts.push(`财务与估值：${financeFacts.slice(0, 5).join("、")}`);
    const events = (report.event_timeline || []).filter((item) => item && (item.title || item.summary)).slice(0, 2).map((item) => `${item.title || "事件"}${item.summary ? `：${item.summary}` : ""}`);
    if (events.length) facts.push(`近期事件：${events.join("；")}`);
    const blocks = (report.blocks || report.report_blocks || report.sections || []).filter((item) => item && (item.body || item.content)).map((item) => String(item.body || item.content)).filter((text) => !/(等待智能体|数据暂未接入|报告已生成|事实数据报告)/.test(text) && text.length > 20).slice(0, 2);
    if (blocks.length) facts.push(`研究判断：${blocks.join(" ").slice(0, 520)}`);
    if (!facts.length) return `目前已保存 ${name} 的报告数据，但可用于核心摘要的有效指标暂未返回，请查看下方研究数据与来源。`;
    return `${name} 核心观察：${facts.join("。" )}。以上为基于当前已返回数据的研究摘要，缺失字段不作推断。`;
  }

  function renderStockReport(report) {
    const stock = report.stock || {};
    document.getElementById("reportTitle")?.replaceChildren(document.createTextNode(report.title || `${stock.stock_name || stock.stock_code || "个股"} 分析报告`));
    const meta = document.getElementById("reportMeta");
    if (meta) meta.textContent = `生成于 ${report.generated_at || "--"}，基于公开信息与可核验来源整理。`;
    const summary = document.getElementById("summaryText");
    if (summary) summary.textContent = report.summary || "暂无摘要。";
    const rawSummary = String(report.summary || "").trim();
    const statusOnlySummary = !rawSummary || rawSummary.length < 60 || /(?:已生成|已整理).*(?:事实数据报告|行情、技术|研究数据摘要).*(?:待验证|待补充|缺失模块|智能体文字)/.test(rawSummary);
    if (summary) summary.textContent = report.core_summary?.conclusion || (statusOnlySummary ? buildStockCoreSummary(report) : rawSummary);
    renderStockCoreSummary(report);
    const status = document.getElementById("statusBadge");
    if (status) status.textContent = "已生成";
    if (status && report.report_mode === "verified_data_fallback") status.textContent = (report.blocks || report.sections || []).length >= 3 ? "研究内容已生成" : "事实数据报告";
    if (status && report.report_mode === "partial") status.textContent = "部分研究已恢复";
    const snapshot = report.market_snapshot || {};
    const lastPrice = document.getElementById("lastPrice"); const changePct = document.getElementById("changePct"); const turnover = document.getElementById("turnoverAmount"); const peTtm = document.getElementById("peTtm");
    const snapshotPrice = snapshot.last_price ?? snapshot.current_price ?? snapshot.last_close ?? snapshot.last ?? snapshot.price;
    const snapshotChange = snapshot.change_percent ?? snapshot.change_pct;
    const snapshotTurnover = snapshot.turnover_amount ?? snapshot.turnover_amount_yuan ?? snapshot.amount_yuan ?? (snapshot.turnover_amount_yi != null ? Number(snapshot.turnover_amount_yi) * 100000000 : null);
    const hasSnapshotValue = (value) => value !== null && value !== undefined && value !== "";
    if (lastPrice) lastPrice.textContent = hasSnapshotValue(snapshotPrice) ? formatStockNumber(snapshotPrice) : "--";
    if (changePct) { changePct.textContent = hasSnapshotValue(snapshotChange) ? formatStockNumber(snapshotChange, "%") : "--"; changePct.classList.toggle("down", Number(snapshotChange) < 0); changePct.classList.toggle("up", Number(snapshotChange) > 0); }
    if (turnover) turnover.textContent = hasSnapshotValue(snapshotTurnover) ? formatStockAmount(snapshotTurnover) : "--";
    const valuation = report.fundamentals?.valuation || report.valuation || {};
    const peValue = valuation.pe_ttm ?? valuation.pe ?? valuation.pe_forward;
    if (peTtm) peTtm.textContent = hasSnapshotValue(peValue) ? formatStockNumber(peValue) : "--";
    activeStockCode = String(stock.stock_code || ""); activeStockTechnical = report.technical || null; activeStockChartPeriod = "day";
    document.querySelectorAll("[data-stock-chart-period]").forEach((button) => button.classList.toggle("active", button.dataset.stockChartPeriod === "day"));
    drawStockChart(report.technical); renderStockResearchDetails(report); renderStockEvents(report.event_timeline); renderStockObservationCalendar(report.event_timeline); renderCatalysts(report.catalysts);
    if (report.report_mode === "v3_agent_final_raw") {
      document.getElementById("stockResearchDetails")?.setAttribute("hidden", "");
      document.getElementById("stockEventTimeline")?.closest("section")?.setAttribute("hidden", "");
      document.getElementById("stockObservationCalendar")?.closest("section")?.setAttribute("hidden", "");
      document.getElementById("stockCatalystTable")?.closest("section")?.setAttribute("hidden", "");
    }
    renderResearchSections(report);
    const dataNote = document.getElementById("stockReportDataNote");
    if (dataNote) dataNote.textContent = report.report_mode === "v3_agent_final_raw" ? "智能体最终回答" : (report.generated_at ? `生成于 ${report.generated_at}` : "");
    if (dataNote && report.report_mode === "verified_data_fallback") dataNote.textContent = (report.blocks || report.sections || []).length >= 3 ? "已展示已返回的研究内容；部分来源仍需核验" : "事实数据报告，AI 文字解读待补充";
    if (dataNote && report.review_status === "needs_review") dataNote.textContent = "报告可阅读，自动发布前需补充核验";
    if (dataNote && report.source_coverage === "limited" && report.review_status !== "needs_review") dataNote.textContent = "来源覆盖有限，部分研究结论仍需结合后续公告核验";
    const compliance = document.getElementById("stockReportCompliance");
    if (compliance) compliance.textContent = report.compliance_note || "本报告基于公开信息和第三方数据自动整理，仅供研究参考，不构成投资建议。";
    const personalized = document.getElementById("personalizedText");
    if (personalized) personalized.textContent = report.personalized_analysis || "请结合自身风险承受能力独立判断。";
    renderPersonalization(report);
    renderMasterReviews(report);
    const sourceCount = document.getElementById("sourceCount");
    if (sourceCount) sourceCount.textContent = String((report.sources || []).length);
    renderStockSources(report.sources);
  }

  function masterContentText(value) {
    if (typeof value === "string") {
      const text = value.trim();
      if (/^[{[]/.test(text)) {
        try {
          const parsed = JSON.parse(text);
          if (parsed && typeof parsed === "object") {
            const nested = parsed.content ?? parsed.body ?? parsed.answer ?? parsed.analysis ?? parsed.markdown ?? parsed.text ?? parsed.sections ?? parsed.blocks;
            if (nested !== undefined) return masterContentText(nested);
          }
        } catch (_) { /* Display non-JSON text as returned. */ }
      }
      return value;
    }
    if (Array.isArray(value)) return value.map((item) => typeof item === "string" ? item : (item?.body || item?.content || JSON.stringify(item))).join("\n");
    if (value && typeof value === "object") return Object.entries(value).map(([key, item]) => `${key}\n${masterContentText(item)}`).join("\n\n");
    return "";
  }

  function masterReviewBodyHtml(review) {
    const payload = review?.payload || {};
    const rawPayload = review?.raw_payload || {};
    const content = masterContentText(payload.content) || masterContentText(rawPayload.content) || masterContentText(rawPayload.result?.content) || masterContentText(rawPayload.output?.content) || masterContentText(rawPayload.data?.content);
    const blocks = Array.isArray(payload.normalized_blocks) ? payload.normalized_blocks : [];
    const title = payload.title || rawPayload.title || rawPayload.result?.title || `${review?.master_name || "大师"}投资框架点评`;
    const body = blocks.length
      ? blocks.map((block) => `<section><h5>${escapeHtml(block.title || "研究点评")}</h5><p>${escapeHtml(block.body || "")}</p></section>`).join("")
      : content ? `<div class="master-review-raw">${escapeHtml(content).replace(/\n/g, "<br>")}</div>`
        : `<p class="muted-text">智能体已返回任务状态，但暂未形成可展示正文，请稍后重试。</p>`;
    return `<h4>${escapeHtml(title)}</h4><div class="master-review-body">${body}</div><p class="muted-text master-review-disclaimer">本内容由 AI 基于公开数据生成，不代表相关人物本人观点或投资建议。</p>`;
  }

  function renderMasterReviewOutput(review) {
    const target = document.getElementById("masterReviewOutput");
    if (!target) return;
    target.hidden = false;
    target.dataset.masterReviewId = String(review?.review_id || "");
    if (["queued", "running"].includes(review?.status)) {
      target.innerHTML = taskProgressHtml(review.progress, "大师点评正在后台生成，完成后会自动展示。");
      return;
    }
    if (["queued", "running"].includes(review?.status)) { target.innerHTML = '<p class="muted-text">大师点评生成中，请稍后。</p>'; return; }
    if (review?.status === "failed") { target.innerHTML = `<p class="muted-text">点评暂不可用：${escapeHtml(review.error || "智能体未返回有效内容")}</p>`; return; }
    target.innerHTML = masterReviewBodyHtml(review);
  }

  async function renderMasterReviews(report) {
    const choices = document.getElementById("masterReviewChoices");
    if (!choices || !report?.report_id) return;
    try {
      const [masterData, reviewData] = await Promise.all([fetchJson(`${STOCK_ANALYSIS_API_BASE}/masters`), fetchJson(`${STOCK_ANALYSIS_API_BASE}/reports/${encodeURIComponent(report.report_id)}/master-reviews`)]);
      const reviews = reviewData.reviews || [];
      const quota = masterData.quota || {};
      const quotaNode = document.getElementById("masterReviewQuota");
      if (quotaNode) quotaNode.textContent = quota.unlimited ? "无限" : quota.is_paid_user ? `今日剩余 ${quota.master_review?.remaining_today ?? 0} 次` : "付费会员专属";
      choices.innerHTML = (masterData.masters || []).map((master) => {
        const existing = reviews.find((item) => item.master_id === master.master_id);
        const isPending = existing && ["queued", "running"].includes(existing.status);
        const canUse = quota.is_paid_user || quota.unlimited;
        const buttonDisabled = !canUse || isPending;
        const progress = isPending ? taskProgressHtml(existing.progress, "大师点评正在后台生成，完成后会自动展示。") : "";
        const buttonLabel = isPending ? "点评生成中" : existing ? "重新生成" : canUse ? "生成点评" : "开通会员";
        return `<article class="master-review-choice"><div class="master-review-head"><button type="button" class="master-review-title" data-master-title="${escapeHtml(master.master_id)}"><strong>${escapeHtml(master.display_name)}投资框架</strong><p>${escapeHtml(master.description || "")}</p></button><button type="button" class="master-review-action" data-master-id="${escapeHtml(master.master_id)}" ${buttonDisabled ? "disabled" : ""}>${buttonLabel}</button></div></article>`;
      }).join("") || '<p class="muted-text">暂无可用大师。</p>';
      choices.querySelectorAll("[data-master-id]").forEach((button) => {
        const pendingReview = reviews.find((item) => item.master_id === button.dataset.masterId && ["queued", "running"].includes(item.status));
        if (pendingReview) button.closest(".master-review-choice")?.insertAdjacentHTML("beforeend", taskProgressHtml(pendingReview.progress, "大师点评正在后台生成，完成后会自动展示。"));
      });
      choices.querySelectorAll("[data-master-id]").forEach((button) => {
        const existing = reviews.find((item) => item.master_id === button.dataset.masterId);
        const isPending = existing && ["queued", "running"].includes(existing.status);
        const canUse = quota.is_paid_user || quota.unlimited;
        button.disabled = !canUse || isPending;
        if (!canUse && !isPending) {
          button.textContent = "付费会员可用";
          button.title = "开通付费会员后可使用大师点评";
          button.setAttribute("aria-label", "付费会员可用，开通后生成大师点评");
        }
        button.textContent = isPending ? "点评生成中" : existing ? "重新生成" : canUse ? "生成点评" : "开通会员";
      });
      choices.querySelectorAll("[data-master-title]").forEach((title) => {
        const toggle = () => {
          const existing = reviews.find((item) => item.master_id === title.dataset.masterTitle);
          if (!existing || ["queued", "running"].includes(existing.status)) return;
          const output = document.getElementById("masterReviewOutput");
          if (!output) return;
          if (!output.hidden && output.dataset.masterReviewId === String(existing.review_id || "")) {
            output.hidden = true;
          } else {
            renderMasterReviewOutput(existing);
          }
        };
        title.addEventListener("click", toggle);
        title.addEventListener("keydown", (event) => { if (event.key === "Enter" || event.key === " ") { event.preventDefault(); toggle(); } });
      });
      choices.querySelectorAll("[data-master-id]").forEach((button) => button.addEventListener("click", async () => {
        const existing = reviews.find((item) => item.master_id === button.dataset.masterId);
        button.disabled = true;
        try {
          const result = await fetchJson(`${STOCK_ANALYSIS_API_BASE}/reports/${encodeURIComponent(report.report_id)}/master-reviews`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ master_id: button.dataset.masterId }) });
          if (!result?.review) throw new Error("大师点评服务未返回有效任务");
          renderMasterReviewOutput(result.review);
          let current = result.review;
          await trackMasterReview(report, current.review_id);
          current.status = "completed";
          for (let i = 0; i < 60 && ["queued", "running"].includes(current.status); i += 1) { await new Promise((resolve) => setTimeout(resolve, 2000)); const polled = await fetchJson(`${STOCK_ANALYSIS_API_BASE}/master-reviews/${encodeURIComponent(current.review_id)}`); current = polled?.review; if (!current) throw new Error("大师点评状态返回无效"); renderMasterReviewOutput(current); }
          if (!['queued', 'running'].includes(current.status)) await renderMasterReviews(report);
        } catch (error) { const output = document.getElementById("masterReviewOutput"); if (output) { output.hidden = false; output.innerHTML = `<p class="muted-text">${escapeHtml(error.message || "点评暂不可用")}</p>`; } }
        button.disabled = false;
      }));
    } catch (error) { choices.innerHTML = '<p class="muted-text">大师点评服务暂不可用。</p>'; }
  }

  function updateStockQuota(quota) {
    if (!quota) return;
    const free = document.getElementById("freeQuota");
    const paid = document.getElementById("paidQuota");
    const freeWrap = document.getElementById("freeQuotaWrap");
    const paidWrap = document.getElementById("paidQuotaWrap");
    const value = quota.unlimited ? "无限" : String(quota.remaining_today ?? 0);
    if (quota.unlimited) {
      if (paid) paid.textContent = value;
      if (freeWrap) freeWrap.hidden = true;
      if (paidWrap) paidWrap.hidden = false;
    } else if (quota.is_paid_user) {
      if (paid) paid.textContent = value;
      if (freeWrap) freeWrap.hidden = true;
      if (paidWrap) paidWrap.hidden = false;
    } else {
      if (free) free.textContent = value;
      if (freeWrap) freeWrap.hidden = false;
      if (paidWrap) paidWrap.hidden = true;
    }
  }

  function setupStockPersonalization(user, quota = {}) {
    stockPersonalizationEnabled = Boolean(user?.is_paid || quota?.trial_available);
    const panel = document.getElementById("personalizationPanel");
    const access = document.getElementById("personalizationAccess");
    const position = document.getElementById("positionSize");
    const profit = document.getElementById("profitLoss");
    const positionOutput = document.getElementById("positionOutput");
    const profitOutput = document.getElementById("profitOutput");
    const enabled = document.getElementById("enablePersonalization");
    const sync = () => {
      if (positionOutput) positionOutput.textContent = String(position?.value || 0);
      if (profitOutput) profitOutput.textContent = String(profit?.value || 0);
    };
    const refreshSelection = () => {
      const selected = stockPersonalizationEnabled && Boolean(enabled?.checked);
      if (enabled) {
        enabled.disabled = !stockPersonalizationEnabled;
        if (!stockPersonalizationEnabled) enabled.checked = false;
      }
      [position, profit].forEach((input) => { if (input) input.disabled = !selected; });
      panel?.classList.toggle("selection-off", !selected);
    };
    [position, profit].forEach((input) => {
      if (input && !input.dataset.personalizationBound) {
        input.dataset.personalizationBound = "true";
        input.addEventListener("input", sync);
      }
    });
    if (enabled && !enabled.dataset.personalizationBound) {
      enabled.dataset.personalizationBound = "true";
      enabled.addEventListener("change", refreshSelection);
    }
    sync();
    if (panel) panel.classList.toggle("locked", false);
    refreshSelection();
    if (access) access.textContent = stockPersonalizationEnabled
      ? (user?.is_paid ? "可选：勾选后本次生成个性化复评，每日最多 3 次。" : "可选：注册会员首次个股分析可试用一次个性化复评。")
      : "请开通付费会员使用该功能。";
  }

  function renderPersonalization(report) {
    const state = report?.personalization || { status: report?.personalized_analysis ? "legacy" : "not_requested", available: false };
    const status = document.getElementById("personalizationStatus");
    const text = document.getElementById("personalizedText");
    const details = document.getElementById("personalizationDetails");
    const badges = document.getElementById("personalizationBadges");
    if ((!stockPersonalizationEnabled && !["completed", "queued", "running", "unavailable"].includes(state.status)) || ["not_requested", "legacy"].includes(state.status)) {
      if (status) status.textContent = "基础研究报告";
      if (text) text.textContent = stockPersonalizationEnabled ? "本次未选择个性化复评。" : "请开通付费会员使用个性化复评功能。";
      if (details) { details.hidden = true; details.innerHTML = ""; }
      if (badges) { badges.hidden = true; badges.innerHTML = ""; }
      return;
    }
    if (status) status.textContent = state.status === "completed" ? "个性化复评已完成" : state.status === "unavailable" ? "个性化复评暂不可用" : "个性化复评处理中";
    if (text) text.textContent = state.available ? (state.overview || report.personalized_analysis || "") : (state.message || report.personalized_analysis || "正在生成个性化复评。");
    if (!details) return;
    const balance = state.evidence_balance || {};
    const scenarios = state.scenario_guidance || {};
    const listText = (value) => Array.isArray(value) ? value.filter(Boolean).join("；") : (value || "");
    const groups = [
      ["当前持仓处境", [state.position_assessment || state.position_risk, state.profit_loss_assessment || state.profit_loss_context].filter(Boolean).join("\n")],
      ["技术与价格位置", state.market_context || state.technical_range?.trend],
      ["利好利空平衡", [["正向", listText(balance.positive)], ["负向", listText(balance.negative)], ["分歧", listText(balance.disputes)], ["待验证", listText(balance.unverified)]].filter(([, value]) => value).map(([label, value]) => `${label}：${value}`).join("\n")],
      ["情景观察与风险动作", [["强势延续", scenarios.strong], ["震荡", scenarios.range], ["转弱", scenarios.weak], ["风险动作", listText(state.risk_actions || state.actions)]].filter(([, value]) => value).map(([label, value]) => `${label}：${value}`).join("\n")]
    ].filter(([, value]) => value);
    const refs = Array.isArray(state.evidence_refs) ? state.evidence_refs.filter(Boolean) : [];
    if (badges) {
      const trend = state.market_context ? "已评估趋势" : "趋势待补充";
      badges.hidden = false;
      badges.innerHTML = [state.position_band, state.profit_loss_band, trend, refs.length ? `依据 ${refs.length} 项` : "证据不足"].filter(Boolean).map((item) => `<span>${escapeHtml(item)}</span>`).join("");
    }
    details.hidden = !groups.length && !refs.length;
    details.innerHTML = groups.map(([label, value]) => `<section><h4>${escapeHtml(label)}</h4><p>${escapeHtml(value)}</p></section>`).join("") + (refs.length ? `<div class="personalization-evidence"><b>依据：</b>${refs.map((item) => `<a href="#stockSourcesSection">${escapeHtml(item)}</a>`).join(" · ")}</div>` : '<div class="personalization-evidence muted-text">基础报告来源不足，本次仅作数据风险观察。</div>');
  }

  const stockJobStatusText = {
    queued: "智能体分析中请稍后",
    running: "智能体分析中请稍后",
    completed: "已生成",
    needs_review: "需复核",
    failed: "生成失败"
  };

  function setStockJobState(job) {
    const status = document.getElementById("statusBadge");
    const meta = document.getElementById("reportMeta");
    const title = document.getElementById("reportTitle");
    const label = stockJobStatusText[job?.status] || job?.status || "等待查询";
    if (status) status.textContent = label;
    renderStockJobProgress(job);
    if (["queued", "running"].includes(job?.status)) {
      const note = document.getElementById("stockReportDataNote");
      const summary = document.getElementById("summaryText");
      const sections = document.getElementById("stockReportSections");
      if (note) note.textContent = "智能体分析中请稍后";
      if (summary) summary.textContent = "智能体正在整理行情、公司信息、公告与研究证据。";
      if (sections) sections.innerHTML = '<p class="muted-text">智能体分析中请稍后。</p>';
    }
    if (title && job?.status === "queued") title.textContent = `${job.stock_name || job.stock_code || "个股"} 分析任务已创建`;
    if (title && job?.status === "running") title.textContent = `${job.stock_name || job.stock_code || "个股"} 正在分析`;
    if (title && job?.status === "needs_review") title.textContent = `${job.stock_name || job.stock_code || "个股"} 报告需复核`;
    if (title && job?.status === "failed") title.textContent = `${job.stock_name || job.stock_code || "个股"} 报告生成失败`;
    if (!meta) return;
    if (job?.status === "queued") meta.textContent = "任务已创建，正在等待分析资源。";
    else if (job?.status === "running") meta.textContent = "智能体正在整理公开行情、公告和新闻来源，请保持当前页面。";
    else if (job?.status === "needs_review" && job?.report_id) meta.textContent = `报告已生成，当前为待复核版本：${job.error || "部分来源或数据字段待核验。"}`;
    else if (job?.status === "failed") meta.textContent = `本次报告生成失败：${job.error || "智能体调用或数据处理异常，请稍后重试。"}`;
  }

  function clearStockReportForNewJob(stock) {
    const setText = (id, value) => { const element = document.getElementById(id); if (element) element.textContent = value; };
    setText("reportTitle", `${stock || "个股"} 分析任务已创建`);
    setText("summaryText", "智能体分析中请稍后。");
    setText("stockReportDataNote", "正在创建新的分析任务，不复用历史报告。");
    ["lastPrice", "changePct", "turnoverAmount", "peTtm"].forEach((id) => setText(id, "--"));
    const sections = document.getElementById("stockReportSections");
    if (sections) sections.innerHTML = '<p class="muted-text">智能体分析中请稍后。</p>';
    const summaryRow = document.querySelector(".stock-summary-row");
    if (summaryRow) summaryRow.hidden = false;
    renderStockSources([]);
  }

  function stockJobDetail(item) {
    if (item?.error) return item.error;
    if (item?.status === "needs_review") return "智能体内容正在等待管理员核验。";
    if (item?.status === "failed") return "任务执行失败，可稍后重新提交。";
    return "处理中";
  }

  function stockHiddenReportsKey() {
    const identity = stockAnalysisUser?.id || stockAnalysisUser?.email || "guest";
    return `stockHiddenReports:${identity}`;
  }

  function readHiddenStockReports() {
    try {
      const value = JSON.parse(localStorage.getItem(stockHiddenReportsKey()) || "[]");
      return new Set(Array.isArray(value) ? value.map(String) : []);
    } catch (error) {
      return new Set();
    }
  }

  function hideStockReport(jobId) {
    const hidden = readHiddenStockReports();
    hidden.add(String(jobId));
    try { localStorage.setItem(stockHiddenReportsKey(), JSON.stringify(Array.from(hidden).slice(-100))); } catch (error) { /* storage may be disabled */ }
  }

  async function loadStockHistory() {
    const list = document.getElementById("stockHistoryList");
    const badge = document.getElementById("stockHistoryStatus");
    if (!list) return;
    try {
      const data = await fetchJson(`${STOCK_ANALYSIS_API_BASE}/history`);
      updateStockQuota(data.quota);
      const hiddenReports = readHiddenStockReports();
      const visibleItems = (data.items || []).filter((item) => !hiddenReports.has(String(item.job_id))).slice(0, 10);
      list.innerHTML = visibleItems.map((item) => `<div class="market-history-day"><time>${escapeHtml(item.stock_name || item.stock_code)}</time><div class="market-history-sessions"><span>${escapeHtml(stockJobStatusText[item.status] || item.status)}</span>${item.report_id ? `<button class="market-report-link" type="button" data-stock-report="${escapeHtml(item.report_id)}">查看报告</button><button class="market-report-delete" type="button" data-stock-delete="${escapeHtml(item.job_id)}">删除</button>` : `<span>${escapeHtml(stockJobDetail(item))}</span>`}</div></div>`).join("") || '<span class="muted-text">暂无个股报告。</span>';
      badge.textContent = "已加载";
      list.querySelectorAll("[data-stock-delete]").forEach((button) => button.addEventListener("click", async () => {
        if (!window.confirm("\u786e\u5b9a\u5220\u9664\u8fd9\u4efd\u4e2a\u80a1\u62a5\u544a\u5417\uff1f\u5220\u9664\u540e\u4ec5\u4ece\u4f60\u7684\u62a5\u544a\u5217\u8868\u79fb\u9664\u3002")) return;
        button.disabled = true;
        try {
          const jobId = button.dataset.stockDelete;
          hideStockReport(jobId);
          button.closest(".market-history-day")?.remove();
          try {
            await fetchJson(`${STOCK_ANALYSIS_API_BASE}/jobs/${encodeURIComponent(jobId)}`, { method: "DELETE", credentials: "include" });
          } catch (error) {
            // Keep the report hidden locally when the API is unavailable. The
            // account's next successful cleanup can still remove it server-side.
          }
          await loadStockHistory();
        } catch (error) {
          button.disabled = false;
          window.alert(error.message || "\u5220\u9664\u5931\u8d25\uff0c\u8bf7\u7a0d\u540e\u91cd\u8bd5\u3002");
        }
      }));
      list.querySelectorAll("[data-stock-report]").forEach((button) => button.addEventListener("click", async () => {
        const report = await fetchJson(`${STOCK_ANALYSIS_API_BASE}/reports/${encodeURIComponent(button.dataset.stockReport)}`);
        renderStockReport(report);
        document.getElementById("report")?.scrollIntoView({ behavior: "smooth", block: "start" });
      }));
      // A completed report is private to the current account. Open the newest
      // one automatically so a page reload after a long-running agent task
      // does not leave the user at an empty report shell.
      const latestReport = visibleItems.find((item) => ["completed", "needs_review"].includes(item.status) && item.report_id);
      if (latestReport) {
        const report = await fetchJson(`${STOCK_ANALYSIS_API_BASE}/reports/${encodeURIComponent(latestReport.report_id)}`);
        renderStockReport(report);
      }
    } catch (error) { badge.textContent = "读取失败"; }
  }

  function sleep(ms) { return new Promise((resolve) => window.setTimeout(resolve, ms)); }

  async function trackStockJob(jobId) {
    if (!jobId || activeStockJobId === jobId) return;
    activeStockJobId = jobId;
    try { sessionStorage.setItem(STOCK_JOB_SESSION_KEY, jobId); } catch (error) { /* storage may be disabled */ }
    while (activeStockJobId === jobId) {
      try {
        const state = await fetchJson(`${STOCK_ANALYSIS_API_BASE}/jobs/${encodeURIComponent(jobId)}`);
        updateStockQuota(state.quota);
        setupStockPersonalization(stockAnalysisUser, state.quota);
        const job = state.job;
        setStockJobState(job);
        if (["completed", "needs_review"].includes(job.status) && job.report_id) {
          const report = await fetchJson(`${STOCK_ANALYSIS_API_BASE}/reports/${encodeURIComponent(job.report_id)}`);
          renderStockReport(report);
          await loadStockHistory();
          activeStockJobId = "";
          try { sessionStorage.removeItem(STOCK_JOB_SESSION_KEY); } catch (error) { /* storage may be disabled */ }
          return;
        }
        if (job.status === "failed") {
          activeStockJobId = "";
          try { sessionStorage.removeItem(STOCK_JOB_SESSION_KEY); } catch (error) { /* storage may be disabled */ }
          return;
        }
      } catch (error) {
        // A transient request failure must not discard a task already running on the server.
      }
      await sleep(document.hidden ? 8000 : 2500);
    }
  }

  async function trackMasterReview(report, reviewId) {
    if (!reviewId || activeMasterReviewId === reviewId) return;
    activeMasterReviewId = reviewId;
    try { sessionStorage.setItem(MASTER_REVIEW_SESSION_KEY, JSON.stringify({ report_id: report.report_id, review_id: reviewId })); } catch (error) { /* storage may be disabled */ }
    while (activeMasterReviewId === reviewId) {
      try {
        const data = await fetchJson(`${STOCK_ANALYSIS_API_BASE}/master-reviews/${encodeURIComponent(reviewId)}`);
        const review = data?.review;
        if (!review) throw new Error("大师点评状态返回无效");
        renderMasterReviewOutput(review);
        if (!["queued", "running"].includes(review.status)) {
          activeMasterReviewId = "";
          try { sessionStorage.removeItem(MASTER_REVIEW_SESSION_KEY); } catch (error) { /* storage may be disabled */ }
          await renderMasterReviews(report);
          return;
        }
      } catch (error) {
        // Keep the task active; the next request or a page return will recover it.
      }
      await sleep(document.hidden ? 8000 : 2500);
    }
  }

  function resumeStockTasks() {
    if (!document.getElementById("queryForm")) return;
    try {
      const jobId = sessionStorage.getItem(STOCK_JOB_SESSION_KEY);
      if (jobId) trackStockJob(jobId);
      const savedReview = JSON.parse(sessionStorage.getItem(MASTER_REVIEW_SESSION_KEY) || "null");
      if (savedReview?.report_id && savedReview?.review_id) {
        fetchJson(`${STOCK_ANALYSIS_API_BASE}/reports/${encodeURIComponent(savedReview.report_id)}`)
          .then((report) => trackMasterReview(report, savedReview.review_id))
          .catch(() => {});
      }
    } catch (error) { /* malformed or unavailable session storage */ }
  }

  async function initStockAnalysis() {
    const form = document.getElementById("queryForm");
    if (!form) return;
    const initialStatus = document.getElementById("statusBadge");
    const initialMeta = document.getElementById("reportMeta");
    if (initialStatus) initialStatus.textContent = "检查登录";
    if (initialMeta) initialMeta.textContent = "正在确认账户登录状态。";
    try {
      const me = await authRequest("/me");
      stockAnalysisUser = me.user || null;
      updateStockQuota(me.quota);
      setupStockPersonalization(stockAnalysisUser, me.quota);
      if (initialStatus) initialStatus.textContent = "等待查询";
      if (initialMeta) initialMeta.textContent = "输入股票代码或名称后创建分析任务，完成的报告仅对当前账户可见。";
    } catch (error) {
      window.location.href = `./login.html?next=${encodeURIComponent(`${window.location.pathname.split("/").pop() || "stock.html"}${window.location.search}`)}`;
      return;
    }
    const requested = new URLSearchParams(window.location.search).get("stock");
    if (requested) document.getElementById("stockCode").value = requested;
    document.querySelectorAll("[data-stock-chart-period]").forEach((button) => button.addEventListener("click", () => loadStockChart(button.dataset.stockChartPeriod || "day")));
    document.querySelectorAll("[data-stock-chart-indicator]").forEach((button) => button.addEventListener("click", () => { activeStockChartIndicator = button.dataset.stockChartIndicator || "macd"; document.querySelectorAll("[data-stock-chart-indicator]").forEach((item) => item.classList.toggle("active", item === button)); if (activeStockChartPeriod === "day") drawStockChart(activeStockTechnical); }));
    await loadStockHistory();
    resumeStockTasks();
    document.addEventListener("visibilitychange", () => { if (!document.hidden) resumeStockTasks(); });
    window.addEventListener("focus", resumeStockTasks);
    form.addEventListener("submit", async (event) => {
      event.preventDefault();
      const stock = document.getElementById("stockCode")?.value.trim() || "";
      const status = document.getElementById("statusBadge");
      const submit = form.querySelector("button[type=submit]");
      if (!stock) return;
      submit.disabled = true;
      clearStockReportForNewJob(stock);
      setStockJobState({ status: "queued" });
      try {
        const usePersonalization = Boolean(document.getElementById("enablePersonalization")?.checked && stockPersonalizationEnabled);
        const payload = { stock, personalized: usePersonalization };
        if (usePersonalization) {
          payload.position_percent = Number(document.getElementById("positionSize")?.value || 0);
          payload.profit_loss_percent = Number(document.getElementById("profitLoss")?.value || 0);
        }
        const response = await fetch(`${STOCK_ANALYSIS_API_BASE}/jobs`, { method: "POST", credentials: "include", headers: { "Content-Type": "application/json" }, body: JSON.stringify(payload) });
        const data = await response.json();
        if (!response.ok) throw new Error(data.detail || "创建任务失败");
        updateStockQuota(data.quota);
        setupStockPersonalization(stockAnalysisUser, data.quota);
        const jobId = data.job.job_id;
        trackStockJob(jobId);
        return;
        // The stock pipeline may perform data collection and then report
        // synthesis. A richer report can legitimately take several minutes;
        // timing out the browser must not turn a still-running job into a
        // false failure message.
        let finished = false;
        for (let count = 0; count < 180; count += 1) {
          const state = await fetchJson(`${STOCK_ANALYSIS_API_BASE}/jobs/${encodeURIComponent(jobId)}`);
          updateStockQuota(state.quota);
          setupStockPersonalization(stockAnalysisUser, state.quota);
          setStockJobState(state.job);
          if (["completed", "needs_review"].includes(state.job.status) && state.job.report_id) {
            finished = true;
            renderStockReport(await fetchJson(`${STOCK_ANALYSIS_API_BASE}/reports/${encodeURIComponent(state.job.report_id)}`));
            if (state.job.status === "needs_review" || !["queued", "running"].includes(state.job.personalization_status)) break;
          }
          if (state.job.status === "failed") { finished = true; break; }
          await new Promise((resolve) => setTimeout(resolve, 2000));
        }
        if (!finished) {
          setStockJobState({ status: "running", stock_name: stock });
          const meta = document.getElementById("reportMeta");
          if (meta) meta.textContent = "任务仍在生成，页面不会将超时误判为失败；稍后刷新即可查看报告。";
        }
        await loadStockHistory();
      } catch (error) {
        if (status) status.textContent = "生成失败";
        const meta = document.getElementById("reportMeta");
        if (meta) meta.textContent = error.message || "创建分析任务失败，请稍后重试。";
      }
      finally { submit.disabled = false; }
    });
  }

  function sessionText(payload) {
    const date = String(payload?.report_date || "").replace(/-/g, ".");
    return `${date || "最近"} ${payload?.session || ""}`.trim();
  }

  function marketSnapshot(payload, market) {
    const items = Array.isArray(payload?.market_snapshots) ? payload.market_snapshots : [];
    return items.find((item) => item.market === market) || items[0] || null;
  }

  function setMarketTabValues(snapshot) {
    if (!snapshot) return;
    const indexName = document.getElementById("marketIndexName");
    const indexValue = document.getElementById("marketIndexValue");
    const change = document.getElementById("marketChangeValue");
    const box = document.getElementById("marketChangeBox");
    const note = document.getElementById("marketNote");
    if (indexName) indexName.textContent = snapshot.index_name || snapshot.market;
    if (indexValue) indexValue.textContent = snapshot.index_value || "--";
    if (change) change.textContent = snapshot.change || "--";
    if (box) box.classList.toggle("down", String(snapshot.change || "").includes("-"));
    if (note) note.textContent = `AI 观察：${snapshot.brief || "暂无该市场解读。"}`;
  }

  function movingAverage(candles, size, index) {
    if (index < size - 1) return null;
    let total = 0;
    for (let offset = index - size + 1; offset <= index; offset += 1) total += Number(candles[offset].close || 0);
    return total / size;
  }

  function drawMarketKline(candles) {
    const canvas = document.getElementById("marketKlineCanvas");
    if (!canvas || !candles.length) return;
    const bounds = canvas.getBoundingClientRect();
    const ratio = window.devicePixelRatio || 1;
    const width = Math.max(1, Math.round(bounds.width));
    const height = Math.max(1, Math.round(bounds.height));
    canvas.width = Math.round(width * ratio);
    canvas.height = Math.round(height * ratio);
    const ctx = canvas.getContext("2d");
    if (!ctx) return;
    ctx.setTransform(ratio, 0, 0, ratio, 0, 0);
    ctx.clearRect(0, 0, width, height);

    const padding = { left: 12, right: 56, top: 14, bottom: 18 };
    const priceHeight = Math.round((height - padding.top - padding.bottom) * 0.72);
    const volumeTop = padding.top + priceHeight + 12;
    const volumeHeight = height - volumeTop - padding.bottom;
    const highs = candles.map((item) => Number(item.high));
    const lows = candles.map((item) => Number(item.low));
    const maxPrice = Math.max(...highs);
    const minPrice = Math.min(...lows);
    const range = Math.max(maxPrice - minPrice, 1) * 1.06;
    const center = (maxPrice + minPrice) / 2;
    const topPrice = center + range / 2;
    const bottomPrice = center - range / 2;
    const chartWidth = width - padding.left - padding.right;
    const step = chartWidth / candles.length;
    const candleWidth = Math.max(2, Math.min(10, step * 0.62));
    const priceY = (value) => padding.top + ((topPrice - value) / range) * priceHeight;

    ctx.strokeStyle = "rgba(121, 139, 151, 0.28)";
    ctx.fillStyle = "#75818c";
    ctx.font = "11px Inter, PingFang SC, Microsoft YaHei, sans-serif";
    ctx.textAlign = "left";
    for (let row = 0; row <= 4; row += 1) {
      const y = padding.top + (priceHeight / 4) * row;
      ctx.beginPath();
      ctx.moveTo(padding.left, y);
      ctx.lineTo(width - padding.right + 4, y);
      ctx.stroke();
      const value = topPrice - (range / 4) * row;
      ctx.fillText(value.toFixed(2), width - padding.right + 8, y + 4);
    }

    const maxVolume = Math.max(...candles.map((item) => Number(item.volume || 0)), 1);
    candles.forEach((item, index) => {
      const x = padding.left + step * index + step / 2;
      const up = Number(item.close) >= Number(item.open);
      const color = up ? "#c33b32" : "#16875d";
      const highY = priceY(Number(item.high));
      const lowY = priceY(Number(item.low));
      const openY = priceY(Number(item.open));
      const closeY = priceY(Number(item.close));
      ctx.strokeStyle = color;
      ctx.fillStyle = color;
      ctx.lineWidth = 1;
      ctx.beginPath();
      ctx.moveTo(x, highY);
      ctx.lineTo(x, lowY);
      ctx.stroke();
      const bodyY = Math.min(openY, closeY);
      const bodyHeight = Math.max(1, Math.abs(closeY - openY));
      ctx.fillRect(x - candleWidth / 2, bodyY, candleWidth, bodyHeight);
      const barHeight = (Number(item.volume || 0) / maxVolume) * volumeHeight;
      ctx.globalAlpha = 0.52;
      ctx.fillRect(x - candleWidth / 2, volumeTop + volumeHeight - barHeight, candleWidth, barHeight);
      ctx.globalAlpha = 1;
    });

    [[5, "#d88a20"], [20, "#2557a7"]].forEach(([size, color]) => {
      ctx.beginPath();
      ctx.strokeStyle = color;
      ctx.lineWidth = 1.5;
      let drawing = false;
      candles.forEach((item, index) => {
        const average = movingAverage(candles, size, index);
        if (average === null) return;
        const x = padding.left + step * index + step / 2;
        const y = priceY(average);
        if (!drawing) { ctx.moveTo(x, y); drawing = true; } else ctx.lineTo(x, y);
      });
      ctx.stroke();
    });
    ctx.fillStyle = "#d88a20";
    ctx.fillText("MA5", padding.left, padding.top + 11);
    ctx.fillStyle = "#2557a7";
    ctx.fillText("MA20", padding.left + 34, padding.top + 11);
  }

  function chartCanvas() {
    const canvas = document.getElementById("marketKlineCanvas");
    if (!canvas) return null;
    const bounds = canvas.getBoundingClientRect();
    const ratio = window.devicePixelRatio || 1;
    const width = Math.max(1, Math.round(bounds.width));
    const height = Math.max(1, Math.round(bounds.height));
    canvas.width = Math.round(width * ratio);
    canvas.height = Math.round(height * ratio);
    const ctx = canvas.getContext("2d");
    if (!ctx) return null;
    ctx.setTransform(ratio, 0, 0, ratio, 0, 0);
    ctx.clearRect(0, 0, width, height);
    return { ctx, width, height };
  }

  function drawGrid(ctx, left, right, top, height, min, max) {
    ctx.font = "11px Inter, PingFang SC, Microsoft YaHei, sans-serif";
    ctx.textAlign = "left";
    for (let row = 0; row <= 4; row += 1) {
      const y = top + (height / 4) * row;
      ctx.strokeStyle = "rgba(121, 139, 151, 0.24)";
      ctx.beginPath(); ctx.moveTo(left, y); ctx.lineTo(right, y); ctx.stroke();
      ctx.fillStyle = "#75818c";
      ctx.fillText((max - ((max - min) / 4) * row).toFixed(2), right + 6, y + 4);
    }
  }

  function ema(values, period) {
    const factor = 2 / (period + 1);
    let previous = null;
    return values.map((value) => {
      previous = previous === null ? value : value * factor + previous * (1 - factor);
      return previous;
    });
  }

  function rsi(values, period) {
    return values.map((value, index) => {
      if (index < period) return null;
      let gain = 0; let loss = 0;
      for (let cursor = index - period + 1; cursor <= index; cursor += 1) {
        const diff = values[cursor] - values[cursor - 1];
        if (diff >= 0) gain += diff; else loss -= diff;
      }
      if (!loss) return 100;
      const relative = gain / loss;
      return 100 - (100 / (1 + relative));
    });
  }

  function drawSeries(ctx, values, xFor, yFor, color) {
    let started = false;
    ctx.beginPath(); ctx.strokeStyle = color; ctx.lineWidth = 1.5;
    values.forEach((value, index) => {
      if (value === null || !Number.isFinite(value)) return;
      if (!started) { ctx.moveTo(xFor(index), yFor(value)); started = true; } else ctx.lineTo(xFor(index), yFor(value));
    });
    ctx.stroke();
  }

  function drawDailyChart(candles) {
    const target = chartCanvas();
    if (!target || !candles.length) return;
    const { ctx, width, height } = target;
    const left = 10; const right = width - 58; const top = 12;
    const mainHeight = Math.round(height * 0.54); const volumeTop = top + mainHeight + 10;
    const volumeHeight = Math.round(height * 0.15); const indicatorTop = volumeTop + volumeHeight + 18;
    const indicatorHeight = height - indicatorTop - 14;
    const prices = candles.flatMap((item) => [Number(item.high), Number(item.low)]);
    const rawMin = Math.min(...prices); const rawMax = Math.max(...prices); const padding = Math.max((rawMax - rawMin) * 0.06, 1);
    const minPrice = rawMin - padding; const maxPrice = rawMax + padding;
    const xFor = (index) => left + ((right - left) / candles.length) * (index + 0.5);
    const priceY = (value) => top + ((maxPrice - value) / (maxPrice - minPrice)) * mainHeight;
    drawGrid(ctx, left, right, top, mainHeight, minPrice, maxPrice);
    const step = (right - left) / candles.length; const bodyWidth = Math.max(2, Math.min(10, step * 0.62));
    const maxVolume = Math.max(...candles.map((item) => Number(item.volume || 0)), 1);
    candles.forEach((item, index) => {
      const x = xFor(index); const up = Number(item.close) >= Number(item.open); const color = up ? "#c33b32" : "#16875d";
      ctx.strokeStyle = color; ctx.fillStyle = color; ctx.lineWidth = 1;
      ctx.beginPath(); ctx.moveTo(x, priceY(Number(item.high))); ctx.lineTo(x, priceY(Number(item.low))); ctx.stroke();
      const openY = priceY(Number(item.open)); const closeY = priceY(Number(item.close));
      ctx.fillRect(x - bodyWidth / 2, Math.min(openY, closeY), bodyWidth, Math.max(1, Math.abs(closeY - openY)));
      const barHeight = (Number(item.volume || 0) / maxVolume) * volumeHeight;
      ctx.globalAlpha = 0.52; ctx.fillRect(x - bodyWidth / 2, volumeTop + volumeHeight - barHeight, bodyWidth, barHeight); ctx.globalAlpha = 1;
    });
    const closes = candles.map((item) => Number(item.close));
    [[5, "#d88a20", "MA5"], [10, "#7b5ca7", "MA10"], [20, "#2557a7", "MA20"]].forEach(([size, color, label], offset) => {
      drawSeries(ctx, closes.map((_, index) => movingAverage(candles, size, index)), xFor, priceY, color);
      ctx.fillStyle = color; ctx.font = "11px Inter, sans-serif"; ctx.fillText(label, left + offset * 38, top + 11);
    });
    drawIndicator(ctx, closes, xFor, indicatorTop, indicatorHeight, left, right);
  }

  function drawIndicator(ctx, closes, xFor, top, height, left, right) {
    if (activeChartIndicator === "rsi") {
      const rsi6 = rsi(closes, 6); const rsi12 = rsi(closes, 12);
      ctx.strokeStyle = "rgba(121, 139, 151, 0.24)";
      [30, 50, 70].forEach((value) => { const y = top + ((100 - value) / 100) * height; ctx.beginPath(); ctx.moveTo(left, y); ctx.lineTo(right, y); ctx.stroke(); });
      const yFor = (value) => top + ((100 - value) / 100) * height;
      drawSeries(ctx, rsi6, xFor, yFor, "#d88a20"); drawSeries(ctx, rsi12, xFor, yFor, "#2557a7");
      ctx.fillStyle = "#d88a20"; ctx.fillText("RSI6", left, top + 11); ctx.fillStyle = "#2557a7"; ctx.fillText("RSI12", left + 36, top + 11);
      return;
    }
    const fast = ema(closes, 12); const slow = ema(closes, 26); const dif = closes.map((_, index) => fast[index] - slow[index]); const dea = ema(dif, 9); const histogram = dif.map((value, index) => (value - dea[index]) * 2);
    const maximum = Math.max(...histogram.map(Math.abs), ...dif.map(Math.abs), ...dea.map(Math.abs), 0.01); const yFor = (value) => top + height / 2 - (value / maximum) * (height * 0.42);
    ctx.strokeStyle = "rgba(121, 139, 151, 0.34)"; ctx.beginPath(); ctx.moveTo(left, yFor(0)); ctx.lineTo(right, yFor(0)); ctx.stroke();
    const step = (right - left) / closes.length;
    histogram.forEach((value, index) => { ctx.fillStyle = value >= 0 ? "rgba(195,59,50,.62)" : "rgba(22,135,93,.62)"; ctx.fillRect(xFor(index) - Math.max(1, step * .28), Math.min(yFor(0), yFor(value)), Math.max(2, step * .56), Math.max(1, Math.abs(yFor(value) - yFor(0)))); });
    drawSeries(ctx, dif, xFor, yFor, "#d88a20"); drawSeries(ctx, dea, xFor, yFor, "#2557a7");
    ctx.fillStyle = "#d88a20"; ctx.fillText("DIF", left, top + 11); ctx.fillStyle = "#2557a7"; ctx.fillText("DEA", left + 28, top + 11); ctx.fillStyle = "#75818c"; ctx.fillText("MACD", left + 58, top + 11);
  }

  function drawIntradayChart(points, previousClose) {
    const target = chartCanvas();
    if (!target || !points.length) return;
    const { ctx, width, height } = target;
    const left = 10; const right = width - 58; const top = 12; const mainHeight = Math.round(height * .72); const volumeTop = top + mainHeight + 12; const volumeHeight = height - volumeTop - 14;
    const values = points.flatMap((item) => [Number(item.price), Number(item.average_price || item.price), Number(previousClose || item.price)]);
    const rawMin = Math.min(...values); const rawMax = Math.max(...values); const padding = Math.max((rawMax - rawMin) * .08, 1);
    const minPrice = rawMin - padding; const maxPrice = rawMax + padding; const xFor = (index) => left + ((right - left) / Math.max(1, points.length - 1)) * index; const yFor = (value) => top + ((maxPrice - value) / (maxPrice - minPrice)) * mainHeight;
    drawGrid(ctx, left, right, top, mainHeight, minPrice, maxPrice);
    if (previousClose) { ctx.setLineDash([4, 4]); ctx.strokeStyle = "#9da8b1"; ctx.beginPath(); ctx.moveTo(left, yFor(previousClose)); ctx.lineTo(right, yFor(previousClose)); ctx.stroke(); ctx.setLineDash([]); }
    drawSeries(ctx, points.map((item) => Number(item.price)), xFor, yFor, "#c33b32");
    const averages = points.map((item) => Number(item.average_price)); if (averages.some(Number.isFinite)) drawSeries(ctx, averages, xFor, yFor, "#2557a7");
    const maxVolume = Math.max(...points.map((item) => Number(item.volume || 0)), 1); const step = (right - left) / points.length;
    points.forEach((item, index) => { const bar = (Number(item.volume || 0) / maxVolume) * volumeHeight; const up = index === 0 ? Number(item.price) >= previousClose : Number(item.price) >= Number(points[index - 1].price); ctx.fillStyle = up ? "rgba(195,59,50,.54)" : "rgba(22,135,93,.54)"; ctx.fillRect(xFor(index) - Math.max(1, step * .28), volumeTop + volumeHeight - bar, Math.max(2, step * .56), bar); });
    ctx.fillStyle = "#c33b32"; ctx.font = "11px Inter, sans-serif"; ctx.fillText("价格", left, top + 11); ctx.fillStyle = "#2557a7"; ctx.fillText("均价", left + 28, top + 11);
    [["09:30", left], ["11:30", left + (right - left) * .48], ["13:00", left + (right - left) * .52], ["15:00", right - 24]].forEach(([time, x]) => { ctx.fillStyle = "#75818c"; ctx.fillText(time, x, height - 3); });
  }

  async function loadMarketChart(market = activeChartMarket, period = activeChartPeriod) {
    const status = document.getElementById("marketChartStatus");
    activeChartMarket = market;
    activeChartPeriod = period;
    if (!document.getElementById("marketKlineCanvas")) return;
    if (status) status.textContent = "正在读取真实行情数据。";
    try {
      const chart = await fetchJson(`${MARKET_API_BASE}/chart?market=${encodeURIComponent(market)}&period=${encodeURIComponent(period)}&limit=60`);
      if (market !== activeChartMarket || period !== activeChartPeriod) return;
      const latest = chart.latest || {};
      const name = document.getElementById("marketIndexName");
      const value = document.getElementById("marketIndexValue");
      const change = document.getElementById("marketChangeValue");
      const box = document.getElementById("marketChangeBox");
      if (name) name.textContent = chart.index_name || "--";
      if (value) value.textContent = Number(latest.close || latest.price || 0).toLocaleString("zh-CN", { maximumFractionDigits: 2 });
      const changePercent = period === "intraday" && Number(chart.previous_close)
        ? ((Number(latest.price || 0) - Number(chart.previous_close)) / Number(chart.previous_close)) * 100
        : Number(latest.change_percent || 0);
      const changeText = `${changePercent >= 0 ? "+" : ""}${changePercent.toFixed(2)}%`;
      if (change) change.textContent = changeText;
      if (box) box.classList.toggle("down", changePercent < 0);
      if (period === "intraday") drawIntradayChart(Array.isArray(chart.points) ? chart.points : [], Number(chart.previous_close || 0));
      else drawDailyChart(Array.isArray(chart.candles) ? chart.candles : []);
      const providerName = { eastmoney: "东方财富公开行情", tencent: "腾讯财经公开行情", tushare: "Tushare Pro" }[chart.provider] || chart.provider;
      if (status) status.textContent = `${chart.data_as_of || "--"} ${period === "intraday" ? "分时" : "日K"}｜${providerName}${chart.stale ? "｜最近交易日" : ""}${chart.cached ? "｜缓存" : ""}`;
    } catch (error) {
      if (market !== activeChartMarket || period !== activeChartPeriod) return;
      if (status) status.textContent = "真实行情暂不可用，请稍后刷新。";
    }
  }

  function initMarketChart() {
    const canvas = document.getElementById("marketKlineCanvas");
    if (!canvas) return;
    const periodButtons = Array.from(document.querySelectorAll("[data-chart-period]"));
    const indicatorButtons = Array.from(document.querySelectorAll("[data-chart-indicator]"));
    const indicatorGroup = document.querySelector(".market-indicator-switch");
    const renderControls = () => {
      periodButtons.forEach((button) => {
        const selected = button.dataset.chartPeriod === activeChartPeriod;
        button.classList.toggle("active", selected);
        button.setAttribute("aria-selected", String(selected));
      });
      indicatorButtons.forEach((button) => {
        const selected = button.dataset.chartIndicator === activeChartIndicator;
        button.classList.toggle("active", selected);
        button.setAttribute("aria-selected", String(selected));
      });
      indicatorGroup?.classList.toggle("is-disabled", activeChartPeriod !== "day");
    };
    periodButtons.forEach((button) => button.addEventListener("click", () => {
      activeChartPeriod = button.dataset.chartPeriod || "intraday";
      renderControls();
      loadMarketChart(activeChartMarket, activeChartPeriod);
    }));
    indicatorButtons.forEach((button) => button.addEventListener("click", () => {
      activeChartIndicator = button.dataset.chartIndicator || "macd";
      renderControls();
      if (activeChartPeriod === "day") loadMarketChart(activeChartMarket, "day");
    }));
    renderControls();
    loadMarketChart("sh", activeChartPeriod);
    window.addEventListener("resize", () => loadMarketChart(activeChartMarket, activeChartPeriod));
  }

  async function initMarketDigest() {
    const digest = document.getElementById("homeMarketDigest");
    const time = document.getElementById("homeMarketDigestTime");
    const buttons = Array.from(document.querySelectorAll("[data-home-market]"));
    if (!digest || !buttons.length) return;

    const marketMap = { sh: "沪市", sz: "深市", cyb: "创业板" };
    let payload = null;
    try {
      const item = await fetchJson(`${MARKET_API_BASE}/latest`);
      payload = item.payload || {};
    } catch (error) {
      digest.textContent = "暂无已上架大盘 AI 分析报告。";
      if (time) time.textContent = "等待后台审核发布";
      return;
    }
    const render = (key = "sh") => {
      const snapshot = marketSnapshot(payload, marketMap[key]);
      if (time) time.textContent = `${sessionText(payload)}解读`;
      digest.textContent = snapshot?.brief || payload.summary || "暂无市场摘要。";
      buttons.forEach((button) => button.classList.toggle("active", button.dataset.homeMarket === key));
    };
    buttons.forEach((button) => button.addEventListener("click", () => render(button.dataset.homeMarket)));
    render("sh");
  }

  function renderMarketReport(item) {
    const payload = item?.payload || {};
    const analysis = document.getElementById("marketAnalysis");
    const time = document.getElementById("marketTime");
    const title = document.getElementById("marketReportTitle");
    const sections = document.getElementById("marketReportSections");
    if (analysis) analysis.textContent = payload.summary || item.summary || "暂无报告摘要。";
    if (time) time.textContent = `${sessionText(payload)}｜生成于 ${payload.generated_at || item.updated_at || "--"}`;
    if (title) title.textContent = item.title || "完整分析报告";
    const mood = document.getElementById("marketMood");
    const style = document.getElementById("marketStyle");
    const risk = document.getElementById("marketRisk");
    if (mood) mood.textContent = `情绪：${payload.mood || "--"}`;
    if (style) style.textContent = `风格：${payload.style || "--"}`;
    if (risk) risk.textContent = `风险：${payload.risk || "--"}`;
    const snapshots = document.getElementById("marketSnapshotList");
    const snapshotItems = Array.isArray(payload.market_snapshots) ? payload.market_snapshots.filter((entry) => entry && entry.market) : [];
    if (snapshots) {
      snapshots.hidden = !snapshotItems.length;
      snapshots.innerHTML = snapshotItems.map((entry) => `<article class="market-snapshot-item"><header><strong>${escapeHtml(entry.market)}</strong><span class="${String(entry.change || "").includes("-") ? "down" : "up"}">${escapeHtml(entry.change || "--")}</span></header><b>${escapeHtml(entry.index_value || "--")}</b><small>成交额 ${escapeHtml(entry.turnover || "数据暂缺")}</small><p>${escapeHtml(entry.brief || "数据暂缺")}</p></article>`).join("");
    }
    if (sections) {
      const entries = Array.isArray(payload.sections) ? payload.sections : [];
      sections.innerHTML = entries.map((section) => `<article class="report-card"><h3>${escapeHtml(section.title)}</h3><p>${escapeHtml(section.body)}</p></article>`).join("") || `<p>${escapeHtml(item.body || "暂无报告正文。")}</p>`;
    }
    const sourceSection = document.getElementById("marketSourcesSection");
    const sourceList = document.getElementById("marketSources");
    const sourceItems = Array.isArray(payload.sources) ? payload.sources.filter((entry) => entry?.url) : [];
    if (sourceSection && sourceList) {
      sourceSection.hidden = !sourceItems.length;
      sourceList.innerHTML = sourceItems.map((entry) => `<a href="${escapeHtml(entry.url)}" target="_blank" rel="noreferrer"><strong>${escapeHtml(entry.source_name || "公开来源")}</strong><span>${escapeHtml(entry.title || "来源页面")}</span><small>${escapeHtml(entry.published_at || "时间待核验")}</small></a>`).join("");
    }
    let active = "沪市";
    const tabs = Array.from(document.querySelectorAll("[data-market]"));
    const renderTab = (market) => {
      active = market;
      setMarketTabValues(marketSnapshot(payload, market));
      loadMarketChart({ "沪市": "sh", "深市": "sz", "创业板": "cyb" }[market] || "sh");
      tabs.forEach((tab) => {
        const selected = tab.dataset.market === ({ "沪市": "sh", "深市": "sz", "创业板": "cyb" }[market]);
        tab.classList.toggle("active", selected);
        tab.setAttribute("aria-selected", String(selected));
      });
    };
    tabs.forEach((tab) => tab.onclick = () => renderTab({ sh: "沪市", sz: "深市", cyb: "创业板" }[tab.dataset.market] || active));
    renderTab(active);
  }

  async function initMarketPage() {
    const history = document.getElementById("marketHistoryList");
    if (!history) return;
    try {
      const [latest, recentData] = await Promise.all([fetchJson(`${MARKET_API_BASE}/latest`), fetchJson(`${MARKET_API_BASE}/recent?days=5`)]);
      renderMarketReport(latest);
      const sessions = ["早盘", "午间", "收盘"];
      const groups = Array.isArray(recentData.days) ? recentData.days : [];
      history.innerHTML = groups.map((group) => {
        const reports = Array.isArray(group.items) ? group.items : [];
        const bySession = new Map(reports.map((item) => [String(item?.payload?.session || ""), item]));
        const dateLabel = String(group.date || "").replace(/-/g, ".");
        const links = sessions.map((session) => {
          const item = bySession.get(session);
          return item
            ? `<button type="button" class="market-report-link" data-market-history="${escapeHtml(item.id)}">${session}</button>`
            : `<span class="market-report-missing">${session} 暂无</span>`;
        }).join("");
        return `<div class="market-history-day"><time datetime="${escapeHtml(group.date || "")}">${escapeHtml(dateLabel)}</time><div class="market-history-sessions">${links}</div></div>`;
      }).join("") || '<span class="muted-text">暂无已上架市场分析。</span>';
      history.querySelectorAll("[data-market-history]").forEach((button) => button.addEventListener("click", async () => {
        try {
          const report = await fetchJson(`${MARKET_API_BASE}/reports/${encodeURIComponent(button.dataset.marketHistory)}`);
          renderMarketReport(report);
          history.querySelectorAll("[data-market-history]").forEach((item) => item.classList.toggle("active", item === button));
          document.getElementById("marketReportTitle")?.scrollIntoView({ behavior: "smooth", block: "start" });
        } catch (error) {
          button.textContent = "报告暂不可用";
          button.disabled = true;
        }
      }));
    } catch (error) {
      const analysis = document.getElementById("marketAnalysis");
      if (analysis) analysis.textContent = "暂无已上架大盘 AI 分析报告，请在后台生成并审核后发布。";
      history.innerHTML = '<span class="muted-text">暂无已上架市场分析。</span>';
    }
  }

  function setMemberMessage(message) {
    const node = document.getElementById("memberStatusMessage");
    if (node) node.textContent = message || "";
  }

  function renderMemberSummary(data) {
    const user = data.user || {};
    const entitlements = data.entitlements || {};
    const labels = { free: "免费会员", paid: "付费会员", suspended: "账号已暂停" };
    document.getElementById("memberLevel")?.replaceChildren(document.createTextNode(labels[user.member_status] || "会员"));
    const expiry = user.member_expires_at ? `到期 ${String(user.member_expires_at).slice(0, 10)}` : (user.is_paid ? "有效期未设置" : "当前免费");
    document.getElementById("memberExpiry")?.replaceChildren(document.createTextNode(expiry));
    document.getElementById("memberPoints")?.replaceChildren(document.createTextNode(String(user.points ?? 0)));
    const setQuota = (id, feature) => {
      const quota = entitlements[feature] || {};
      const value = quota.unlimited ? "无限" : quota.quota_type === "lifetime" ? `${quota.remaining_today ?? 0} 次赠送` : `${quota.remaining_today ?? 0}/${quota.daily_limit ?? 0}`;
      document.getElementById(id)?.replaceChildren(document.createTextNode(value));
    };
    setQuota("memberStockQuota", "stock"); setQuota("memberQuestionQuota", "question"); setQuota("memberScreeningQuota", "screening");
    const questionQuota = entitlements.question || {};
    document.getElementById("freeAskQuota")?.replaceChildren(document.createTextNode(questionQuota.unlimited ? "无限" : String(questionQuota.remaining_today ?? 0)));
    const questionLabel = document.getElementById("askQuotaLabel");
    if (questionLabel) questionLabel.firstChild.textContent = questionQuota.unlimited ? "问答额度 " : questionQuota.quota_type === "lifetime" ? "剩余赠送问答 " : "今日剩余问答 ";
    document.getElementById("freeScreenerQuota")?.replaceChildren(document.createTextNode(entitlements.screening?.unlimited ? "无限" : String(entitlements.screening?.remaining_today ?? 0)));
    const rules = Array.isArray(data.rules) ? data.rules : [];
    const labelsByFeature = { stock: "个股分析", question: "财经问答", screening: "量化选股" };
    const holder = document.getElementById("memberExchangeRules");
    if (holder) holder.innerHTML = rules.filter((rule) => rule.enabled && ["stock", "question"].includes(rule.feature)).map((rule) => `<button type="button" class="secondary-button" data-member-redeem="${escapeHtml(rule.feature)}">${escapeHtml(labelsByFeature[rule.feature] || rule.feature)}：${escapeHtml(rule.cost)} 积分换 ${escapeHtml(rule.units)} 次</button>`).join("") || "<span class=\"muted-text\">当前没有可兑换权益。</span>";
    holder?.querySelectorAll("[data-member-redeem]").forEach((button) => button.addEventListener("click", async () => {
      try { renderMemberSummary(await membershipRequest("/redeem", { method: "POST", body: JSON.stringify({ feature: button.dataset.memberRedeem }) })); setMemberMessage("兑换成功，额度已即时增加。"); }
      catch (error) { setMemberMessage(error.message); }
    }));
  }

  async function loadMemberSummary() {
    const data = await membershipRequest("/summary");
    const email = String(data.user?.email || "guest").trim().toLowerCase();
    askHistoryKey = `financeAskHistory:${email || "guest"}`;
    renderAskHistory();
    renderMemberSummary(data);
    const holder = document.getElementById("memberPointLedger");
    if (!holder) return data;
    try {
      const ledger = await membershipRequest("/points");
      if (holder) holder.innerHTML = (Array.isArray(ledger) ? ledger : []).map((item) => `<span>${escapeHtml(String(item.created_at || "").slice(0, 16))}｜${escapeHtml(item.note)}｜${Number(item.delta) > 0 ? "+" : ""}${escapeHtml(item.delta)} 分｜余额 ${escapeHtml(item.balance_after)}</span>`).join("") || "<span>暂无积分流水。</span>";
    } catch (error) {
      // The entitlement summary is still usable when the secondary ledger read fails.
      if (holder) holder.innerHTML = "<span>积分流水暂不可用，请稍后刷新。</span>";
    }
    return data;
  }

  async function initMembershipPage() {
    if (!document.getElementById("memberAsk")) return;
    initAskHistory();
    const earlyQuestionForm = document.getElementById("askForm");
    if (earlyQuestionForm && !earlyQuestionForm.dataset.questionBound) {
      earlyQuestionForm.dataset.questionBound = "true";
      earlyQuestionForm.addEventListener("submit", async (event) => {
        event.preventDefault();
        const input = document.getElementById("askInput");
        const answer = document.getElementById("askAnswer");
        const button = document.getElementById("askSubmit");
        if (!input?.value.trim()) return;
        button.disabled = true;
        renderQuestionAnswer(answer, "", "loading");
        try {
          const payload = await questionRequest(input.value.trim());
          renderQuestionAnswer(answer, payload.answer);
          saveAskHistory(input.value.trim(), payload.answer);
          await loadMemberSummary();
        } catch (error) {
          renderQuestionAnswer(answer, error.message, "error");
        } finally {
          button.disabled = false;
        }
      });
    }
    try { await loadMemberSummary(); }
    catch (error) {
      const alreadyRedirected = new URLSearchParams(window.location.search).get("auth") === "1";
      if (error.status === 401 && !alreadyRedirected) {
        window.location.href = `./login.html?next=${encodeURIComponent("./member.html?auth=1")}`;
        return;
      }
      setMemberMessage(error.status === 401 ? "登录状态未生效，请重新登录后刷新本页。" : `会员信息读取失败：${error.message || "请稍后刷新重试"}`);
      return;
    }
    const planHolder = document.getElementById("membershipPlans");
    const historyHolder = document.getElementById("cardCodeHistory");
    const redeemForm = document.getElementById("cardCodeRedeemForm");
    const redeemMessage = document.getElementById("cardCodeRedeemMessage");
    const renderPlans = async () => {
      if (!planHolder) return;
      const data = await membershipRequest("/plans");
      planHolder.innerHTML = (data.plans || []).map((plan) => `<a class="membership-plan" href="https://pay.ldxp.cn/shop/DA3HV07I" target="_blank" rel="noreferrer"><strong>${escapeHtml(plan.display_name)}</strong><span>${escapeHtml(plan.price_yuan)} 元</span><small>${escapeHtml(plan.duration_days)} 天付费权益</small></a>`).join("") || "<span class=\"muted-text\">套餐暂未开放。</span>";
    };
    const renderCardHistory = async () => {
      if (!historyHolder) return;
      const data = await membershipRequest("/card-codes/history");
      const items = data.items || [];
      historyHolder.hidden = items.length === 0;
      historyHolder.innerHTML = items.length ? `<strong>最近核销</strong>${items.map((item) => `<span>${escapeHtml(item.display_name)} ${escapeHtml(item.masked_code)} · ${escapeHtml(String(item.redeemed_at || "").slice(0, 10))} · 到期 ${escapeHtml(String(item.redeemed_expires_at || "").slice(0, 10))}</span>`).join("")}` : "";
    };
    document.getElementById("showCardCodeRedeem")?.addEventListener("click", () => {
      if (redeemForm) { redeemForm.hidden = !redeemForm.hidden; if (!redeemForm.hidden) document.getElementById("cardCodeInput")?.focus(); }
    });
    redeemForm?.addEventListener("submit", async (event) => {
      event.preventDefault();
      const input = document.getElementById("cardCodeInput");
      const button = document.getElementById("cardCodeRedeemSubmit");
      const code = input?.value.trim() || "";
      if (!code) return;
      button.disabled = true;
      if (redeemMessage) redeemMessage.textContent = "正在核销卡密...";
      try {
        const data = await membershipRequest("/card-codes/redeem", { method: "POST", body: JSON.stringify({ code }) });
        if (redeemMessage) redeemMessage.textContent = `${data.plan?.display_name || "会员卡"}核销成功，会员有效期至 ${String(data.expires_at || "").slice(0, 10)}。`;
        if (input) input.value = "";
        await loadMemberSummary();
        await renderCardHistory();
      } catch (error) { if (redeemMessage) redeemMessage.textContent = error.message || "卡密暂时无法核销。"; }
      finally { button.disabled = false; }
    });
    try { await Promise.all([renderPlans(), renderCardHistory()]); }
    catch (error) { if (redeemMessage) redeemMessage.textContent = "会员套餐信息暂时无法读取，请稍后刷新。"; }
    const referralMessage = document.getElementById("referralMessage");
    const referralHistory = document.getElementById("referralHistory");
    const referralCode = document.getElementById("referralCode");
    const renderReferral = async () => {
      const data = await membershipRequest("/referral");
      if (referralCode) referralCode.value = data.referral_code || "";
      document.getElementById("referralCount")?.replaceChildren(document.createTextNode(String(data.invited_count ?? 0)));
      document.getElementById("referralRewardPoints")?.replaceChildren(document.createTextNode(String(data.reward_points ?? 0)));
      if (referralHistory) referralHistory.innerHTML = (data.items || []).map((item) => `<span>${escapeHtml(item.member)} · ${escapeHtml(String(item.created_at || "").slice(0, 10))} · +${escapeHtml(item.points)} 积分</span>`).join("") || "<span>暂无成功邀请记录。</span>";
      return data.referral_code || "";
    };
    const copyReferral = async (kind) => {
      const code = referralCode?.value || await renderReferral();
      const value = kind === "link" ? new URL(`./register.html?ref=${encodeURIComponent(code)}`, window.location.href).href : code;
      try {
        await navigator.clipboard.writeText(value);
        await membershipRequest(`/referral/copy-event?kind=${encodeURIComponent(kind)}`, { method: "POST" });
        if (referralMessage) referralMessage.textContent = kind === "link" ? "邀请链接已复制。" : "邀请码已复制。";
      } catch (error) {
        if (referralMessage) referralMessage.textContent = "复制未完成，请手动复制邀请码。";
      }
    };
    document.getElementById("copyReferralCode")?.addEventListener("click", () => copyReferral("code"));
    document.getElementById("copyReferralLink")?.addEventListener("click", () => copyReferral("link"));
    try { await renderReferral(); }
    catch (error) { if (referralMessage) referralMessage.textContent = "邀请信息暂时无法读取，请稍后刷新。"; }
    document.getElementById("memberRefresh")?.addEventListener("click", () => loadMemberSummary().catch((error) => setMemberMessage(error.message)));
    document.getElementById("memberCheckIn")?.addEventListener("click", async () => {
      try { const data = await membershipRequest("/check-in", { method: "POST" }); renderMemberSummary(data); setMemberMessage(`签到成功，获得 ${data.awarded} 积分。`); await loadMemberSummary(); }
      catch (error) { setMemberMessage(error.message); }
    });
    if (!document.getElementById("askForm")?.dataset.questionBound) document.getElementById("askForm")?.addEventListener("submit", async (event) => {
      event.preventDefault(); const input = document.getElementById("askInput"); const answer = document.getElementById("askAnswer"); const button = document.getElementById("askSubmit");
      if (!input?.value.trim()) return;
      button.disabled = true; answer.textContent = "智能体正在检索并分析公开信息...";
      try { const payload = await questionRequest(input.value.trim()); answer.textContent = payload.answer; await loadMemberSummary(); }
      catch (error) { answer.textContent = error.message; } finally { button.disabled = false; }
    });
    document.getElementById("stockPickerForm")?.addEventListener("submit", async (event) => {
      event.preventDefault(); const result = document.getElementById("screenerResults"); const form = event.currentTarget; const button = form.querySelector("button[type=submit]");
      button.disabled = true; result.textContent = "智能体正在生成候选池...";
      const value = (id) => document.getElementById(id)?.value || "";
      try { const data = await membershipRequest("/screening", { method: "POST", body: JSON.stringify({ market_cap: value("screenerMarketCap"), valuation: value("screenerValuation"), profit: value("screenerProfit"), momentum: value("screenerMomentum"), industry: value("screenerIndustry") }) }); const rows = data.result?.candidates || []; result.innerHTML = `<p>${escapeHtml(data.result?.summary || "")}</p>${rows.map((item) => `<article class="report-card"><h3>${escapeHtml(item.name || item.code || "候选标的")}</h3><p>${escapeHtml(item.reason || "")}</p><p>风险：${escapeHtml((item.risks || []).join("；"))}</p></article>`).join("")}`; renderMemberSummary({ user: (await membershipRequest("/summary")).user, entitlements: data.entitlements, rules: (await membershipRequest("/exchange-rules")).rules }); }
      catch (error) { result.textContent = error.message; } finally { button.disabled = false; }
    });
  }

  function initMemberEntry() {
    const form = document.getElementById("homeMemberForm");
    const label = document.getElementById("homeMemberLabel");
    const input = document.getElementById("homeMemberInput");
    const buttons = Array.from(document.querySelectorAll("[data-member-service]"));
    if (!form || !buttons.length) return;

    const config = {
      ask: ["财经问题", "今天红利板块还能追吗？", "./member.html#memberAsk"],
      screen: ["选股条件", "低估值 高股息 放量突破", "./member.html#stockPicker"],
      mail: ["订阅邮箱", "name@example.com", "./member.html#subscribe"],
    };
    let active = "ask";

    const render = (key) => {
      active = key;
      const item = config[key] || config.ask;
      if (label) label.textContent = item[0];
      if (input) input.value = item[1];
      buttons.forEach((button) => button.classList.toggle("active", button.dataset.memberService === key));
    };

    buttons.forEach((button) => button.addEventListener("click", () => render(button.dataset.memberService)));
    form.addEventListener("submit", (event) => {
      event.preventDefault();
      window.location.href = config[active]?.[2] || "./member.html";
    });
    render("ask");
  }

  function nextTradingDayLabel() {
    const date = new Date();
    date.setDate(date.getDate() + 1);
    while (date.getDay() === 0 || date.getDay() === 6) {
      date.setDate(date.getDate() + 1);
    }
    return `预测${date.getMonth() + 1}月${date.getDate()}日 ${weekdayText(date)} 收盘涨跌`;
  }

  function initLegacyGuessCard() {
    const target = document.getElementById("nextRoundTarget");
    const participants = document.getElementById("guessParticipants");
    const points = document.getElementById("userPoints");
    const checkIn = document.getElementById("checkInButton");
    const bars = Array.from(document.querySelectorAll("[data-guess-direction]"));
    if (!target || !bars.length) return;

    let userPoints = Number(localStorage.getItem("guessPoints") || "10");
    let joined = Number(localStorage.getItem("guessParticipants") || "1286");
    let bull = Number(localStorage.getItem("guessBullRatio") || "58");

    const render = () => {
      const bear = 100 - bull;
      target.textContent = nextTradingDayLabel();
      if (participants) participants.textContent = `${joined.toLocaleString("zh-CN")} 人参与`;
      if (points) points.textContent = String(userPoints);
      const bullBar = document.getElementById("bullRatioBar");
      const bearBar = document.getElementById("bearRatioBar");
      if (bullBar) {
        bullBar.style.width = `${bull}%`;
        bullBar.textContent = `看涨 ${bull}%`;
      }
      if (bearBar) {
        bearBar.style.width = `${bear}%`;
        bearBar.textContent = `看跌 ${bear}%`;
      }
    };

    const vote = (direction) => {
      joined += 1;
      bull = direction === "bull" ? Math.min(92, bull + 1) : Math.max(8, bull - 1);
      localStorage.setItem("guessParticipants", String(joined));
      localStorage.setItem("guessBullRatio", String(bull));
      render();
    };

    bars.forEach((bar) => {
      bar.addEventListener("click", () => vote(bar.dataset.guessDirection));
      bar.addEventListener("keydown", (event) => {
        if (event.key === "Enter" || event.key === " ") {
          event.preventDefault();
          vote(bar.dataset.guessDirection);
        }
      });
    });

    checkIn?.addEventListener("click", async () => {
      try {
        const data = await membershipRequest("/check-in", { method: "POST" });
        userPoints = Number(data.points ?? userPoints);
        render();
        return;
      } catch (error) {
        if (!/401|登录|请先/.test(error.message || "")) return;
      }
      const today = toDateKey(new Date());
      if (localStorage.getItem("lastCheckInDate") === today) return;
      userPoints += 1;
      localStorage.setItem("lastCheckInDate", today);
      localStorage.setItem("guessPoints", String(userPoints));
      render();
    });

    render();
  }

  function initGuessCard() {
    const target = document.getElementById("nextRoundTarget");
    const participants = document.getElementById("guessParticipants");
    const points = document.getElementById("userPoints");
    const checkIn = document.getElementById("checkInButton");
    const loginAction = document.getElementById("guessLoginAction");
    const note = document.getElementById("guessLockNote");
    const message = document.getElementById("guessActionMessage");
    const bars = Array.from(document.querySelectorAll("[data-guess-direction]"));
    if (!target || !bars.length) return;

    let signedIn = false;
    const setMessage = (value = "") => { if (message) message.textContent = value; };
    const labelDirection = (value) => value === "bull" ? "看涨" : "看跌";
    const renderRound = (round, member = null) => {
      if (!round) return;
      target.textContent = `预测 ${round.target_date || "--"} 上证指数收盘涨跌`;
      if (participants) participants.textContent = `${Number(round.participants || 0).toLocaleString("zh-CN")} 人参与`;
      const percentages = { bull: Number(round.bull_percent ?? 50), bear: Number(round.bear_percent ?? 50) };
      bars.forEach((bar) => {
        const direction = bar.dataset.guessDirection;
        const selected = member?.round?.user_prediction?.direction === direction;
        bar.style.width = `${Math.max(0, percentages[direction])}%`;
        bar.textContent = `${labelDirection(direction)} ${percentages[direction]}%`;
        bar.classList.toggle("active", selected);
        bar.disabled = !signedIn || round.status !== "open";
        bar.title = !signedIn ? "登录后可参与" : round.status !== "open" ? "本期预测已锁定" : `选择${labelDirection(direction)}`;
      });
      if (note) {
        if (round.status === "settled") note.textContent = `本期已结算：${round.outcome === "bull" ? "上证指数上涨" : round.outcome === "bear" ? "上证指数下跌" : "上证指数平盘，本期不奖不扣"}。`;
        else if (round.status === "locked") note.textContent = "本期预测已锁定，等待目标交易日收盘自动结算。";
        else note.textContent = `预测上证指数下一交易日收盘涨跌，${String(round.lock_at || "").slice(0, 16).replace("T", " ")} 锁定。猜对积分+1，猜错积分-1。`;
      }
      if (!signedIn) {
        if (points) points.textContent = "登录后可见";
        if (checkIn) { checkIn.disabled = true; checkIn.textContent = "登录后签到"; }
        if (loginAction) loginAction.hidden = false;
        return;
      }
      const activity = member || {};
      if (points) points.textContent = String(activity.points ?? "--");
      const checkin = activity.checkin || {};
      if (checkIn) { checkIn.disabled = Boolean(checkin.checked_in_today); checkIn.textContent = checkin.checked_in_today ? "今日已签到" : "签到 +1"; }
      const streak = document.getElementById("streakRewardText");
      if (streak) streak.textContent = `连续签到 ${checkin.streak_days || 0} 天；每日 +1，每满 7 天额外 +5。`;
      if (loginAction) loginAction.hidden = true;
      const prediction = activity.round?.user_prediction;
      const previous = activity.round?.previous_result;
      if (prediction?.status === "settled") setMessage(`本期${prediction.result === "correct" ? "猜对" : prediction.result === "wrong" ? "猜错" : "平盘不结算"}，积分 ${Number(prediction.point_delta || 0) > 0 ? "+" : ""}${prediction.point_delta || 0}。`);
      else if (prediction) setMessage(`已选择${labelDirection(prediction.direction)}，${round.status === "open" ? "锁定前可修改" : "等待收盘结算"}。`);
      else if (previous) setMessage(`上期结果：${previous.result === "correct" ? "猜对" : previous.result === "wrong" ? "猜错" : "平盘"}，积分 ${Number(previous.point_delta || 0) > 0 ? "+" : ""}${previous.point_delta || 0}。`);
      else setMessage("");
    };

    const loadActivity = async () => {
      const publicRound = await fetchJson(MARKET_ACTIVITY_API_BASE);
      try {
        await authRequest("/me");
        signedIn = true;
        const member = await membershipRequest("/market-activity/me");
        renderRound(member.round || publicRound, member);
      } catch (error) {
        signedIn = false;
        renderRound(publicRound);
      }
    };

    checkIn?.addEventListener("click", async () => {
      if (!signedIn) return;
      checkIn.disabled = true;
      try { const data = await membershipRequest("/check-in", { method: "POST" }); setMessage(`签到成功，获得 ${data.awarded} 积分。`); await loadActivity(); }
      catch (error) { setMessage(error.message || "签到失败，请稍后重试。"); await loadActivity(); }
    });
    bars.forEach((bar) => bar.addEventListener("click", async () => {
      if (!signedIn || bar.disabled) return;
      try { await membershipRequest("/market-activity/prediction", { method: "POST", body: JSON.stringify({ direction: bar.dataset.guessDirection }) }); await loadActivity(); }
      catch (error) { setMessage(error.message || "提交预测失败，请稍后重试。"); }
    }));
    loadActivity().catch(() => setMessage("活动状态暂时无法读取，请稍后刷新。"));
  }

  document.addEventListener("DOMContentLoaded", () => {
    initCalendarPage();
    initHomeCalendar();
    initStockEntry();
    initAuthPages();
    initSiteNavigation();
    initSiteNotices();
    initHeaderAccount();
    initStockAnalysis();
    initMarketDigest();
    initMarketPage();
    initMarketChart();
    initMemberEntry();
    initMembershipPage();
    initGuessCard();
  });
})();
