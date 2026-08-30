(function () {
  const isLocalDevelopment = ["localhost", "127.0.0.1"].includes(window.location.hostname)
    && ["3000", "4173", "4400"].includes(window.location.port);
  const API_BASE = isLocalDevelopment
    ? `http://${window.location.hostname}:8101/api/admin`
    : `${window.location.origin}/api/admin`;
  let latestItems = [];
  let latestEvents = [];
  let latestAIContent = [];
  let latestTaskPrompts = [];
  let latestStockMasters = [];
  let activeAdminView = "agent";
  let activeCalendarTab = "news";

  const $ = (selector) => document.querySelector(selector);

  const escapeHtml = (value) => String(value ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");

  const adminHeaders = () => ({ "Content-Type": "application/json" });

  const todayKey = () => {
    const now = new Date();
    return `${now.getFullYear()}-${String(now.getMonth() + 1).padStart(2, "0")}-${String(now.getDate()).padStart(2, "0")}`;
  };

  const adminViews = {
    agent: { title: "智能体管理", eyebrow: "Agent Control", description: "统一管理智能体网关、任务 Prompt 和技能路由。" },
    calendar: { title: "财经日历", eyebrow: "Calendar Operations", description: "管理新闻采集、事件提炼、审核发布与定时任务。" },
    market: { title: "大盘分析", eyebrow: "Market Intelligence", description: "生成、审核和发布 A 股大盘 AI 报告。" },
    notices: { title: "网站公告", eyebrow: "Site Notices", description: "创建、编辑、上架和删除面向所有访客的网站公告。" },
    stock: { title: "个股分析", eyebrow: "Stock Intelligence", description: "查看用户私有请求，并处理异常或需要人工复核的报告。" },
    member: { title: "会员服务", eyebrow: "Member Services", description: "配置会员可用的功能与服务入口。" },
    system: { title: "审核与功能", eyebrow: "Platform Rules", description: "查看自动审核规则与站点功能控制。" }
  };

  adminViews.masters = { title: "大师点评", eyebrow: "Master Review", description: "管理前台可选的大师、对应 skill 和点评框架。" };

  function activateAdminView(view, updateHash = true) {
    const config = adminViews[view] || adminViews.agent;
    activeAdminView = adminViews[view] ? view : "agent";
    document.querySelectorAll("[data-admin-section]").forEach((panel) => {
      const sections = (panel.dataset.adminSection || "").split(/\s+/);
      panel.hidden = !sections.includes(activeAdminView);
    });
    document.querySelectorAll("[data-admin-view]").forEach((button) => {
      button.classList.toggle("active", button.dataset.adminView === activeAdminView);
    });
    const current = $("#adminSidebarCurrent");
    const title = $("#adminWorkspaceTitle");
    const eyebrow = $("#adminWorkspaceEyebrow");
    const description = $("#adminWorkspaceDescription");
    if (current) current.textContent = config.title;
    if (title) title.textContent = config.title;
    if (eyebrow) eyebrow.textContent = config.eyebrow;
    if (description) description.textContent = config.description;

    if (activeAdminView === "market" || activeAdminView === "stock") {
      const moduleFilter = $("#aiContentModuleFilter");
      if (moduleFilter) moduleFilter.value = activeAdminView;
      updateAIContentTargetField();
      loadAIContent();
      if (activeAdminView === "stock") loadStockJobs();
      if (activeAdminView === "market") {
        loadMarketSchedulerStatus();
        loadMarketChartSettings();
      }
    }
    if (activeAdminView === "member") { loadMemberOperations(); loadMarketActivityHistory(); loadCardCodeOperations(); loadReferralOperations(); }
    if (activeAdminView === "masters") loadStockMasters();
    if (activeAdminView === "notices") loadNotices();
    if (activeAdminView === "system") loadSiteNavigation();
    if (updateHash) history.replaceState(null, "", `#${activeAdminView}`);
  }

  function activateCalendarTab(tab) {
    activeCalendarTab = tab === "events" ? "events" : "news";
    document.querySelectorAll("[data-calendar-tab]").forEach((button) => {
      const isActive = button.dataset.calendarTab === activeCalendarTab;
      button.classList.toggle("active", isActive);
      button.setAttribute("aria-selected", String(isActive));
    });
    document.querySelectorAll("[data-calendar-stage]").forEach((stage) => {
      stage.hidden = stage.dataset.calendarStage !== activeCalendarTab;
    });
    if (activeCalendarTab === "events") loadEvents();
    else loadItems();
  }

  const statusLabel = {
    draft: "待审核",
    published: "已上架",
    offline: "已下架"
  };

  function getDateValue() {
    return $("#adminCalendarDate")?.value.trim() || todayKey();
  }

  function setStatus(text) {
    const node = $("#adminCalendarStatus");
    if (node) node.textContent = text;
  }

  function setEventStatus(text) {
    const node = $("#adminCalendarEventStatus");
    if (node) node.textContent = text;
  }

  async function request(path, options = {}) {
    const response = await fetch(`${API_BASE}${path}`, {
      ...options,
      headers: { ...adminHeaders(), ...(options.headers || {}) },
      credentials: "include",
      cache: "no-store"
    });
    if (!response.ok) {
      const text = await response.text();
      throw new Error(text || `请求失败 ${response.status}`);
    }
    return response.json();
  }

  const memberFeatureLabel = { stock: "个股分析", question: "财经问答", screening: "量化选股" };

  function memberError(error) { return String(error?.message || "操作失败").replace(/^\{.*?"detail":"?/, "").replace(/"?\}$/, ""); }

  function renderMemberOverview(data) {
    const labels = ["total_users", "paid_users", "active_today", "expiring_soon", "redeemed_today"];
    document.querySelectorAll("#memberOverview strong").forEach((node, index) => { node.textContent = String(data[labels[index]] ?? 0); });
  }

  function memberQuotaText(entitlements) {
    return Object.entries(entitlements || {}).map(([key, item]) => `${memberFeatureLabel[key] || key} ${item.unlimited ? "无限" : item.quota_type === "lifetime" ? `赠送剩余 ${item.remaining_today}` : `${item.remaining_today}/${item.daily_limit}`}`).join(" ｜ ");
  }

  function memberStatusLabel(status) {
    return ({ paid: "付费", suspended: "已暂停", free: "免费" })[status] || "免费";
  }

  function memberExpiryLabel(value, status) {
    if (!value || status !== "paid") return "--";
    const expiry = new Date(value);
    const remaining = Math.ceil((expiry.getTime() - Date.now()) / 86400000);
    const reminder = Number.isFinite(remaining) && remaining >= 0 && remaining <= 7 ? `<small class="member-expiring-note">${remaining === 0 ? "今日到期" : `${remaining} 天内到期`}</small>` : "";
    return `${escapeHtml(String(value).slice(0, 10))}${reminder}`;
  }

  async function loadMemberOperations() {
    try {
      const query = encodeURIComponent($("#memberSearch")?.value.trim() || "");
      const status = encodeURIComponent($("#memberStatusFilter")?.value || "");
      const [overview, members, rules] = await Promise.all([request("/members/overview"), request(`/members?query=${query}&status=${status}`), request("/members/exchange-rules")]);
      renderMemberOverview(overview);
      const list = $("#memberList");
      if (list) list.innerHTML = (members.items || []).map((item) => `<tr><td><strong>${escapeHtml(item.email)}</strong><small>${escapeHtml(String(item.id || "").slice(0, 8))}</small></td><td><span class="member-status member-status-${escapeHtml(item.member_status)}">${escapeHtml(memberStatusLabel(item.member_status))}</span></td><td>${escapeHtml(item.points)}</td><td><span>${escapeHtml(String(item.created_at || "--").slice(0, 10))}</span><small>${escapeHtml(String(item.last_active_at || "从未").slice(0, 16))}</small></td><td>${memberExpiryLabel(item.member_expires_at, item.member_status)}</td><td><button type="button" class="member-manage-button" data-member-detail="${escapeHtml(item.id)}">管理</button></td></tr>`).join("") || "<tr><td colspan=\"6\" class=\"member-empty\">未找到符合条件的会员。</td></tr>";
      const summary = $("#memberListSummary");
      if (summary) summary.textContent = `共 ${members.count || 0} 位会员`;
      list?.querySelectorAll("[data-member-detail]").forEach((button) => button.addEventListener("click", () => loadMemberDetail(button.dataset.memberDetail)));
      const ruleList = $("#memberExchangeRuleList");
      if (ruleList) ruleList.innerHTML = (rules.rules || []).map((rule) => `<div class="member-exchange-row" role="row"><strong>${escapeHtml(memberFeatureLabel[rule.feature] || rule.feature)}</strong><label class="member-switch" title="启用或停用此兑换规则"><input type="checkbox" data-member-rule-enabled="${escapeHtml(rule.feature)}" ${rule.enabled ? "checked" : ""} /><span></span></label><label><input data-member-rule-cost="${escapeHtml(rule.feature)}" type="number" min="1" step="1" value="${Number(rule.cost)}" /><em>积分</em></label><label><input data-member-rule-units="${escapeHtml(rule.feature)}" type="number" min="1" step="1" value="${Number(rule.units)}" /><em>次</em></label></div>`).join("");
    } catch (error) { const list = $("#memberList"); if (list) list.innerHTML = `<tr><td colspan="6" class="member-empty">${escapeHtml(memberError(error))}</td></tr>`; }
  }

  async function loadMarketActivityHistory() {
    const target = $("#adminMarketActivityList");
    if (!target) return;
    try {
      const data = await request("/market-activity/history?limit=12");
      target.innerHTML = (data.items || []).map((item) => `<article><strong>${escapeHtml(item.target_date || "--")}</strong><span>${escapeHtml(item.status || "--")}</span><span>${escapeHtml(item.participants || 0)} 人参与</span><span>${item.outcome === "bull" ? "上涨" : item.outcome === "bear" ? "下跌" : item.outcome === "flat" ? "平盘" : "待结算"}</span><small>${escapeHtml(item.error || item.settled_at || "--")}</small></article>`).join("") || "<span>暂无竞猜轮次。</span>";
    } catch (error) { target.textContent = memberError(error); }
  }

  async function loadMemberDetail(userId) {
    const previous = document.getElementById("memberInlineDetail");
    const trigger = document.querySelector(`[data-member-detail="${CSS.escape(userId)}"]`);
    const row = trigger?.closest("tr");
    if (!row) return;
    if (previous?.dataset.memberId === userId) { previous.remove(); return; }
    previous?.remove();
    row.insertAdjacentHTML("afterend", `<tr id="memberInlineDetail" class="member-inline-detail" data-member-id="${escapeHtml(userId)}"><td colspan="6"><div class="member-inline-loading">正在读取会员详情...</div></td></tr>`);
    const panel = document.querySelector("#memberInlineDetail td");
    try {
      const data = await request(`/members/${encodeURIComponent(userId)}`); const user = data.user;
      panel.innerHTML = `<div class="member-inline-head"><strong>${escapeHtml(user.email)}</strong><span>${escapeHtml(memberQuotaText(data.entitlements))}</span><button id="memberDelete" class="member-delete-button" type="button">删除账号</button><button id="memberCloseDetail" type="button" title="关闭会员详情">关闭</button></div><div class="member-admin-forms member-admin-forms-simple"><div><h3>会员有效期</h3><input id="memberEditStatus" type="hidden" value="${escapeHtml(user.member_status)}" /><input id="memberEditNote" type="hidden" value="${escapeHtml(user.admin_note || "")}" /><div class="member-expiry-editor"><label>会员到期日<input id="memberEditExpires" type="date" value="${escapeHtml(String(user.member_expires_at || "").slice(0, 10))}" /></label><button type="button" id="memberSaveDetail">保存到期日</button></div></div><div><h3>积分调整</h3><div class="member-points-editor"><label>积分增减（负数扣减）<input id="memberPointDelta" type="number" step="1" value="0" placeholder="例如 -30" /></label><label>调整原因<input id="memberPointNote" type="text" placeholder="必填" /></label><button type="button" id="memberAdjustPoints">调整积分</button></div></div></div><details class="member-inline-history"><summary>积分流水与管理员操作</summary><div class="member-detail-history"><div><h3>积分流水</h3><div>${(data.points || []).map((item) => `<p><time>${escapeHtml(String(item.created_at).slice(0, 16))}</time>${escapeHtml(item.note)}<strong>${item.delta > 0 ? "+" : ""}${item.delta}｜余额 ${item.balance_after}</strong></p>`).join("") || "<p>暂无积分流水。</p>"}</div></div><div><h3>管理员操作</h3><div>${(data.audits || []).map((item) => `<p><time>${escapeHtml(String(item.created_at).slice(0, 16))}</time>${escapeHtml(item.action)}<strong>${escapeHtml(item.note || "--")}</strong></p>`).join("") || "<p>暂无管理员操作。</p>"}</div></div></div></details>`;
      $("#memberCloseDetail")?.addEventListener("click", () => { document.getElementById("memberInlineDetail")?.remove(); });
      $("#memberDelete")?.addEventListener("click", async () => {
        if (!window.confirm(`确认永久删除账号 ${user.email}？该操作会清除登录会话、积分记录和私有个股报告，无法恢复。`)) return;
        try {
          await request(`/members/${userId}`, { method: "DELETE" });
          await loadMemberOperations();
        } catch (error) { alert(memberError(error)); }
      });
      $("#memberSaveDetail")?.addEventListener("click", async () => { try { await request(`/members/${userId}`, { method: "PUT", body: JSON.stringify({ status: $("#memberEditStatus").value, expires_at: $("#memberEditExpires").value || null, note: $("#memberEditNote").value.trim() }) }); await loadMemberOperations(); } catch (error) { alert(memberError(error)); } });
      $("#memberAdjustPoints")?.addEventListener("click", async () => { try { await request(`/members/${userId}/points`, { method: "POST", body: JSON.stringify({ delta: Number($("#memberPointDelta").value), note: $("#memberPointNote").value.trim() }) }); await loadMemberOperations(); } catch (error) { alert(memberError(error)); } });
    } catch (error) { panel.innerHTML = `<div class="member-inline-loading">${escapeHtml(memberError(error))}</div>`; }
  }

  async function saveMemberRules() {
    const rules = ["stock", "question", "screening"].map((feature) => ({ feature, enabled: Boolean(document.querySelector(`[data-member-rule-enabled="${feature}"]`)?.checked), cost: Number(document.querySelector(`[data-member-rule-cost="${feature}"]`)?.value || 0), units: Number(document.querySelector(`[data-member-rule-units="${feature}"]`)?.value || 0) }));
    try { await request("/members/exchange-rules", { method: "PUT", body: JSON.stringify({ rules }) }); await loadMemberOperations(); }
    catch (error) { alert(memberError(error)); }
  }

  function setCardCodeStatus(text) {
    const node = $("#cardCodeAdminStatus");
    if (node) node.textContent = text;
  }

  async function loadCardCodeOperations() {
    const planHolder = $("#cardCodePlanSettings");
    if (!planHolder) return;
    try {
      const [plans, batches, redemptions, inventory] = await Promise.all([
        request("/membership/plans"), request("/membership/card-code-batches"), request("/membership/card-code-redemptions"), request("/membership/card-codes")
      ]);
      planHolder.innerHTML = (plans.plans || []).map((plan) => `<label><input type="checkbox" data-card-plan="${escapeHtml(plan.plan_id)}" ${plan.enabled ? "checked" : ""} />${escapeHtml(plan.display_name)} ${escapeHtml(plan.price_yuan)} 元 / ${escapeHtml(plan.duration_days)} 天</label>`).join("");
      renderCardCodeBatches(batches.items || []);
      renderCardCodeRedemptions(redemptions.items || []);
      renderCardCodeInventory(inventory.items || []);
      setCardCodeStatus("已读取");
    } catch (error) { setCardCodeStatus(memberError(error)); }
  }

  function renderCardCodeBatches(items) {
    const holder = $("#cardCodeBatchList");
    if (!holder) return;
    holder.innerHTML = items.map((item) => `<div><span><strong>${escapeHtml(item.display_name)} · ${escapeHtml(String(item.created_at || "").slice(0, 10))}</strong><small>总计 ${item.quantity}｜未用 ${item.active_count || 0}｜已核销 ${item.redeemed_count || 0}｜已作废 ${item.disabled_count || 0}</small></span>${item.exported_at ? "<small>CSV 已导出</small>" : `<button type="button" data-card-export="${escapeHtml(item.id)}">下载 CSV</button>`}</div>`).join("") || "<div><span>暂无卡密批次。</span></div>";
    holder.querySelectorAll("[data-card-export]").forEach((button) => button.addEventListener("click", () => exportCardCodeBatch(button.dataset.cardExport)));
  }

  function renderCardCodeRedemptions(items) {
    const holder = $("#cardCodeRedemptionList");
    if (!holder) return;
    holder.innerHTML = items.map((item) => `<div><span><strong>${escapeHtml(item.email)} · ${escapeHtml(item.display_name)}</strong><small>${escapeHtml(item.masked_code)}｜${escapeHtml(String(item.redeemed_at || "").slice(0, 16))}｜到期 ${escapeHtml(String(item.redeemed_expires_at || "").slice(0, 10))}</small></span></div>`).join("") || "<div><span>暂无核销记录。</span></div>";
  }

  function renderCardCodeInventory(items) {
    const holder = $("#cardCodeInventoryList");
    if (!holder) return;
    holder.innerHTML = items.filter((item) => item.status === "active").map((item) => `<div><span><strong>${escapeHtml(item.masked_code)} · ${escapeHtml(item.plan_id)}</strong><small>批次 ${escapeHtml(String(item.batch_id).slice(0, 8))}｜失效 ${escapeHtml(String(item.expires_at || "").slice(0, 10))}</small></span><button type="button" data-card-disable="${escapeHtml(item.id)}">作废</button></div>`).join("") || "<div><span>暂无未使用卡密。</span></div>";
    holder.querySelectorAll("[data-card-disable]").forEach((button) => button.addEventListener("click", async () => {
      const reason = window.prompt("请输入作废原因：");
      if (!reason?.trim()) return;
      try { await request(`/membership/card-codes/${encodeURIComponent(button.dataset.cardDisable)}/disable`, { method: "POST", body: JSON.stringify({ reason: reason.trim() }) }); await loadCardCodeOperations(); }
      catch (error) { alert(memberError(error)); }
    }));
  }

  async function exportCardCodeBatch(batchId) {
    try {
      const response = await fetch(`${API_BASE}/membership/card-code-batches/${encodeURIComponent(batchId)}/export`, { credentials: "include", cache: "no-store" });
      if (!response.ok) throw new Error((await response.json().catch(() => ({}))).detail || "导出失败");
      const url = URL.createObjectURL(await response.blob());
      const link = document.createElement("a");
      link.href = url; link.download = `card-codes-${String(batchId).slice(0, 8)}.csv`; link.click();
      URL.revokeObjectURL(url);
      await loadCardCodeOperations();
    } catch (error) { alert(memberError(error)); }
  }

  async function createCardCodeBatch() {
    const button = $("#createCardCodeBatch");
    const planId = $("#cardCodePlanSelect")?.value || "monthly";
    const quantity = Number($("#cardCodeQuantity")?.value || 0);
    const note = $("#cardCodeBatchNote")?.value.trim() || "";
    button.disabled = true; setCardCodeStatus("正在生成");
    try {
      const batch = await request("/membership/card-code-batches", { method: "POST", body: JSON.stringify({ plan_id: planId, quantity, note }) });
      await exportCardCodeBatch(batch.id);
      setCardCodeStatus("已生成并下载");
    } catch (error) { setCardCodeStatus(memberError(error)); }
    finally { button.disabled = false; }
  }

  async function saveCardCodePlans() {
    const plans = ["monthly", "quarterly", "yearly"].map((planId) => ({ plan_id: planId, enabled: Boolean(document.querySelector(`[data-card-plan="${planId}"]`)?.checked) }));
    try { await request("/membership/plans", { method: "PUT", body: JSON.stringify({ plans }) }); setCardCodeStatus("套餐设置已保存"); }
    catch (error) { setCardCodeStatus(memberError(error)); }
  }

  async function searchCardCodeRedemptions() {
    const holder = $("#cardCodeRedemptionList");
    try { const data = await request(`/membership/card-code-redemptions?query=${encodeURIComponent($("#cardCodeRedemptionSearch")?.value.trim() || "")}`); renderCardCodeRedemptions(data.items || []); }
    catch (error) { if (holder) holder.textContent = memberError(error); }
  }

  async function loadReferralOperations() {
    const holder = $("#referralAdminList");
    const status = $("#referralAdminStatus");
    if (!holder) return;
    try {
      const query = encodeURIComponent($("#referralSearch")?.value.trim() || "");
      const data = await request(`/members/referrals?query=${query}`);
      holder.innerHTML = (data.items || []).map((item) => `<div><span><strong>${escapeHtml(item.referrer_email)} 邀请 ${escapeHtml(item.referred_email)}</strong><small>${escapeHtml(item.referral_code)}｜邀请人 +${escapeHtml(item.referrer_points)}｜新会员 +${escapeHtml(item.referred_points)}｜${escapeHtml(String(item.created_at || "").slice(0, 16))}</small></span><small>${escapeHtml(item.status || "awarded")}</small></div>`).join("") || "<div><span>暂无邀请注册记录。</span></div>";
      if (status) status.textContent = "已读取";
    } catch (error) {
      if (status) status.textContent = memberError(error);
    }
  }

  function selectedIds() {
    return Array.from(document.querySelectorAll("[data-admin-news-check]:checked"))
      .map((item) => item.value);
  }

  function selectedEventIds() {
    return Array.from(document.querySelectorAll("[data-admin-event-check]:checked"))
      .map((item) => item.value);
  }

  function calendarItemChecks() {
    return Array.from(document.querySelectorAll("[data-admin-news-check]"));
  }

  function calendarEventChecks() {
    return Array.from(document.querySelectorAll("[data-admin-event-check]"));
  }

  function updateCalendarSelectAllState() {
    const selectAll = $("#adminCalendarSelectAll");
    if (!selectAll) return;
    const checks = calendarItemChecks();
    const checkedCount = checks.filter((item) => item.checked).length;
    selectAll.checked = checks.length > 0 && checkedCount === checks.length;
    selectAll.indeterminate = checkedCount > 0 && checkedCount < checks.length;
    selectAll.disabled = checks.length === 0;
  }

  function setCalendarSelection(checked) {
    calendarItemChecks().forEach((item) => {
      item.checked = checked;
    });
    updateCalendarSelectAllState();
  }

  function updateCalendarEventSelectAllState() {
    const selectAll = $("#adminCalendarEventSelectAll");
    if (!selectAll) return;
    const checks = calendarEventChecks();
    const checkedCount = checks.filter((item) => item.checked).length;
    selectAll.checked = checks.length > 0 && checkedCount === checks.length;
    selectAll.indeterminate = checkedCount > 0 && checkedCount < checks.length;
    selectAll.disabled = checks.length === 0;
  }

  function setCalendarEventSelection(checked) {
    calendarEventChecks().forEach((item) => {
      item.checked = checked;
    });
    updateCalendarEventSelectAllState();
  }

  function collectFilters() {
    const params = new URLSearchParams({ date: getDateValue() });
    const status = $("#adminCalendarStatusFilter")?.value;
    const source = $("#adminCalendarSourceFilter")?.value;
    const query = $("#adminCalendarQuery")?.value.trim();
    if (status) params.set("status", status);
    if (source) params.set("source_name", source);
    if (query) params.set("q", query);
    params.set("item_kind", "news");
    return params.toString();
  }

  function eventFilters() {
    const params = new URLSearchParams({ date: getDateValue() });
    const status = $("#adminCalendarEventStatusFilter")?.value;
    const query = $("#adminCalendarEventQuery")?.value.trim();
    if (status) params.set("status", status);
    if (query) params.set("q", query);
    params.set("item_kind", "event");
    return params.toString();
  }

  async function loadItems() {
    setStatus("读取中");
    try {
      const data = await request(`/calendar/news?${collectFilters()}`);
      latestItems = data.items || [];
      renderSourceOptions(latestItems);
      renderItems(latestItems);
      setStatus(`${data.count} 条`);
    } catch (error) {
      setStatus("读取失败");
      $("#adminCalendarList").innerHTML = `<div class="loading-line">${escapeHtml(error.message)}</div>`;
    }
  }

  async function loadEvents() {
    const list = $("#adminCalendarEventList");
    if (!list) return;
    setEventStatus("读取中");
    try {
      const data = await request(`/calendar/news?${eventFilters()}`);
      latestEvents = data.items || [];
      renderEventItems(latestEvents);
      setEventStatus(`${data.count} 条`);
    } catch (error) {
      setEventStatus("读取失败");
      list.innerHTML = `<div class="loading-line">${escapeHtml(error.message)}</div>`;
    }
  }

  function numberValue(selector, fallback) {
    const value = Number($(selector)?.value);
    return Number.isFinite(value) ? value : fallback;
  }

  function setSettingsStatus(text) {
    const node = $("#adminSettingsStatus");
    if (node) node.textContent = text;
  }

  function setAgentStatus(text) {
    const node = $("#adminAgentStatus");
    if (node) node.textContent = text;
  }

  function setAIContentStatus(text) {
    const node = $("#adminAIContentStatus");
    if (node) node.textContent = text;
  }

  function setNoticeStatus(text) {
    const node = $("#adminNoticeStatus");
    if (node) node.textContent = text;
  }

  async function loadNotices() {
    const list = $("#adminNoticeList");
    if (!list) return;
    setNoticeStatus("读取中");
    try {
      const data = await request("/ai-content?module=notice");
      const items = data.items || [];
      setNoticeStatus(`${data.count || 0} 条`);
      list.innerHTML = items.length ? items.map((item) => `
        <article class="notice-admin-item" data-notice-id="${escapeHtml(item.id)}">
          <div class="notice-admin-edit">
            <input data-notice-field="title" type="text" value="${escapeHtml(item.title)}" />
            <input data-notice-field="summary" type="text" value="${escapeHtml(item.summary)}" placeholder="简短摘要" />
            <textarea data-notice-field="body" rows="4">${escapeHtml(item.body)}</textarea>
          </div>
          <div class="notice-admin-meta"><span class="admin-status ${escapeHtml(item.status)}">${escapeHtml(statusLabel[item.status] || item.status)}</span><time>更新于 ${escapeHtml(String(item.updated_at || "").replace("T", " ").slice(0, 16))}</time></div>
          <div class="admin-row-actions">
            <button type="button" data-notice-save="${escapeHtml(item.id)}">保存</button>
            <button type="button" data-notice-publish="${escapeHtml(item.id)}">上架</button>
            <button type="button" data-notice-unpublish="${escapeHtml(item.id)}">下架</button>
            <button class="danger-button" type="button" data-notice-delete="${escapeHtml(item.id)}">删除</button>
          </div>
        </article>
      `).join("") : '<div class="loading-line">暂无网站公告。</div>';
    } catch (error) {
      setNoticeStatus("读取失败");
      list.innerHTML = `<div class="loading-line">${escapeHtml(error.message)}</div>`;
    }
  }

  async function createNotice(event) {
    event.preventDefault();
    const title = $("#noticeCreateTitle")?.value.trim() || "";
    const summary = $("#noticeCreateSummary")?.value.trim() || "";
    const body = $("#noticeCreateBody")?.value.trim() || "";
    if (!title || !body) return;
    try {
      await request("/ai-content", { method: "POST", body: JSON.stringify({ module: "notice", title, summary, body, task_name: "site_notice", risk_level: "low" }) });
      $("#noticeCreateForm")?.reset();
      setNoticeStatus("已新建草稿");
      await loadNotices();
    } catch (error) { setNoticeStatus(error.message || "新建失败"); }
  }

  async function updateNotice(id) {
    const item = document.querySelector(`[data-notice-id="${CSS.escape(id)}"]`);
    if (!item) return;
    const field = (name) => item.querySelector(`[data-notice-field="${name}"]`)?.value.trim() || "";
    try {
      await request(`/ai-content/${encodeURIComponent(id)}`, { method: "PATCH", body: JSON.stringify({ title: field("title"), summary: field("summary"), body: field("body") }) });
      setNoticeStatus("已保存");
      await loadNotices();
    } catch (error) { setNoticeStatus(error.message || "保存失败"); }
  }

  async function noticeAction(action, id) {
    if (action === "delete" && !window.confirm("确认删除这条网站公告吗？")) return;
    const path = action === "delete" ? "/ai-content/delete" : action === "publish" ? "/ai-content/publish" : "/ai-content/unpublish";
    try {
      await request(path, { method: "POST", body: JSON.stringify({ ids: [id] }) });
      setNoticeStatus(action === "publish" ? "已上架" : action === "unpublish" ? "已下架" : "已删除");
      await loadNotices();
    } catch (error) { setNoticeStatus(error.message || "操作失败"); }
  }

  function setTaskPromptStatus(text) {
    const node = $("#adminTaskPromptStatus");
    if (node) node.textContent = text;
  }

  function setSchedulerStatus(text) {
    const node = $("#adminSchedulerStatus");
    if (node) node.textContent = text;
  }

  function fixedSourceId() {
    return `fixed-${Date.now()}-${Math.random().toString(16).slice(2, 8)}`;
  }

  function readFixedPageSources() {
    return Array.from(document.querySelectorAll("[data-fixed-page-source]")).map((card) => ({
      id: card.dataset.fixedSourceId || fixedSourceId(),
      name: card.querySelector("[data-fixed-field='name']")?.value.trim() || "指定网页来源",
      url: card.querySelector("[data-fixed-field='url']")?.value.trim() || "",
      page_type: card.querySelector("[data-fixed-field='page_type']")?.value || "list",
      source_quality: card.querySelector("[data-fixed-field='source_quality']")?.value || "professional",
      enabled: Boolean(card.querySelector("[data-fixed-field='enabled']")?.checked),
      max_items: Number(card.querySelector("[data-fixed-field='max_items']")?.value) || 5,
      note: card.querySelector("[data-fixed-field='note']")?.value.trim() || ""
    })).filter((source) => source.url);
  }

  function renderFixedPageSources(sources = []) {
    const list = $("#fixedPageSourceList");
    if (!list) return;
    const summary = $("#fixedPageSourceSummary");
    if (summary) summary.textContent = `${sources.length} 个来源`;
    if (!sources.length) {
      list.innerHTML = '<div class="loading-line">暂无指定网页来源。点击“新增指定网页来源”后填写栏目页、专题页、公告列表页或单篇文章 URL。</div>';
      return;
    }
    list.innerHTML = sources.map((source) => `
      <article class="fixed-source-card" data-fixed-page-source data-fixed-source-id="${escapeHtml(source.id || fixedSourceId())}">
        <div class="fixed-source-head">
          <label class="check-row"><input data-fixed-field="enabled" type="checkbox" ${source.enabled !== false ? "checked" : ""} /> 启用</label>
          <button class="danger-button" type="button" data-remove-fixed-source>删除</button>
        </div>
        <div class="admin-settings-grid compact-grid">
          <label>
            来源名称
            <input data-fixed-field="name" type="text" value="${escapeHtml(source.name || "")}" placeholder="例如：央行公开市场业务公告" />
          </label>
          <label>
            指定 URL
            <input data-fixed-field="url" type="text" value="${escapeHtml(source.url || "")}" placeholder="https://example.com/column/news.html" />
          </label>
        </div>
        <div class="admin-settings-grid">
          <label>
            页面类型
            <select data-fixed-field="page_type">
              <option value="list" ${(source.page_type || "list") === "list" ? "selected" : ""}>列表页</option>
              <option value="article" ${source.page_type === "article" ? "selected" : ""}>单篇页</option>
            </select>
          </label>
          <label>
            来源质量
            <select data-fixed-field="source_quality">
              <option value="official" ${source.source_quality === "official" ? "selected" : ""}>官方来源</option>
              <option value="professional" ${(source.source_quality || "professional") === "professional" ? "selected" : ""}>专业媒体</option>
              <option value="aggregated" ${source.source_quality === "aggregated" ? "selected" : ""}>聚合来源</option>
              <option value="unverified" ${source.source_quality === "unverified" ? "selected" : ""}>待核验</option>
            </select>
          </label>
          <label>
            最大抓取条数
            <input data-fixed-field="max_items" type="number" min="1" max="20" value="${escapeHtml(source.max_items || 5)}" />
          </label>
          <label>
            备注
            <input data-fixed-field="note" type="text" value="${escapeHtml(source.note || "")}" placeholder="采集说明，可选" />
          </label>
        </div>
      </article>
    `).join("");
  }

  function addFixedPageSource() {
    const sources = readFixedPageSources();
    sources.push({
      id: fixedSourceId(),
      name: "指定网页来源",
      url: "",
      page_type: "list",
      source_quality: "professional",
      enabled: true,
      max_items: 5,
      note: ""
    });
    renderFixedPageSources(sources);
  }

  function displayCalendarSource(sourceName) {
    const source = String(sourceName || "").trim();
    const normalized = source.toLowerCase().replace(/_/g, "-");
    if (!source || normalized.includes("picoclaw") || normalized.includes("openclaw") || normalized === "agent" || normalized.startsWith("agent ") || normalized.endsWith("-search")) {
      return "智能体来源";
    }
    const agentInternalSources = new Set([
      "agent",
      "agent 智能体补充",
      "agent 输出池",
      "baidu-search",
      "duckduckgo-search",
      "news-search",
      "web-search",
      "calendar-search",
      "announcement-search",
      "exchange-search",
      "picoclaw",
      "picoclaw api bridge",
      "picoclaw-api-bridge",
      "openclaw"
    ]);
    if (!source || agentInternalSources.has(normalized) || normalized.includes("picoclaw") || normalized.startsWith("agent ")) {
      return "智能体来源";
    }
    if (normalized.endsWith("-search") && !["tavily-search", "baidu-ai-search"].includes(normalized)) {
      return "智能体来源";
    }
    return source;
  }

  function readSettingsForm() {
    const collectionQuery = $("#settingCollectionQuery")?.value.trim() || "{date} A股 财经新闻 宏观政策 交易所公告 股市 收盘分析 重要事项";
    return {
      tavily_enabled: Boolean($("#settingTavilyEnabled")?.checked),
      baidu_enabled: Boolean($("#settingBaiduEnabled")?.checked),
      agent_enabled: Boolean($("#settingAgentEnabled")?.checked),
      fixed_page_sources_enabled: Boolean($("#settingFixedPagesEnabled")?.checked),
      fixed_page_sources: readFixedPageSources(),
      collection_query_template: collectionQuery,
      tavily_query_template: collectionQuery,
      baidu_query_template: `搜索${collectionQuery}，返回重要新闻来源`,
      agent_query_template: $("#settingAgentQuery")?.value.trim() || "{date} A股 财经日历 宏观数据 政策 交易所公告 公司新闻 市场要闻",
      dedupe_enabled: Boolean($("#settingDedupeEnabled")?.checked),
      dedupe_strategy: $("#settingDedupeStrategy")?.value || "url_or_title",
      max_results_per_source: numberValue("#settingMaxResults", 8),
      auto_review_limit: numberValue("#settingAutoLimit", 6),
      min_importance: numberValue("#settingMinImportance", 3),
      min_source_quality: $("#settingMinSourceQuality")?.value || "aggregated",
      min_title_length: numberValue("#settingMinTitleLength", 8),
      require_source_url: Boolean($("#settingRequireUrl")?.checked)
    };
  }

  function renderSettings(settings) {
    if ($("#settingTavilyEnabled")) $("#settingTavilyEnabled").checked = Boolean(settings.tavily_enabled);
    if ($("#settingBaiduEnabled")) $("#settingBaiduEnabled").checked = Boolean(settings.baidu_enabled);
    if ($("#settingAgentEnabled")) $("#settingAgentEnabled").checked = Boolean(settings.agent_enabled);
    if ($("#settingFixedPagesEnabled")) $("#settingFixedPagesEnabled").checked = Boolean(settings.fixed_page_sources_enabled);
    renderFixedPageSources(settings.fixed_page_sources || []);
    if ($("#settingCollectionQuery")) {
      $("#settingCollectionQuery").value = settings.collection_query_template || settings.tavily_query_template || "";
    }
    if ($("#settingAgentQuery")) {
      $("#settingAgentQuery").value = settings.agent_query_template || "{date} A股 财经日历 宏观数据 政策 交易所公告 公司新闻 市场要闻";
    }
    if ($("#settingDedupeEnabled")) $("#settingDedupeEnabled").checked = settings.dedupe_enabled !== false;
    if ($("#settingDedupeStrategy")) $("#settingDedupeStrategy").value = settings.dedupe_strategy || "url_or_title";
    if ($("#settingMaxResults")) $("#settingMaxResults").value = settings.max_results_per_source || 8;
    if ($("#settingAutoLimit")) $("#settingAutoLimit").value = settings.auto_review_limit || 6;
    if ($("#settingMinImportance")) $("#settingMinImportance").value = settings.min_importance || 3;
    if ($("#settingMinSourceQuality")) $("#settingMinSourceQuality").value = settings.min_source_quality || "aggregated";
    if ($("#settingMinTitleLength")) $("#settingMinTitleLength").value = settings.min_title_length || 8;
    if ($("#settingRequireUrl")) $("#settingRequireUrl").checked = Boolean(settings.require_source_url);
  }

  async function loadSettings() {
    if (!$("#collectionSettings")) return;
    setSettingsStatus("读取中");
    try {
      const settings = await request("/calendar/settings");
      renderSettings(settings);
      setSettingsStatus("已读取");
    } catch (error) {
      setSettingsStatus("读取失败");
    }
  }

  async function saveSettings() {
    setSettingsStatus("保存中");
    try {
      const settings = await request("/calendar/settings", {
        method: "PUT",
        body: JSON.stringify(readSettingsForm())
      });
      renderSettings(settings);
      setSettingsStatus("已保存");
    } catch (error) {
      setSettingsStatus("保存失败");
    }
  }

  function renderSchedulerStatus(status) {
    const info = $("#adminSchedulerInfo");
    if (!info) return;
    const schedule = status.schedule || {};
    const lastStatus = status.last_error
      ? `最近错误：${status.last_error}`
      : status.last_success
      ? `最近成功：${status.last_success}`
      : "最近状态：尚未执行";
    info.innerHTML = `
      <span>早采：${escapeHtml(schedule.morning_collect || "--")}</span>
      <span>午补：${escapeHtml(schedule.midday_collect || "--")}</span>
      <span>次日预览：${escapeHtml(schedule.evening_preview || "--")}</span>
      <span>${escapeHtml(lastStatus)}</span>
    `;
    const toggle = $("#adminCalendarSchedulerEnabled");
    if (toggle) toggle.checked = Boolean(status.enabled);
    setSchedulerStatus(status.running ? "运行中" : status.enabled ? "已启用" : "未启用");
  }

  async function loadSchedulerStatus() {
    if (!$("#adminSchedulerInfo")) return;
    setSchedulerStatus("读取中");
    try {
      const status = await request("/calendar/scheduler/status");
      renderSchedulerStatus(status);
    } catch (error) {
      setSchedulerStatus("读取失败");
    }
  }

  async function runSchedulerJob(job) {
    setSchedulerStatus("执行中");
    try {
      const status = await request(`/calendar/scheduler/run?job=${encodeURIComponent(job)}`, { method: "POST" });
      renderSchedulerStatus(status);
      await loadItems();
      await loadEvents();
    } catch (error) {
      setSchedulerStatus("执行失败");
    }
  }

  async function updateCalendarSchedulerEnabled(enabled) {
    setSchedulerStatus("保存中");
    try {
      const status = await request("/calendar/scheduler/settings", {
        method: "PUT",
        body: JSON.stringify({ enabled })
      });
      renderSchedulerStatus(status);
    } catch (error) {
      setSchedulerStatus("保存失败");
      await loadSchedulerStatus();
    }
  }

  function readAgentSettingsForm() {
    return {
      enabled: Boolean($("#agentEnabled")?.checked),
      provider: $("#agentProvider")?.value || "http_task",
      protocol: $("#agentProtocol")?.value || "json_http",
      endpoint: $("#agentEndpoint")?.value.trim() || "",
      command: $("#agentCommand")?.value.trim() || "",
      model: $("#agentModel")?.value.trim() || "",
      api_key: $("#agentApiKey")?.value.trim() || "",
      timeout_seconds: numberValue("#agentTimeout", 90),
      calendar_collect_task: $("#agentCalendarCollectTask")?.value.trim() || "calendar_news_collect",
      calendar_summary_task: $("#agentCalendarSummaryTask")?.value.trim() || "calendar_summary_generate",
      market_analysis_task: $("#agentMarketTask")?.value.trim() || "market_analysis",
      stock_analysis_task: "stock_report_v3_generate",
      question_answer_task: $("#agentQuestionTask")?.value.trim() || "financial_question_answer",
      stock_screening_task: $("#agentScreeningTask")?.value.trim() || "stock_screening"
    };

    // Legacy settings form retained below for source compatibility.
    return {
      enabled: Boolean($("#agentEnabled")?.checked),
      provider: $("#agentProvider")?.value || "openclaw",
      endpoint: $("#agentEndpoint")?.value.trim() || "",
      api_key: $("#agentApiKey")?.value.trim() || "",
      timeout_seconds: numberValue("#agentTimeout", 90),
      calendar_collect_task: $("#agentCalendarCollectTask")?.value.trim() || "calendar_news_collect",
      calendar_summary_task: $("#agentCalendarSummaryTask")?.value.trim() || "calendar_summary_generate",
      market_analysis_task: $("#agentMarketTask")?.value.trim() || "market_analysis",
      stock_analysis_task: "stock_report_v3_generate",
      question_answer_task: $("#agentQuestionTask")?.value.trim() || "financial_question_answer",
      stock_screening_task: $("#agentScreeningTask")?.value.trim() || "stock_screening"
    };
  }

  function renderAgentSettings(settings) {
    if ($("#agentProtocol")) $("#agentProtocol").value = settings.protocol || "json_http";
    if ($("#agentCommand")) $("#agentCommand").value = settings.command || "";
    if ($("#agentModel")) $("#agentModel").value = settings.model || "";
    if ($("#agentEnabled")) $("#agentEnabled").checked = Boolean(settings.enabled);
    if ($("#agentProvider")) $("#agentProvider").value = settings.provider || "openclaw";
    if ($("#agentEndpoint")) $("#agentEndpoint").value = settings.endpoint || "";
    if ($("#agentApiKey")) $("#agentApiKey").value = settings.api_key || "";
    if ($("#agentTimeout")) $("#agentTimeout").value = settings.timeout_seconds || 90;
    if ($("#agentCalendarCollectTask")) $("#agentCalendarCollectTask").value = settings.calendar_collect_task || "calendar_news_collect";
    if ($("#agentCalendarSummaryTask")) $("#agentCalendarSummaryTask").value = settings.calendar_summary_task || "calendar_summary_generate";
    if ($("#agentMarketTask")) $("#agentMarketTask").value = settings.market_analysis_task || "market_analysis";
    if ($("#agentStockTask")) $("#agentStockTask").value = "stock_report_v3_generate";
    if ($("#agentQuestionTask")) $("#agentQuestionTask").value = settings.question_answer_task || "financial_question_answer";
    if ($("#agentScreeningTask")) $("#agentScreeningTask").value = settings.stock_screening_task || "stock_screening";
    updateAgentProviderHint();
  }

  function updateAgentProviderHint() {
    const selected = $("#agentProvider")?.value || "http_task";
    const endpointField = $("#agentEndpoint");
    const hintField = $("#agentProviderHint");
    const genericHints = {
      http_task: ["http://127.0.0.1:8765/task", "通用 HTTP 任务接口：接收 task、input、instructions、tools 和 output_schema。现有 Bridge 可直接使用。"],
      hermes_local: ["", "本机 Hermes：在 Command 填写 hermes 或完整命令路径。接口地址可留空。"],
      picoclaw_gateway: ["ws://127.0.0.1:18790/pico", "PicoClaw Gateway：使用 WebSocket 协议，需确保 Gateway 已启用对应通道。"],
      openai_compatible: ["https://host/v1/chat/completions", "OpenAI 兼容接口：填写 Chat Completions 地址、API Key，必要时填写模型名称。"],
      mock: ["", "本地演示模式：不访问外部智能体，仅用于界面和流程验证。"]
    };
    const generic = genericHints[selected] || genericHints.http_task;
    if (endpointField) endpointField.placeholder = generic[0];
    if (hintField) hintField.textContent = generic[1];
    const protocol = $("#agentProtocol");
    const protocolByProvider = {
      http_task: "json_http", hermes_local: "command", picoclaw_gateway: "websocket",
      openai_compatible: "openai_chat", mock: "local"
    };
    if (protocol && protocolByProvider[selected]) protocol.value = protocolByProvider[selected];
    return;

    const provider = $("#agentProvider")?.value || "openclaw";
    const endpoint = $("#agentEndpoint");
    const hint = $("#agentProviderHint");
    const hints = {
      picoclaw_bridge: {
        placeholder: "http://你的机器:8765/task",
        text: "HTTP Task API 使用 HTTP POST /task，适用于通用智能体任务服务。"
      },
      picoclaw: {
        placeholder: "ws://你的机器:18790/pico",
        text: "PicoClaw Gateway WebSocket 直接连接 Pico Channel，需要 Gateway 开启 pico 通道；若不稳定，建议改用 API Bridge。"
      },
      openclaw: {
        placeholder: "http://127.0.0.1:9000/run",
        text: "OpenClaw/HTTP Agent 需要提供可接收 task/input/output_schema 的任务执行 HTTP 地址。"
      }
    };
    const item = hints[provider] || {
      placeholder: "http://127.0.0.1:9000/run",
      text: "Dify/Coze/自定义 HTTP API 需要提供任务执行地址，后续可按各平台协议增加专用适配器。"
    };
    if (endpoint) endpoint.placeholder = item.placeholder;
    if (hint) hint.textContent = item.text;
  }

  async function loadAgentSettings() {
    if (!$("#agentSettings")) return;
    setAgentStatus("读取中");
    try {
      const settings = await request("/agent/settings");
      renderAgentSettings(settings);
      setAgentStatus("已读取");
    } catch (error) {
      setAgentStatus("读取失败");
    }
  }

  async function saveAgentSettings() {
    setAgentStatus("保存中");
    try {
      const settings = await request("/agent/settings", {
        method: "PUT",
        body: JSON.stringify(readAgentSettingsForm())
      });
      renderAgentSettings(settings);
      setAgentStatus("已保存");
    } catch (error) {
      setAgentStatus("保存失败");
    }
  }

  async function checkAgentStatus() {
    setAgentStatus("检查中");
    try {
      const result = await request("/agent/status");
      setAgentStatus(result.ok ? "连接正常" : result.message || "连接失败");
    } catch (error) {
      setAgentStatus("检查失败");
    }
  }

  function renderTaskPrompts(items) {
    const list = $("#agentTaskPromptList");
    if (!list) return;
    const filter = $("#taskPromptFilter")?.value || "";
    const visibleItems = filter ? items.filter((item) => item.module === filter) : items;
    if (!visibleItems.length) {
      list.innerHTML = '<div class="loading-line">暂无任务 Prompt 配置。</div>';
      return;
    }
    list.innerHTML = visibleItems.map((item) => {
      const index = latestTaskPrompts.findIndex((entry) => entry.module === item.module);
      const taskType = item.module === "calendar_event_extract" ? "事件提炼" : "任务配置";
      return `
      <article class="agent-task-card ${item.module === "calendar_event_extract" ? "featured-task-card" : ""}" data-task-prompt-index="${index}">
        <div class="agent-task-card-head">
          <div>
            <strong>${escapeHtml(item.label || item.module)}</strong>
            <span>${escapeHtml(item.module || "")} · ${escapeHtml(taskType)}</span>
          </div>
          <label class="check-row">
            <input data-task-field="enabled" type="checkbox" ${item.enabled === false ? "" : "checked"} />
            启用
          </label>
        </div>
        <div class="agent-task-grid">
          <label>
            任务名
            <input data-task-field="task_name" type="text" value="${escapeHtml(item.task_name || "")}" />
          </label>
          <label>
            允许调用的智能体技能/工具
            <input data-task-field="tools" type="text" value="${escapeHtml((item.tools || []).join(", "))}" placeholder="建议优先使用；可留空，由智能体自行选择" />
          </label>
          <label>
            输出用途
            <input data-task-field="output_usage" type="text" value="${escapeHtml(item.output_usage || "")}" />
          </label>
        </div>
        <label>
          Prompt / instructions
          <textarea data-task-field="prompt" ${item.module === "stock" ? 'placeholder="必须包含 {{stock_name}} 和 {{stock_code}}"' : ""}>${escapeHtml(item.prompt || "")}</textarea>
        </label>
      </article>
    `;
    }).join("");
  }

  async function loadTaskPrompts() {
    if (!$("#agentTaskPrompts")) return;
    setTaskPromptStatus("读取中");
    try {
      const data = await request("/agent/task-prompts");
      latestTaskPrompts = data.items || [];
      renderTaskPrompts(latestTaskPrompts);
      setTaskPromptStatus(`${data.count || latestTaskPrompts.length} 项`);
    } catch (error) {
      setTaskPromptStatus("读取失败");
      const list = $("#agentTaskPromptList");
      if (list) list.innerHTML = `<div class="loading-line">${escapeHtml(error.message)}</div>`;
    }
  }

  function readTaskPromptCards() {
    return Array.from(document.querySelectorAll("[data-task-prompt-index]")).map((card) => {
      const index = Number(card.dataset.taskPromptIndex);
      const original = latestTaskPrompts[index] || {};
      const field = (name) => card.querySelector(`[data-task-field="${name}"]`);
      const toolsValue = field("tools")?.value || "";
      return {
        module: original.module || "",
        label: original.label || original.module || "",
        task_name: field("task_name")?.value.trim() || original.task_name || "",
        tools: toolsValue.split(/[,，\n]/).map((item) => item.trim()).filter(Boolean),
        prompt: field("prompt")?.value.trim() || "",
        output_usage: field("output_usage")?.value.trim() || "",
        enabled: Boolean(field("enabled")?.checked)
      };
    });
  }

  async function saveTaskPrompts() {
    setTaskPromptStatus("保存中");
    try {
      const data = await request("/agent/task-prompts", {
        method: "PUT",
        body: JSON.stringify({
          count: latestTaskPrompts.length,
          items: readTaskPromptCards()
        })
      });
      latestTaskPrompts = data.items || [];
      renderTaskPrompts(latestTaskPrompts);
      setTaskPromptStatus("已保存");
    } catch (error) {
      setTaskPromptStatus(error.message || "保存失败");
    }
  }

  function setStockMastersStatus(text) {
    const node = $("#stockMastersStatus");
    if (node) node.textContent = text;
  }

  function stockMasterCard(item = {}, isNew = false) {
    const masterId = String(item.master_id || "");
    return `
      <article class="stock-master-card" data-stock-master-index="${escapeHtml(masterId)}" data-new-master="${isNew ? "true" : "false"}">
        <div class="stock-master-card-head">
          <div><strong>${escapeHtml(item.display_name || "新增大师")}</strong><span>${escapeHtml(masterId || "待填写 master_id")}</span></div>
          <label class="check-row"><input data-master-field="enabled" type="checkbox" ${item.enabled === false ? "" : "checked"} /> 启用前台选择</label>
        </div>
        <div class="admin-settings-grid compact-grid">
          <label>大师 ID<input data-master-field="master_id" type="text" value="${escapeHtml(masterId)}" placeholder="例如 buffett" ${isNew ? "" : "readonly"} /></label>
          <label>skill 名称<input data-master-field="skill_name" type="text" value="${escapeHtml(item.skill_name || "")}" placeholder="例如 buffett" /></label>
          <label>显示名称<input data-master-field="display_name" type="text" value="${escapeHtml(item.display_name || "")}" placeholder="例如 巴菲特" /></label>
          <label>排序<input data-master-field="sort_order" type="number" value="${Number(item.sort_order || 0)}" /></label>
        </div>
        <label>投资框架简介<input data-master-field="description" type="text" value="${escapeHtml(item.description || "")}" placeholder="简要说明该大师的分析视角" /></label>
        <label>点评 Prompt / instructions<textarea data-master-field="prompt_profile" placeholder="可选：补充点评重点、表达风格和研究边界">${escapeHtml(item.prompt_profile || "")}</textarea></label>
        ${isNew ? "" : `<div class="admin-actions"><button type="button" class="danger-button" data-master-disable="${escapeHtml(masterId)}">停用该大师</button></div>`}
      </article>`;
  }

  function renderStockMasters(items) {
    const holder = $("#stockMastersList");
    if (!holder) return;
    latestStockMasters = Array.isArray(items) ? items : [];
    holder.innerHTML = latestStockMasters.length ? latestStockMasters.map((item) => stockMasterCard(item)).join("") : '<div class="loading-line">暂无大师配置，请新增。</div>';
  }

  async function loadStockMasters() {
    if (!$("#stockMastersSettings")) return;
    setStockMastersStatus("读取中");
    try {
      const data = await request("/stock-masters");
      renderStockMasters(data.masters || []);
      setStockMastersStatus(`${(data.masters || []).length} 位大师`);
    } catch (error) {
      setStockMastersStatus("读取失败");
      const holder = $("#stockMastersList");
      if (holder) holder.innerHTML = `<div class="loading-line">${escapeHtml(memberError(error))}</div>`;
    }
  }

  function readStockMasterCards() {
    return Array.from(document.querySelectorAll("[data-stock-master-index]")).map((card) => {
      const field = (name) => card.querySelector(`[data-master-field="${name}"]`);
      return {
        master_id: field("master_id")?.value.trim() || "",
        display_name: field("display_name")?.value.trim() || "",
        skill_name: field("skill_name")?.value.trim() || "",
        description: field("description")?.value.trim() || "",
        prompt_profile: field("prompt_profile")?.value.trim() || "",
        enabled: Boolean(field("enabled")?.checked),
        sort_order: Number(field("sort_order")?.value || 0),
        isNew: card.dataset.newMaster === "true"
      };
    });
  }

  async function saveStockMasters() {
    const cards = readStockMasterCards();
    if (!cards.length) return;
    const invalid = cards.find((item) => !/^[a-z0-9_-]+$/.test(item.master_id) || !item.display_name || !item.skill_name);
    if (invalid) {
      setStockMastersStatus("请填写有效 ID、显示名称和 skill");
      return;
    }
    setStockMastersStatus("保存中");
    try {
      for (const item of cards) {
        const path = item.isNew ? "/stock-masters" : `/stock-masters/${encodeURIComponent(item.master_id)}`;
        const payload = { ...item };
        delete payload.isNew;
        await request(path, { method: item.isNew ? "POST" : "PUT", body: JSON.stringify(payload) });
      }
      await loadStockMasters();
      setStockMastersStatus("已保存");
    } catch (error) {
      setStockMastersStatus(`保存失败：${memberError(error)}`);
    }
  }

  async function disableStockMaster(masterId) {
    if (!masterId || !window.confirm("停用后前台将不能新建该大师点评，历史点评仍保留。确定继续吗？")) return;
    setStockMastersStatus("停用中");
    try {
      await request(`/stock-masters/${encodeURIComponent(masterId)}`, { method: "DELETE" });
      await loadStockMasters();
    } catch (error) {
      setStockMastersStatus(`停用失败：${memberError(error)}`);
    }
  }

  function renderSourceOptions(items) {
    const select = $("#adminCalendarSourceFilter");
    if (!select) return;
    const current = select.value;
    const sources = Array.from(new Set([
      "Tavily 新闻搜索",
      "百度 AI 搜索",
      "智能体来源",
      ...items.map((item) => displayCalendarSource(item.source_name)).filter(Boolean)
    ]));
    select.innerHTML = '<option value="">全部来源</option>' + sources.map((source) => (
      `<option value="${escapeHtml(source)}">${escapeHtml(source)}</option>`
    )).join("");
    select.value = sources.includes(current) ? current : "";
  }

  function displayReviewItemSource(item) {
    if (item?.item_kind === "event") {
      return "日历事件";
    }
    if (item?.collection_channel === "agent") {
      return "智能体补充源";
    }
    return displayCalendarSource(item?.source_name);
  }

  function renderItems(items) {
    const list = $("#adminCalendarList");
    if (!list) return;
    if (!items.length) {
      list.innerHTML = '<div class="loading-line">暂无内容。可以先点击“采集原始新闻”，再点击“生成日历事件”。</div>';
      updateCalendarSelectAllState();
      return;
    }

    list.innerHTML = items.map((item) => `
      <article class="admin-news-item" data-admin-news-id="${escapeHtml(item.id)}">
        <label class="admin-check">
          <input type="checkbox" data-admin-news-check value="${escapeHtml(item.id)}" />
        </label>
        <div class="admin-news-edit">
          <input data-field="title" type="text" value="${escapeHtml(item.title)}" />
          <input data-field="source_url" type="text" value="${escapeHtml(item.source_url || "")}" placeholder="新闻链接" />
          <textarea data-field="summary">${escapeHtml(item.summary)}</textarea>
        </div>
        <div class="admin-news-meta">
          <strong>${escapeHtml(displayReviewItemSource(item))}</strong>
          ${item.collection_channel ? `<span>采集通道：${escapeHtml(item.collection_channel === "agent" ? "智能体补充源" : item.collection_channel)}</span>` : ""}
          ${item.evidence_source_name ? `<span>证据来源：${escapeHtml(item.evidence_source_name)}</span>` : ""}
          <span class="admin-status ${escapeHtml(item.status)}">${escapeHtml(statusLabel[item.status] || item.status)}</span>
          <span>${escapeHtml(sourceQualityLabel(item.source_quality))}</span>
          <span>${escapeHtml(item.date)} ${escapeHtml(item.time)}</span>
          <span>${escapeHtml((item.tags || []).join(" / "))}</span>
        </div>
        <div class="admin-row-actions">
          <button type="button" data-admin-save="${escapeHtml(item.id)}" disabled>保存修改</button>
          <button class="danger-button" type="button" data-admin-delete="${escapeHtml(item.id)}">删除</button>
        </div>
      </article>
    `).join("");
    list.querySelectorAll("[data-field]").forEach((field) => { field.dataset.initialValue = field.value; });
    updateCalendarSelectAllState();
  }

  function confidenceLabel(value) {
    return {
      high: "高",
      medium: "中",
      low: "低"
    }[value] || "中";
  }

  function sourceQualityLabel(value) {
    return {
      official: "官方来源",
      professional: "专业媒体",
      aggregated: "搜索/智能体聚合",
      unverified: "待核验来源"
    }[value] || "搜索/智能体聚合";
  }

  function renderEventItems(items) {
    const list = $("#adminCalendarEventList");
    if (!list) return;
    if (!items.length) {
      list.innerHTML = '<div class="loading-line">暂无日历事件。可以先在财经日历新闻管理中采集原始新闻，再点击“生成日历事件”。</div>';
      updateCalendarEventSelectAllState();
      return;
    }

    list.innerHTML = items.map((item) => `
      <article class="admin-news-item admin-event-item" data-admin-event-id="${escapeHtml(item.id)}">
        <label class="admin-check">
          <input type="checkbox" data-admin-event-check value="${escapeHtml(item.id)}" />
        </label>
        <div class="admin-news-edit">
          <div class="event-inline-grid">
            <input data-event-field="time" type="text" value="${escapeHtml(item.time)}" placeholder="时间" />
            <input data-event-field="category" type="text" value="${escapeHtml(item.category || "market")}" placeholder="分类" />
          </div>
          <input data-event-field="title" type="text" value="${escapeHtml(item.title)}" />
          <textarea data-event-field="summary">${escapeHtml(item.summary)}</textarea>
          <input data-event-field="source_url" type="text" value="${escapeHtml(item.source_url || "")}" placeholder="来源链接" />
        </div>
        <div class="admin-news-meta event-score-panel">
          <strong>${escapeHtml(statusLabel[item.status] || item.status)}</strong>
          <label>重要性
            <select data-event-field="importance">
              ${[5, 4, 3, 2, 1].map((level) => `<option value="${level}" ${Number(item.importance) === level ? "selected" : ""}>${level} 星</option>`).join("")}
            </select>
          </label>
          <label>可信度
            <select data-event-field="confidence">
              ${["high", "medium", "low"].map((level) => `<option value="${level}" ${item.confidence === level ? "selected" : ""}>${confidenceLabel(level)}</option>`).join("")}
            </select>
          </label>
          <label>影响
            <select data-event-field="impact">
              ${["positive", "neutral", "negative"].map((impact) => `<option value="${impact}" ${item.impact === impact ? "selected" : ""}>${impact}</option>`).join("")}
            </select>
          </label>
          <label>来源数
            <input data-event-field="source_count" type="number" min="0" value="${escapeHtml(item.source_count ?? 1)}" />
          </label>
          <label>来源质量
            <select data-event-field="source_quality">
              ${["official", "professional", "aggregated", "unverified"].map((quality) => `<option value="${quality}" ${(item.source_quality || "aggregated") === quality ? "selected" : ""}>${sourceQualityLabel(quality)}</option>`).join("")}
            </select>
          </label>
          <span>${escapeHtml(item.source_name || "AI 事件提炼")}</span>
          <span>${escapeHtml((item.tags || []).join(" / "))}</span>
        </div>
        <div class="admin-row-actions">
          <button type="button" data-event-save="${escapeHtml(item.id)}" disabled>保存修改</button>
          <button type="button" data-event-publish="${escapeHtml(item.id)}">上架</button>
          <button type="button" data-event-unpublish="${escapeHtml(item.id)}">下架</button>
          <button class="danger-button" type="button" data-event-delete="${escapeHtml(item.id)}">删除</button>
        </div>
      </article>
    `).join("");
    list.querySelectorAll("[data-event-field]").forEach((field) => { field.dataset.initialValue = field.value; });
    updateCalendarEventSelectAllState();
  }

  function aiContentFilters() {
    const params = new URLSearchParams();
    const module = $("#aiContentModuleFilter")?.value;
    const status = $("#aiContentStatusFilter")?.value;
    if (module) params.set("module", module);
    if (status) params.set("status", status);
    const query = params.toString();
    return query ? `?${query}` : "";
  }

  function selectedAIContentIds() {
    return Array.from(document.querySelectorAll("[data-ai-content-check]:checked"))
      .map((item) => item.value);
  }

  function updateAIContentTargetField() {
    const marketFields = document.querySelectorAll("[data-ai-market-field]");
    const button = $("#adminGenerateAIContent");
    marketFields.forEach((marketField) => {
      marketField.hidden = false;
    });
    if (button) button.textContent = "生成大盘报告";
  }

  function updateAIContentSelectAllState() {
    const selectAll = $("#adminAIContentSelectAll");
    if (!selectAll) return;
    const checks = Array.from(document.querySelectorAll("[data-ai-content-check]"));
    const checkedCount = checks.filter((item) => item.checked).length;
    selectAll.checked = checks.length > 0 && checkedCount === checks.length;
    selectAll.indeterminate = checkedCount > 0 && checkedCount < checks.length;
    selectAll.disabled = checks.length === 0;
  }

  function setAIContentSelection(checked) {
    document.querySelectorAll("[data-ai-content-check]").forEach((item) => {
      item.checked = checked;
    });
    updateAIContentSelectAllState();
  }

  async function loadAIContent() {
    const list = $("#adminAIContentList");
    if (!list) return;
    setAIContentStatus("读取中");
    try {
      const data = await request(`/ai-content${aiContentFilters()}`);
      latestAIContent = data.items || [];
      renderAIContent(latestAIContent);
      setAIContentStatus(`${data.count} 条`);
    } catch (error) {
      setAIContentStatus("读取失败");
      list.innerHTML = `<div class="loading-line">${escapeHtml(error.message)}</div>`;
    }
  }

  function renderAIContent(items) {
    const list = $("#adminAIContentList");
    if (!list) return;
    if (!items.length) {
      list.innerHTML = '<div class="loading-line">暂无大盘报告草稿。可以点击“生成大盘报告”。</div>';
      return;
    }
    list.innerHTML = items.map((item) => `
      <article class="admin-news-item" data-ai-content-id="${escapeHtml(item.id)}">
        <label class="admin-check">
          <input type="checkbox" data-ai-content-check value="${escapeHtml(item.id)}" />
        </label>
        <div class="admin-news-edit">
          <input data-ai-field="title" type="text" value="${escapeHtml(item.title)}" />
          <input data-ai-field="summary" type="text" value="${escapeHtml(item.summary)}" placeholder="前台摘要" />
          <textarea data-ai-field="body">${escapeHtml(item.body)}</textarea>
          <input data-ai-field="compliance_note" type="text" value="${escapeHtml(item.compliance_note || "")}" placeholder="审核备注" />
        </div>
        <div class="admin-news-meta">
          <strong>${escapeHtml(moduleLabel(item.module))}</strong>
          <span class="admin-status ${escapeHtml(item.status)}">${escapeHtml(statusLabel[item.status] || item.status)}</span>
          <span>${escapeHtml(item.task_name || "未指定任务")}</span>
          <span>${escapeHtml(item.target_ref || "无目标")}</span>
          <span>风险：${escapeHtml(item.risk_level || "low")}</span>
        </div>
        <div class="admin-row-actions">
          <button type="button" data-ai-save="${escapeHtml(item.id)}">保存</button>
          <button type="button" data-ai-publish="${escapeHtml(item.id)}">上架</button>
          <button type="button" data-ai-unpublish="${escapeHtml(item.id)}">下架</button>
          <button class="danger-button" type="button" data-ai-delete="${escapeHtml(item.id)}">删除</button>
        </div>
      </article>
    `).join("");
    updateAIContentSelectAllState();
  }

  function moduleLabel(module) {
    return {
      market: "大盘分析",
      calendar: "财经日历",
      question: "财经问答",
      screening: "量化选股"
    }[module] || module || "AI 内容";
  }

  async function generateAIContent() {
    const module = "market";
    const button = $("#adminGenerateAIContent");
    if (button) button.disabled = true;
    setAIContentStatus("大盘报告生成中，智能体检索可能需要数分钟");
    try {
      const reportDate = $("#marketReportDate")?.value || todayKey();
      const session = $("#marketReportSession")?.value || "收盘";
      const result = await request("/market/reports/generate", {
        method: "POST",
        body: JSON.stringify({ report_date: reportDate, session, force: true })
      });
      await loadAIContent();
      const generationError = result?.payload?.generation_error;
      setAIContentStatus(generationError ? `生成失败：${generationError}` : "已生成，等待审核");
    } catch (error) {
      setAIContentStatus(`生成失败：${error.message || "请求异常"}`);
    } finally {
      if (button) button.disabled = false;
    }
  }

  async function loadMarketSchedulerStatus() {
    const container = $("#adminMarketSchedulerInfo");
    if (!container) return;
    try {
      const status = await request("/market/scheduler/status");
      const schedule = status.schedule || {};
      const toggle = $("#marketSchedulerEnabled");
      if (toggle) toggle.checked = Boolean(status.enabled);
      container.innerHTML = [
        `<span>&#33258;&#21160;&#23450;&#26102;&#65306;${status.enabled ? "&#24050;&#21551;&#29992;" : "&#24050;&#20572;&#29992;"}</span>`,
        `<span>早盘：${escapeHtml(schedule.morning || "--")}</span>`,
        `<span>午间：${escapeHtml(schedule.midday || "--")}</span>`,
        `<span>收盘：${escapeHtml(schedule.close || "--")}</span>`,
        `<span>${escapeHtml(status.last_success || "暂无成功记录")}</span>`
      ].join("");
    } catch (error) {
      container.innerHTML = "";
    }
  }

  async function loadStockJobs() {
    const list = $("#adminStockJobsList");
    const badge = $("#adminStockJobsStatus");
    if (!list) return;
    try {
      const status = $("#adminStockJobStatusFilter")?.value || "";
      const data = await request(`/stock-jobs${status ? `?status=${encodeURIComponent(status)}` : ""}`);
      const labels = { queued: "排队中", running: "分析中", completed: "已完成", needs_review: "需复核", failed: "失败" };
      const items = data.items || [];
      list.innerHTML = items.map((item) => {
        const completed = item.status === "completed";
        const note = item.error || (completed ? "报告已生成，可查看" : item.status === "running" ? "智能体分析中" : item.status === "queued" ? "等待分析" : "--");
        const retryAction = ["needs_review", "failed"].includes(item.status) ? `<button type="button" data-stock-job-retry="${escapeHtml(item.job_id)}">重试</button>` : "";
        const dataStatus = `${item.data_source || "--"}${item.a_data_fallback_enabled ? " + a-stock-data" : ""}`;
        const progressText = item.progress ? `${item.progress.percent ?? 0}% ${item.progress.message || item.progress.stage || "处理中"}` : "";
        const personalStatus = item.personalization_status === "completed" ? "复评完成" : item.personalization_status === "queued" || item.personalization_status === "running" ? "复评处理中" : "基础报告";
        return `<tr><td><strong>${escapeHtml(item.stock_name || item.stock_code || "--")}</strong><small>${escapeHtml(item.stock_code || "--")}</small></td><td>${escapeHtml(item.user || "--")}</td><td><span class="stock-job-status stock-job-status-${escapeHtml(item.status)}">${escapeHtml(labels[item.status] || item.status || "--")}</span></td><td>${escapeHtml(dataStatus)}<small>${escapeHtml(personalStatus)}</small>${progressText ? `<small class="stock-job-progress-text">${escapeHtml(progressText)}</small>` : ""}</td><td><time>${escapeHtml(String(item.created_at || "--").replace("T", " ").slice(0, 16))}</time></td><td><time>${escapeHtml(String(item.updated_at || "--").replace("T", " ").slice(0, 16))}</time></td><td class="stock-job-error" title="${escapeHtml(note)}">${escapeHtml(note)}</td><td><div class="stock-job-actions"><button type="button" data-stock-job-detail="${escapeHtml(item.job_id)}">查看</button>${retryAction}<button class="stock-job-delete" type="button" data-stock-job-delete="${escapeHtml(item.job_id)}">删除</button></div></td></tr>`;
      }).join("") || '<tr><td colspan="8" class="stock-job-empty">暂无符合条件的个股请求。</td></tr>';
      if (badge) { const completedCount = items.filter((item) => item.status === "completed").length; badge.textContent = `共 ${data.count || 0} 条，已生成 ${completedCount} 条`; }
      list.querySelectorAll("[data-stock-job-detail]").forEach((button) => button.addEventListener("click", () => {
        window.open(`./admin-stock-report.html?job_id=${encodeURIComponent(button.dataset.stockJobDetail)}`, "_blank", "noopener");
      }));
      list.querySelectorAll("[data-stock-job-retry]").forEach((button) => button.addEventListener("click", async () => {
        await request(`/stock-jobs/${encodeURIComponent(button.dataset.stockJobRetry)}/retry`, { method: "POST" });
        await loadStockJobs();
      }));
      list.querySelectorAll("[data-stock-job-delete]").forEach((button) => button.addEventListener("click", async () => {
        await request(`/stock-jobs/${encodeURIComponent(button.dataset.stockJobDelete)}`, { method: "DELETE" });
        await loadStockJobs();
      }));
    } catch (error) { if (badge) badge.textContent = "读取失败"; list.innerHTML = `<tr><td colspan="6" class="stock-job-empty">${escapeHtml(memberError(error))}</td></tr>`; }
  }

  function ensureMarketSchedulerToggle() {
    if ($("#marketSchedulerEnabled")) return;
    const actions = $("#adminReloadMarketScheduler")?.parentElement;
    if (!actions) return;
    const label = document.createElement("label");
    label.className = "check-row";
    label.innerHTML = '<input id="marketSchedulerEnabled" type="checkbox" /> &#21551;&#29992;&#33258;&#21160;&#23450;&#26102;&#29983;&#25104;';
    actions.prepend(label);
  }

  async function updateMarketSchedulerEnabled(enabled) {
    const toggle = $("#marketSchedulerEnabled");
    if (toggle) toggle.disabled = true;
    try {
      await request("/market/scheduler/settings", {
        method: "PUT",
        body: JSON.stringify({ enabled })
      });
      await loadMarketSchedulerStatus();
    } catch (error) {
      if (toggle) toggle.checked = !enabled;
      setAIContentStatus(`Scheduler setting failed: ${error.message || "request error"}`);
    } finally {
      if (toggle) toggle.disabled = false;
    }
  }

  async function runMarketScheduler(session) {
    setAIContentStatus(`${session}报告生成中`);
    await request(`/market/scheduler/run?session=${encodeURIComponent(session)}`, { method: "POST" });
    await loadMarketSchedulerStatus();
    await loadAIContent();
  }

  function renderMarketChartSettings(settings) {
    if ($("#marketChartProvider")) $("#marketChartProvider").value = settings.provider || "eastmoney";
    if ($("#stockResearchProvider")) $("#stockResearchProvider").value = settings.stock_research_provider || "tushare";
    if ($("#stockMcpSource")) $("#stockMcpSource").value = settings.mcp_source || "investoday";
    if ($("#stockADataFallbackEnabled")) $("#stockADataFallbackEnabled").checked = settings.stock_a_data_fallback_enabled !== false;
    if ($("#marketChartCacheSeconds")) $("#marketChartCacheSeconds").value = settings.cache_seconds || 300;
    if ($("#marketChartIntradayCacheSeconds")) $("#marketChartIntradayCacheSeconds").value = settings.intraday_cache_seconds || 60;
    if ($("#marketChartTushareToken")) $("#marketChartTushareToken").value = "";
    if ($("#stockPublicFallbackEnabled")) $("#stockPublicFallbackEnabled").checked = settings.stock_public_fallback_enabled !== false;
    const hint = $("#marketChartProviderHint");
    if (hint) {
      hint.textContent = settings.provider === "tushare"
        ? (settings.tushare_configured ? "Tushare Pro Token 已配置。留空保存不会覆盖现有 Token。" : "尚未配置 Tushare Pro Token；切换后图表将无法读取。")
        : (settings.tushare_configured ? "Tushare Pro Token 已配置，可随时切换供应商。" : "默认使用东方财富公开行情；需要时可填写 Token 后切换至 Tushare Pro。 ");
    }
    const modules = $("#stockDataModuleStatus");
    if (modules) modules.innerHTML = Object.entries(settings.stock_data_modules || {}).map(([name, status]) => `<span class="${status === "已配置" ? "available" : "unavailable"}">${escapeHtml(name)} ${escapeHtml(status)}</span>`).join("");
  }

  async function loadMarketChartSettings() {
    const badge = $("#marketChartSettingsStatus");
    if (!badge) return;
    try {
      const settings = await request("/market/chart-settings");
      renderMarketChartSettings(settings);
      badge.textContent = "已加载";
    } catch (error) {
      badge.textContent = "读取失败";
    }
  }

  async function saveMarketChartSettings() {
    const badge = $("#marketChartSettingsStatus");
    if (badge) badge.textContent = "保存中";
    try {
      const settings = await request("/market/chart-settings", {
        method: "PUT",
        body: JSON.stringify({
          provider: $("#marketChartProvider")?.value || "eastmoney",
          stock_research_provider: $("#stockResearchProvider")?.value || "tushare",
          mcp_source: $("#stockMcpSource")?.value || "investoday",
          stock_a_data_fallback_enabled: $("#stockADataFallbackEnabled")?.checked !== false,
          cache_seconds: numberValue("#marketChartCacheSeconds", 300),
          intraday_cache_seconds: numberValue("#marketChartIntradayCacheSeconds", 60),
          tushare_token: $("#marketChartTushareToken")?.value.trim() || null,
          stock_public_fallback_enabled: $("#stockPublicFallbackEnabled")?.checked !== false
        })
      });
      renderMarketChartSettings(settings);
      if (badge) badge.textContent = "已保存";
    } catch (error) {
      if (badge) badge.textContent = "保存失败";
    }
  }

  async function aiContentBulkAction(action, ids) {
    if (!ids.length) {
      setAIContentStatus("请先勾选 AI 内容");
      return;
    }
    if (action === "delete" && !window.confirm(`确认删除选中的 ${ids.length} 条 AI 内容吗？此操作不可恢复。`)) {
      return;
    }
    const path = {
      publish: "/ai-content/publish",
      unpublish: "/ai-content/unpublish",
      delete: "/ai-content/delete"
    }[action];
    if (!path) return;
    const result = await request(path, {
      method: "POST",
      body: JSON.stringify({ ids })
    });
    setAIContentStatus(result.message);
    await loadAIContent();
  }

  async function autoReviewAIContent() {
    setAIContentStatus("自动审核中");
    const module = $("#aiContentModuleFilter")?.value;
    const suffix = module ? `?module=${encodeURIComponent(module)}` : "";
    const result = await request(`/ai-content/auto-review${suffix}`, { method: "POST" });
    setAIContentStatus(result.message);
    await loadAIContent();
  }

  async function saveAIContent(itemId) {
    const row = document.querySelector(`[data-ai-content-id="${CSS.escape(itemId)}"]`);
    if (!row) return;
    const payload = {};
    row.querySelectorAll("[data-ai-field]").forEach((field) => {
      payload[field.dataset.aiField] = field.value.trim();
    });
    await request(`/ai-content/${encodeURIComponent(itemId)}`, {
      method: "PATCH",
      body: JSON.stringify(payload)
    });
    setAIContentStatus("已保存");
    await loadAIContent();
  }

  async function collectNews() {
    setStatus("智能体分析中，通常约 30-90 秒");
    const params = new URLSearchParams({ date: getDateValue() });
    try {
      const data = await request(`/calendar/collect?${params.toString()}`, { method: "POST" });
      // This view intentionally renders the response from this collection run.
      // Historical filters must not hide newly collected agent evidence.
      const sourceFilter = $("#adminCalendarSourceFilter");
      const queryFilter = $("#adminCalendarQuery");
      if (sourceFilter) sourceFilter.value = "";
      if (queryFilter) queryFilter.value = "";
      latestItems = data.items || [];
      renderSourceOptions(latestItems);
      renderItems(latestItems);
      const diagnostics = (data.diagnostics || []).join("；");
      setStatus(diagnostics || (data.count ? `本次采集 ${data.count} 条` : "未找到可展示新闻，请查看智能体诊断"));
    } catch (error) {
      setStatus("采集失败：" + String(error?.message || "智能体服务暂不可用"));
    }
  }

  async function extractCalendarEvents() {
    setStatus("提炼事件中");
    const params = new URLSearchParams({ date: getDateValue() });
    await request(`/calendar/events/extract?${params.toString()}`, { method: "POST" });
    await loadItems();
    await loadEvents();
    activateCalendarTab("events");
  }

  async function autoReview() {
    setEventStatus("自动审核中");
    const params = new URLSearchParams({ date: getDateValue() });
    const result = await request(`/calendar/auto-review?${params.toString()}`, { method: "POST" });
    setEventStatus(result.message);
    await loadEvents();
    activateCalendarTab("events");
  }

  async function generateSummary() {
    setStatus("生成摘要中");
    const params = new URLSearchParams({ date: getDateValue() });
    const result = await request(`/calendar/summary/generate?${params.toString()}`, { method: "POST" });
    setStatus(result?.headline ? "首页摘要已生成" : "摘要已生成");
  }

  async function bulkAction(action, ids) {
    if (!ids.length) {
      setStatus("请先勾选新闻");
      return;
    }
    if (action === "delete" && !window.confirm(`确定删除选中的 ${ids.length} 条内容吗？删除后不会在前台展示，也不会保留在审核池。`)) {
      return;
    }
    const pathByAction = {
      publish: "/calendar/news/publish",
      unpublish: "/calendar/news/unpublish",
      delete: "/calendar/news/delete"
    };
    const path = pathByAction[action] || pathByAction.unpublish;
    const result = await request(path, {
      method: "POST",
      body: JSON.stringify({ ids })
    });
    setStatus(result.message);
    await loadItems();
  }

  async function eventBulkAction(action, ids) {
    if (!ids.length) {
      setEventStatus("请先勾选事件");
      return;
    }
    if (action === "delete" && !window.confirm(`确定删除选中的 ${ids.length} 条日历事件吗？`)) {
      return;
    }
    const pathByAction = {
      publish: "/calendar/news/publish",
      unpublish: "/calendar/news/unpublish",
      delete: "/calendar/news/delete"
    };
    const result = await request(pathByAction[action] || pathByAction.unpublish, {
      method: "POST",
      body: JSON.stringify({ ids })
    });
    setEventStatus(result.message);
    await loadEvents();
    await loadItems();
  }

  async function saveItem(itemId) {
    const row = document.querySelector(`[data-admin-news-id="${CSS.escape(itemId)}"]`);
    if (!row) return;
    const payload = {};
    row.querySelectorAll("[data-field]").forEach((field) => {
      payload[field.dataset.field] = field.value.trim();
    });
    await request(`/calendar/news/${encodeURIComponent(itemId)}`, {
      method: "PATCH",
      body: JSON.stringify(payload)
    });
    setStatus("已保存");
    await loadItems();
  }

  async function saveEventItem(itemId) {
    const row = document.querySelector(`[data-admin-event-id="${CSS.escape(itemId)}"]`);
    if (!row) return;
    const payload = {};
    row.querySelectorAll("[data-event-field]").forEach((field) => {
      payload[field.dataset.eventField] = field.value.trim();
    });
    await request(`/calendar/news/${encodeURIComponent(itemId)}`, {
      method: "PATCH",
      body: JSON.stringify(payload)
    });
    setEventStatus("已保存");
    await loadEvents();
  }

  function updateRowSaveState(row, fieldSelector, buttonSelector) {
    const fields = Array.from(row.querySelectorAll(fieldSelector));
    const changed = fields.some((field) => String(field.value) !== String(field.dataset.initialValue ?? ""));
    const button = row.querySelector(buttonSelector);
    if (button) button.disabled = !changed;
  }

  function setSiteNavigationStatus(message) {
    const node = $("#siteNavigationStatus");
    if (node) node.textContent = message;
  }

  async function loadSiteNavigation() {
    if (!$("#siteNavigationSettings")) return;
    setSiteNavigationStatus("读取中");
    try {
      const data = await request("/site-navigation");
      const input = $("#siteLogUrl");
      if (input) input.value = data.log_url || "";
      setSiteNavigationStatus(data.log_url ? "已配置" : "未配置");
    } catch (error) {
      setSiteNavigationStatus("读取失败");
    }
  }

  async function saveSiteNavigation() {
    setSiteNavigationStatus("保存中");
    try {
      const data = await request("/site-navigation", { method: "PUT", body: JSON.stringify({ log_url: $("#siteLogUrl")?.value.trim() || "" }) });
      const input = $("#siteLogUrl");
      if (input) input.value = data.log_url || "";
      setSiteNavigationStatus(data.log_url ? "已保存" : "已隐藏");
    } catch (error) {
      setSiteNavigationStatus(error.message || "保存失败");
    }
  }

  function bindEvents() {
    ensureMarketSchedulerToggle();
    document.querySelectorAll("[data-admin-view]").forEach((button) => {
      button.addEventListener("click", () => activateAdminView(button.dataset.adminView || "agent"));
    });
    $("#adminCollectCalendar")?.addEventListener("click", collectNews);
    $("#adminExtractCalendarEvents")?.addEventListener("click", extractCalendarEvents);
    $("#adminAutoReview")?.addEventListener("click", autoReview);
    $("#adminGenerateSummary")?.addEventListener("click", generateSummary);
    $("#adminDeleteSelected")?.addEventListener("click", () => bulkAction("delete", selectedIds()));
    $("#adminRefreshCalendar")?.addEventListener("click", loadItems);
    $("#adminPublishSelectedEvents")?.addEventListener("click", () => eventBulkAction("publish", selectedEventIds()));
    $("#adminUnpublishSelectedEvents")?.addEventListener("click", () => eventBulkAction("unpublish", selectedEventIds()));
    $("#adminDeleteSelectedEvents")?.addEventListener("click", () => eventBulkAction("delete", selectedEventIds()));
    $("#adminRefreshEvents")?.addEventListener("click", loadEvents);
    $("#adminCalendarSelectAll")?.addEventListener("change", (event) => {
      const target = event.target;
      if (target instanceof HTMLInputElement) {
        setCalendarSelection(target.checked);
      }
    });
    $("#adminCalendarEventSelectAll")?.addEventListener("change", (event) => {
      const target = event.target;
      if (target instanceof HTMLInputElement) {
        setCalendarEventSelection(target.checked);
      }
    });
    $("#adminSaveSettings")?.addEventListener("click", saveSettings);
    $("#adminReloadSettings")?.addEventListener("click", loadSettings);
    $("#addFixedPageSource")?.addEventListener("click", addFixedPageSource);
    $("#fixedPageSourceList")?.addEventListener("click", (event) => {
      const target = event.target;
      if (!(target instanceof HTMLElement) || !target.matches("[data-remove-fixed-source]")) return;
      const card = target.closest("[data-fixed-page-source]");
      if (card) card.remove();
      if (!document.querySelector("[data-fixed-page-source]")) renderFixedPageSources([]);
    });
    $("#adminRunCalendarScheduler")?.addEventListener("click", () => runSchedulerJob($("#adminCalendarSchedulerRun")?.value || "morning_collect"));
    $("#adminCalendarSchedulerEnabled")?.addEventListener("change", (event) => {
      const target = event.target;
      if (target instanceof HTMLInputElement) updateCalendarSchedulerEnabled(target.checked);
    });
    document.querySelectorAll("[data-calendar-tab]").forEach((button) => {
      button.addEventListener("click", () => activateCalendarTab(button.dataset.calendarTab));
    });
    $("#adminSaveAgentSettings")?.addEventListener("click", saveAgentSettings);
    $("#adminReloadAgentSettings")?.addEventListener("click", loadAgentSettings);
    $("#adminCheckAgent")?.addEventListener("click", checkAgentStatus);
    $("#adminSaveTaskPrompts")?.addEventListener("click", saveTaskPrompts);
    $("#adminReloadTaskPrompts")?.addEventListener("click", loadTaskPrompts);
    $("#taskPromptFilter")?.addEventListener("change", () => renderTaskPrompts(latestTaskPrompts));
    $("#addStockMaster")?.addEventListener("click", () => {
      const holder = $("#stockMastersList");
      if (holder) holder.insertAdjacentHTML("beforeend", stockMasterCard({}, true));
    });
    $("#saveStockMasters")?.addEventListener("click", saveStockMasters);
    $("#reloadStockMasters")?.addEventListener("click", loadStockMasters);
    $("#stockMastersList")?.addEventListener("click", (event) => {
      const target = event.target;
      if (!(target instanceof HTMLElement)) return;
      const masterId = target.dataset.masterDisable;
      if (masterId) disableStockMaster(masterId);
    });
    $("#agentProvider")?.addEventListener("change", updateAgentProviderHint);
    $("#adminGenerateAIContent")?.addEventListener("click", generateAIContent);
    $("#adminAutoReviewAIContent")?.addEventListener("click", autoReviewAIContent);
    $("#adminPublishAIContent")?.addEventListener("click", () => aiContentBulkAction("publish", selectedAIContentIds()));
    $("#adminUnpublishAIContent")?.addEventListener("click", () => aiContentBulkAction("unpublish", selectedAIContentIds()));
    $("#adminDeleteAIContent")?.addEventListener("click", () => aiContentBulkAction("delete", selectedAIContentIds()));
    $("#adminRefreshAIContent")?.addEventListener("click", loadAIContent);
    $("#adminAIContentSelectAll")?.addEventListener("change", (event) => {
      const target = event.target;
      if (target instanceof HTMLInputElement) setAIContentSelection(target.checked);
    });
    $("#adminReloadMarketScheduler")?.addEventListener("click", loadMarketSchedulerStatus);
    $("#noticeCreateForm")?.addEventListener("submit", createNotice);
    $("#adminNoticeList")?.addEventListener("click", async (event) => {
      const target = event.target;
      if (!(target instanceof HTMLElement)) return;
      if (target.dataset.noticeSave) await updateNotice(target.dataset.noticeSave);
      if (target.dataset.noticePublish) await noticeAction("publish", target.dataset.noticePublish);
      if (target.dataset.noticeUnpublish) await noticeAction("unpublish", target.dataset.noticeUnpublish);
      if (target.dataset.noticeDelete) await noticeAction("delete", target.dataset.noticeDelete);
    });
    $("#saveSiteNavigation")?.addEventListener("click", saveSiteNavigation);
    $("#reloadSiteNavigation")?.addEventListener("click", loadSiteNavigation);
    $("#adminRefreshStockJobs")?.addEventListener("click", loadStockJobs);
    $("#adminSaveMarketChartSettings")?.addEventListener("click", saveMarketChartSettings);
    $("#adminReloadMarketChartSettings")?.addEventListener("click", loadMarketChartSettings);
    $("#marketSchedulerEnabled")?.addEventListener("change", (event) => {
      const target = event.target;
      if (target instanceof HTMLInputElement) updateMarketSchedulerEnabled(target.checked);
    });
    document.querySelectorAll("[data-run-market-session]").forEach((button) => {
      button.addEventListener("click", () => runMarketScheduler(button.dataset.runMarketSession || "收盘"));
    });
    $("#aiContentModuleFilter")?.addEventListener("change", () => {
      updateAIContentTargetField();
      loadAIContent();
    });
    $("#aiContentStatusFilter")?.addEventListener("change", loadAIContent);
    $("#adminCalendarStatusFilter")?.addEventListener("change", loadItems);
    $("#adminCalendarSourceFilter")?.addEventListener("change", loadItems);
    $("#adminCalendarDate")?.addEventListener("change", () => {
      loadItems();
      loadEvents();
    });
    $("#memberSearchButton")?.addEventListener("click", loadMemberOperations);
    $("#memberStatusFilter")?.addEventListener("change", loadMemberOperations);
    $("#memberSearch")?.addEventListener("keydown", (event) => { if (event.key === "Enter") loadMemberOperations(); });
    $("#memberSaveRules")?.addEventListener("click", saveMemberRules);
    $("#cardCodePlanSettings")?.addEventListener("change", saveCardCodePlans);
    $("#createCardCodeBatch")?.addEventListener("click", createCardCodeBatch);
    $("#searchCardCodeRedemptions")?.addEventListener("click", searchCardCodeRedemptions);
    $("#cardCodeRedemptionSearch")?.addEventListener("keydown", (event) => { if (event.key === "Enter") searchCardCodeRedemptions(); });
    $("#referralSearchButton")?.addEventListener("click", loadReferralOperations);
    $("#referralSearch")?.addEventListener("keydown", (event) => { if (event.key === "Enter") loadReferralOperations(); });
    $("#adminRefreshMarketActivity")?.addEventListener("click", loadMarketActivityHistory);
    $("#adminStockJobStatusFilter")?.addEventListener("change", loadStockJobs);
    $("#adminCalendarEventStatusFilter")?.addEventListener("change", loadEvents);
    $("#adminCalendarQuery")?.addEventListener("keydown", (event) => {
      if (event.key === "Enter") loadItems();
    });
    $("#adminCalendarEventQuery")?.addEventListener("keydown", (event) => {
      if (event.key === "Enter") loadEvents();
    });

    $("#adminCalendarList")?.addEventListener("click", async (event) => {
      const target = event.target;
      if (!(target instanceof HTMLElement)) return;
      const saveId = target.dataset.adminSave;
      const deleteId = target.dataset.adminDelete;
      if (saveId) await saveItem(saveId);
      if (deleteId) await bulkAction("delete", [deleteId]);
    });

    $("#adminCalendarList")?.addEventListener("input", (event) => {
      const target = event.target;
      if (target instanceof HTMLInputElement && target.matches("[data-admin-news-check]")) {
        updateCalendarSelectAllState();
      }
      const row = target instanceof HTMLElement ? target.closest("[data-admin-news-id]") : null;
      if (row) updateRowSaveState(row, "[data-field]", "[data-admin-save]");
    });
    $("#adminCalendarList")?.addEventListener("change", (event) => {
      const target = event.target;
      if (target instanceof HTMLInputElement && target.matches("[data-admin-news-check]")) updateCalendarSelectAllState();
      const row = target instanceof HTMLElement ? target.closest("[data-admin-news-id]") : null;
      if (row) updateRowSaveState(row, "[data-field]", "[data-admin-save]");
    });

    $("#adminCalendarEventList")?.addEventListener("click", async (event) => {
      const target = event.target;
      if (!(target instanceof HTMLElement)) return;
      const saveId = target.dataset.eventSave;
      const publishId = target.dataset.eventPublish;
      const unpublishId = target.dataset.eventUnpublish;
      const deleteId = target.dataset.eventDelete;
      if (saveId) await saveEventItem(saveId);
      if (publishId) await eventBulkAction("publish", [publishId]);
      if (unpublishId) await eventBulkAction("unpublish", [unpublishId]);
      if (deleteId) await eventBulkAction("delete", [deleteId]);
    });

    $("#adminCalendarEventList")?.addEventListener("input", (event) => {
      const target = event.target;
      if (target instanceof HTMLInputElement && target.matches("[data-admin-event-check]")) {
        updateCalendarEventSelectAllState();
      }
      const row = target instanceof HTMLElement ? target.closest("[data-admin-event-id]") : null;
      if (row) updateRowSaveState(row, "[data-event-field]", "[data-event-save]");
    });
    $("#adminCalendarEventList")?.addEventListener("change", (event) => {
      const target = event.target;
      if (target instanceof HTMLInputElement && target.matches("[data-admin-event-check]")) updateCalendarEventSelectAllState();
      const row = target instanceof HTMLElement ? target.closest("[data-admin-event-id]") : null;
      if (row) updateRowSaveState(row, "[data-event-field]", "[data-event-save]");
    });

    $("#adminAIContentList")?.addEventListener("click", async (event) => {
      const target = event.target;
      if (!(target instanceof HTMLElement)) return;
      const saveId = target.dataset.aiSave;
      const publishId = target.dataset.aiPublish;
      const unpublishId = target.dataset.aiUnpublish;
      const deleteId = target.dataset.aiDelete;
      if (saveId) await saveAIContent(saveId);
      if (publishId) await aiContentBulkAction("publish", [publishId]);
      if (unpublishId) await aiContentBulkAction("unpublish", [unpublishId]);
      if (deleteId) await aiContentBulkAction("delete", [deleteId]);
    });

    $("#adminAIContentList")?.addEventListener("change", (event) => {
      const target = event.target;
      if (target instanceof HTMLInputElement && target.matches("[data-ai-content-check]")) {
        updateAIContentSelectAllState();
      }
    });
  }

  async function ensureAdminSession() {
    const response = await fetch(`${API_BASE}/session`, { credentials: "include", cache: "no-store" });
    if (response.ok) {
      document.querySelector(".admin-login-card")?.remove();
      document.body.classList.remove("admin-pending");
      return true;
    }
    const next = `${window.location.pathname.split("/").pop() || "admin.html"}${window.location.hash}`;
    window.location.replace(`./admin-login.html?next=${encodeURIComponent(next)}`);
    return false;
  }

  document.addEventListener("DOMContentLoaded", async () => {
    if (!await ensureAdminSession()) return;
    const dateInput = $("#adminCalendarDate");
    if (dateInput && (!dateInput.value || dateInput.value === "2026-06-15")) {
      dateInput.value = todayKey();
    }
    bindEvents();
    const initialView = window.location.hash.slice(1);
    activateAdminView(adminViews[initialView] ? initialView : "agent", false);
    loadAgentSettings();
    loadTaskPrompts();
    loadAIContent();
    if ($("#marketReportDate")) $("#marketReportDate").value = todayKey();
    loadMarketSchedulerStatus();
    loadMarketChartSettings();
    loadSettings();
    loadSchedulerStatus();
    loadItems();
    loadEvents();
  });
})();
