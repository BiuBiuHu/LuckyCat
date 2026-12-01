(() => {
  const cfg = window.__LUCKYCAT__ || {};
  const API_BASE = (cfg.apiBase || "").replace(/\/$/, "");
  const WS_URL =
    cfg.wsUrl ||
    `${location.protocol === "https:" ? "wss" : "ws"}://${location.host}${API_BASE}/ws`;

  const fmt = new Intl.NumberFormat("zh-CN", { maximumFractionDigits: 2 });
  const fmtInt = new Intl.NumberFormat("zh-CN");
  let ws = null;
  let pollTimer = null;
  let runMode = "dry_run";

  function api(path, opts) {
    return fetch(`${API_BASE}${path}`, opts).then(async (r) => {
      const data = await r.json().catch(() => ({}));
      if (!r.ok) throw new Error(data.error || data.detail || `HTTP ${r.status}`);
      return data;
    });
  }

  function money(n) {
    if (n == null || Number.isNaN(n)) return "—";
    return fmt.format(n);
  }
  function pct(n) {
    if (n == null || Number.isNaN(n)) return "—";
    return (n > 0 ? "+" : "") + fmt.format(n) + "%";
  }
  function tone(n) {
    if (n == null || Number.isNaN(n) || n === 0) return "flat";
    return n > 0 ? "up" : "down";
  }
  function setStatus(kind, text) {
    document.getElementById("statusDot").className = "dot " + kind;
    document.getElementById("statusText").textContent = text;
  }
  function showErr(msg) {
    const b = document.getElementById("errBox");
    if (!msg) {
      b.style.display = "none";
      b.textContent = "";
      return;
    }
    b.style.display = "block";
    b.textContent = msg;
  }
  function switchTab(name) {
    document.querySelectorAll(".tab").forEach((t) =>
      t.classList.toggle("active", t.dataset.tab === name)
    );
    ["holdings", "board", "signals", "pipeline", "daily"].forEach((id) => {
      document.getElementById("view-" + id).classList.toggle("hidden", id !== name);
    });
    if (name === "daily") loadDaily().catch(() => {});
  }
  document.getElementById("tabs").addEventListener("click", (e) => {
    const t = e.target.closest(".tab");
    if (t) switchTab(t.dataset.tab);
  });

  function loadDaily() {
    return Promise.all([api("/api/alerts"), api("/api/ledger")]).then(([alerts, ledger]) => {
      const a = alerts.alert;
      const L = ledger.ledger;
      const n = a ? a.n_changes != null ? a.n_changes : (a.changes || []).length : 0;
      document.getElementById("dailyStats").innerHTML = `
        <div class="stat"><div class="label">alerts</div><div class="value">${a ? alerts.as_of : "暂无"}</div></div>
        <div class="stat"><div class="label">需关注</div><div class="value">${a && a.should_notify ? n : 0}</div></div>
        <div class="stat"><div class="label">台账行</div><div class="value">${L ? (L.rows || []).length : 0}</div></div>
        <div class="stat"><div class="label">门控</div><div class="value">${(a && a.liquidity_gate) || (L && L.liquidity_gate) || "—"}</div></div>`;
      document.getElementById("alertBox").textContent = a
        ? JSON.stringify(
            {
              as_of: a.as_of,
              should_notify: a.should_notify,
              lines: a.lines,
              changes: a.changes,
            },
            null,
            2
          )
        : "暂无 alerts（先跑日更）";
      document.getElementById("ledgerBox").textContent = L
        ? JSON.stringify(
            {
              as_of: L.as_of,
              mode: L.mode,
              liquidity_gate: L.liquidity_gate,
              rows: L.rows,
            },
            null,
            2
          )
        : "暂无 ledger（先跑日更）";
      document.getElementById("alertMd").textContent = alerts.latest_md || "—";
    });
  }

  function renderHoldings(data) {
    const t = data.totals || {};
    document.getElementById("holdStats").innerHTML = `
      <div class="stat"><div class="label">总市值</div><div class="value">${money(t.market_value)}</div></div>
      <div class="stat"><div class="label">总成本</div><div class="value">${money(t.cost_value)}</div></div>
      <div class="stat"><div class="label">相对成本</div><div class="value ${tone(t.pnl_vs_cost_pct)}">${pct(t.pnl_vs_cost_pct)}</div></div>
      <div class="stat"><div class="label">当日盈亏</div><div class="value ${tone(t.day_pnl)}">${money(t.day_pnl)}</div></div>`;
    document.getElementById("holdBody").innerHTML = (data.positions || [])
      .map(
        (p) => `
      <tr><td><div class="name">${p.name || ""}</div><div class="code">${p.code || ""}</div></td>
      <td>${money(p.last)}</td><td>${fmtInt.format(p.shares || 0)} 股</td><td>${money(p.market_value)}</td>
      <td class="${tone(p.day_pnl_pct)}">${pct(p.day_pnl_pct)}<div class="code">${money(p.day_pnl)}</div></td>
      <td class="${tone(p.pnl_pct_vs_cost)}">${pct(p.pnl_pct_vs_cost)}</td>
      <td>${p.weight_pct != null ? money(p.weight_pct) + "%" : "—"}</td></tr>`
      )
      .join("");
    document.getElementById("fetchedAt").textContent = data.fetched_at
      ? `行情 ${data.fetched_at}`
      : "尚未拉取行情";
    document.getElementById("foot").textContent = data.disclaimer || "";
  }

  function emptyRow(cols) {
    return `<tr><td colspan="${cols}">（无）</td></tr>`;
  }

  function renderBoard(board) {
    const g = board.liquidity_gate || "数据不足";
    const c = board.counts || {};
    document.getElementById("boardStats").innerHTML = `
      <div class="stat"><div class="label">门控</div><div class="value"><span class="pill gate-${g}">${g}</span></div></div>
      <div class="stat"><div class="label">卖/减</div><div class="value">${c.sell || 0}</div></div>
      <div class="stat"><div class="label">加仓</div><div class="value">${c.add || 0}</div></div>
      <div class="stat"><div class="label">持有</div><div class="value">${c.hold || 0}</div></div>`;
    const sell = board.sell || [];
    const add = board.add || [];
    const hold = board.hold || [];
    document.getElementById("sellBody").innerHTML = sell.length
      ? sell
          .map(
            (r) => `
      <tr><td><div class="name">${r.name}</div><div class="code">${r.code}</div></td>
      <td><span class="pill sell">${r.action}</span></td><td>${r.confidence || "—"}</td>
      <td class="${tone(r.pnl_pct)}">${pct(r.pnl_pct)}</td><td>${r.reason || "—"}</td><td>${r.trigger || "—"}</td></tr>`
          )
          .join("")
      : emptyRow(6);
    document.getElementById("addBody").innerHTML = add.length
      ? add
          .map(
            (r) => `
      <tr><td><div class="name">${r.name}</div><div class="code">${r.code}</div></td>
      <td>${r.confidence || "—"}</td><td class="${tone(r.pnl_pct)}">${pct(r.pnl_pct)}</td>
      <td>${r.max_weight_pct ?? "—"}</td><td>${r.reason || "—"}</td><td>${r.trigger || "—"}</td></tr>`
          )
          .join("")
      : emptyRow(6);
    document.getElementById("holdActBody").innerHTML = hold.length
      ? hold
          .map(
            (r) => `
      <tr><td><div class="name">${r.name}</div><div class="code">${r.code}</div></td>
      <td><span class="pill hold">${r.action || "持有"}</span></td><td>${r.confidence || "—"}</td>
      <td class="${tone(r.pnl_pct)}">${pct(r.pnl_pct)}</td><td>${r.reason || "—"}</td><td>${r.trigger || "—"}</td></tr>`
          )
          .join("")
      : emptyRow(6);
    document.getElementById("changesBox").textContent = (board.changes || []).join("\n") || "—";
  }

  function renderSignals(signals) {
    const list = Object.values(signals || {});
    document.getElementById("sigList").innerHTML = list.length
      ? list
          .map((c) => {
            const ctx = c.position_context || {};
            const ev = (c.evidence || [])
              .map((e) => `[${e.type}] ${e.text} ⟨${e.source || ""}⟩`)
              .join("\n");
            return `<div class="sig">
        <div style="display:flex;gap:8px;flex-wrap:wrap;align-items:center;margin-bottom:6px">
          <strong>${c.name || c.code}</strong><span class="code">${c.code}</span>
          <span class="pill ${
            c.action === "加仓"
              ? "add"
              : c.action === "减仓" || c.action === "卖出"
                ? "sell"
                : "hold"
          }">${c.action}</span>
          <span class="pill">置信 ${c.confidence || "—"}</span>
          <span class="pill gate-${c.liquidity_gate || ""}">门控 ${c.liquidity_gate || "—"}</span>
        </div>
        <div class="code">浮盈亏 ${pct(ctx.pnl_pct)} · 成本 ${ctx.cost ?? "—"} · 股数 ${ctx.shares ?? "—"}</div>
        <div class="mono" style="margin-top:8px">${ev || "无证据"}</div>
      </div>`;
          })
          .join("")
      : `<div class="sig">暂无信号卡。点「跑持仓复盘」生成。</div>`;
  }

  function renderPipelineSummary(sum) {
    if (!sum || sum.empty) {
      document.getElementById("pipeSummary").textContent = "尚无流水线结果";
      return;
    }
    document.getElementById("pipeSummary").textContent = [
      `saved_at: ${sum.saved_at || "—"}`,
      `gate: ${sum.gate || "—"} (${sum.gate_note || ""})`,
      `mode: ${sum.mode || "—"} · intent: ${sum.intent || "—"}`,
      `board: ${sum.board_path || "—"}`,
      `actions: ${JSON.stringify(sum.actions || {})}`,
      `errors: ${JSON.stringify(sum.errors || [])}`,
    ].join("\n");
    if (sum.board) renderBoard(sum.board);
    if (sum.signals) renderSignals(sum.signals);
  }

  function handleMessage(msg) {
    if (!msg || !msg.type) return;
    if (msg.type === "holdings") {
      renderHoldings(msg.data);
      setStatus("live", "持仓已推送");
      showErr("");
    } else if (msg.type === "board") {
      renderBoard(msg.data);
      setStatus("live", "行动看板已更新");
    } else if (msg.type === "pipeline") {
      renderPipelineSummary(msg.data);
      setStatus("live", "流水线完成");
      document.getElementById("btnRun").disabled = false;
    } else if (msg.type === "status") {
      const st = msg.data || {};
      if (st.refreshing || st.running) {
        setStatus("busy", st.running ? "流水线运行中…" : "刷新行情中…");
        document.getElementById("btnRun").disabled = !!st.running;
        document.getElementById("btnRefresh").disabled = !!st.refreshing;
      } else {
        document.getElementById("btnRun").disabled = false;
        document.getElementById("btnRefresh").disabled = false;
        if (st.last_error) showErr(st.last_error);
      }
    } else if (msg.type === "error") {
      setStatus("err", msg.message || "错误");
      showErr(msg.message || "错误");
      document.getElementById("btnRun").disabled = false;
    }
  }

  async function loadAll() {
    const [h, b, s, p] = await Promise.all([
      api("/api/holdings"),
      api("/api/board"),
      api("/api/signals"),
      api("/api/pipeline/latest"),
    ]);
    renderHoldings(h);
    if (!b.error) renderBoard(b);
    if (s.signals) renderSignals(s.signals);
    if (p && !p.empty) renderPipelineSummary(p);
  }

  function connectWs() {
    ws = new WebSocket(WS_URL);
    ws.onopen = () => {
      document.getElementById("transport").textContent = "WebSocket";
      setStatus("live", "WebSocket 已连接");
      if (pollTimer) {
        clearInterval(pollTimer);
        pollTimer = null;
      }
      ws.send(JSON.stringify({ op: "subscribe" }));
    };
    ws.onmessage = (ev) => {
      try {
        handleMessage(JSON.parse(ev.data));
      } catch (_) {}
    };
    ws.onclose = () => {
      setStatus("busy", "WS 断开，回退轮询");
      document.getElementById("transport").textContent = "HTTP";
      if (!pollTimer)
        pollTimer = setInterval(
          () => loadAll().catch((e) => setStatus("err", String(e.message || e))),
          8000
        );
      setTimeout(connectWs, 2000);
    };
  }

  document.getElementById("btnReload").onclick = () => {
    if (ws && ws.readyState === 1) ws.send(JSON.stringify({ op: "snapshot" }));
    else
      loadAll().catch((e) => {
        setStatus("err", String(e.message || e));
        showErr(String(e.message || e));
      });
  };
  document.getElementById("btnRefresh").onclick = () => {
    document.getElementById("btnRefresh").disabled = true;
    setStatus("busy", "正在拉行情…");
    if (ws && ws.readyState === 1) ws.send(JSON.stringify({ op: "refresh" }));
    else api("/api/refresh?async_mode=true", { method: "POST" }).catch(() => {});
  };
  document.getElementById("btnRun").onclick = () => {
    const gate = document.getElementById("gateSel").value;
    document.getElementById("btnRun").disabled = true;
    setStatus("busy", "持仓复盘流水线运行中…");
    showErr("");
    switchTab("board");
    if (ws && ws.readyState === 1) {
      ws.send(JSON.stringify({ op: "run_portfolio", gate: gate || null, mode: runMode }));
      return;
    }
    api("/api/run-portfolio", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ gate: gate || null, mode: runMode }),
    })
      .then((d) => {
        renderPipelineSummary(d);
        setStatus("live", "流水线完成");
      })
      .catch((e) => {
        setStatus("err", String(e.message || e));
        showErr(String(e.message || e));
      })
      .finally(() => {
        document.getElementById("btnRun").disabled = false;
      });
  };
  document.getElementById("btnDaily").onclick = () => {
    const gate = document.getElementById("gateSel").value;
    const btn = document.getElementById("btnDaily");
    btn.disabled = true;
    setStatus("busy", "日更运行中…");
    showErr("");
    switchTab("daily");
    api("/api/run-daily", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        mode: runMode,
        gate: gate || null,
        force: true,
        notify: false,
      }),
    })
      .then((d) => {
        setStatus("live", d.skipped ? "日更跳过" : "日更完成");
        return loadDaily();
      })
      .catch((e) => {
        setStatus("err", String(e.message || e));
        showErr(String(e.message || e));
      })
      .finally(() => {
        btn.disabled = false;
      });
  };
  document.getElementById("btnSym").onclick = () => {
    const code = (document.getElementById("symInput").value || "").trim();
    if (!code) return;
    document.getElementById("pipeLog").textContent = "运行中…";
    api("/api/run-symbol", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ code, mode: runMode }),
    })
      .then((d) => {
        document.getElementById("pipeLog").textContent = JSON.stringify(d.card || d, null, 2);
        if (d.summary) renderPipelineSummary(d.summary);
        switchTab("signals");
      })
      .catch((e) => {
        document.getElementById("pipeLog").textContent = String(e.message || e);
      });
  };

  document.getElementById("apiBaseLabel").textContent = API_BASE || "(同源 / nginx 反代)";
  api("/api/status")
    .then((st) => {
      runMode = st.default_mode || (st.llm_ready ? "llm" : "dry_run");
      const hint = document.getElementById("modeHint");
      if (hint) {
        hint.textContent = st.llm_ready
          ? `llm · ${st.llm_model || "qwen-flash"}`
          : "dry_run（未配置 LLM_API_KEY / DASHSCOPE_API_KEY）";
      }
    })
    .catch(() => {
      runMode = "dry_run";
      const hint = document.getElementById("modeHint");
      if (hint) hint.textContent = "dry_run";
    })
    .finally(() => {
      connectWs();
      loadAll().catch((e) => {
        setStatus("err", String(e.message || e));
        showErr(String(e.message || e));
      });
    });
})();
