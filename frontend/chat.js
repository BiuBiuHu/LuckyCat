(() => {
  const cfg = window.__LUCKYCAT__ || {};
  const API_BASE = (cfg.apiBase || "").replace(/\/$/, "");
  const WS_URL =
    cfg.wsUrl ||
    `${location.protocol === "https:" ? "wss" : "ws"}://${location.host}${API_BASE}/ws`;

  const thread = document.getElementById("thread");
  const input = document.getElementById("input");
  const btnSend = document.getElementById("btnSend");
  const fileList = document.getElementById("fileList");
  const fileCount = document.getElementById("fileCount");
  const preview = document.getElementById("preview");
  const previewTitle = document.getElementById("previewTitle");
  const previewBody = document.getElementById("previewBody");

  let conversationId = localStorage.getItem("luckycat.conversation_id") || "";
  let runMode = "dry_run";
  let busy = false;
  let ws = null;
  let activeStepsEl = null;
  let lastReport = null;

  const fmt = new Intl.NumberFormat("zh-CN", { maximumFractionDigits: 2 });

  function api(path, opts) {
    return fetch(`${API_BASE}${path}`, opts).then(async (r) => {
      const data = await r.json().catch(() => ({}));
      if (!r.ok) throw new Error(data.detail || data.error || `HTTP ${r.status}`);
      return data;
    });
  }

  function setStatus(kind, text) {
    document.getElementById("statusDot").className = "dot " + kind;
    document.getElementById("statusText").textContent = text;
  }

  function setBusy(on) {
    busy = on;
    btnSend.disabled = on;
    input.disabled = on;
    setStatus(on ? "busy" : "live", on ? "研究执行中…" : "已连接");
  }

  function esc(s) {
    return String(s || "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  function addUser(text) {
    const el = document.createElement("div");
    el.className = "msg user";
    el.innerHTML = `<div class="bubble">${esc(text)}</div>`;
    thread.appendChild(el);
    thread.scrollTop = thread.scrollHeight;
  }

  function addAssistantShell() {
    const el = document.createElement("div");
    el.className = "msg assistant";
    el.innerHTML = `
      <div class="meta-line">LuckyCat · 研究助手</div>
      <div class="bubble">
        <div class="exec-wrap"></div>
        <div class="body-text">正在执行…</div>
        <div class="report-slot"></div>
        <div class="disclaimer">研究信号 ≠ 投资建议；可能错误或过时；盈亏自负。</div>
      </div>`;
    thread.appendChild(el);
    thread.scrollTop = thread.scrollHeight;
    const execWrap = el.querySelector(".exec-wrap");
    const details = document.createElement("details");
    details.className = "exec";
    details.open = true;
    details.innerHTML = `<summary><span>执行过程</span><span class="elapsed">计时中…</span></summary><ol></ol>`;
    execWrap.appendChild(details);
    activeStepsEl = details.querySelector("ol");
    const started = Date.now();
    const timer = setInterval(() => {
      const sec = ((Date.now() - started) / 1000).toFixed(1);
      const span = details.querySelector(".elapsed");
      if (span) span.textContent = `已用 ${sec}s`;
    }, 200);
    return {
      el,
      details,
      body: el.querySelector(".body-text"),
      reportSlot: el.querySelector(".report-slot"),
      stopTimer: (finalSec) => {
        clearInterval(timer);
        const span = details.querySelector(".elapsed");
        if (span) span.textContent = `耗时 ${finalSec != null ? finalSec : ((Date.now() - started) / 1000).toFixed(1)}s`;
      },
    };
  }

  function upsertStep(step, label, status, detail) {
    if (!activeStepsEl) return;
    let li = activeStepsEl.querySelector(`[data-step="${CSS.escape(step)}"]`);
    if (!li) {
      li = document.createElement("li");
      li.dataset.step = step;
      activeStepsEl.appendChild(li);
    }
    li.className = status === "done" ? "done" : "run";
    li.textContent = `${label}${detail ? " · " + detail : ""}${status === "done" ? " ✓" : " …"}`;
    thread.scrollTop = thread.scrollHeight;
  }

  function renderFiles(files) {
    const list = files || [];
    fileCount.textContent = String(list.length);
    if (!list.length) {
      fileList.innerHTML = `<div class="empty">跑完一轮后，报告会出现在这里。</div>`;
      return;
    }
    fileList.innerHTML = "";
    list.forEach((f) => {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "file-item";
      btn.innerHTML = `<div class="t">${esc(f.title || f.name)}</div>
        <div class="m">${esc(f.kind)} · ${esc(String(f.size))} B · ${esc(f.mtime || "")}</div>`;
      btn.onclick = () => openFile(f.name, f.title || f.name);
      fileList.appendChild(btn);
    });
  }

  async function openFile(name, title) {
    if (!conversationId) return;
    const r = await fetch(
      `${API_BASE}/api/conversations/${encodeURIComponent(conversationId)}/files/${encodeURIComponent(name)}`
    );
    if (!r.ok) throw new Error("读取文件失败");
    const text = await r.text();
    preview.classList.remove("hidden");
    previewTitle.textContent = title || name;
    previewBody.textContent = text;
  }

  function renderReportCard(slot, result) {
    const report = result.report || {};
    lastReport = result;
    slot.innerHTML = "";
    const card = document.createElement("div");
    card.className = "report-card";
    card.innerHTML = `
      <h3 class="title">${esc(report.title || "研究报告")}</h3>
      <p class="sub">Markdown · ${esc(report.filename || "")} · 意图 ${esc(result.intent || "")} · 门控 ${esc((result.summary || {}).gate || "—")}</p>
      <div class="report-actions">
        <button type="button" class="btn" data-act="open">打开报告</button>
        <button type="button" class="btn" data-act="download">下载</button>
        <button type="button" class="btn primary" data-act="verify">开始求证 →</button>
      </div>`;
    slot.appendChild(card);
    card.querySelector('[data-act="open"]').onclick = () => {
      preview.classList.remove("hidden");
      previewTitle.textContent = report.title || report.filename;
      previewBody.textContent = report.markdown || "";
    };
    card.querySelector('[data-act="download"]').onclick = () => {
      const blob = new Blob([report.markdown || ""], { type: "text/markdown;charset=utf-8" });
      const a = document.createElement("a");
      a.href = URL.createObjectURL(blob);
      a.download = report.filename || "report.md";
      a.click();
      URL.revokeObjectURL(a.href);
    };
    card.querySelector('[data-act="verify"]').onclick = () => {
      const q = input.dataset.lastQuery || "请对上一份报告做求证复核";
      sendMessage(q, { verify: true });
    };
  }

  function finishAssistant(ui, result) {
    ui.stopTimer(result.elapsed_s);
    ui.details.open = false;
    ui.body.textContent = result.assistant_text || "已完成。";
    renderReportCard(ui.reportSlot, result);
    if (result.conversation_id) {
      conversationId = result.conversation_id;
      localStorage.setItem("luckycat.conversation_id", conversationId);
    }
    renderFiles(result.files || []);
    thread.scrollTop = thread.scrollHeight;
  }

  async function sendMessage(text, opts = {}) {
    const message = (text || "").trim();
    if (!message || busy) return;
    input.dataset.lastQuery = message;
    addUser(message);
    input.value = "";
    autoGrow();
    setBusy(true);
    const ui = addAssistantShell();
    activeStepsEl = ui.details.querySelector("ol");

    // 同步请求：HTTP 等结果；期间 WS 推送 chat_step 更新执行过程
    try {
      const body = {
        message,
        mode: runMode,
        verify: !!opts.verify,
        async: false,
      };
      if (conversationId) body.conversation_id = conversationId;
      window.__lcChatWait = { ui }; // 供 WS 步骤绑定当前气泡
      const result = await api("/api/chat", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
      });
      finishAssistant(ui, result);
    } catch (e) {
      ui.stopTimer();
      ui.body.textContent = "执行失败：" + (e.message || e);
      upsertStep("error", "失败", "done", String(e.message || e));
      setStatus("err", "出错");
    } finally {
      setBusy(false);
      window.__lcChatWait = null;
      activeStepsEl = null;
    }
  }

  function connectWs() {
    try {
      ws = new WebSocket(WS_URL);
    } catch (e) {
      setStatus("err", "WS 不可用");
      return;
    }
    ws.onopen = () => setStatus("live", "已连接");
    ws.onclose = () => {
      setStatus("err", "WS 断开，3s 重连");
      setTimeout(connectWs, 3000);
    };
    ws.onmessage = (ev) => {
      let msg;
      try {
        msg = JSON.parse(ev.data);
      } catch {
        return;
      }
      if (msg.type === "chat_step" && msg.data) {
        const d = msg.data;
        if (conversationId && d.conversation_id && d.conversation_id !== conversationId) return;
        upsertStep(d.step || "step", d.label || d.step || "步骤", d.status || "running", d.detail || "");
      }
      if (msg.type === "status" && msg.data) {
        if (msg.data.running) setStatus("busy", "研究执行中…");
      }
    };
  }

  function autoGrow() {
    input.style.height = "auto";
    input.style.height = Math.min(140, input.scrollHeight) + "px";
  }

  document.getElementById("composer").addEventListener("submit", (e) => {
    e.preventDefault();
    sendMessage(input.value);
  });
  input.addEventListener("input", autoGrow);
  input.addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.shiftKey) {
      e.preventDefault();
      sendMessage(input.value);
    }
  });
  document.getElementById("chips").addEventListener("click", (e) => {
    const btn = e.target.closest("button[data-q]");
    if (!btn) return;
    input.value = btn.dataset.q;
    autoGrow();
    sendMessage(btn.dataset.q);
  });
  document.getElementById("btnClearConv").onclick = () => {
    conversationId = "";
    localStorage.removeItem("luckycat.conversation_id");
    renderFiles([]);
    preview.classList.add("hidden");
  };
  document.getElementById("btnClosePreview").onclick = () => preview.classList.add("hidden");

  function showView(view) {
    document.querySelectorAll(".nav-item[data-view]").forEach((b) => {
      b.classList.toggle("active", b.dataset.view === view);
    });
    document.getElementById("view-chat").classList.toggle("hidden", view !== "chat");
    document.getElementById("view-holdings").classList.toggle("hidden", view !== "holdings");
    document.getElementById("view-daily").classList.toggle("hidden", view !== "daily");
    if (view === "holdings") loadHoldings();
    if (view === "daily") loadDaily();
  }

  document.querySelectorAll(".nav-item[data-view]").forEach((btn) => {
    btn.addEventListener("click", () => showView(btn.dataset.view));
  });

  function loadDaily() {
    const alertBox = document.getElementById("alertBox");
    const ledgerBox = document.getElementById("ledgerBox");
    const alertPill = document.getElementById("alertPill");
    const ledgerPill = document.getElementById("ledgerPill");
    const alertMd = document.getElementById("alertMd");
    const windowBox = document.getElementById("windowBox");
    const windowPill = document.getElementById("windowPill");
    alertBox.textContent = "加载中…";
    ledgerBox.textContent = "加载中…";
    if (windowBox) windowBox.textContent = "加载中…";
    Promise.all([api("/api/alerts"), api("/api/ledger"), api("/api/release-window")])
      .then(([alerts, ledger, windowRes]) => {
        const a = alerts.alert;
        if (!a) {
          alertPill.textContent = "暂无";
          alertPill.className = "pill";
          alertBox.textContent = "还没有 alerts 文件。点「跑日更」生成。";
        } else {
          const n = a.n_changes != null ? a.n_changes : (a.changes || []).length;
          const notify = !!a.should_notify;
          alertPill.textContent = notify ? `${n} 条需关注` : "无卖/加仓变化";
          alertPill.className = "pill " + (notify ? "warn" : "ok");
          const lines = (a.lines || []).join("\n") || "—";
          alertBox.textContent =
            `as_of ${a.as_of || alerts.as_of}\n门控 ${a.liquidity_gate || "—"}\n` +
            `推送标记 ${notify ? "是" : "否"}\n\n${lines}`;
        }
        alertMd.textContent = alerts.latest_md || "";

        const L = ledger.ledger;
        if (!L) {
          ledgerPill.textContent = "暂无";
          ledgerPill.className = "pill";
          ledgerBox.textContent = "还没有纸面台账。点「跑日更」生成。";
        } else {
          const rows = L.rows || [];
          ledgerPill.textContent = `${rows.length} 行`;
          ledgerPill.className = "pill ok";
          const summary = rows
            .map((r) => `${r.name || r.code}: ${r.action || "—"} · 浮盈亏 ${r.pnl_pct ?? "—"}%`)
            .join("\n");
          ledgerBox.textContent =
            `as_of ${L.as_of || ledger.as_of}\n门控 ${L.liquidity_gate || "—"}\n模式 ${L.mode || "—"}\n\n` +
            (summary || "（空）");
        }

        const st = (windowRes && windowRes.state) || {};
        const count = st.trading_day_count || 0;
        const target = st.target_trading_days || 3;
        if (windowPill) {
          windowPill.textContent = st.complete ? `完成 ${count}/${target}` : `${count}/${target} 交易日`;
          windowPill.className = "pill " + (st.complete ? "ok" : "warn");
        }
        if (windowBox) {
          windowBox.textContent = windowRes.readme || JSON.stringify(st.days || [], null, 2) || "尚无观察记录";
        }
      })
      .catch((e) => {
        alertBox.textContent = String(e.message || e);
        ledgerBox.textContent = String(e.message || e);
        if (windowBox) windowBox.textContent = String(e.message || e);
      });
  }

  async function runDaily() {
    if (busy) return;
    setBusy(true);
    setStatus("busy", "日更运行中…");
    const btn = document.getElementById("btnRunDaily");
    if (btn) btn.disabled = true;
    try {
      const out = await api("/api/run-daily", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          mode: runMode,
          force: true,
          notify: false,
        }),
      });
      showView("daily");
      loadDaily();
      const n = (out.alerts && out.alerts.n_changes) || 0;
      setStatus("live", out.skipped ? "已跳过（非交易日）" : `日更完成 · 变化 ${n}`);
      if (out.skipped) {
        document.getElementById("alertBox").textContent = out.reason || "非交易日已跳过";
      }
    } catch (e) {
      setStatus("err", String(e.message || e));
    } finally {
      setBusy(false);
      if (btn) btn.disabled = false;
    }
  }

  const btnRunDaily = document.getElementById("btnRunDaily");
  if (btnRunDaily) btnRunDaily.onclick = () => runDaily();
  const btnDailyChip = document.getElementById("btnDailyChip");
  if (btnDailyChip) {
    btnDailyChip.onclick = (e) => {
      e.preventDefault();
      runDaily();
    };
  }

  function loadHoldings() {
    api("/api/holdings")
      .then((d) => {
        const rows = d.positions || d.holdings || [];
        const body = document.getElementById("holdBody");
        const stats = document.getElementById("holdStats");
        stats.textContent = `共 ${rows.length} 只 · 更新 ${d.fetched_at || "—"}`;
        body.innerHTML = rows
          .map((p) => {
            const chg = p.day_pnl_pct ?? p.change_pct ?? p.pct_chg;
            const pnl = p.pnl_pct_vs_cost ?? p.pnl_pct;
            const px = p.last ?? p.price;
            const tone = (n) => (n == null || n === 0 ? "" : n > 0 ? "up" : "down");
            return `<tr>
              <td>${esc(p.name || "")} <span style="color:var(--muted)">${esc(p.code || "")}</span></td>
              <td>${px != null ? fmt.format(px) : "—"}</td>
              <td class="${tone(chg)}">${chg == null ? "—" : (chg > 0 ? "+" : "") + fmt.format(chg) + "%"}</td>
              <td class="${tone(pnl)}">${pnl == null ? "—" : (pnl > 0 ? "+" : "") + fmt.format(pnl) + "%"}</td>
              <td>${p.weight_pct != null ? fmt.format(p.weight_pct) + "%" : "—"}</td>
            </tr>`;
          })
          .join("");
      })
      .catch((e) => {
        document.getElementById("holdStats").textContent = String(e.message || e);
      });
  }

  api("/api/status")
    .then((st) => {
      runMode = st.default_mode || (st.llm_ready ? "llm" : "dry_run");
      const hint = document.getElementById("modeHint");
      if (hint) {
        hint.textContent = st.llm_ready
          ? `模式 llm · ${st.llm_model || "qwen-flash"}`
          : "模式 dry_run（未配置 Key）";
      }
      const fh = document.getElementById("feishuHint");
      if (fh) {
        fh.textContent = st.feishu_configured
          ? "飞书 Webhook 已配置"
          : "飞书未配置（.env FEISHU_WEBHOOK 为空）";
      }
      const wh = document.getElementById("windowHint");
      const win = st.release_window || {};
      if (wh) {
        const c = win.trading_day_count || 0;
        const t = win.target_trading_days || 3;
        wh.textContent = win.complete
          ? `观察窗口已完成 ${c}/${t}`
          : `观察窗口 ${c}/${t} 交易日`;
      }
    })
    .catch(() => {
      runMode = "dry_run";
    })
    .finally(() => {
      connectWs();
      if (conversationId) {
        api(`/api/conversations/${encodeURIComponent(conversationId)}/files`)
          .then((d) => renderFiles(d.files || []))
          .catch(() => renderFiles([]));
      }
    });
})();
