(function () {
  const CALENDAR_API_BASE = "http://127.0.0.1:8000/api/calendar";
  const SEARCH_API_BASE = "http://127.0.0.1:8000/api/search";
  const MARKET_API_BASE = "http://127.0.0.1:8000/api/market";

  const eventCache = new Map();
  const summaryCache = new Map();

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
    const response = await fetch(url, { cache: "no-store" });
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
    const sources = document.getElementById("marketReportSources");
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
    if (sources) {
      const entries = Array.isArray(payload.sources) ? payload.sources : [];
      sources.innerHTML = entries.map((source) => `<a href="${escapeHtml(source.url)}" target="_blank" rel="noreferrer">${escapeHtml(source.source_name || "来源")}｜${escapeHtml(source.title)}</a>`).join("") || '<span class="muted-text">暂无可核验来源。</span>';
    }
    let active = "沪市";
    const tabs = Array.from(document.querySelectorAll("[data-market]"));
    const renderTab = (market) => {
      active = market;
      setMarketTabValues(marketSnapshot(payload, market));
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
      const [latest, historyData] = await Promise.all([fetchJson(`${MARKET_API_BASE}/latest`), fetchJson(`${MARKET_API_BASE}/history?limit=6`)]);
      renderMarketReport(latest);
      const items = historyData.items || [];
      history.innerHTML = items.map((item) => `<button type="button" data-market-history="${escapeHtml(item.id)}">${escapeHtml(sessionText(item.payload))}｜${escapeHtml(item.summary)}</button>`).join("") || '<span class="muted-text">暂无已上架收盘分析。</span>';
      history.querySelectorAll("[data-market-history]").forEach((button) => button.addEventListener("click", async () => {
        const report = await fetchJson(`${MARKET_API_BASE}/reports/${encodeURIComponent(button.dataset.marketHistory)}`);
        renderMarketReport(report);
      }));
    } catch (error) {
      const analysis = document.getElementById("marketAnalysis");
      if (analysis) analysis.textContent = "暂无已上架大盘 AI 分析报告，请在后台生成并审核后发布。";
      history.innerHTML = '<span class="muted-text">暂无已上架收盘分析。</span>';
    }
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

  function initGuessCard() {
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

    checkIn?.addEventListener("click", () => {
      const today = toDateKey(new Date());
      if (localStorage.getItem("lastCheckInDate") === today) return;
      userPoints += 1;
      localStorage.setItem("lastCheckInDate", today);
      localStorage.setItem("guessPoints", String(userPoints));
      render();
    });

    render();
  }

  async function renderSearchLinks(containerId, query) {
    const container = document.getElementById(containerId);
    if (!container || !query) return;
    try {
      const data = await fetchJson(`${SEARCH_API_BASE}/links?query=${encodeURIComponent(query)}`);
      const links = data.links || [];
      container.innerHTML = links.map((item) => (
        `<a href="${escapeHtml(item.url)}" target="_blank" rel="noreferrer">${escapeHtml(item.label || item.title || item.url)}</a>`
      )).join("");
    } catch (error) {
      container.innerHTML = "";
    }
  }

  function initOpenClawSearchLinks() {
    const stockInput = document.getElementById("stockCode");
    if (stockInput) {
      renderSearchLinks("stockSearchLinks", `${stockInput.value || "A股"} 公告 新闻 舆情`);
      stockInput.addEventListener("change", () => renderSearchLinks("stockSearchLinks", `${stockInput.value} 公告 新闻 舆情`));
    }

    const askInput = document.getElementById("askInput");
    if (askInput) {
      renderSearchLinks("questionSearchLinks", askInput.value || "A股 财经 问答");
      askInput.addEventListener("change", () => renderSearchLinks("questionSearchLinks", askInput.value));
    }
  }

  document.addEventListener("DOMContentLoaded", () => {
    initCalendarPage();
    initHomeCalendar();
    initStockEntry();
    initMarketDigest();
    initMarketPage();
    initMemberEntry();
    initGuessCard();
    initOpenClawSearchLinks();
  });
})();
