(() => {
  const form = document.getElementById("loginForm");
  const username = document.getElementById("username");
  const password = document.getElementById("password");
  const revealBtn = document.getElementById("revealBtn");
  const loginBtn = document.getElementById("loginBtn");
  const errorBox = document.getElementById("loginError");
  const card = document.querySelector(".login-card");
  const themeToggle = document.getElementById("themeToggle");

  function updateThemeButton() {
    const dark = document.documentElement.dataset.theme === "dark";
    themeToggle.textContent = dark ? "浅色外观" : "深色外观";
    themeToggle.setAttribute("aria-label", dark ? "切换到浅色外观" : "切换到深色外观");
  }

  updateThemeButton();
  themeToggle.addEventListener("click", () => {
    const theme = document.documentElement.dataset.theme === "dark" ? "light" : "dark";
    document.documentElement.dataset.theme = theme;
    localStorage.setItem("multi-theme", theme);
    updateThemeButton();
  });

  const EYE =
    '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M2.5 12s3.6-6 9.5-6 9.5 6 9.5 6-3.6 6-9.5 6-9.5-6-9.5-6Z"></path><circle cx="12" cy="12" r="2.6"></circle></svg>';
  const EYE_OFF =
    '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M4 5l16 14"></path><path d="M9.9 6.3A9.8 9.8 0 0 1 12 6c5.9 0 9.5 6 9.5 6a17 17 0 0 1-2.7 3.3"></path><path d="M6.4 8.1A17 17 0 0 0 2.5 12s3.6 6 9.5 6c1.2 0 2.3-.2 3.3-.6"></path><path d="M9.9 9.9a3 3 0 0 0 4.2 4.2"></path></svg>';

  function showError(message) {
    errorBox.textContent = message;
    errorBox.classList.add("show");
    card.classList.remove("shake");
    void card.offsetWidth;
    card.classList.add("shake");
  }

  function clearError() {
    errorBox.textContent = "";
    errorBox.classList.remove("show");
  }

  function setLoading(loading) {
    loginBtn.disabled = loading;
    loginBtn.querySelector("span").textContent = loading ? "验证中…" : "进入工作台";
  }

  async function checkSession() {
    try {
      const response = await fetch("/api/auth/me", { credentials: "same-origin" });
      if (!response.ok) return;
      const data = await response.json();
      if (data.authenticated) window.location.replace("/");
    } catch (_) {
      /* 网络异常时留在登录页 */
    }
  }

  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    clearError();

    const account = username.value.trim();
    const secret = password.value;
    if (!account || !secret) {
      showError("请填写账号和密码");
      (account ? password : username).focus();
      return;
    }

    setLoading(true);
    try {
      const response = await fetch("/api/auth/login", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        credentials: "same-origin",
        body: JSON.stringify({ username: account, password: secret }),
      });
      const data = await response.json().catch(() => ({}));
      if (!response.ok) {
        throw new Error(data.detail || "登录失败，请稍后再试");
      }
      document.body.classList.add("leaving");
      window.setTimeout(() => window.location.replace("/"), 220);
    } catch (error) {
      showError(error.message || "登录失败，请稍后再试");
      password.select();
      setLoading(false);
    }
  });

  revealBtn.addEventListener("click", () => {
    const revealing = password.type === "password";
    password.type = revealing ? "text" : "password";
    revealBtn.innerHTML = revealing ? EYE_OFF : EYE;
    revealBtn.classList.toggle("is-on", revealing);
    revealBtn.setAttribute("aria-label", revealing ? "隐藏密码" : "显示密码");
    password.focus();
  });

  [username, password].forEach((input) => {
    input.addEventListener("input", clearError);
  });

  checkSession();
  window.setTimeout(() => {
    (username.value ? password : username).focus();
  }, 260);
})();
