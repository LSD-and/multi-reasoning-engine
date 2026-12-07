(function () {
  "use strict";

  const $ = (selector, root) => (root || document).querySelector(selector);
  const state = {
    meta: null,
    runId: null,
    stream: null,
    eventCount: 0,
    totalRounds: 2,
    detail: null,
    attachments: [],
    uploading: 0,
    mode: "debate",
    template: null,
    busy: false,
    historyLimit: 6,
    lastRequest: null,
  };

  const EVENT_LABELS = {
    run_started: "启动",
    round_started: "轮次",
    solve: "首答",
    critique: "质询",
    answer: "应答",
    revise: "修订",
    divergence: "分歧",
    reject: "否决",
    round_evaluated: "判定",
    retry: "重问",
    warning: "提示",
    report_ready: "报告定稿",
    run_completed: "收敛",
    run_failed: "失败",
    run_cancelled: "已停止",
    stream_end: "结束",
    stream_error: "异常",
  };

  const STATUS_LABELS = {
    pending: "排队中",
    running: "进行中",
    completed: "已完成",
    failed: "失败",
    cancelled: "已停止",
    answered: "已应答",
    open: "未决",
    unresolved: "未解决",
  };

  const ROOT_LABELS = {
    supported: "结论存活",
    defeated: "结论被证伪",
    undecided: "结论未定",
  };

  const GUIDE_FIELDS = {
    debate: [
      { label: "补现状", text: "现状：目前……" },
      { label: "补目标", text: "目标：希望在……内达成……" },
      { label: "补约束", text: "约束：预算 / 人力 / 时间 / 合规……" },
      { label: "补判据", text: "成功判据：……（可观测、可验证）" },
    ],
    paper: [
      { label: "补研究问题", text: "研究问题：……" },
      { label: "补中心论点", text: "中心论点：……" },
      { label: "补分论点", text: "分论点：其一……；其二……" },
      { label: "补证据/反例", text: "证据与反例：……" },
    ],
  };

  const HINT_DIMENSIONS = {
    debate: [
      { label: "现状", pattern: /现状|目前|现在|当前|我们|团队|系统|业务/ },
      { label: "目标", pattern: /目标|希望|想要|计划|需要|要不要|是否|该不该|上线|迁移/ },
      { label: "约束", pattern: /约束|预算|成本|人力|人手|周期|时间|合规|风险|限制|个月|周/ },
      { label: "判据", pattern: /判据|指标|衡量|验证|可观测|多久|天|周|月|年|\d/ },
    ],
    paper: [
      { label: "研究问题", pattern: /研究问题|研究|问题|探讨|影响|关系|是否|为什么/ },
      { label: "中心论点", pattern: /中心论点|主张|观点|认为|本文提出|本文认为/ },
      { label: "分论点", pattern: /分论点|其一|首先|其次|第一|第二|论证/ },
      { label: "证据或反例", pattern: /证据|数据|文献|反例|样本|案例|访谈|实验|调查/ },
    ],
  };

  GUIDE_FIELDS.report = [
    { label: "补报告目标", text: "报告目标与读者：……" },
    { label: "补事实数据", text: "已知事实与数据来源：……" },
    { label: "补时间范围", text: "报告时间范围：……" },
    { label: "补验收标准", text: "必须覆盖的内容：……" },
  ];
  HINT_DIMENSIONS.report = [
    { label: "目标", pattern: /目标|报告|读者|用途/ },
    { label: "事实资料", pattern: /事实|数据|资料|来源|证据/ },
    { label: "范围", pattern: /范围|时间|期间|年度|月|年/ },
  ];

  const MODE_COPY = {
    debate: {
      title: "设置辩论议题",
      desc: "问题越具体，质询越锋利。系统不会承诺“更正确”，只承诺“可证伪、可审计”。",
      label: "待解决问题",
      placeholder: "例如：我们团队只有 3 个后端，老板要求三个月内把单体服务拆成微服务，这个目标现实吗？",
      submit: "启动辩论",
      hint: "补充现状、目标、约束，质询会更有针对性。",
    },
    paper: {
      title: "设置论文论证",
      desc: "不写整篇正文，只搭建可经受同行质询的论证骨架：中心论点、分论点、证据与反例。",
      label: "论文题目 / 研究问题",
      placeholder: "例如：社区团购对本地零售业态的影响——中心论点与反论点如何成立？",
      submit: "开始论文论证",
      hint: "补充研究问题、中心论点、分论点与证据，审稿质询会更有针对性。",
    },
  };

  MODE_COPY.report = {
    title: "补全与审查报告",
    desc: "上传模板，提供事实资料；先补全报告，再辩论章节与证据是否完整，最后下载定稿。",
    label: "报告要求 / 已知信息",
    placeholder: "请说明报告用途、时间范围、已知事实与必须覆盖的内容，并上传参考资料。",
    submit: "补全并审查报告",
    hint: "提供事实与来源，缺失信息将明确标注，不会自动编造。",
  };

  // -------------------------------------------------------------------
  // 基础工具
  // -------------------------------------------------------------------

  function esc(value) {
    return String(value === null || value === undefined ? "" : value).replace(
      /[&<>"']/g,
      (ch) =>
        ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[ch])
    );
  }

  function renderImages(images) {
    return (images || []).map((image) => {
      const dataUrl = image.data_url || "";
      const safeUrl = /^data:image\/(?:png|jpeg);base64,(?:[A-Za-z0-9+/]{4})*(?:[A-Za-z0-9+/]{4}|[A-Za-z0-9+/]{2}==|[A-Za-z0-9+/]{3}=)(?![\s\S])/.test(dataUrl);
      return `<figure style="margin:8px 0;overflow-wrap:anywhere">${safeUrl ? `<img src="${esc(dataUrl)}" alt="${esc(image.name)}" loading="lazy" style="max-width:120px;max-height:96px;object-fit:contain" />` : ""}<figcaption>${esc(image.name)}<p class="hint">${esc(image.description || "暂无图片描述（需视觉模型识别，mock 未识别）")}</p></figcaption></figure>`;
    }).join("");
  }

  function fmtTime(iso) {
    if (!iso) return "—";
    const date = new Date(iso);
    if (Number.isNaN(date.getTime())) return "—";
    return date.toLocaleString("zh-CN", {
      month: "2-digit",
      day: "2-digit",
      hour: "2-digit",
      minute: "2-digit",
    });
  }

  async function fetchJSON(url, options) {
    const response = await fetch(url, {
      credentials: "same-origin",
      ...(options || {}),
    });
    if (response.status === 401) {
      window.location.replace("/login");
      throw new Error("登录已过期");
    }
    if (!response.ok) {
      let detail = "";
      try {
        const data = await response.json();
        detail = data.detail || JSON.stringify(data);
      } catch (_) {
        detail = await response.text();
      }
      throw new Error(detail || `HTTP ${response.status}`);
    }
    return response.json();
  }

  // -------------------------------------------------------------------
  // 初始化
  // -------------------------------------------------------------------

  async function boot() {
    bindEvents();
    try {
      const identity = await fetchJSON("/api/auth/me");
      if (identity.authenticated) {
        $("#userName").textContent = identity.username || "已登录";
        $("#userChip").querySelector("i").textContent =
          (identity.username || "A").slice(0, 1).toUpperCase();
      }
    } catch (_) {
      /* 身份信息加载失败不阻塞主流程 */
    }
    try {
      const meta = await fetchJSON("/api/meta");
      state.meta = meta;
      hydrateMeta(meta);
    } catch (error) {
      console.error("加载元信息失败", error);
    }
    await loadHistory();
  }

  function hydrateMeta(meta) {
    $("#envPill").textContent = "工作台";
    $("#heroProviders").textContent = String(
      (meta.providers || []).filter((item) => item.available).length
    );
    $("#heroRounds").textContent = String(meta.max_rounds_default);
    $("#heroThreshold").textContent = Number(meta.convergence_threshold).toFixed(2);

    const roundsSelect = $("#rounds");
    roundsSelect.innerHTML = "";
    for (let i = 1; i <= meta.max_rounds_limit; i += 1) {
      const option = document.createElement("option");
      option.value = String(i);
      option.textContent = `${i} 轮`;
      roundsSelect.appendChild(option);
    }
    roundsSelect.value = String(meta.max_rounds_default);
    state.totalRounds = meta.max_rounds_default;

    const providerSelect = $("#provider");
    providerSelect.innerHTML = "";
    (meta.providers || []).forEach((provider) => {
      const option = document.createElement("option");
      option.value = provider.name;
      option.textContent = provider.available
        ? provider.label
        : `${provider.label}（未配置）`;
      option.disabled = !provider.available;
      if (provider.name === meta.default_provider && provider.available) {
        option.selected = true;
      }
      providerSelect.appendChild(option);
    });
    if (!providerSelect.value || providerSelect.selectedOptions[0]?.disabled) {
      providerSelect.value = "mock";
    }

    const samples = $("#samples");
    samples.innerHTML = "";
    (meta.sample_questions || []).forEach((question) => {
      const chip = document.createElement("button");
      chip.type = "button";
      chip.className = "sample-chip";
      chip.textContent = question;
      chip.title = question;
      chip.addEventListener("click", () => {
        $("#question").value = question;
        $("#question").focus();
      });
      samples.appendChild(chip);
    });

    const question = $("#question");


    const note = $("#uploadNote");
    if (note) note.textContent = uploadNoteText();
    updateQuestionHint();
  }

  function uploadNoteText() {
    const meta = state.meta || {};
    const maxMb = Math.round((meta.upload_max_bytes || 2097152) / (1024 * 1024));
    const maxFiles = meta.max_attachments || 5;
    return `txt / md / csv / json / pdf / docx / png / jpg / jpeg / webp / gif / bmp · 单文件 ≤ ${maxMb}MB · 最多 ${maxFiles} 个 · 图片需视觉模型，mock 未识别`;
  }

  function bindEvents() {
    bindWorkspace();
    $("#submit").addEventListener("click", () => submitRun());
    $("#question").addEventListener("input", updateQuestionHint);
    $("#question").addEventListener("keydown", (event) => {
      if ((event.metaKey || event.ctrlKey) && event.key === "Enter") {
        event.preventDefault();
        submitRun();
      }
    });
    initGuide();
    bindUpload();
    bindTemplateUpload();
    bindModeSwitch();
    $("#logoutBtn").addEventListener("click", logout);
  }

  function setFormError(message) {
    $("#formError").textContent = message;
    $("#formError").classList.toggle("hidden", !message);
  }

  function bindWorkspace() {
    const theme = $("#themeToggle");
    const applySavedTheme = () => {
      try { document.documentElement.dataset.theme = localStorage.getItem("multi-theme") === "dark" ? "dark" : "light"; } catch (_) {}
      const dark = document.documentElement.dataset.theme === "dark";
      theme.textContent = dark ? "浅色外观" : "深色外观";
      theme.setAttribute("aria-pressed", String(dark));
    };
    applySavedTheme();
    window.addEventListener("pageshow", applySavedTheme);
    theme.addEventListener("click", () => {
      const next = document.documentElement.dataset.theme === "dark" ? "light" : "dark";
      document.documentElement.dataset.theme = next;
      try { localStorage.setItem("multi-theme", next); } catch (_) {}
      applySavedTheme();
    });
    const showHelp = (open) => {
      $("#hero").classList.toggle("hidden", !open);
      $("#helpToggle").setAttribute("aria-expanded", String(open));
    };
    $("#helpToggle").addEventListener("click", () => showHelp($("#hero").classList.contains("hidden")));
    $("#emptyHelp").addEventListener("click", () => showHelp(true));
    $("#closeHelp").addEventListener("click", () => showHelp(false));
    $("#historyMore").addEventListener("click", () => { state.historyLimit = Math.min(100, state.historyLimit + 10); loadHistory(); });
    $("#stopRun").addEventListener("click", async () => {
      if (!state.runId) return;
      const button = $("#stopRun");
      button.disabled = true;
      try {
        await fetchJSON(`/api/runs/${encodeURIComponent(state.runId)}/cancel`, {method: "POST"});
        closeStream();
        await finalize("cancelled");
      } catch (error) { setFormError(`停止失败：${error.message}`); }
      finally { button.disabled = false; }
    });
    $("#retryRun").addEventListener("click", () => {
      const request = state.detail ? { question: state.detail.question, max_rounds: state.detail.max_rounds, provider: state.detail.provider, mode: state.detail.mode, template: state.detail.mode === "report" ? (state.lastRequest?.question === state.detail.question ? state.lastRequest.template : null) : null, attachments: state.lastRequest?.question === state.detail.question ? state.lastRequest.attachments : [] } : state.lastRequest;
      if (!request) return;
      if (request.mode === "report" && !request.template) { setFormError("重新生成历史报告前，请重新上传原模板和资料，再点击启动。"); return; }
      submitRun(request);
    });
  }

  async function logout() {
    const button = $("#logoutBtn");
    button.disabled = true;
    try {
      const response = await fetch("/api/auth/logout", {
        method: "POST",
        credentials: "same-origin",
        keepalive: true,
      });
      await response.json().catch(() => null);
    } finally {
      window.location.replace("/login");
    }
  }

  // -------------------------------------------------------------------
  // 发起运行
  // -------------------------------------------------------------------

  async function submitRun(retryRequest = null) {
    if (state.busy) return;
    setFormError("");
    $("#questionError").classList.add("hidden");
    $("#question").setAttribute("aria-invalid", "false");
    const question = retryRequest?.question || $("#question").value.trim();
    if (question.length < 4) {
      $("#questionError").textContent = "请填写至少 4 个字，说明要论证的问题或报告要求。";
      $("#questionError").classList.remove("hidden");
      $("#question").setAttribute("aria-invalid", "true");
      setFormError("请填写至少 4 个字，说明要论证的问题或报告要求。");
      $("#question").focus();
      return;
    }
    if (state.uploading > 0) {
      setFormError("模板或资料还在解析，请稍等再启动。");
      return;
    }
    if (!retryRequest && state.mode === "report" && !state.template) {
      setFormError("请先上传报告模板。");
      $("#templateInput").focus();
      return;
    }
    const request = retryRequest || { question, max_rounds: Number($("#rounds").value), provider: $("#provider").value || "mock", mode: state.mode, template: state.mode === "report" ? state.template : null, attachments: state.attachments.map(({name, text, images}) => ({name, text, images})) };
    const button = $("#submit");
    state.busy = true;
    button.disabled = true;
    button.querySelector("span").textContent = "正在创建…";

    try {
      const run = await fetchJSON("/api/runs", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(request),
      });
      state.lastRequest = request;
      state.runId = run.id;
      state.totalRounds = run.max_rounds;
      state.attachments = [];
      renderAttachments();
      prepareArena(run);
      connectStream(run.id);
      loadHistory();
    } catch (error) {
      state.busy = false;
      setFormError(`创建运行失败：${error.message}`);
    } finally {
      button.disabled = state.busy;
      button.querySelector("span").textContent = state.busy ? "生成中，请在右侧查看进度" : MODE_COPY[state.mode].submit;
    }
  }

  // -------------------------------------------------------------------
  // 提问引导 / 资料上传
  // -------------------------------------------------------------------

  function initGuide() {
    const wrap = $("#guideChips");
    if (!wrap) return;
    wrap.innerHTML = "";
    (GUIDE_FIELDS[state.mode] || GUIDE_FIELDS.debate).forEach((field) => {
      const chip = document.createElement("button");
      chip.type = "button";
      chip.className = "guide-chip";
      chip.textContent = `＋ ${field.label}`;
      chip.addEventListener("click", () => {
        const question = $("#question");
        const value = question.value;
        const separator = !value.trim() || value.endsWith("\n") ? "" : "\n";
        question.value = `${value}${separator}${field.text}`;
        question.focus();
        question.selectionStart = question.selectionEnd = question.value.length;
        updateQuestionHint();
      });
      wrap.appendChild(chip);
    });
  }

  function updateQuestionHint() {
    const hint = $("#qHint");
    if (!hint) return;
    const value = $("#question").value.trim();
    if (value.length >= 4) { $("#questionError").classList.add("hidden"); $("#question").setAttribute("aria-invalid", "false"); if ($("#formError").textContent.startsWith("请填写至少")) setFormError(""); }
    if (!value) {
      hint.textContent = (MODE_COPY[state.mode] || MODE_COPY.debate).hint;
      hint.dataset.level = "empty";
      return;
    }
    const dimensions = HINT_DIMENSIONS[state.mode] || HINT_DIMENSIONS.debate;
    const missing = dimensions.filter(
      (item) => !item.pattern.test(value)
    ).map((item) => item.label);
    if (missing.length) {
      hint.textContent = `已识别 ${dimensions.length - missing.length}/${dimensions.length} 个要素，可补充：${missing.join("、")}`;
      hint.dataset.level = "partial";
      return;
    }
    const ready = state.mode === "paper" ? "适合直接开始论文论证。" : state.mode === "report" ? "可以开始补全与审查。" : "适合直接开辩。";
    hint.textContent = state.attachments.length
      ? `要素齐全，且已附参考资料，${ready}`
      : `要素齐全，可以开始；附上参考资料能让质询引用真实依据。`;
    hint.dataset.level = "full";
  }

  function bindModeSwitch() {
    const wrap = $("#modeSwitch");
    if (!wrap) return;
    wrap.querySelectorAll("[data-mode]").forEach((button) => {
      button.addEventListener("click", () => {
        if (button.dataset.mode === state.mode) return;
        state.mode = button.dataset.mode;
        applyModeUI();
      });
    });
  }

  function applyModeUI() {
    const copy = MODE_COPY[state.mode] || MODE_COPY.debate;
    const wrap = $("#modeSwitch");
    if (wrap) {
      wrap.querySelectorAll("[data-mode]").forEach((button) => {
        button.classList.toggle("is-active", button.dataset.mode === state.mode);
      });
    }
    $("#panelTitle").textContent = copy.title;
    $("#panelDesc").textContent = copy.desc;
    $("#questionLabel").textContent = copy.label;
    $("#question").placeholder = copy.placeholder;
    $("#submit span").textContent = copy.submit;
    $("#templatePanel").classList.toggle("hidden", state.mode !== "report");
    initGuide();
    updateQuestionHint();
  }

  function bindTemplateUpload() {
    const input = $("#templateInput");
    input.addEventListener("change", async () => {
      const file = input.files[0];
      if (!file) return;
      state.template = null;
      const status = $("#templateStatus");
      if (file.size > (state.meta?.upload_max_bytes || 2097152)) {
        status.textContent = "模板文件过大，请缩小后上传。";
        input.value = "";
        return;
      }
      state.uploading += 1;
      input.disabled = true;
      status.textContent = `正在解析 ${file.name}……`;
      try {
        const data = await fetchJSON(`/api/uploads?name=${encodeURIComponent(file.name)}&provider=${encodeURIComponent($("#provider").value)}`, {
          method: "POST", headers: { "Content-Type": "application/octet-stream" }, body: file,
        });
        if (data.truncated) throw new Error("模板过长已被截断，请精简后重新上传，避免遗漏章节");
        state.template = { name: data.name, text: data.text, images: data.images || [], template_data: data.template_data };
        status.innerHTML = `<div class="upload-item"><span class="upload-name">${esc(data.name)}</span><span class="upload-meta">${esc(data.chars)} 字 · ${esc(state.template.images.length)} 张图片</span><button type="button" class="upload-remove" aria-label="移除模板">×</button></div>`;
        status.querySelector("button").addEventListener("click", () => {
          state.template = null;
          input.value = "";
          status.textContent = "";
        });
      } catch (error) {
        status.textContent = `模板解析失败：${error.message}`;
        input.value = "";
      } finally {
        state.uploading -= 1;
        input.disabled = false;
      }
    });
  }

  function bindUpload() {
    const zone = $("#uploadZone");
    const input = $("#fileInput");
    if (!zone || !input) return;

    zone.addEventListener("click", () => input.click());
    zone.addEventListener("keydown", (event) => {
      if (event.key === "Enter" || event.key === " ") {
        event.preventDefault();
        input.click();
      }
    });
    ["dragenter", "dragover"].forEach((type) => {
      zone.addEventListener(type, (event) => {
        event.preventDefault();
        zone.classList.add("drag");
      });
    });
    ["dragleave", "drop"].forEach((type) => {
      zone.addEventListener(type, (event) => {
        event.preventDefault();
        zone.classList.remove("drag");
      });
    });
    zone.addEventListener("drop", (event) => {
      const files = Array.from(event.dataTransfer?.files || []);
      if (files.length) handleFiles(files);
    });
    input.addEventListener("change", () => {
      handleFiles(Array.from(input.files || []));
      input.value = "";
    });
  }

  async function handleFiles(files) {
    const meta = state.meta || {};
    const maxFiles = meta.max_attachments || 5;
    const maxBytes = meta.upload_max_bytes || 2 * 1024 * 1024;
    for (const file of files) {
      if (state.attachments.length >= maxFiles) {
        window.alert(`最多上传 ${maxFiles} 个参考资料`);
        break;
      }
      if (file.size > maxBytes) {
        const maxMb = Math.round(maxBytes / (1024 * 1024));
        window.alert(`${file.name} 超过 ${maxMb}MB，请压缩或转成文本`);
        continue;
      }
      await uploadFile(file);
    }
  }

  async function uploadFile(file) {
    setUploadBusy(1, file.name);
    try {
      const data = await fetchJSON(
        `/api/uploads?name=${encodeURIComponent(file.name)}&provider=${encodeURIComponent($("#provider").value)}`,
        {
          method: "POST",
          headers: { "Content-Type": "application/octet-stream" },
          body: file,
        }
      );
      state.attachments.push({
        name: data.name,
        chars: data.chars,
        text: data.text,
        images: data.images || [],
        truncated: Boolean(data.truncated),
      });
      renderAttachments();
      updateQuestionHint();
    } catch (error) {
      window.alert(`上传「${file.name}」失败：${error.message}`);
    } finally {
      setUploadBusy(-1);
    }
  }

  function setUploadBusy(delta, name) {
    state.uploading = Math.max(0, state.uploading + delta);
    const zone = $("#uploadZone");
    const note = $("#uploadNote");
    if (zone) zone.classList.toggle("busy", state.uploading > 0);
    if (!note) return;
    note.textContent = state.uploading > 0
      ? `正在解析 ${name || "资料"}……`
      : uploadNoteText();
  }

  function renderAttachments() {
    const list = $("#uploadList");
    if (!list) return;
    list.innerHTML = state.attachments
      .map(
        (item, index) => `
      <div class="upload-item">
        <span class="upload-name" title="${esc(item.name)}">${esc(item.name)}</span>
        <span class="upload-meta">${esc(item.chars)} 字 · ${esc((item.images || []).length)} 张图片${item.truncated ? " · 已截断" : ""}</span>
        <button type="button" class="upload-remove" data-index="${index}" aria-label="移除">×</button>
      </div>`
      )
      .join("");
    list.querySelectorAll(".upload-remove").forEach((button) => {
      button.addEventListener("click", () => {
        state.attachments.splice(Number(button.dataset.index), 1);
        renderAttachments();
        updateQuestionHint();
      });
    });
  }

  function prepareArena(run) {
    $("#workspaceEmpty").classList.add("hidden");
    $("#hero").classList.add("hidden");
    $("#arena").classList.remove("hidden");
    $("#timelinePanel").classList.remove("hidden");
    $("#resultPanel").classList.add("hidden");
    $("#resultPanel").innerHTML = "";

    state.eventCount = 0;
    $("#timeline").innerHTML = '<p class="empty">正在等待第一个事件……</p>';
    $("#eventCount").textContent = "0 事件";

    resetRoles();
    resetMetrics();

    $("#arenaTitle").textContent = truncate(run.question, 52);
    setArenaState(run.status);
    $("#liveMetrics").dataset.rounds = String(run.max_rounds);
    $("#mRound").textContent = `0 / ${run.max_rounds}`;

    $("#arena").scrollIntoView({ behavior: "smooth", block: "start" });
    highlightHistory();
  }

  function truncate(text, max) {
    const value = String(text || "");
    return value.length > max ? `${value.slice(0, max)}…` : value;
  }

  function resetRoles() {
    const lines = { A: "等待议题输入……", B: "待命：等待 A 的首版结论。", C: "待命：等待 B 完成第一轮质询。" };
    Object.entries(lines).forEach(([role, text]) => {
      setRoleLine(role, text);
      setRoleActive(role, false);
    });
  }

  function resetMetrics() {
    $("#mRound").textContent = `0 / ${state.totalRounds}`;
    $("#mRaised").textContent = "0";
    $("#mOpen").textContent = "0";
    $("#mSimilarity").textContent = "—";
    $("#mSurvival").textContent = "—";
  }

  function setArenaState(status) {
    const live = $("#liveState");
    const label = $("#arenaState");
    live.classList.remove("done", "failed");
    const active = status === "pending" || status === "running";
    state.busy = active;
    $("#submit").disabled = active;
    $("#submit span").textContent = active ? "生成中，请在右侧查看进度" : MODE_COPY[state.mode].submit;
    $("#stopRun").classList.toggle("hidden", !active);
    $("#retryRun").classList.toggle("hidden", active);
    $("#loadingPreview").classList.toggle("hidden", !active);
    $("#runProgress").classList.toggle("hidden", !active);
    $("#arena").setAttribute("aria-busy", String(active));
    if (active) $("#runProgress").textContent = status === "pending" ? "任务已创建，正在准备首轮回答……" : "多个角色正在分轮推理，结果将随事件实时更新。";
    if (status === "completed") live.classList.add("done");
    if (status === "failed") live.classList.add("failed");
    label.textContent = (STATUS_LABELS[status] || status || "PENDING").toUpperCase();
  }

  // -------------------------------------------------------------------
  // SSE
  // -------------------------------------------------------------------

  function connectStream(runId) {
    closeStream();
    const source = new EventSource(`/api/runs/${encodeURIComponent(runId)}/events?after=0`);
    state.stream = source;

    Object.keys(EVENT_LABELS).forEach((kind) => {
      source.addEventListener(kind, (event) => {
        let data;
        try {
          data = JSON.parse(event.data);
        } catch (_) {
          return;
        }
        handleEvent(kind, data);
      });
    });
  }

  function closeStream() {
    if (state.stream) {
      state.stream.close();
      state.stream = null;
    }
  }

  function handleEvent(kind, data) {
    if (kind === "stream_end") {
      closeStream();
      setArenaState(data.status || "completed");
      finalize(data.status || "completed");
      return;
    }
    if (kind === "stream_error") {
      closeStream();
      setFormError("实时连接出现异常，请从历史记录重新打开任务查看进度。");
      return;
    }

    addEvent(kind, data);
    updateRoles(kind, data);

    if (kind === "run_started") {
      setArenaState("running");
      state.totalRounds = Number(data.payload?.max_rounds || state.totalRounds);
      $("#liveMetrics").dataset.rounds = String(state.totalRounds);
      $("#mRound").textContent = `0 / ${state.totalRounds}`;
    }
    if (kind === "round_started") {
      const round = data.payload?.round || data.round_no || 0;
      $("#mRound").textContent = `${round} / ${state.totalRounds}`;
    }
    if (kind === "round_evaluated") {
      updateMetrics(data.payload || {});
    }
    if (kind === "run_cancelled") {
      closeStream();
      setArenaState("cancelled");
      finalize("cancelled");
    }
    if (kind === "run_failed") {
      setArenaState("failed");
      closeStream();
      renderFailure(data.payload?.error || data.content || "运行失败");
      loadHistory();
    }
  }

  async function finalize(status) {
    if (!state.runId) return;
    try {
      const detail = await fetchJSON(`/api/runs/${encodeURIComponent(state.runId)}`);
      state.detail = detail;
      setArenaState(detail.status);
      updateMetricsFromDetail(detail);
      renderResult(detail);
    } catch (error) {
      console.error("拉取结果失败", error);
    }
    loadHistory();
  }

  // -------------------------------------------------------------------
  // 事件渲染
  // -------------------------------------------------------------------

  function addEvent(kind, data) {
    const timeline = $("#timeline");
    const placeholder = timeline.querySelector(".empty");
    if (placeholder) placeholder.remove();

    state.eventCount += 1;
    $("#eventCount").textContent = `${state.eventCount} 事件`;

    const actor = data.actor || data.payload?.actor || "SYS";
    const row = document.createElement("div");
    row.className = "evt";
    row.innerHTML = `
      <span class="evt-seq">#${String(data.seq || state.eventCount).padStart(3, "0")}</span>
      <span class="evt-kind k-${esc(kind)}">${esc(EVENT_LABELS[kind] || kind)}</span>
      <span class="evt-main">
        <span class="evt-actor">${esc(actor)}</span>
        <span class="evt-content">${esc(data.content || "")}</span>
      </span>
    `;
    timeline.appendChild(row);
    timeline.scrollTop = timeline.scrollHeight;
  }

  function updateRoles(kind, data) {
    let actor = data.actor || data.payload?.actor;
    if (kind === "solve") actor = "A";
    if (kind === "revise" && !actor) actor = data.payload?.actor;
    if (!actor || !["A", "B", "C"].includes(actor)) return;

    let text = data.content || "";
    if (kind === "critique") {
      const payload = data.payload || {};
      text = payload.exhausted ? "未发现新的可证伪问题，质询枯竭。" : payload.text || text;
    }
    if (kind === "answer") {
      text = data.payload?.answer || text;
    }
    if (kind === "revise") {
      const payload = data.payload || {};
      text = `${payload.claim_ref || "结论"}：${payload.change || text}`;
    }
    if (kind === "solve") {
      text = data.payload?.conclusion || text;
    }
    if (!text) return;

    setRoleLine(actor, text);
    setRoleActive(actor, true);
    window.clearTimeout(setRoleActive.timers?.[actor]);
    setRoleActive.timers = setRoleActive.timers || {};
    setRoleActive.timers[actor] = window.setTimeout(() => setRoleActive(actor, false), 1600);
  }

  function setRoleLine(role, text) {
    const line = document.querySelector(`[data-line="${role}"]`);
    if (line) line.textContent = text;
  }

  function setRoleActive(role, active) {
    const card = document.querySelector(`.role[data-role="${role}"]`);
    if (card) card.classList.toggle("active", Boolean(active));
  }

  function updateMetrics(payload) {
    if (payload.round) {
      $("#mRound").textContent = `${payload.round} / ${state.totalRounds}`;
    }
    if (payload.raised !== undefined) $("#mRaised").textContent = String(payload.raised);
    if (payload.open !== undefined) $("#mOpen").textContent = String(payload.open);
    if (payload.similarity !== undefined) {
      $("#mSimilarity").textContent = Number(payload.similarity).toFixed(2);
    }
    if (Array.isArray(payload.in_set)) {
      $("#mSurvival").textContent = String(payload.in_set.length);
    }
  }

  function updateMetricsFromDetail(detail) {
    $("#mRound").textContent = `${detail.rounds_done || 0} / ${detail.max_rounds}`;
    const lastRound = (detail.rounds || [])[(detail.rounds || []).length - 1];
    if (lastRound) {
      $("#mRaised").textContent = String(lastRound.raised);
      $("#mOpen").textContent = String(lastRound.open_count);
      $("#mSimilarity").textContent = Number(lastRound.similarity).toFixed(2);
      $("#mSurvival").textContent = String((lastRound.in_set || []).length);
    }
    if (detail.stable) {
      $("#mOpen").textContent = String((detail.stable.open_questions || []).length);
      $("#mSurvival").textContent = String((detail.stable.supported || []).length);
    }
  }

  // -------------------------------------------------------------------
  // 历史
  // -------------------------------------------------------------------

  async function loadHistory() {
    const container = $("#history");
    try {
      const runs = await fetchJSON(`/api/runs?limit=${state.historyLimit + 1}`);
      $("#historyMore").classList.toggle("hidden", runs.length <= state.historyLimit || state.historyLimit >= 100);
      if (!runs.length) {
        container.innerHTML = '<p class="empty">暂无运行</p>';
        return;
      }
      container.innerHTML = runs.slice(0, state.historyLimit)
        .map(
          (run) => `
        <button class="history-item ${run.id === state.runId ? "active" : ""}" data-run="${esc(run.id)}">
          <span class="history-q">${esc(run.question)}</span>
          <span class="history-meta">
            <i class="dot ${esc(run.status)}"></i>${esc(STATUS_LABELS[run.status] || run.status)}
            <span>·</span>${fmtTime(run.created_at)}
            <span>·</span>${run.rounds_done || 0}R${run.attachments?.length ? " · " + run.attachments.length + " 份资料" : ""}${run.mode === "paper" ? " · 论文" : run.mode === "report" ? " · 报告" : ""}
          </span>
        </button>`
        )
        .join("");
      container.querySelectorAll("[data-run]").forEach((button) => {
        button.addEventListener("click", () => openRun(button.dataset.run));
      });
    } catch (error) {
      container.innerHTML = `<p class="empty">加载失败：${esc(error.message)}</p>`;
    }
  }

  function highlightHistory() {
    document.querySelectorAll(".history-item").forEach((item) => {
      item.classList.toggle("active", item.dataset.run === state.runId);
    });
  }

  async function openRun(runId) {
    closeStream();
    state.runId = runId;
    try {
      const detail = await fetchJSON(`/api/runs/${encodeURIComponent(runId)}`);
      state.detail = detail;
      state.totalRounds = detail.max_rounds;

      $("#hero").classList.add("hidden");
      $("#workspaceEmpty").classList.add("hidden");
      $("#arena").classList.remove("hidden");
      $("#timelinePanel").classList.remove("hidden");
      $("#resultPanel").classList.add("hidden");
      $("#resultPanel").innerHTML = "";

      $("#arenaTitle").textContent = truncate(detail.question, 52);
      setArenaState(detail.status);
      $("#liveMetrics").dataset.rounds = String(detail.max_rounds);

      resetRoles();
      resetMetrics();
      $("#timeline").innerHTML = '<p class="empty">正在回放事件……</p>';
      await replayEvents(runId);

      updateMetricsFromDetail(detail);
      if (["completed", "failed", "cancelled"].includes(detail.status)) {
        renderResult(detail);
      } else {
        connectStream(runId);
      }
      highlightHistory();
      $("#arena").scrollIntoView({ behavior: "smooth", block: "start" });
    } catch (error) {
      window.alert(`加载运行失败：${error.message}`);
    }
  }

  async function replayEvents(runId) {
    state.eventCount = 0;
    $("#eventCount").textContent = "0 事件";
    $("#timeline").innerHTML = "";
    try {
      const events = await fetchJSON(
        `/api/runs/${encodeURIComponent(runId)}/events/history`
      );
      events.forEach((event) => {
        addEvent(event.kind, event);
        updateRoles(event.kind, event);
        if (event.kind === "round_evaluated") updateMetrics(event.payload || {});
      });
    } catch (_) {
      /* 回放失败不影响结果展示 */
    }
    if (!state.eventCount) {
      $("#timeline").innerHTML = '<p class="empty">暂无事件记录。</p>';
    }
  }

  // -------------------------------------------------------------------
  // 结果渲染
  // -------------------------------------------------------------------

  function renderFailure(message) {
    const panel = $("#resultPanel");
    panel.classList.remove("hidden");
    panel.innerHTML = `
      <section class="panel">
        <div class="section-head">
          <div><span class="eyebrow">运行失败</span><h3>辩论中断</h3></div>
        </div>
        <div class="failure-box">${esc(message)}</div>
      </section>
    `;
  }

  function renderResult(detail) {
    const panel = $("#resultPanel");
    panel.classList.remove("hidden");

    if (detail.status === "failed") {
      renderFailure(detail.error || "运行失败，请检查模型配置或服务日志。");
      return;
    }

    const stable = detail.stable || {};
    const supported = stable.supported || [];
    const defeated = stable.defeated || [];
    const undecided = stable.undecided || [];
    const openQuestions = stable.open_questions || [];
    const divergences = stable.divergences || [];
    const rejected = stable.rejected_options || [];
    const summary = stable.evidence_summary || {};
    const rootStatus = stable.root_status || "undecided";
    const badgeClass = rootStatus === "supported" ? "" : rootStatus === "defeated" ? "red" : "amber";

    const confidence = detail.confidence || "—";
    const confidenceShort = confidence.includes("：")
      ? confidence.split("：")[0]
      : confidence;

    const statCards = [
      { label: "存活主张", value: supported.length, note: "通过攻击检验" },
      { label: "被证伪", value: defeated.length, note: "存在未决攻击" },
      { label: "未决质询", value: openQuestions.length, note: "仍需外部证据" },
      { label: "残余分歧", value: divergences.length, note: "保留人工裁决" },
    ]
      .map(
        (item) => `
        <div class="stat">
          <span>${item.label}</span>
          <strong>${item.value}</strong>
          <small>${item.note}</small>
        </div>`
      )
      .join("");

    const supportedHtml = supported.length
      ? `<div class="claim-list">${supported
          .map((claim) => claimCard(claim))
          .join("")}</div>`
      : `<div class="empty-state">没有主张通过攻击检验，请补充轮次或外部证据。</div>`;

    const defeatedHtml = defeated.length
      ? `<div class="claim-list">${defeated
          .map((claim) => claimCard(claim, true))
          .join("")}</div>`
      : `<div class="empty-state">没有被证伪的主张。</div>`;

    const undecidedHtml = undecided.length
      ? `<div class="claim-list">${undecided
          .map((claim) => claimCard(claim))
          .join("")}</div>`
      : "";

    const openHtml = openQuestions.length
      ? `<div class="claim-list">${openQuestions
          .map(
            (question) => `
          <article class="claim defeated">
            <div class="claim-head">
              <span class="claim-key">${esc(question.key)}</span>
              <span class="grade g-否决">${esc(STATUS_LABELS[question.status] || question.status)}</span>
              <span class="tag">${esc(question.by)} → ${esc(question.claim_ref || "结论")}</span>
            </div>
            <p class="claim-text">${esc(question.text)}</p>
            <ul class="claim-evidence"><li>证伪条件：${esc(question.falsify_if)}</li></ul>
          </article>`
          )
          .join("")}</div>`
      : `<div class="empty-state">所有质询均已闭环。</div>`;

    const divergenceHtml = divergences.length
      ? divergences
          .map(
            (item) => `
        <div class="divergence">
          <h4>${esc(item.point)}</h4>
          <div class="split">
            <div><b>A 主张</b><p>${esc(item.a_view)}</p></div>
            <div><b>B 主张</b><p>${esc(item.b_view)}</p></div>
          </div>
        </div>`
          )
          .join("")
      : `<div class="empty-state">无残余分歧。</div>`;

    const rejectedHtml = rejected.length
      ? rejected
          .map(
            (item) => `
        <div class="reject-item">
          <b>${esc(item.option)}</b>
          <p>${esc(item.reason)}</p>
        </div>`
          )
          .join("")
      : `<div class="empty-state">没有被否决的方案。</div>`;

    const questionRows = (detail.questions || [])
      .map(
        (question) => `
      <tr>
        <td class="mono">${esc(question.key)}</td>
        <td class="mono">${esc(question.by)} → ${esc(question.target)}</td>
        <td>${esc(question.text)}
          <div class="falsify">证伪：${esc(question.falsify_if)}</div>
          <div class="falsify">应答：${esc(question.answer || "—")}</div>
        </td>
        <td><span class="tag ${esc(question.status)}">${esc(STATUS_LABELS[question.status] || question.status)}</span></td>
      </tr>`
      )
      .join("");

    const revisionRows = (detail.revisions || [])
      .map(
        (revision) => `
      <tr>
        <td class="mono">R${esc(revision.round_no)} · ${esc(revision.actor)}</td>
        <td class="mono">${esc(revision.claim_ref || "结论")}</td>
        <td>${esc(revision.change)}<div class="falsify">${esc(revision.why)}</div></td>
      </tr>`
      )
      .join("");

    const roundRows = (detail.rounds || [])
      .map((round) => {
        const percent = Math.min(100, Math.max(0, Number(round.similarity) * 100));
        return `
        <div class="round-row">
          <span class="round-label">第 ${round.round_no} 轮</span>
          <span class="round-bar"><i style="width:${percent}%"></i></span>
          <span class="round-value">${percent.toFixed(0)}% · ${round.converged ? "收敛" : "继续"}</span>
        </div>`;
      })
      .join("");

    const assumptions = (stable.assumptions || [])
      .map((item) => `<li>${esc(item)}</li>`)
      .join("");

    const legend = Object.entries(stable.grade_legend || {})
      .map(([key, value]) => `<li><b>${esc(key)}</b>：${esc(value)}</li>`)
      .join("");

    panel.innerHTML = `
      <section class="verdict status-${esc(rootStatus)}">
        <div class="verdict-top">
          <span class="eyebrow">05 / 稳定答案</span>
          <span class="status-badge ${badgeClass}">${esc(ROOT_LABELS[rootStatus] || rootStatus)}</span>
        </div>
        <p class="verdict-conclusion">${esc(detail.conclusion || "暂无结论")}</p>
        <div class="verdict-meta">
          <span class="meta-chip">置信度 <strong>${esc(confidenceShort)}</strong></span>
          <span class="meta-chip">引擎 <strong>${esc(detail.provider)}</strong></span>
          <span class="meta-chip">轮次 <strong>${detail.rounds_done || 0} / ${detail.max_rounds}</strong></span>
          ${
            (detail.attachments || []).length
              ? `<span class="meta-chip">资料 <strong>${detail.attachments.length} 份</strong></span>`
              : ""
          }
          <span class="meta-chip">收敛 <strong>${esc(detail.convergence_reason || "—")}</strong></span>
        </div>
      </section>

      <div id="reportPanel"></div>
      <div id="paperPanel"></div>

      <div id="followupPanel"></div>

      <div class="stat-grid">${statCards}</div>

      <section class="panel">
        <div class="section-head">
          <div><span class="eyebrow">证据分级</span><h3>攻击存活集</h3></div>
          <span class="section-note">确认 ${summary.confirmed || 0} · 疑似 ${summary.suspected || 0} · 推测 ${summary.speculative || 0}</span>
        </div>
        ${supportedHtml}
      </section>

      <section class="panel">
        <div class="section-head">
          <div><span class="eyebrow">被否决</span><h3>攻击下失败的主张</h3></div>
          <span class="section-note">${defeated.length} 条</span>
        </div>
        ${defeatedHtml}
      </section>

      ${
        undecidedHtml
          ? `<section class="panel">
              <div class="section-head"><div><span class="eyebrow">悬而未决</span><h3>无法判定的主张</h3></div></div>
              ${undecidedHtml}
            </section>`
          : ""
      }

      <section class="panel">
        <div class="section-head">
          <div><span class="eyebrow">未决</span><h3>仍需验证的质询</h3></div>
          <span class="section-note">未决质询会持续攻击结论</span>
        </div>
        ${openHtml}
      </section>

      <div class="two-col">
        <section class="panel">
          <div class="section-head"><div><span class="eyebrow">分歧</span><h3>残余分歧</h3></div></div>
          ${divergenceHtml}
        </section>
        <section class="panel">
          <div class="section-head"><div><span class="eyebrow">否决</span><h3>被排除的方案</h3></div></div>
          ${rejectedHtml}
        </section>
      </div>

      <section class="panel">
        <div class="section-head">
          <div><span class="eyebrow">审计</span><h3>质询记录</h3></div>
          <span class="section-note">${(detail.questions || []).length} 条</span>
        </div>
        <div style="overflow-x:auto">
          <table class="data-table">
            <thead><tr><th>ID</th><th>路径</th><th>质询 / 证伪条件 / 应答</th><th>状态</th></tr></thead>
            <tbody>${questionRows || '<tr><td colspan="4">暂无质询</td></tr>'}</tbody>
          </table>
        </div>
      </section>

      <section class="panel">
        <div class="section-head">
          <div><span class="eyebrow">修订</span><h3>论证轨迹</h3></div>
          <span class="section-note">${(detail.revisions || []).length} 次修订</span>
        </div>
        <div style="overflow-x:auto">
          <table class="data-table">
            <thead><tr><th>轮次 / 角色</th><th>对象</th><th>改了什么 / 为什么</th></tr></thead>
            <tbody>${revisionRows || '<tr><td colspan="3">暂无修订</td></tr>'}</tbody>
          </table>
        </div>
      </section>

      <section class="panel">
        <div class="section-head">
          <div><span class="eyebrow">收敛</span><h3>轮次判定</h3></div>
          <span class="section-note">${esc(detail.convergence_reason || "")}</span>
        </div>
        ${roundRows || '<div class="empty-state">暂无轮次记录。</div>'}
      </section>

      ${
        assumptions || legend
          ? `<section class="panel">
              <div class="section-head"><div><span class="eyebrow">前提</span><h3>假设与分级口径</h3></div></div>
              <div class="two-col">
                <div>
                  <ul class="claim-evidence">${assumptions || "<li>未声明前提假设</li>"}</ul>
                </div>
                <div>
                  <ul class="claim-evidence">${legend}</ul>
                </div>
              </div>
            </section>`
          : ""
      }
    `;

    renderReport(detail);
    renderPaperOutline(detail, stable);
    renderFollowUps(detail, stable);
  }

  function renderReport(detail) {
    const wrap = $("#reportPanel");
    if (detail.mode !== "report" || !detail.report) { wrap.remove(); return; }
    const report = detail.report;
    const statuses = { filled: "已按资料补全", partial: "待完善", missing: "缺失" };
    const sections = (report.sections || []).map((section) => `<tr><td>${esc(section.name)}</td><td>${esc(statuses[section.status] || section.status)}</td><td>${esc(section.note || "")}</td></tr>`).join("");
    wrap.innerHTML = `<section class="panel">
      <div class="section-head"><div><span class="eyebrow">报告定稿</span><h3>完整度 ${esc(report.completeness)} / 100</h3></div><span class="section-note">模型审查结果，仍需人工核验</span></div>
      <p class="hint">模板：${esc(detail.template_name || "报告模板")} · 缺失事实不会编造，下载内容可能仍包含待补充项。</p>
      <div class="row"><a class="sample-chip" href="/api/runs/${encodeURIComponent(detail.id)}/report" download>下载 Markdown</a><a class="sample-chip" href="/api/runs/${encodeURIComponent(detail.id)}/report.docx" download>下载 Word</a></div>
      <div style="overflow-x:auto"><table class="data-table"><thead><tr><th>章节</th><th>状态</th><th>审查说明</th></tr></thead><tbody>${sections || '<tr><td colspan="3">暂无逐章审查结果</td></tr>'}</tbody></table></div>
      <h4>待补充清单</h4><ul class="claim-evidence">${(report.missing || []).map((item) => `<li>${esc(item)}</li>`).join("") || "<li>未列出缺失项，请核对原始资料。</li>"}</ul>
      ${(report.images || []).length ? `<h4>报告图片（${esc(report.images.length)} 张）</h4>${renderImages(report.images)}` : ""}
      <details><summary>查看报告正文</summary><pre style="white-space:pre-wrap;overflow-wrap:anywhere;font:inherit">${esc(report.markdown)}</pre></details>
    </section>`;
  }

  function renderPaperOutline(detail, stable) {
    const wrap = $("#paperPanel");
    if (!wrap) return;
    if ((detail.mode || "debate") !== "paper") {
      wrap.remove();
      return;
    }
    const supported = stable.supported || [];
    const defeated = stable.defeated || [];
    const open = stable.open_questions || [];
    const assumptions = stable.assumptions || [];

    const argumentsHtml = supported.length
      ? supported
          .map(
            (claim) => `
          <li class="paper-arg">
            <div class="paper-arg-head">
              <span>${esc(claim.key)}</span>
              <strong>${esc(claim.text)}</strong>
              <em>${esc(claim.grade)}</em>
            </div>
            <ul>${(claim.evidence || []).map((item) => `<li>${esc(item)}</li>`).join("") || "<li>暂无外部证据</li>"}</ul>
          </li>`
          )
          .join("")
      : `<li class="paper-arg empty">暂无论证在质询中存活，建议补充证据或调整中心论点。</li>`;

    const limitHtml =
      [
        ...open.map(
          (question) => `
        <li><span>未决</span>${esc(question.text)}${
            question.falsify_if
              ? `<small>证伪条件：${esc(question.falsify_if)}</small>`
              : ""
          }</li>`
        ),
        ...defeated.map(
          (claim) => `<li><span>反例</span>${esc(claim.text)}</li>`
        ),
      ].join("") || "<li>暂无明显反方质询。</li>";

    const assumptionHtml = assumptions.length
      ? assumptions.map((item) => `<li>${esc(item)}</li>`).join("")
      : "<li>模型未显式给出前提假设，建议补充概念界定。</li>";

    wrap.innerHTML = `
      <section class="panel paper-outline">
        <div class="section-head">
          <div><span class="eyebrow">论文论证结构</span><h3>中心论点与论证链</h3></div>
          <span class="section-note">自动整理 · 仍需人工核验文献</span>
        </div>
        <div class="paper-thesis">
          <span>中心论点</span>
          <p>${esc(detail.conclusion || "尚未形成中心论点。")}</p>
        </div>
        <div class="paper-block">
          <h4>论证链（质询存活的分论点）</h4>
          <ol class="paper-args">${argumentsHtml}</ol>
        </div>
        <div class="paper-grid">
          <div class="paper-block">
            <h4>反方质询 / 局限</h4>
            <ul class="paper-list">${limitHtml}</ul>
          </div>
          <div class="paper-block">
            <h4>前提假设 / 概念界定</h4>
            <ul class="paper-list">${assumptionHtml}</ul>
          </div>
        </div>
        <p class="paper-note">把未决质询当作论文的“讨论与局限”：能补证据的补证据，补不了的就明确写成适用范围。</p>
      </section>
    `;
  }

  function followUpSuggestions(detail, stable) {
    const items = [];
    const open = stable.open_questions || [];
    const divergences = stable.divergences || [];
    const defeated = stable.defeated || [];

    open.slice(0, 2).forEach((question) => {
      items.push({
        label: "补齐证据",
        text: `为了验证「${question.text}」，我们需要拿到哪些可观测的证据？`,
      });
    });
    divergences.slice(0, 1).forEach((item) => {
      items.push({
        label: "裁决分歧",
        text: `关于「${item.point}」，怎样用数据或实验裁决 A 与 B 的分歧？`,
      });
    });
    defeated.slice(0, 1).forEach((claim) => {
      items.push({
        label: "重开方案",
        text: `主张「${claim.text}」已被证伪，是否存在前提不同的替代方案？`,
      });
    });
    if (!items.length && detail.conclusion) {
      items.push({
        label: "推进落地",
        text: "基于上面的结论，给出一个 30 天内可验证的落地计划与回滚条件。",
      });
    }
    return items.slice(0, 3);
  }

  function renderFollowUps(detail, stable) {
    const wrap = $("#followupPanel");
    if (!wrap) return;
    const items = followUpSuggestions(detail, stable);
    if (!items.length) {
      wrap.remove();
      return;
    }
    wrap.innerHTML = `
      <section class="panel followup">
        <div class="section-head">
          <div><span class="eyebrow">继续追问</span><h3>把未决问题变成下一轮议题</h3></div>
          <span class="section-note">点击即可填入提问框</span>
        </div>
        <div class="followup-list">
          ${items
            .map(
              (item) => `
            <button type="button" class="followup-chip" data-question="${esc(item.text)}">
              <span>${esc(item.label)}</span>${esc(item.text)}
            </button>`
            )
            .join("")}
        </div>
      </section>
    `;
    wrap.querySelectorAll("[data-question]").forEach((button) => {
      button.addEventListener("click", () => {
        $("#question").value = button.dataset.question;
        updateQuestionHint();
        window.scrollTo({ top: 0, behavior: "smooth" });
        $("#question").focus({ preventScroll: true });
      });
    });
  }

  function claimCard(claim, defeated) {
    const grade = claim.grade || "推测";
    const evidence = (claim.evidence || [])
      .map((item) => `<li>${esc(item)}</li>`)
      .join("");
    return `
      <article class="claim ${defeated ? "defeated" : ""} grade-${esc(defeated ? "否决" : grade)}">
        <div class="claim-head">
          <span class="claim-key">${esc(claim.key)}</span>
          <span class="grade g-${esc(defeated ? "否决" : grade)}">${esc(defeated ? "已否决" : grade)}</span>
        </div>
        <p class="claim-text">${esc(claim.text)}</p>
        ${evidence ? `<ul class="claim-evidence">${evidence}</ul>` : ""}
      </article>
    `;
  }

  document.addEventListener("DOMContentLoaded", boot);
})();
