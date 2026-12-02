/* FlowMusic API control room — vanilla JS, no build step. */
(() => {
  "use strict";

  const API_KEY_STORAGE = "flowmusic-api-key";
  const state = {
    apiKey: localStorage.getItem(API_KEY_STORAGE) || "",
    filter: "all",
    search: "",
    tasks: [],
    selectedTaskId: null,
    modelsLoaded: false,
    eventAbort: null,
    pollTimer: null,
    refreshMs: 3000,
    // Timers live on the state object so handlers defined earlier in the file
    // can reset them without hitting a temporal-dead-zone error on a later `let`.
    accountLoadedAt: 0,
    modelsFailedAt: 0,
  };

  const $ = (id) => document.getElementById(id);
  const el = {
    version: $("version-label"),
    sessionDot: $("session-dot"),
    sessionEmail: $("session-email"),
    credits: $("credits-value"),
    tier: $("tier-value"),
    running: $("stat-running"),
    runningFoot: $("stat-running-foot"),
    queued: $("stat-queued"),
    completed: $("stat-completed"),
    failed: $("stat-failed"),
    p95: $("stat-p95"),
    rps: $("stat-rps"),
    breaker: $("stat-breaker"),
    breakerFoot: $("stat-breaker-foot"),
    taskList: $("task-list"),
    taskEmpty: $("task-empty"),
    liveDot: $("live-dot"),
    form: $("generate-form"),
    submitBtn: $("submit-btn"),
    formStatus: $("form-status"),
    model: $("model"),
    mode: $("mode"),
    count: $("count"),
    prompt: $("prompt"),
    tags: $("tags"),
    title: $("title"),
    lyrics: $("lyrics"),
    instrumental: $("instrumental"),
    search: $("task-search"),
    drawer: $("drawer"),
    drawerClose: $("drawer-close"),
    drawerKicker: $("drawer-kicker"),
    drawerTitle: $("drawer-title"),
    drawerBar: $("drawer-bar"),
    drawerStage: $("drawer-stage"),
    drawerProgress: $("drawer-progress"),
    drawerKv: $("drawer-kv"),
    drawerEvents: $("drawer-events"),
    drawerSongs: $("drawer-songs"),
    drawerRaw: $("drawer-raw"),
    scrim: $("scrim"),
    keyDialog: $("key-dialog"),
    keyInput: $("key-input"),
    keyForm: $("key-form"),
    keyBtn: $("api-key-btn"),
    cookieDialog: $("cookie-dialog"),
    cookieForm: $("cookie-form"),
    cookieBtn: $("cookie-btn"),
    cookiePart0: $("cookie-part-0"),
    cookiePart1: $("cookie-part-1"),
    cookieStatus: $("cookie-status"),
    cookieCancel: $("cookie-cancel"),
    cookieSave: $("cookie-save"),
    toasts: $("toasts"),
  };

  /* --------------------------------------------------------------- helpers */
  function escapeHtml(value) {
    return String(value ?? "").replace(/[&<>"']/g, (ch) => ({
      "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
    }[ch]));
  }

  function fmtDuration(seconds) {
    if (seconds == null) return "—";
    const s = Math.max(0, Math.round(seconds));
    if (s < 60) return `${s}s`;
    const m = Math.floor(s / 60);
    const rest = s % 60;
    if (m < 60) return `${m}m ${String(rest).padStart(2, "0")}s`;
    return `${Math.floor(m / 60)}h ${String(m % 60).padStart(2, "0")}m`;
  }

  function fmtNumber(value) {
    if (value == null || Number.isNaN(Number(value))) return "—";
    return Number(value).toLocaleString("en-US", { maximumFractionDigits: 0 });
  }

  function fmtRelative(iso) {
    if (!iso) return "—";
    const then = new Date(iso).getTime();
    if (Number.isNaN(then)) return "—";
    const diff = Math.max(0, Date.now() - then) / 1000;
    if (diff < 60) return `${Math.round(diff)}s ago`;
    if (diff < 3600) return `${Math.round(diff / 60)}m ago`;
    if (diff < 86400) return `${Math.round(diff / 3600)}h ago`;
    return `${Math.round(diff / 86400)}d ago`;
  }

  function toast(message, type = "info") {
    const node = document.createElement("div");
    node.className = `toast${type === "error" ? " error" : ""}`;
    node.textContent = message;
    el.toasts.appendChild(node);
    setTimeout(() => node.remove(), 4200);
  }

  function statusClass(status) {
    return ["completed", "failed", "running", "queued", "needs_input"].includes(status) ? status : "";
  }

  function setFormStatus(message, type = "") {
    el.formStatus.textContent = message || "";
    el.formStatus.className = `form-status${type ? ` ${type}` : ""}`;
  }

  /* ------------------------------------------------------------------ api */
  async function api(path, options = {}) {
    const headers = new Headers(options.headers || {});
    headers.set("Accept", "application/json");
    if (state.apiKey) headers.set("X-API-Key", state.apiKey);
    if (options.body && !headers.has("Content-Type")) headers.set("Content-Type", "application/json");
    const response = await fetch(path, { ...options, headers });
    const text = await response.text();
    let payload = null;
    try { payload = text ? JSON.parse(text) : null; } catch { payload = { raw: text }; }
    if (!response.ok) {
      const err = payload && payload.error ? payload.error : {};
      const error = new Error(err.message || `HTTP ${response.status}`);
      error.code = err.code;
      error.status = response.status;
      // Only our own key gate deserves the dialog. An expired FlowMusic session
      // is a different problem and must not hijack the UI on every poll.
      if (response.status === 401 && err.code !== "session_expired") openKeyDialog();
      throw error;
    }
    return payload;
  }

  function openKeyDialog() {
    el.keyInput.value = state.apiKey;
    if (typeof el.keyDialog.showModal === "function") el.keyDialog.showModal();
    else el.keyDialog.setAttribute("open", "");
  }

  el.keyBtn.addEventListener("click", openKeyDialog);
  el.keyForm.addEventListener("submit", (event) => {
    const submitter = event.submitter;
    if (submitter && submitter.value === "cancel") return;
    event.preventDefault();
    state.apiKey = el.keyInput.value.trim();
    localStorage.setItem(API_KEY_STORAGE, state.apiKey);
    el.keyDialog.close();
    state.modelsLoaded = false;
    state.modelsFailedAt = 0;
    refreshAll();
    toast("API key saved");
  });

  /* ------------------------------------------------------- session import */
  function openCookieDialog() {
    setCookieStatus("");
    if (typeof el.cookieDialog.showModal === "function") el.cookieDialog.showModal();
    else el.cookieDialog.setAttribute("open", "");
    el.cookiePart0.focus();
  }

  function setCookieStatus(message, kind = "") {
    el.cookieStatus.textContent = message || "";
    el.cookieStatus.className = `cookie-status${kind ? ` ${kind}` : ""}`;
  }

  // Users paste values that may already carry the `name=` prefix or surrounding
  // quotes; normalise both so the join below stays correct.
  function cleanCookieChunk(raw) {
    return String(raw || "")
      .replace(/^\s*sb-sb-auth-token(\.\d+)?\s*=\s*/, "")
      .trim()
      .replace(/^["']|["']$/g, "")
      .replace(/\s+/g, "");
  }

  el.cookieBtn.addEventListener("click", openCookieDialog);
  el.cookieCancel.addEventListener("click", () => el.cookieDialog.close());

  el.cookieForm.addEventListener("submit", async (event) => {
    event.preventDefault();
    const first = cleanCookieChunk(el.cookiePart0.value);
    const second = cleanCookieChunk(el.cookiePart1.value);
    if (!first) {
      setCookieStatus("Paste sb-sb-auth-token.0 first.", "bad");
      el.cookiePart0.focus();
      return;
    }
    // Chunks are concatenated in numeric order with no separator; that joined
    // string is exactly what the server decodes.
    const joined = first + second;
    el.cookieSave.disabled = true;
    setCookieStatus("Importing…");
    try {
      const result = await api("/v1/account/session/import", {
        method: "POST",
        body: JSON.stringify({ value: joined }),
      });
      setCookieStatus(`Session imported for ${result.email || "this account"}.`, "ok");
      el.cookiePart0.value = "";
      el.cookiePart1.value = "";
      state.modelsLoaded = false;
      state.modelsFailedAt = 0;
      state.accountLoadedAt = 0;
      await refreshAll();
      toast("Session updated");
      el.cookieDialog.close();
    } catch (error) {
      setCookieStatus(error.message || "Import failed.", "bad");
    } finally {
      el.cookieSave.disabled = false;
    }
  });

  /* -------------------------------------------------------------- overview */
  async function loadOverview() {
    try {
      const status = await api("/v1/status");
      const session = status.session || {};
      el.version.textContent = `v${status.version || "?"}`;
      el.sessionDot.className = `dot ${session.logged_in ? "ok" : "bad"}`;
      if (session.logged_in) {
        el.sessionEmail.textContent = session.email || "signed in";
        el.sessionEmail.removeAttribute("title");
        el.cookieBtn.classList.remove("needs-action");
        el.cookieBtn.removeAttribute("title");
        el.cookieBtn.textContent = "Update cookie";
      } else {
        // Surface the real cause: "expired" alone leaves the user guessing.
        el.sessionEmail.textContent = session.error ? "session expired — paste a fresh cookie" : "not signed in";
        el.sessionEmail.title = session.error || "";
        // Point at the fix instead of only describing the problem.
        el.cookieBtn.classList.add("needs-action");
        el.cookieBtn.title = session.error || "Paste a fresh sb-sb-auth-token export";
        el.cookieBtn.textContent = "Fix session";
      }
      el.running.textContent = String(status.tasks?.running ?? 0);
      el.runningFoot.textContent = `of ${status.runner?.max_workers ?? 0} workers · ${status.runner?.sse_subscribers ?? 0} SSE`;
      el.queued.textContent = String(status.tasks?.queued ?? 0);
      el.completed.textContent = String(status.tasks?.completed ?? 0);
      el.failed.textContent = String(status.tasks?.failed ?? 0);
      const breaker = status.circuit_breaker || {};
      el.breaker.textContent = breaker.state || "closed";
      el.breaker.className = `stat-value ${breaker.state === "open" ? "is-bad" : breaker.state === "half_open" ? "is-warn" : "is-ok"}`;
      el.breakerFoot.textContent = breaker.state === "open"
        ? `retry in ${Math.ceil(breaker.reopen_in_s || 0)}s`
        : `${breaker.consecutive_failures || 0} consecutive failures`;
    } catch (error) {
      el.sessionDot.className = "dot bad";
      el.sessionEmail.textContent = error.message;
    }
  }

  // Account data changes slowly; refresh it much less often than the task table.
  // Stamp the clock on failure too, otherwise a dead session is re-polled every
  // tick and the console fills with 401s.
  async function loadAccount(force = false) {
    if (!force && Date.now() - state.accountLoadedAt < 30000) return;
    state.accountLoadedAt = Date.now();
    try {
      const account = await api("/v1/account");
      const credits = account.credits || {};
      el.credits.textContent = fmtNumber(credits.remaining);
      el.tier.textContent = (account.subscription || {}).subscription_tier || "—";
    } catch { /* account endpoint is optional for the dashboard */ }
  }

  async function loadMetrics() {
    try {
      const metrics = await api("/v1/metrics");
      const latency = metrics.latency_ms || {};
      el.p95.innerHTML = `${fmtNumber(latency.p95)}<small>ms</small>`;
      el.rps.textContent = `${fmtNumber(metrics.requests?.total)} req · ${metrics.requests?.errors_5xx || 0} 5xx`;
    } catch { /* metrics are informative only */ }
  }

  // A failed lookup is not retried on the next poll: bisecting the upstream on
  // every 2 s tick just buries the real error in console noise.
  async function loadModels() {
    if (state.modelsLoaded) return;
    if (state.modelsFailedAt && Date.now() - state.modelsFailedAt < 60000) return;
    try {
      const payload = await api("/v1/models");
      const models = payload.data || [];
      el.model.innerHTML = "";
      for (const model of models) {
        const option = document.createElement("option");
        option.value = model.id;
        option.textContent = model.is_default ? `${model.id} (default)` : model.id;
        el.model.appendChild(option);
      }
      const preferred = models.find((model) => model.is_default) || models[0];
      if (preferred) el.model.value = preferred.id;
      state.modelsLoaded = true;
      state.modelsFailedAt = 0;
    } catch { state.modelsFailedAt = Date.now(); /* keep the empty select; server validates */ }
  }

  /* ----------------------------------------------------------------- tasks */
  function taskMatchesFilter(task) {
    if (state.filter === "active") return task.status === "queued" || task.status === "running";
    if (state.filter !== "all") return task.status === state.filter;
    return true;
  }

  function renderTasks() {
    const needle = state.search.trim().toLowerCase();
    const visible = state.tasks.filter((task) => {
      if (!taskMatchesFilter(task)) return false;
      if (!needle) return true;
      return `${task.task_id} ${task.prompt || ""}`.toLowerCase().includes(needle);
    });
    el.taskEmpty.hidden = visible.length > 0;
    el.taskList.innerHTML = visible.map((task) => {
      const progress = Math.max(0, Math.min(100, Number(task.progress) || 0));
      const barClass = task.status === "failed" ? "is-failed"
        : task.status === "completed" ? "is-done"
        : task.status === "queued" ? "is-idle" : "";
      return `
        <div class="task-row" role="button" tabindex="0" data-task-id="${escapeHtml(task.task_id)}">
          <div class="task-main">
            <p class="task-prompt">${escapeHtml(task.prompt || "(no prompt)")}</p>
            <p class="task-sub">${escapeHtml(task.task_id)} · ${escapeHtml(task.kind)}</p>
          </div>
          <span class="badge ${statusClass(task.status)}">${escapeHtml(task.progress_label || task.status)}</span>
          <div class="task-stage">
            <div class="bar ${barClass}"><span style="width:${progress}%"></span></div>
            <span class="task-stage-label">${escapeHtml(task.stage || "")} · ${progress.toFixed(0)}%</span>
          </div>
          <span class="task-meta hide-md">${escapeHtml(fmtDuration(task.elapsed_s))}</span>
          <span class="task-meta">${escapeHtml(fmtRelative(task.created_at))}</span>
        </div>`;
    }).join("");

    el.taskList.querySelectorAll(".task-row").forEach((row) => {
      const open = () => openDrawer(row.dataset.taskId);
      row.addEventListener("click", open);
      row.addEventListener("keydown", (event) => {
        if (event.key === "Enter" || event.key === " ") { event.preventDefault(); open(); }
      });
    });
  }

  async function loadTasks() {
    const params = new URLSearchParams({ limit: "50" });
    if (state.filter !== "all" && state.filter !== "active") params.set("status", state.filter);
    if (state.filter === "active") params.set("active_only", "true");
    try {
      const payload = await api(`/v1/music/tasks?${params}`);
      state.tasks = payload.data || [];
      renderTasks();
      el.liveDot.classList.add("pulse");
      setTimeout(() => el.liveDot.classList.remove("pulse"), 350);
      if (state.selectedTaskId) refreshDrawer(state.selectedTaskId, { silent: true });
    } catch { /* surfaced by the overview call */ }
  }

  document.querySelectorAll(".seg-btn").forEach((button) => {
    button.addEventListener("click", () => {
      document.querySelectorAll(".seg-btn").forEach((other) => {
        other.classList.remove("active");
        other.setAttribute("aria-selected", "false");
      });
      button.classList.add("active");
      button.setAttribute("aria-selected", "true");
      state.filter = button.dataset.filter;
      loadTasks();
    });
  });

  el.search.addEventListener("input", (event) => {
    state.search = event.target.value;
    renderTasks();
  });

  /* ---------------------------------------------------------------- drawer */
  function openDrawer(taskId) {
    state.selectedTaskId = taskId;
    el.drawer.hidden = false;
    el.scrim.hidden = false;
    refreshDrawer(taskId);
    startEventStream(taskId);
  }

  function closeDrawer() {
    state.selectedTaskId = null;
    el.drawer.hidden = true;
    el.scrim.hidden = true;
    stopEventStream();
  }

  el.drawerClose.addEventListener("click", closeDrawer);
  el.scrim.addEventListener("click", closeDrawer);
  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape" && !el.drawer.hidden) closeDrawer();
  });

  function renderSongs(songs) {
    if (!songs || !songs.length) {
      el.drawerSongs.innerHTML = `<p class="muted">No songs yet.</p>`;
      return;
    }
    el.drawerSongs.innerHTML = songs.map((song) => {
      const cover = song.image_url
        ? `<img class="song-cover" src="${escapeHtml(song.image_url)}" alt="" loading="lazy">`
        : `<div class="song-cover"></div>`;
      const downloads = song.downloads || {};
      const actions = [
        downloads.m4a ? `<a href="#" data-download="${escapeHtml(downloads.m4a)}" data-filename="${escapeHtml(song.id || "song")}.m4a">m4a</a>` : "",
        downloads.wav ? `<a href="#" data-download="${escapeHtml(downloads.wav)}" data-filename="${escapeHtml(song.id || "song")}.wav">wav</a>` : "",
        song.web_url ? `<a href="${escapeHtml(song.web_url)}" target="_blank" rel="noreferrer">open</a>` : "",
      ].join("");
      return `
        <div class="song-card">
          ${cover}
          <div>
            <p class="song-title">${escapeHtml(song.title || "(untitled)")}</p>
            <p class="song-meta">${escapeHtml(song.id || "")} · ${fmtDuration(song.duration)}</p>
          </div>
          <div class="song-actions">${actions}</div>
        </div>`;
    }).join("");

    el.drawerSongs.querySelectorAll("[data-download]").forEach((link) => {
      link.addEventListener("click", async (event) => {
        event.preventDefault();
        await downloadWithKey(link.dataset.download, link.dataset.filename);
      });
    });
  }

  async function downloadWithKey(path, filename) {
    try {
      const headers = state.apiKey ? { "X-API-Key": state.apiKey } : {};
      const response = await fetch(path, { headers });
      if (!response.ok) throw new Error(`HTTP ${response.status}`);
      const blob = await response.blob();
      const url = URL.createObjectURL(blob);
      const anchor = document.createElement("a");
      anchor.href = url;
      anchor.download = filename;
      document.body.appendChild(anchor);
      anchor.click();
      anchor.remove();
      URL.revokeObjectURL(url);
    } catch (error) {
      toast(`Download failed: ${error.message}`, "error");
    }
  }

  async function refreshDrawer(taskId, { silent = false } = {}) {
    try {
      const task = await api(`/v1/music/tasks/${taskId}`);
      if (state.selectedTaskId !== taskId) return;
      const progress = Math.max(0, Math.min(100, Number(task.progress) || 0));
      el.drawerKicker.textContent = `${task.kind} · ${task.task_id}`;
      el.drawerTitle.textContent = task.prompt || "(no prompt)";
      el.drawerBar.style.width = `${progress}%`;
      el.drawerBar.parentElement.className = `bar ${task.status === "failed" ? "is-failed" : task.status === "completed" ? "is-done" : ""}`;
      el.drawerStage.textContent = `${task.progress_label || task.stage} · estimate`;
      el.drawerProgress.textContent = `${progress.toFixed(0)}% · ${fmtDuration(task.elapsed_s)}`;
      const rows = [
        ["status", task.status],
        ["stage", task.stage],
        ["model", task.model || "—"],
        ["conversation", task.conversation_id || "—"],
        ["created", task.created_at],
        ["updated", task.updated_at],
        ["completed", task.completed_at || "—"],
        ["webhook", task.webhook ? `${task.webhook.status} (${task.webhook.attempts} attempts)` : "—"],
      ];
      el.drawerKv.innerHTML = rows.map(([key, value]) =>
        `<dt>${escapeHtml(key)}</dt><dd>${escapeHtml(value)}</dd>`).join("");
      renderSongs((task.result || {}).songs || []);
      el.drawerRaw.textContent = JSON.stringify(task, null, 2);
    } catch (error) {
      if (!silent) toast(error.message, "error");
    }
  }

  async function loadEvents(taskId) {
    // This endpoint returns text/event-stream even with follow=false, so read
    // it as text instead of going through the JSON helper.
    try {
      const headers = { Accept: "text/event-stream" };
      if (state.apiKey) headers["X-API-Key"] = state.apiKey;
      const response = await fetch(`/v1/music/tasks/${taskId}/events?follow=false`, { headers });
      if (!response.ok) return;
      renderEventsText(await response.text());
    } catch { /* SSE will still provide live events */ }
  }

  function eventClass(type) {
    if (type === "task.completed" || type === "task.failed" || type === "task.needs_input") return "terminal";
    if (type === "task.progress") return "progress";
    return "";
  }

  function renderEvent(event) {
    const type = event.type || "event";
    const stage = event.stage || "";

    const item = document.createElement("li");
    const seq = document.createElement("span");
    seq.className = "seq";
    seq.textContent = `#${event.seq ?? "—"}`;

    const detail = document.createElement("span");
    const label = document.createElement("span");
    label.className = `etype ${eventClass(type)}`.trim();
    label.textContent = type;
    detail.append(label, stage ? ` · ${stage}` : "");

    item.append(seq, detail);
    el.drawerEvents.appendChild(item);
    while (el.drawerEvents.children.length > 200) el.drawerEvents.firstElementChild.remove();
    el.drawerEvents.scrollTop = el.drawerEvents.scrollHeight;
  }

  function renderEventsText(raw) {
    el.drawerEvents.replaceChildren();
    for (const line of String(raw || "").split("\n")) {
      if (!line.startsWith("data: ")) continue;
      try { renderEvent(JSON.parse(line.slice(6))); } catch { /* ignore malformed frame */ }
    }
  }

  async function startEventStream(taskId) {
    stopEventStream();
    el.drawerEvents.innerHTML = "";
    await loadEvents(taskId);
    const controller = new AbortController();
    state.eventAbort = controller;
    const headers = { Accept: "text/event-stream" };
    if (state.apiKey) headers["X-API-Key"] = state.apiKey;
    try {
      const response = await fetch(`/v1/music/tasks/${taskId}/events`, { headers, signal: controller.signal });
      if (!response.ok || !response.body) return;
      const reader = response.body.getReader();
      const decoder = new TextDecoder();
      let buffer = "";
      while (true) {
        const { value, done } = await reader.read();
        buffer += done ? decoder.decode() : decoder.decode(value, { stream: true });
        let split;
        while ((split = buffer.indexOf("\n\n")) >= 0) {
          const frame = buffer.slice(0, split);
          buffer = buffer.slice(split + 2);
          for (const line of frame.split("\n")) {
            if (!line.startsWith("data: ")) continue;
            try {
              const event = JSON.parse(line.slice(6));
              if (event.type === "task.progress" || event.type.startsWith("task.")) {
                renderEvent(event);
                if (event.type.startsWith("task.") && ["task.completed", "task.failed", "task.needs_input", "task.cancelled"].includes(event.type)) {
                  refreshDrawer(taskId, { silent: true });
                }
              }
            } catch { /* partial frame, ignore */ }
          }
        }
        if (done) break;
      }
    } catch (error) {
      if (error.name !== "AbortError") { /* stream ended, polling still refreshes */ }
    }
  }

  function stopEventStream() {
    if (state.eventAbort) {
      state.eventAbort.abort();
      state.eventAbort = null;
    }
  }

  /* -------------------------------------------------------------- composer */
  el.form.addEventListener("submit", async (event) => {
    event.preventDefault();
    const prompt = el.prompt.value.trim();
    if (!prompt) { setFormStatus("Prompt is required.", "error"); return; }
    el.submitBtn.disabled = true;
    setFormStatus("Queueing…");
    const tags = el.tags.value.split(",").map((tag) => tag.trim()).filter(Boolean);
    const body = {
      prompt,
      model: el.model.value || undefined,
      tags: tags.length ? tags : undefined,
      title: el.title.value.trim() || undefined,
      lyrics: el.lyrics.value.trim() || undefined,
      instrumental: el.instrumental.checked,
      mode: el.mode.value,
      count: Number(el.count.value) || 1,
    };
    try {
      const task = await api("/v1/music/generations", { method: "POST", body: JSON.stringify(body) });
      setFormStatus(`Queued ${task.task_id}`, "ok");
      toast(`Generation queued: ${task.task_id}`);
      el.prompt.value = "";
      el.lyrics.value = "";
      await loadTasks();
    } catch (error) {
      setFormStatus(error.message, "error");
      toast(error.message, "error");
    } finally {
      el.submitBtn.disabled = false;
      setTimeout(() => setFormStatus(""), 6000);
    }
  });

  /* --------------------------------------------------------------- polling */
  async function refreshAll() {
    await Promise.all([loadOverview(), loadMetrics(), loadModels(), loadTasks(), loadAccount()]);
  }

  function schedulePolling() {
    if (state.pollTimer) clearInterval(state.pollTimer);
    state.pollTimer = setInterval(() => {
      if (!document.hidden) refreshAll();
    }, state.refreshMs);
  }

  document.addEventListener("visibilitychange", () => {
    if (!document.hidden) refreshAll();
  });

  async function boot() {
    await refreshAll();
    schedulePolling();
  }

  boot();
})();
