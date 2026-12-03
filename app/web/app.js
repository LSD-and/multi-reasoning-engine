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
    run_completed: "收敛",
    run_failed: "失败",
    stream_end: "结束",
    stream_error: "异常",
  };

  const STATUS_LABELS = {
    pending: "排队中",
    running: "进行中",
    completed: "已完成",
    failed: "失败",
    answered: "已应答",
    open: "未决",
    unresolved: "未解决",
  };

  const ROOT_LABELS = {
    supported: "结论存活",
    defeated: "结论被证伪",
    undecided: "结论未定",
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
    const response = await fetch(url, options);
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
      const meta = await fetchJSON("/api/meta");
      state.meta = meta;
      hydrateMeta(meta);
    } catch (error) {
      console.error("加载元信息失败", error);
    }
    await loadHistory();
  }

  function hydrateMeta(meta) {
    $("#envPill").textContent = (meta.env || "dev").toUpperCase();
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
    if (!question.value.trim() && meta.sample_questions?.length) {
      question.value = meta.sample_questions[0];
    }
  }

  function bindEvents() {
    $("#submit").addEventListener("click", submitRun);
    $("#question").addEventListener("keydown", (event) => {
      if ((event.metaKey || event.ctrlKey) && event.key === "Enter") {
        event.preventDefault();
        submitRun();
      }
    });
  }

  // -------------------------------------------------------------------
  // 发起运行
  // -------------------------------------------------------------------

  async function submitRun() {
    const question = $("#question").value.trim();
    if (question.length < 4) {
      $("#question").focus();
      return;
    }
    const button = $("#submit");
    button.disabled = true;
    button.querySelector("span").textContent = "正在创建…";

    try {
      const run = await fetchJSON("/api/runs", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          question,
          max_rounds: Number($("#rounds").value),
          provider: $("#provider").value || "mock",
        }),
      });
      state.runId = run.id;
      state.totalRounds = run.max_rounds;
      prepareArena(run);
      connectStream(run.id);
      loadHistory();
    } catch (error) {
      window.alert(`创建运行失败：${error.message}`);
    } finally {
      button.disabled = false;
      button.querySelector("span").textContent = "启动辩论";
    }
  }

  function prepareArena(run) {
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
      const runs = await fetchJSON("/api/runs?limit=14");
      if (!runs.length) {
        container.innerHTML = '<p class="empty">暂无运行</p>';
        return;
      }
      container.innerHTML = runs
        .map(
          (run) => `
        <button class="history-item ${run.id === state.runId ? "active" : ""}" data-run="${esc(run.id)}">
          <span class="history-q">${esc(run.question)}</span>
          <span class="history-meta">
            <i class="dot ${esc(run.status)}"></i>${esc(STATUS_LABELS[run.status] || run.status)}
            <span>·</span>${fmtTime(run.created_at)}
            <span>·</span>${run.rounds_done || 0}R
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
      if (detail.status === "completed" || detail.status === "failed") {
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
          <span class="meta-chip">收敛 <strong>${esc(detail.convergence_reason || "—")}</strong></span>
        </div>
      </section>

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
