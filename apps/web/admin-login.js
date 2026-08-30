(function () {
  const isLocalDevelopment = ["localhost", "127.0.0.1"].includes(window.location.hostname)
    && ["3000", "4173", "4400"].includes(window.location.port);
  const API_BASE = isLocalDevelopment
    ? `http://${window.location.hostname}:8101/api/admin`
    : `${window.location.origin}/api/admin`;
  const form = document.getElementById("adminLoginForm");
  const message = document.getElementById("adminLoginMessage");
  const next = new URLSearchParams(window.location.search).get("next") || "admin.html";

  function safeNext(value) {
    return value.startsWith("admin.html") || value.startsWith("admin-stock-report.html") ? value : "admin.html";
  }

  async function checkExistingSession() {
    const response = await fetch(`${API_BASE}/session`, { credentials: "include", cache: "no-store" });
    if (response.ok) window.location.replace(`./${safeNext(next)}`);
  }

  form?.addEventListener("submit", async (event) => {
    event.preventDefault();
    const button = form.querySelector("button[type=submit]");
    button.disabled = true;
    message.textContent = "正在验证管理员身份...";
    try {
      const response = await fetch(`${API_BASE}/login`, {
        method: "POST",
        credentials: "include",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ email: document.getElementById("adminEmail").value.trim(), password: document.getElementById("adminPassword").value })
      });
      const data = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(response.status === 403 ? "该账户没有管理员权限。" : (data.detail || "登录失败，请检查邮箱和密码。"));
      window.location.replace(`./${safeNext(next)}`);
    } catch (error) {
      message.textContent = error.message || "登录失败，请稍后重试。";
      button.disabled = false;
    }
  });

  checkExistingSession().catch(() => {});
})();
