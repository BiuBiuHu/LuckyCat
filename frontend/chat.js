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

  let dashCache = null;

  function setBoardStatus(kind, text) {
    const dot = document.getElementById("boardStatusDot");
    const el = document.getElementById("boardStatusText");
    if (dot) dot.className = "dot " + kind;
    if (el) el.textContent = text;
  }

  function money(n) {
    if (n == null || Number.isNaN(Number(n))) return "—";
    return fmt.format(Number(n));
  }
  function pct(n) {
    if (n == null || Number.isNaN(Number(n))) return "—";
    const v = Number(n);
    return (v > 0 ? "+" : "") + fmt.format(v) + "%";
  }
  function tone(n) {
    if (n == null || Number.isNaN(Number(n)) || Number(n) === 0) return "";
    return Number(n) > 0 ? "up" : "down";
  }
  function actionClass(a) {
    if (a === "卖出" || a === "减仓") return "sell";
    if (a === "加仓" || a === "买入") return "add";
    if (a === "观望") return "watch";
    return "hold";
  }
  function priceBandText(band) {
    if (!band || (band.low == null && band.high == null)) return "—";
    return `${band.low ?? "—"}–${band.high ?? "—"}`;
  }

  function renderWhy(row) {
    const panel = document.getElementById("whyPanel");
    if (!panel || !row) return;
    const sig = row.signal || {};
    const facts = (sig.evidence || []).filter((e) => e && e.type === "FACT");
    const inferences = (sig.evidence || []).filter((e) => e && e.type === "INFERENCE");
    const other = (sig.evidence || []).filter(
      (e) => e && e.type !== "FACT" && e.type !== "INFERENCE"
    );
    const list = (items, empty) =>
      items.length
        ? `<ul>${items
            .map(
              (e) =>
                `<li>${esc(e.text || "")}${
                  e.source ? ` <span class="src">⟨${esc(e.source)}⟩</span>` : ""
                }</li>`
            )
            .join("")}</ul>`
        : `<div class="empty">${empty}</div>`;
    panel.innerHTML = `
      <div class="why-card">
        <h3>${esc(row.name || row.code)} · ${esc(sig.action || "观望")}</h3>
        <div style="display:flex;flex-wrap:wrap;gap:6px;margin-bottom:8px">
          <span class="pill ${actionClass(sig.action)}">${esc(sig.action || "观望")}</span>
          <span class="pill">置信 ${esc(sig.confidence || "—")}</span>
          <span class="pill gate-${esc(sig.liquidity_gate || "")}">门控 ${esc(sig.liquidity_gate || "—")}</span>
        </div>
        <p style="margin:0;font-size:0.9rem">${esc(sig.one_liner || "")}</p>
        <div class="sec"><h4>价位 / 止损 / 仓位</h4>
          <div class="mono">价位 ${esc(priceBandText(sig.price_band))}
止损 ${esc(sig.stop_loss != null ? String(sig.stop_loss) : "—")}
建议仓位 ${esc(sig.sizing || (row.max_weight_pct != null ? "上限 " + row.max_weight_pct + "%" : "—"))}</div>
        </div>
        <div class="sec"><h4>FACT</h4>${list(facts, "暂无 FACT")}</div>
        <div class="sec"><h4>推理</h4>${list(inferences.concat(other), "暂无推理")}</div>
        <div class="sec"><h4>失效条件</h4>
          ${(sig.invalid_if || []).length
            ? `<ul>${(sig.invalid_if || []).map((x) => `<li>${esc(x)}</li>`).join("")}</ul>`
            : `<div class="empty">—</div>`}
        </div>
        <div class="sec"><h4>规则</h4>
          <div class="mono">出场：${esc((sig.exit_rules || []).join("；") || "—")}
加仓：${esc((sig.add_rules || []).join("；") || "—")}
入场：${esc((sig.entry_rules || []).join("；") || "—")}</div>
        </div>
        <p class="disclaimer">${esc(sig.disclaimer || "研究信号，非投资建议；可能错误；盈亏自负。")}</p>
        <div class="report-actions" style="margin-top:10px">
          <button type="button" class="btn" id="btnAskWhy">问对话：为何这样判断</button>
          <button type="button" class="btn primary" id="btnVerifyRow">求证</button>
        </div>
      </div>`;
    const ask = document.getElementById("btnAskWhy");
    if (ask) {
      ask.onclick = () => {
        showView("chat");
        const q = `为什么建议对 ${row.name || row.code}（${row.code}）采取「${sig.action || "观望"}」？请引用信号卡证据说明。`;
        input.value = q;
        autoGrow();
        sendMessage(q);
      };
    }
    const ver = document.getElementById("btnVerifyRow");
    if (ver) {
      ver.onclick = () => {
        showView("chat");
        const q = `请对 ${row.name || row.code}（${row.code}）的「${sig.action || "观望"}」信号做求证复核。`;
        sendMessage(q, { verify: true });
      };
    }
  }

  function renderDashboard(data) {
    dashCache = data;
    const t = data.totals || {};
    const stats = document.getElementById("holdStats");
    stats.innerHTML = `
      <div class="stat"><div class="label">总市值</div><div class="value">${money(t.market_value)}</div></div>
      <div class="stat"><div class="label">总成本</div><div class="value">${money(t.cost_value)}</div></div>
      <div class="stat"><div class="label">相对成本</div><div class="value ${tone(t.pnl_vs_cost_pct)}">${pct(t.pnl_vs_cost_pct)}</div></div>
      <div class="stat"><div class="label">当日盈亏</div><div class="value ${tone(t.day_pnl)}">${money(t.day_pnl)}</div></div>
      <div class="stat"><div class="label">门控</div><div class="value"><span class="pill gate-${esc(data.liquidity_gate || "")}">${esc(data.liquidity_gate || "—")}</span></div></div>`;
    const disc = document.getElementById("dashDisclaimer");
    if (disc) disc.textContent = data.disclaimer || disc.textContent;
    const meta = document.getElementById("dashMeta");
    if (meta) {
      const c = data.board_counts || {};
      meta.textContent = `持仓 as_of ${data.as_of || "—"} · 信号 ${data.signals_as_of || "—"} · 行情 ${data.fetched_at || "—"} · 卖/减 ${c.sell || 0} · 加仓 ${c.add || 0} · 持有 ${c.hold || 0}`;
    }
    const body = document.getElementById("holdBody");
    const rows = data.rows || [];
    if (!rows.length) {
      body.innerHTML = `<tr><td colspan="8">暂无持仓。请检查 configs/portfolio.yaml。</td></tr>`;
      return;
    }
    body.innerHTML = rows
      .map((row, idx) => {
        const sig = row.signal || {};
        const action = sig.action || "观望";
        const stop =
          sig.stop_loss != null ? String(sig.stop_loss) : "—";
        return `<tr data-idx="${idx}">
          <td><div class="name">${esc(row.name || "")}</div><div class="code">${esc(row.code || "")}</div></td>
          <td>${money(row.cost)}</td>
          <td>${money(row.last)}</td>
          <td class="${tone(row.pnl_pct_vs_cost)}">${pct(row.pnl_pct_vs_cost)}<div class="code">${money(row.day_pnl)} · 当日 ${pct(row.day_pnl_pct)}</div></td>
          <td>${row.weight_pct != null ? money(row.weight_pct) + "%" : "—"}</td>
          <td><span class="pill ${actionClass(action)}">${esc(action)}</span>
            <div class="one-liner">${esc(sig.one_liner || "")}</div></td>
          <td><div>${esc(priceBandText(sig.price_band))}</div><div class="code">止损 ${esc(stop)}</div></td>
          <td><button type="button" class="why-btn" data-why="${idx}">为何</button></td>
        </tr>`;
      })
      .join("");
    body.querySelectorAll("[data-why]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const i = Number(btn.dataset.why);
        const row = (dashCache.rows || [])[i];
        body.querySelectorAll("tr").forEach((tr) => tr.classList.remove("row-active"));
        const tr = body.querySelector(`tr[data-idx="${i}"]`);
        if (tr) tr.classList.add("row-active");
        renderWhy(row);
      });
    });
  }

  function syncSidePanel(view) {
    const whyHead = document.getElementById("sideHeadWhy");
    const whyPanel = document.getElementById("whyPanel");
    const filesHead = document.getElementById("sideHeadFiles");
    const fileListEl = document.getElementById("fileList");
    const isChat = view === "chat";
    if (whyHead) whyHead.classList.toggle("hidden", isChat);
    if (whyPanel) whyPanel.classList.toggle("hidden", isChat);
    if (filesHead) filesHead.classList.toggle("hidden", !isChat);
    if (fileListEl) fileListEl.classList.toggle("hidden", !isChat);
  }

  function showView(view) {
    document.querySelectorAll(".nav-item[data-view]").forEach((b) => {
      b.classList.toggle("active", b.dataset.view === view);
    });
    document.getElementById("view-chat").classList.toggle("hidden", view !== "chat");
    document.getElementById("view-holdings").classList.toggle("hidden", view !== "holdings");
    document.getElementById("view-daily").classList.toggle("hidden", view !== "daily");
    syncSidePanel(view);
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
    setBoardStatus("busy", "加载大盘…");
    api("/api/dashboard")
      .then((d) => {
        renderDashboard(d);
        setBoardStatus("live", `已更新 · ${(d.rows || []).length} 只`);
      })
      .catch((e) => {
        setBoardStatus("err", String(e.message || e));
        document.getElementById("holdStats").textContent = String(e.message || e);
      });
  }

  const btnRefreshDash = document.getElementById("btnRefreshDash");
  if (btnRefreshDash) {
    btnRefreshDash.onclick = () => {
      setBoardStatus("busy", "刷新行情…");
      api("/api/refresh", { method: "POST" })
        .then(() => loadHoldings())
        .catch((e) => setBoardStatus("err", String(e.message || e)));
    };
  }
  const btnRunPortfolio = document.getElementById("btnRunPortfolio");
  if (btnRunPortfolio) {
    btnRunPortfolio.onclick = () => {
      if (busy) return;
      setBusy(true);
      setBoardStatus("busy", "持仓复盘中…");
      api("/api/run-portfolio", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ mode: runMode, async: false }),
      })
        .then(() => {
          loadHoldings();
          setBoardStatus("live", "复盘完成");
        })
        .catch((e) => setBoardStatus("err", String(e.message || e)))
        .finally(() => setBusy(false));
    };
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
      const wx = document.getElementById("wechatHint");
      if (wx) {
        wx.textContent = st.wechat_configured
          ? `微信已配置 · ${st.wechat_provider || ""}`
          : "微信未配置（WECHAT_PUSH_*）";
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
      showView("holdings");
      if (conversationId) {
        api(`/api/conversations/${encodeURIComponent(conversationId)}/files`)
          .then((d) => renderFiles(d.files || []))
          .catch(() => renderFiles([]));
      }
    });
})();
