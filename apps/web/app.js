(function () {
  const CALENDAR_API_BASE = "http://127.0.0.1:8100/api/calendar";
  const MARKET_API_BASE = "http://127.0.0.1:8100/api/market";
  const AUTH_API_BASE = "http://127.0.0.1:8100/api/auth";
  const STOCK_ANALYSIS_API_BASE = "http://127.0.0.1:8100/api/stock-analysis";
  const MEMBERSHIP_API_BASE = "http://127.0.0.1:8100/api/membership";
  const MARKET_ACTIVITY_API_BASE = `${MEMBERSHIP_API_BASE}/market-activity`;

  const eventCache = new Map();
  const summaryCache = new Map();
  let activeChartMarket = "sh";
  let activeChartPeriod = "intraday";
  let activeChartIndicator = "macd";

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

  async function fetchJson(url) {
    const response = await fetch(url, { cache: "no-store", credentials: "include" });
    if (!response.ok) throw new Error(`Request failed: ${response.status}`);
    return response.json();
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
    const response = await fetch(`${AUTH_API_BASE}${path}`, {
      ...options,
      credentials: "include",
      headers: { "Content-Type": "application/json", ...(options.headers || {}) }
    });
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

  function setAuthMessage(id, text, kind = "") {
    const node = document.getElementById(id);
    if (!node) return;
    node.textContent = text;
    node.className = `auth-message ${kind}`.trim();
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
      const account = document.createElement("div");
      account.className = "account-menu";
      account.innerHTML = `<button class="account-menu-trigger" type="button" aria-expanded="false" aria-haspopup="menu" aria-label="打开账户菜单"><span class="account-avatar">${escapeHtml(email.slice(0, 1).toUpperCase())}</span><span class="account-copy"><strong>${escapeHtml(status)}</strong><small>${escapeHtml(email)}</small></span></button><div class="account-menu-popover" role="menu" hidden><a href="./member.html" role="menuitem">个人中心</a><button type="button" role="menuitem" data-account-logout>退出登录</button></div>`;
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
    registerForm?.addEventListener("submit", async (event) => {
      event.preventDefault();
      const email = document.getElementById("registerEmail")?.value.trim() || "";
      const password = document.getElementById("registerPassword")?.value || "";
      const confirm = document.getElementById("registerConfirm")?.value || "";
      if (password !== confirm) return setAuthMessage("registerMessage", "两次密码输入不一致", "error");
      try {
        await authRequest("/register", { method: "POST", body: JSON.stringify({ email, password }) });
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
    const left = 44; const right = 12; const top = 14; const bottom = 44; const chartWidth = width - left - right; const chartHeight = height - top - bottom;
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
    target.innerHTML = upcoming.length ? upcoming.map((item) => `<article><time>${escapeHtml(item.date)}</time><span>${escapeHtml(item.type === "disclosure" ? "信息披露" : item.type === "positive" ? "正向催化" : item.type === "negative" ? "风险观察" : "待验证")}</span><strong>${escapeHtml(item.title || "观察事项")}</strong></article>`).join("") : '<p class="muted-text">暂无已核验的未来 30 天公司事件；待后续公告和授权事件数据接入。</p>';
  }

  function renderCatalysts(items) {
    const target = document.getElementById("stockCatalystTable"); if (!target) return;
    target.innerHTML = Array.isArray(items) && items.length ? items.map((item) => `<article class="catalyst-item ${escapeHtml(item.direction || "watch")}"><span>${escapeHtml(item.direction === "positive" ? "正向催化" : item.direction === "negative" ? "风险因素" : "待验证")}</span><h4>${escapeHtml(item.title || "研究线索")}</h4><p>${escapeHtml(item.date || "待定")}｜可信度 ${escapeHtml(item.confidence || "low")}</p>${item.source_url ? `<a href="${escapeHtml(item.source_url)}" target="_blank" rel="noreferrer">查看来源</a>` : ""}</article>`).join("") : '<p class="muted-text">暂无催化剂与风险事项。</p>';
  }

  function renderDataModules(modules) {
    const target = document.getElementById("dataModuleStatus"); if (!target) return;
    const labels = { market: "行情", technical: "技术", fundamentals: "基本面", capital_flow: "资金", institutional: "机构评级", events: "事件" };
    target.innerHTML = Object.entries(labels).map(([key, label]) => `<span class="${modules?.[key] === "available" ? "available" : "unavailable"}">${label} ${modules?.[key] === "available" ? "已接入" : modules?.[key] === "agent" ? "AI整理" : "待接入"}</span>`).join("");
  }

  function researchValue(value, formatter = formatStockNumber) {
    if (value === null || value === undefined || value === "") return "--";
    return formatter(value);
  }

  function renderStockResearchDetails(report) {
    const section = document.getElementById("stockResearchDetails");
    const grid = document.getElementById("stockResearchDetailGrid");
    const asOf = document.getElementById("stockResearchDataAsOf");
    const risks = document.getElementById("stockRiskFactors");
    if (!section || !grid || !asOf || !risks) return;

    const fundamentals = report.fundamentals || {};
    const capitalFlow = report.capital_flow || {};
    const institutional = report.institutional_view || {};
    const riskFactors = Array.isArray(report.risk_factors) ? report.risk_factors.filter(Boolean) : [];
    const cards = [];
    const dataTimes = [];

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

  function renderStockSources(sources) {
    const section = document.getElementById("stockSourcesSection"); const target = document.getElementById("stockSources");
    if (!section || !target) return;
    const items = Array.isArray(sources) ? sources.filter((item) => item && item.url) : [];
    section.hidden = !items.length;
    target.innerHTML = items.map((item) => `<a class="source-card stock-source-card" href="${escapeHtml(item.url)}" target="_blank" rel="noreferrer"><span>${escapeHtml(item.source_name || "公开来源")}</span><h3>${escapeHtml(item.title || "来源页面")}</h3><p>${escapeHtml(item.published_at || "数据时点未提供")}</p></a>`).join("");
  }

  function renderStockReport(report) {
    const stock = report.stock || {};
    document.getElementById("reportTitle")?.replaceChildren(document.createTextNode(report.title || `${stock.stock_name || stock.stock_code || "个股"} 分析报告`));
    const meta = document.getElementById("reportMeta");
    if (meta) meta.textContent = `生成于 ${report.generated_at || "--"}，基于公开信息与可核验来源整理。`;
    const summary = document.getElementById("summaryText");
    if (summary) summary.textContent = report.summary || "暂无摘要。";
    const status = document.getElementById("statusBadge");
    if (status) status.textContent = "已生成";
    const snapshot = report.market_snapshot || {};
    const lastPrice = document.getElementById("lastPrice"); const changePct = document.getElementById("changePct"); const turnover = document.getElementById("turnoverAmount"); const coverage = document.getElementById("coveragePercent");
    if (lastPrice) lastPrice.textContent = snapshot.available ? formatStockNumber(snapshot.last_price) : "--";
    if (changePct) { changePct.textContent = snapshot.available ? formatStockNumber(snapshot.change_percent, "%") : "--"; changePct.classList.toggle("down", Number(snapshot.change_percent) < 0); changePct.classList.toggle("up", Number(snapshot.change_percent) > 0); }
    if (turnover) turnover.textContent = snapshot.available ? formatStockAmount(snapshot.turnover_amount) : "--";
    if (coverage) coverage.textContent = `${report.scores?.coverage_percent ?? 0}%`;
    activeStockCode = String(stock.stock_code || ""); activeStockTechnical = report.technical || null; activeStockChartPeriod = "day";
    document.querySelectorAll("[data-stock-chart-period]").forEach((button) => button.classList.toggle("active", button.dataset.stockChartPeriod === "day"));
    drawStockChart(report.technical); renderResearchScores(report.scores); renderDataModules(report.data_modules); renderStockResearchDetails(report); renderStockEvents(report.event_timeline); renderStockObservationCalendar(report.event_timeline); renderCatalysts(report.catalysts);
    const cards = document.getElementById("stockReportSections");
    if (cards) cards.innerHTML = (report.sections || []).map((section) => `<article class="report-card"><h3>${escapeHtml(section.title)}</h3><p>${escapeHtml(section.body)}</p></article>`).join("");
    const dataNote = document.getElementById("stockReportDataNote");
    if (dataNote) dataNote.textContent = report.generated_at ? `生成于 ${report.generated_at}` : "";
    const compliance = document.getElementById("stockReportCompliance");
    if (compliance) compliance.textContent = report.compliance_note || "本报告基于公开信息和第三方数据自动整理，仅供研究参考，不构成投资建议。";
    const personalized = document.getElementById("personalizedText");
    if (personalized) personalized.textContent = report.personalized_analysis || "请结合自身风险承受能力独立判断。";
    const sourceCount = document.getElementById("sourceCount");
    if (sourceCount) sourceCount.textContent = String((report.sources || []).length);
    renderStockSources(report.sources);
  }

  function updateStockQuota(quota) {
    if (!quota) return;
    const free = document.getElementById("freeQuota");
    const paid = document.getElementById("paidQuota");
    const value = String(quota.remaining_today ?? 0);
    if (quota.is_paid_user) { if (paid) paid.textContent = value; } else if (free) free.textContent = value;
  }

  const stockJobStatusText = {
    queued: "排队中",
    running: "分析中",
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
    if (title && job?.status === "queued") title.textContent = `${job.stock_name || job.stock_code || "个股"} 分析任务已创建`;
    if (title && job?.status === "running") title.textContent = `${job.stock_name || job.stock_code || "个股"} 正在分析`;
    if (title && job?.status === "needs_review") title.textContent = `${job.stock_name || job.stock_code || "个股"} 报告需复核`;
    if (title && job?.status === "failed") title.textContent = `${job.stock_name || job.stock_code || "个股"} 报告生成失败`;
    if (!meta) return;
    if (job?.status === "queued") meta.textContent = "任务已创建，正在等待分析资源。";
    else if (job?.status === "running") meta.textContent = "智能体正在整理公开行情、公告和新闻来源，请保持当前页面。";
    else if (["needs_review", "failed"].includes(job?.status)) meta.textContent = `本次报告未向你展示：${job.error || "智能体返回的数据未通过完整性校验。"}`;
  }

  function stockJobDetail(item) {
    if (item?.error) return item.error;
    if (item?.status === "needs_review") return "智能体内容正在等待管理员核验。";
    if (item?.status === "failed") return "任务执行失败，可稍后重新提交。";
    return "处理中";
  }

  async function loadStockHistory() {
    const list = document.getElementById("stockHistoryList");
    const badge = document.getElementById("stockHistoryStatus");
    if (!list) return;
    try {
      const data = await fetchJson(`${STOCK_ANALYSIS_API_BASE}/history`);
      updateStockQuota(data.quota);
      list.innerHTML = (data.items || []).map((item) => `<div class="market-history-day"><time>${escapeHtml(item.stock_name || item.stock_code)}</time><div class="market-history-sessions"><span>${escapeHtml(stockJobStatusText[item.status] || item.status)}</span>${item.report_id ? `<button class="market-report-link" type="button" data-stock-report="${escapeHtml(item.report_id)}">查看报告</button>` : `<span>${escapeHtml(stockJobDetail(item))}</span>`}</div></div>`).join("") || '<span class="muted-text">暂无个股报告。</span>';
      badge.textContent = "已加载";
      list.querySelectorAll("[data-stock-report]").forEach((button) => button.addEventListener("click", async () => {
        const report = await fetchJson(`${STOCK_ANALYSIS_API_BASE}/reports/${encodeURIComponent(button.dataset.stockReport)}`);
        renderStockReport(report);
        document.getElementById("report")?.scrollIntoView({ behavior: "smooth", block: "start" });
      }));
    } catch (error) { badge.textContent = "读取失败"; }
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
      updateStockQuota(me.quota);
      if (initialStatus) initialStatus.textContent = "等待查询";
      if (initialMeta) initialMeta.textContent = "输入股票代码或名称后创建分析任务，完成的报告仅对当前账户可见。";
    } catch (error) {
      window.location.href = `./login.html?next=${encodeURIComponent(`${window.location.pathname.split("/").pop() || "stock.html"}${window.location.search}`)}`;
      return;
    }
    const requested = new URLSearchParams(window.location.search).get("stock");
    if (requested) document.getElementById("stockCode").value = requested;
    document.querySelectorAll("[data-stock-chart-period]").forEach((button) => button.addEventListener("click", () => loadStockChart(button.dataset.stockChartPeriod || "day")));
    await loadStockHistory();
    form.addEventListener("submit", async (event) => {
      event.preventDefault();
      const stock = document.getElementById("stockCode")?.value.trim() || "";
      const status = document.getElementById("statusBadge");
      const submit = form.querySelector("button[type=submit]");
      if (!stock) return;
      submit.disabled = true;
      setStockJobState({ status: "queued" });
      try {
        const response = await fetch(`${STOCK_ANALYSIS_API_BASE}/jobs`, { method: "POST", credentials: "include", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ stock, position_percent: Number(document.getElementById("positionSize")?.value || 0), profit_loss_percent: Number(document.getElementById("profitLoss")?.value || 0) }) });
        const data = await response.json();
        if (!response.ok) throw new Error(data.detail || "创建任务失败");
        updateStockQuota(data.quota);
        const jobId = data.job.job_id;
        for (let count = 0; count < 90; count += 1) {
          const state = await fetchJson(`${STOCK_ANALYSIS_API_BASE}/jobs/${encodeURIComponent(jobId)}`);
          updateStockQuota(state.quota);
          setStockJobState(state.job);
          if (state.job.status === "completed" && state.job.report_id) { renderStockReport(await fetchJson(`${STOCK_ANALYSIS_API_BASE}/reports/${encodeURIComponent(state.job.report_id)}`)); break; }
          if (["needs_review", "failed"].includes(state.job.status)) break;
          await new Promise((resolve) => setTimeout(resolve, 2000));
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
    if (sections) {
      const entries = Array.isArray(payload.sections) ? payload.sections : [];
      sections.innerHTML = entries.map((section) => `<article class="report-card"><h3>${escapeHtml(section.title)}</h3><p>${escapeHtml(section.body)}</p></article>`).join("") || `<p>${escapeHtml(item.body || "暂无报告正文。")}</p>`;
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
      document.getElementById(id)?.replaceChildren(document.createTextNode(`${quota.remaining_today ?? 0}/${quota.daily_limit ?? 0}`));
    };
    setQuota("memberStockQuota", "stock"); setQuota("memberQuestionQuota", "question"); setQuota("memberScreeningQuota", "screening");
    document.getElementById("freeAskQuota")?.replaceChildren(document.createTextNode(String(entitlements.question?.remaining_today ?? 0)));
    document.getElementById("freeScreenerQuota")?.replaceChildren(document.createTextNode(String(entitlements.screening?.remaining_today ?? 0)));
    const rules = Array.isArray(data.rules) ? data.rules : [];
    const labelsByFeature = { stock: "个股分析", question: "财经问答", screening: "量化选股" };
    const holder = document.getElementById("memberExchangeRules");
    if (holder) holder.innerHTML = rules.filter((rule) => rule.enabled).map((rule) => `<button type="button" class="secondary-button" data-member-redeem="${escapeHtml(rule.feature)}">${escapeHtml(labelsByFeature[rule.feature] || rule.feature)}：${escapeHtml(rule.cost)} 积分换 ${escapeHtml(rule.units)} 次</button>`).join("") || "<span class=\"muted-text\">当前没有可兑换权益。</span>";
    holder?.querySelectorAll("[data-member-redeem]").forEach((button) => button.addEventListener("click", async () => {
      try { renderMemberSummary(await membershipRequest("/redeem", { method: "POST", body: JSON.stringify({ feature: button.dataset.memberRedeem }) })); setMemberMessage("兑换成功，额度已即时增加。"); }
      catch (error) { setMemberMessage(error.message); }
    }));
  }

  async function loadMemberSummary() {
    const data = await membershipRequest("/summary");
    renderMemberSummary(data);
    const ledger = await membershipRequest("/points");
    const holder = document.getElementById("memberPointLedger");
    if (holder) holder.innerHTML = (Array.isArray(ledger) ? ledger : []).map((item) => `<span>${escapeHtml(String(item.created_at || "").slice(0, 16))}｜${escapeHtml(item.note)}｜${Number(item.delta) > 0 ? "+" : ""}${escapeHtml(item.delta)} 分｜余额 ${escapeHtml(item.balance_after)}</span>`).join("") || "<span>暂无积分流水。</span>";
    return data;
  }

  async function initMembershipPage() {
    if (!document.getElementById("memberPoints")) return;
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
    document.getElementById("memberRefresh")?.addEventListener("click", () => loadMemberSummary().catch((error) => setMemberMessage(error.message)));
    document.getElementById("memberCheckIn")?.addEventListener("click", async () => {
      try { const data = await membershipRequest("/check-in", { method: "POST" }); renderMemberSummary(data); setMemberMessage(`签到成功，获得 ${data.awarded} 积分。`); await loadMemberSummary(); }
      catch (error) { setMemberMessage(error.message); }
    });
    document.getElementById("askForm")?.addEventListener("submit", async (event) => {
      event.preventDefault(); const input = document.getElementById("askInput"); const answer = document.getElementById("askAnswer"); const button = document.getElementById("askSubmit");
      if (!input?.value.trim()) return;
      button.disabled = true; answer.textContent = "智能体正在检索并分析公开信息...";
      try { const data = await fetch("http://127.0.0.1:8100/api/questions", { method: "POST", credentials: "include", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ question: input.value.trim() }) }); const payload = await data.json(); if (!data.ok) throw new Error(payload.detail || "问答生成失败"); answer.textContent = payload.answer; await loadMemberSummary(); }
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
        else note.textContent = `预测上证指数下一交易日收盘涨跌，${String(round.lock_at || "").slice(0, 16).replace("T", " ")} 锁定。`;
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
