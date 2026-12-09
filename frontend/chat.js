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
  const ideShell = document.getElementById("ideShell");
  const ideTabBar = document.getElementById("ideTabBar");
  const panelFiles = document.getElementById("panelFiles");
  const panelEditor = document.getElementById("panelEditor");
  const preview = document.getElementById("preview");
  const previewTitle = document.getElementById("previewTitle");
  const previewBody = document.getElementById("previewBody");
  const previewEditor = document.getElementById("previewEditor");
  const previewMedia = document.getElementById("previewMedia");

  let conversationId = localStorage.getItem("luckycat.conversation_id") || "";
  let runMode = "dry_run";
  let busy = false;
  let ws = null;
  let activePanel = null;
  let lastReport = null;
  let abortCtrl = null;
  let firstTokenMs = null;
  let fileTree = [];
  let expandedKeys = new Set();
  let selectedKey = "";
  let treeBootstrapped = false;
  let codePreview = null;
  let pendingImages = []; // [{name, data_url, mime}]
  /** @type {Map<string, {id:string,title:string,kind:'text'|'image',nameHint:string,text?:string,url?:string}>} */
  const openTabs = new Map();
  let activeTabId = "files";
  let jsTreeReady = false;

  function modeForName(nameHint) {
    const n = String(nameHint || "").toLowerCase();
    if (/\.json$/i.test(n) || /\.ndjson$/i.test(n)) return { name: "javascript", json: true };
    if (/\.md$/i.test(n) || n === "summary.md") return "markdown";
    return "text/plain";
  }

  function destroyCodePreview() {
    if (codePreview) {
      try {
        const wrapper = codePreview.getWrapperElement();
        if (wrapper && wrapper.parentNode) wrapper.parentNode.removeChild(wrapper);
      } catch (_) {
        /* ignore */
      }
      codePreview = null;
    }
    if (previewEditor) {
      previewEditor.value = "";
      previewEditor.classList.remove("hidden");
      previewEditor.style.display = "";
      if (previewBody && !previewBody.contains(previewEditor)) {
        previewBody.innerHTML = "";
        previewBody.appendChild(previewEditor);
      }
    }
  }

  function resizeCodePreview() {
    if (!codePreview || !previewBody || activeTabId === "files") return;
    const h = previewBody.clientHeight || 0;
    const w = previewBody.clientWidth || 0;
    if (h < 40 || w < 40) return;
    try {
      codePreview.setSize(w, h);
      codePreview.refresh();
    } catch (_) {
      /* ignore */
    }
  }

  function renderIdeTabs() {
    if (!ideTabBar) return;
    const parts = [
      `<button type="button" class="ide-tab${activeTabId === "files" ? " active" : ""}" data-tab="files" role="tab" aria-selected="${
        activeTabId === "files"
      }"><span class="ide-tab-label">文件</span></button>`,
    ];
    openTabs.forEach((tab) => {
      parts.push(
        `<button type="button" class="ide-tab${activeTabId === tab.id ? " active" : ""}" data-tab="${esc(
          tab.id
        )}" role="tab" aria-selected="${activeTabId === tab.id}" title="${esc(tab.title)}">
          <span class="ide-tab-label">${esc(tab.title)}</span>
          <span class="ide-tab-close" data-close="${esc(tab.id)}" title="关闭" aria-label="关闭">×</span>
        </button>`
      );
    });
    ideTabBar.innerHTML = parts.join("");
  }

  function showEditorContent(tab) {
    if (!tab) return;
    if (previewTitle) previewTitle.textContent = tab.title || "预览";
    if (tab.kind === "image") {
      destroyCodePreview();
      if (previewBody) previewBody.classList.add("hidden");
      if (previewMedia) {
        previewMedia.classList.remove("hidden");
        previewMedia.innerHTML = `<img alt="${esc(tab.title || "图片")}" src="${esc(
          tab.url || ""
        )}" style="max-width:100%;border-radius:8px" />`;
      }
      return;
    }
    if (previewMedia) {
      previewMedia.classList.add("hidden");
      previewMedia.innerHTML = "";
    }
    if (previewBody) previewBody.classList.remove("hidden");
    const text = tab.text || "";
    const nameHint = tab.nameHint || tab.title || "file.txt";
    if (!previewEditor || typeof CodeMirror === "undefined") {
      if (previewBody) {
        previewBody.innerHTML = `<pre class="plain-preview"></pre>`;
        previewBody.querySelector("pre").textContent = text;
      }
      return;
    }
    const mode = modeForName(nameHint);
    if (codePreview) {
      codePreview.setOption("mode", mode);
      codePreview.setValue(text);
      requestAnimationFrame(() => resizeCodePreview());
      return;
    }
    previewEditor.classList.remove("hidden");
    previewEditor.value = text;
    codePreview = CodeMirror.fromTextArea(previewEditor, {
      value: text,
      mode,
      lineNumbers: true,
      lineWrapping: true,
      readOnly: true,
      cursorBlinkRate: -1,
      styleActiveLine: false,
      theme: "default",
    });
    requestAnimationFrame(() => {
      resizeCodePreview();
      setTimeout(resizeCodePreview, 50);
    });
  }

  function activateTab(tabId) {
    if (tabId !== "files" && !openTabs.has(tabId)) tabId = "files";
    activeTabId = tabId;
    renderIdeTabs();
    if (panelFiles) panelFiles.classList.toggle("hidden", tabId !== "files");
    if (panelEditor) panelEditor.classList.toggle("hidden", tabId === "files");
    if (tabId === "files") {
      if (previewMedia) {
        previewMedia.classList.add("hidden");
        previewMedia.innerHTML = "";
      }
      return;
    }
    showEditorContent(openTabs.get(tabId));
  }

  function closeTab(tabId) {
    if (!openTabs.has(tabId)) return;
    openTabs.delete(tabId);
    if (selectedKey === tabId) selectedKey = "";
    if (activeTabId === tabId) {
      const remaining = Array.from(openTabs.keys());
      activateTab(remaining.length ? remaining[remaining.length - 1] : "files");
    } else {
      renderIdeTabs();
    }
  }

  function closeAllFileTabs() {
    openTabs.clear();
    destroyCodePreview();
    activateTab("files");
  }

  function upsertFileTab(tab) {
    openTabs.set(tab.id, tab);
    selectedKey = tab.id;
    activateTab(tab.id);
  }

  function showCodePreview(text, nameHint, title) {
    const id = `buf:${nameHint || title || "preview"}`;
    upsertFileTab({
      id,
      title: title || nameHint || "预览",
      kind: "text",
      nameHint: nameHint || "file.txt",
      text: text || "",
    });
  }

  function showPlainPreview(text, nameHint) {
    showCodePreview(text, nameHint || "plain.txt");
  }

  function showImagePreview(title, url, tabId) {
    upsertFileTab({
      id: tabId || `img:${url}`,
      title: title || "图片",
      kind: "image",
      nameHint: title || "image",
      url,
    });
  }

  if (ideTabBar) {
    ideTabBar.addEventListener("click", (e) => {
      const closer = e.target.closest("[data-close]");
      if (closer) {
        e.preventDefault();
        e.stopPropagation();
        closeTab(closer.getAttribute("data-close"));
        return;
      }
      const tabBtn = e.target.closest(".ide-tab[data-tab]");
      if (tabBtn) activateTab(tabBtn.getAttribute("data-tab"));
    });
  }
  window.addEventListener("resize", () => {
    if (activeTabId !== "files") resizeCodePreview();
  });
  activateTab("files");

  function renderAttachRow() {
    const row = document.getElementById("attachRow");
    if (!row) return;
    if (!pendingImages.length) {
      row.hidden = true;
      row.innerHTML = "";
      return;
    }
    row.hidden = false;
    row.innerHTML = "";
    pendingImages.forEach((img, idx) => {
      const wrap = document.createElement("div");
      wrap.className = "attach-thumb";
      wrap.innerHTML = `<img alt="" src="${img.data_url}" /><button type="button" aria-label="移除">×</button>`;
      wrap.querySelector("button").onclick = () => {
        pendingImages.splice(idx, 1);
        renderAttachRow();
      };
      row.appendChild(wrap);
    });
  }

  function fileToDataUrl(file) {
    return new Promise((resolve, reject) => {
      const reader = new FileReader();
      reader.onload = () => resolve(String(reader.result || ""));
      reader.onerror = () => reject(new Error("读取图片失败"));
      reader.readAsDataURL(file);
    });
  }

  const fmt = new Intl.NumberFormat("zh-CN", { maximumFractionDigits: 2 });
  const fmt3 = new Intl.NumberFormat("zh-CN", {
    minimumFractionDigits: 3,
    maximumFractionDigits: 3,
  });

  function renderMarkdown(text) {
    const raw = String(text || "");
    if (window.marked && typeof window.marked.parse === "function") {
      try {
        return window.marked.parse(raw);
      } catch (_) {
        /* fallthrough */
      }
    }
    return `<pre class="mono">${esc(raw)}</pre>`;
  }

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

  const GATE_TONE = { "绿": "绿（正常）", "黄": "黄（谨慎）", "红": "红（风险高）", "数据不足": "数据不足" };
  function gateLabel(g) {
    const v = String(g || "").trim();
    if (!v) return "—";
    return GATE_TONE[v] || v;
  }
  function gateDisplay(g) {
    const v = String(g || "").trim();
    if (!v) return "大环境风险 · —";
    return "大环境风险 · " + (GATE_TONE[v] || v);
  }
  const GATE_HELP = "绿=环境正常，可按信号操作；黄=偏谨慎，以持有观察为主，少加仓；红=风险高，不建议加仓，但需要卖出的仍然提示。";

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

  function createProcessPanel(hostEl, opts = {}) {
    const details = document.createElement("details");
    details.className = "exec";
    details.open = true;
    details.innerHTML = `
      <summary>
        <span>执行过程</span>
        <span class="exec-actions">
          <button type="button" class="btn-cancel hidden" data-act="cancel">取消</button>
          <span class="elapsed">计时中…</span>
        </span>
      </summary>
      <ol></ol>`;
    hostEl.appendChild(details);
    const ol = details.querySelector("ol");
    const started = Date.now();
    const steps = new Map();
    let currentStep = null;
    const timer = setInterval(() => {
      const sec = ((Date.now() - started) / 1000).toFixed(1);
      const span = details.querySelector(".elapsed");
      if (span) span.textContent = `已用 ${sec}s`;
    }, 200);
    const cancelBtn = details.querySelector('[data-act="cancel"]');
    if (opts.onCancel && cancelBtn) {
      cancelBtn.classList.remove("hidden");
      cancelBtn.onclick = () => opts.onCancel();
    }
    const panel = {
      details,
      ol,
      started,
      steps,
      hideCancel() {
        if (cancelBtn) cancelBtn.classList.add("hidden");
      },
      stopTimer(finalSec) {
        clearInterval(timer);
        const span = details.querySelector(".elapsed");
        if (span) {
          span.textContent = `耗时 ${
            finalSec != null ? finalSec : ((Date.now() - started) / 1000).toFixed(1)
          }s`;
        }
      },
      upsertStep(evt) {
        const step = evt.step || "step";
        const label = evt.label || step;
        let status = evt.status || "running";
        if (status === "run") status = "running";
        if (!["pending", "running", "done", "failed"].includes(status)) {
          status = status === "error" ? "failed" : "running";
        }
        // 同一时刻只保留一个 running
        if (status === "running" && currentStep && currentStep !== step) {
          const prev = steps.get(currentStep);
          if (prev && prev.status === "running") {
            prev.status = "done";
            prev.summary = prev.summary || "（已切换）";
            renderLi(prev);
          }
        }
        let st = steps.get(step);
        if (!st) {
          st = {
            step,
            label,
            status,
            summary: "",
            detail: "",
            elapsed_ms: null,
            reasoning: "",
            content: "",
            open: status === "running",
          };
          steps.set(step, st);
        }
        st.label = label;
        st.status = status;
        if (evt.summary) st.summary = evt.summary;
        else if (evt.detail) st.summary = evt.detail;
        if (evt.elapsed_ms != null) st.elapsed_ms = evt.elapsed_ms;
        if (status === "running") {
          currentStep = step;
          st.open = true;
        }
        if (status === "done" || status === "failed") {
          st.open = false;
          if (currentStep === step) currentStep = null;
        }
        renderLi(st);
        if (hostEl.closest) {
          const scroller = hostEl.closest(".thread") || hostEl.closest(".sheet") || thread;
          if (scroller) scroller.scrollTop = scroller.scrollHeight;
        }
      },
      appendStream(evt) {
        const step =
          evt.step && steps.has(evt.step)
            ? evt.step
            : currentStep || [...steps.keys()].pop();
        if (!step) return;
        const st = steps.get(step);
        if (!st) return;
        const typ = evt.type || evt.stream_type;
        const text = evt.text || "";
        if (typ === "reasoning_delta") st.reasoning += text;
        else if (typ === "content_delta") st.content += text;
        st.open = true;
        renderLi(st);
      },
      replaySteps(list) {
        (list || []).forEach((e) => {
          if (e.kind === "llm") panel.appendStream(e);
          else panel.upsertStep(e);
        });
      },
    };

    function renderLi(st) {
      let li = ol.querySelector(`[data-step="${CSS.escape(st.step)}"]`);
      if (!li) {
        li = document.createElement("li");
        li.dataset.step = st.step;
        ol.appendChild(li);
      }
      li.className = st.status;
      const mark =
        st.status === "done" ? "✓" : st.status === "failed" ? "✕" : st.status === "running" ? "…" : "·";
      const ms =
        st.elapsed_ms != null ? `${(st.elapsed_ms / 1000).toFixed(1)}s` : st.status === "running" ? "进行中" : "";
      const stream =
        st.reasoning || st.content
          ? `<div class="step-stream"><div class="reasoning">${esc(st.reasoning)}</div>${
              st.content ? `<div class="content">${esc(st.content)}</div>` : ""
            }</div>`
          : "";
      const body = `${
        st.summary ? `<div class="step-summary">${esc(st.summary)}</div>` : ""
      }${stream}`;
      if (st.status === "done" || st.status === "failed") {
        li.innerHTML = `
          <div class="step-head"><span>${esc(st.label)} ${mark}</span><span class="step-meta">${esc(ms)}</span></div>
          <details class="step-fold" ${st.open ? "open" : ""}>
            <summary>${esc(st.summary ? st.summary.slice(0, 72) : "展开详情")}</summary>
            ${body}
          </details>`;
      } else {
        li.innerHTML = `
          <div class="step-head"><span>${esc(st.label)} ${mark}</span><span class="step-meta">${esc(ms)}</span></div>
          ${body}`;
      }
    }
    return panel;
  }

  function addAssistantShell(opts = {}) {
    const el = document.createElement("div");
    el.className = "msg assistant";
    el.innerHTML = `
      <div class="meta-line">LuckyCat · 研究助手</div>
      <div class="bubble">
        <div class="exec-wrap"></div>
        <div class="conclusion-slot"></div>
        <div class="body-text">正在执行…</div>
        <div class="report-slot"></div>
        <div class="disclaimer">研究信号 ≠ 投资建议；可能错误或过时；盈亏自负。</div>
      </div>`;
    thread.appendChild(el);
    thread.scrollTop = thread.scrollHeight;
    const execWrap = el.querySelector(".exec-wrap");
    const panel = createProcessPanel(execWrap, {
      onCancel: opts.onCancel,
    });
    // 默认折叠过程，跑起来再展开
    panel.details.open = true;
    activePanel = panel;
    return {
      el,
      panel,
      details: panel.details,
      body: el.querySelector(".body-text"),
      conclusion: el.querySelector(".conclusion-slot"),
      reportSlot: el.querySelector(".report-slot"),
      stopTimer: (s) => {
        panel.stopTimer(s);
        // 结束后允许折叠查看正文
        try {
          panel.details.open = false;
        } catch (_) {
          /* ignore */
        }
      },
    };
  }

  function upsertStep(step, label, status, detail) {
    if (!activePanel) return;
    activePanel.upsertStep({ step, label, status, detail, summary: detail });
  }

  function countTreeFiles(nodes) {
    let n = 0;
    (nodes || []).forEach((c) => {
      n += (c.files || []).length;
      (c.runs || []).forEach((r) => {
        n += (r.files || []).length;
      });
    });
    return n;
  }

  function ensureExpandedDefaults(nodes) {
    if (!treeBootstrapped) {
      (nodes || []).slice(0, 3).forEach((c) => {
        expandedKeys.add(`c:${c.conversation_id}`);
        if ((c.runs || []).length) expandedKeys.add(`runs:${c.conversation_id}`);
      });
      treeBootstrapped = true;
    }
    if (conversationId) {
      expandedKeys.add(`c:${conversationId}`);
      expandedKeys.add(`runs:${conversationId}`);
    }
  }

  function shortId(id) {
    const s = String(id || "");
    return s.length > 12 ? `${s.slice(0, 8)}…` : s;
  }

  function statusLabel(st) {
    const m = {
      done: "完成",
      failed: "失败",
      cancelled: "取消",
      running: "运行中",
      unknown: "未知",
    };
    return m[st] || st || "";
  }

  function fileIcon(kind, name) {
    if (kind === "image" || /\.(png|jpe?g|gif|webp)$/i.test(name || "")) return "jstree-file";
    if (kind === "md" || /\.md$/i.test(name || "")) return "jstree-file";
    return "jstree-file";
  }

  function buildJsTreeData(focus) {
    const cid = focus.conversation_id || "";
    const roots = [];
    (focus.files || []).forEach((f) => {
      const id = `cf:${cid}:${f.name}`;
      roots.push({
        id,
        text: f.title || f.name,
        icon: fileIcon(f.kind, f.name),
        li_attr: { title: f.mtime || f.kind || f.name },
        data: { type: "cfile", cid, name: f.name, title: f.title || f.name, kind: f.kind },
      });
    });
    const runs = focus.runs || [];
    if (runs.length) {
      const runChildren = runs.map((run) => {
        const rid = run.run_id;
        const kids = (run.files || []).map((f) => ({
          id: `rf:${rid}:${f.name}`,
          text: f.title || f.name,
          icon: fileIcon(f.kind, f.name),
          data: { type: "rfile", rid, name: f.name, title: f.title || f.name, kind: f.kind },
        }));
        return {
          id: `run:${rid}`,
          text: `${shortId(rid)} · ${statusLabel(run.status)}`,
          icon: "jstree-folder",
          state: { opened: expandedKeys.has(`run:${rid}`) },
          children: kids,
          data: { type: "run", rid, run },
        };
      });
      roots.push({
        id: `runs:${cid}`,
        text: `runs（${runs.length}）`,
        icon: "jstree-folder",
        state: { opened: expandedKeys.has(`runs:${cid}`) || true },
        children: runChildren,
        data: { type: "runs" },
      });
    }
    return roots;
  }

  function onJsTreeSelect(node) {
    const d = (node && node.data) || {};
    if (d.type === "cfile") {
      selectedKey = node.id;
      openConversationFile(d.cid, d.name, d.title, d.kind);
      return;
    }
    if (d.type === "rfile") {
      selectedKey = node.id;
      openRunFile(d.rid, d.name, d.title);
      return;
    }
    if (d.type === "run") {
      selectedKey = node.id;
      expandedKeys.add(node.id);
      openRunSummary(d.rid, d.run);
    }
  }

  function mountJsTree(data) {
    if (!fileList) return;
    const $ = window.jQuery;
    if (!$ || !$.fn || !$.fn.jstree) {
      fileList.innerHTML = `<div class="empty">文件树组件未加载。</div>`;
      return;
    }
    if (jsTreeReady) {
      try {
        $(fileList).jstree(true).destroy();
      } catch (_) {
        /* ignore */
      }
      jsTreeReady = false;
    }
    fileList.innerHTML = "";
    $(fileList)
      .jstree({
        core: {
          data,
          themes: { dots: false, stripes: false, responsive: true },
          multiple: false,
          check_callback: false,
        },
        plugins: ["wholerow", "types"],
        types: {
          default: { icon: "jstree-file" },
        },
      })
      .on("ready.jstree", function () {
        jsTreeReady = true;
        if (selectedKey) {
          try {
            $(fileList).jstree(true).select_node(selectedKey, true, false);
          } catch (_) {
            /* ignore */
          }
        }
      })
      .on("open_node.jstree", function (_e, data) {
        if (data && data.node) expandedKeys.add(data.node.id);
      })
      .on("close_node.jstree", function (_e, data) {
        if (data && data.node) expandedKeys.delete(data.node.id);
      })
      .on("select_node.jstree", function (_e, data) {
        onJsTreeSelect(data.node);
      });
  }

  function renderSessionList(nodes) {
    const pane = document.getElementById("sessionList");
    if (!pane) return;
    const list = nodes || [];
    if (!list.length) {
      pane.innerHTML = `<div class="empty">暂无会话，发送一条消息开始。</div>`;
      return;
    }
    pane.innerHTML = "";
    list.forEach((conv) => {
      const cid = conv.conversation_id;
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "session-item" + (cid === conversationId ? " active" : "");
      const nFiles = (conv.files || []).length + (conv.runs || []).reduce((n, r) => n + ((r.files || []).length), 0);
      btn.innerHTML = `<div class="t">${esc(conv.title || shortId(cid))}</div>
        <div class="m">${esc(shortId(cid))} · ${esc(String(nFiles))} 文件 · ${esc(
        String(conv.updated_at || "").replace("T", " ").slice(0, 16)
      )}</div>`;
      btn.onclick = () => selectConversation(cid, { restore: true });
      pane.appendChild(btn);
    });
  }

  async function selectConversation(cid, opts = {}) {
    if (!cid) return;
    conversationId = cid;
    localStorage.setItem("luckycat.conversation_id", conversationId);
    expandedKeys.add(`c:${cid}`);
    expandedKeys.add(`runs:${cid}`);
    renderSessionList(fileTree);
    renderFileTree(fileTree);
    if (opts.restore) {
      thread.innerHTML = "";
      await restoreConversation();
    }
  }

  function renderFileTree(nodes) {
    const list = nodes || [];
    fileTree = list;
    ensureExpandedDefaults(list);
    renderSessionList(list);
    const current =
      list.find((c) => c.conversation_id === conversationId) ||
      (list.length ? list[0] : null);
    if (current && !conversationId) {
      conversationId = current.conversation_id;
      localStorage.setItem("luckycat.conversation_id", conversationId);
    }
    const focus = current || { files: [], runs: [], conversation_id: conversationId || "" };
    const cid = focus.conversation_id || "";
    const n =
      (focus.files || []).length +
      (focus.runs || []).reduce((acc, r) => acc + ((r.files || []).length), 0);
    if (fileCount) fileCount.textContent = String(n);
    if (!fileList) return;
    if (!cid || (!n && !(focus.files || []).length && !(focus.runs || []).length)) {
      if (jsTreeReady && window.jQuery) {
        try {
          window.jQuery(fileList).jstree(true).destroy();
        } catch (_) {
          /* ignore */
        }
        jsTreeReady = false;
      }
      fileList.innerHTML = `<div class="empty">本会话生成的报告与 run 产物会出现在这里。</div>`;
      return;
    }
    mountJsTree(buildJsTreeData(focus));
  }

  function renderFiles(files) {
    // 兼容旧调用：仅刷新当前会话文件后拉整棵树
    if (Array.isArray(files) && files.length && conversationId) {
      const hit = fileTree.find((c) => c.conversation_id === conversationId);
      if (hit) hit.files = files;
    }
    refreshFileTree();
  }

  async function refreshFileTree() {
    try {
      const data = await api("/api/conversations?limit=40");
      renderFileTree(data.conversations || []);
    } catch (_) {
      if (!fileTree.length) {
        fileList.innerHTML = `<div class="empty">暂无法加载文件树。</div>`;
      }
    }
  }

  function showPreviewText(title, text, nameHint, tabId) {
    let body = text || "";
    let hint = nameHint || "file.txt";
    const looksJson =
      /\.json$/i.test(hint) ||
      (/\.ndjson$/i.test(hint) === false && /^\s*[\[{]/.test(body));
    if (looksJson && !/\.ndjson$/i.test(hint)) {
      try {
        body = JSON.stringify(JSON.parse(body), null, 2);
        hint = hint || "data.json";
      } catch (_) {
        /* keep raw */
      }
    }
    upsertFileTab({
      id: tabId || `buf:${hint}`,
      title: title || hint || "预览",
      kind: "text",
      nameHint: hint,
      text: body,
    });
  }

  function showReportInSide(report) {
    if (!report) return;
    const name = report.filename || "report.md";
    showPreviewText(report.title || name, report.markdown || "", name, `report:${name}`);
  }

  async function openConversationFile(cid, name, title, kind) {
    const tabId = `cf:${cid}:${name}`;
    if (openTabs.has(tabId)) {
      activateTab(tabId);
      return;
    }
    const url = `${API_BASE}/api/conversations/${encodeURIComponent(cid)}/files/${encodeURIComponent(name)}`;
    if (kind === "image" || /\.(png|jpe?g|gif|webp)$/i.test(name)) {
      showImagePreview(title || name, url, tabId);
      return;
    }
    const r = await fetch(url);
    if (!r.ok) throw new Error("读取文件失败");
    const text = await r.text();
    showPreviewText(title || name, text, name, tabId);
  }

  async function openFile(name, title) {
    if (!conversationId) return;
    await openConversationFile(conversationId, name, title);
  }

  async function openRunFile(runId, name, title) {
    const tabId = `rf:${runId}:${name}`;
    if (openTabs.has(tabId)) {
      activateTab(tabId);
      return;
    }
    const r = await fetch(
      `${API_BASE}/api/runs/${encodeURIComponent(runId)}/files/${encodeURIComponent(name)}`
    );
    if (!r.ok) throw new Error("读取 run 文件失败");
    const text = await r.text();
    showPreviewText(title || name, text, name, tabId);
  }

  async function openRunSummary(runId, runMeta) {
    try {
      const data = await api(`/api/runs/${encodeURIComponent(runId)}`);
      const meta = data.meta || runMeta || {};
      const steps = data.steps || [];
      const lines = [
        `# Run ${runId}`,
        "",
        `- 状态：${statusLabel(meta.status) || meta.status || "—"}`,
        `- 意图：${meta.intent || "—"}`,
        `- 来源：${meta.source || "—"}`,
        `- 提问：${meta.query || "—"}`,
        `- 开始：${meta.started_at || "—"}`,
        `- 结束：${meta.finished_at || "—"}`,
        `- 耗时：${meta.elapsed_s != null ? meta.elapsed_s + "s" : "—"}`,
        meta.error ? `- 错误：${meta.error}` : "",
        "",
        `## 步骤（${steps.length}）`,
        "",
      ].filter(Boolean);
      steps.slice(-40).forEach((s) => {
        lines.push(
          `- [${s.status || s.kind || "step"}] ${s.label || s.step || ""}${
            s.detail || s.summary ? " — " + String(s.detail || s.summary).slice(0, 120) : ""
          }`
        );
      });
      showPreviewText(`run · ${shortId(runId)}`, lines.join("\n"), "summary.md", `run:${runId}`);
    } catch (_) {
      showPreviewText(
        `run · ${shortId(runId)}`,
        JSON.stringify(runMeta || { run_id: runId }, null, 2),
        "meta.json",
        `run:${runId}`
      );
    }
  }

  function renderReportCard(slot, result) {
    const report = result.report || {};
    lastReport = result;
    slot.innerHTML = "";
    const card = document.createElement("div");
    card.className = "report-card";
    card.innerHTML = `
      <h3 class="title">${esc(report.title || "研究报告")}</h3>
      <p class="sub">已推到右侧栏 · ${esc(report.filename || "")} · 意图 ${esc(result.intent || "")} · 大环境风险 ${esc(gateLabel((result.summary || {}).gate))}</p>
      <div class="report-actions">
        <button type="button" class="btn" data-act="open">右侧查看</button>
        <button type="button" class="btn" data-act="download">下载</button>
        <button type="button" class="btn primary" data-act="verify">继续求证 →</button>
      </div>`;
    slot.appendChild(card);
    card.querySelector('[data-act="open"]').onclick = () => showReportInSide(report);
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
    ui.panel.hideCancel();
    ui.stopTimer(result.elapsed_s);
    ui.details.open = false;
    const text = result.assistant_text || "已完成。";
    if (ui.conclusion) {
      ui.conclusion.innerHTML = `<div class="conclusion-first"><div class="kicker">结论</div><div>${esc(
        text
      )}</div></div>`;
      ui.body.textContent = "";
    } else {
      ui.body.textContent = text;
    }
    if (result.signal_update_note) {
      const ban = document.createElement("div");
      ban.className = "signal-banner";
      ban.textContent = result.signal_update_note;
      ui.reportSlot.prepend(ban);
    }
    renderReportCard(ui.reportSlot, result);
    if (result.conversation_id) {
      conversationId = result.conversation_id;
      localStorage.setItem("luckycat.conversation_id", conversationId);
    }
    renderFiles(result.files || []);
    if (result.report && result.report.markdown) {
      showReportInSide(result.report);
    }
    if (result.signal_updated) loadHoldings();
    thread.scrollTop = thread.scrollHeight;
  }

  async function cancelChat() {
    if (!conversationId) return;
    try {
      await api("/api/chat/cancel", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ conversation_id: conversationId }),
      });
    } catch (_) {
      /* ignore */
    }
    if (abortCtrl) abortCtrl.abort();
  }

  async function sendMessage(text, opts = {}) {
    const message = (text || "").trim();
    const images = pendingImages.slice(0, 3);
    if ((!message && !images.length) || busy) return;
    input.dataset.lastQuery = message;
    if (!opts.skipUserBubble) {
      addUser(message || `（附图 ×${images.length}）`);
    }
    input.value = "";
    pendingImages = [];
    renderAttachRow();
    autoGrow();
    setBusy(true);
    firstTokenMs = null;
    const t0 = Date.now();
    const targetHost = opts.processHost || null;
    let ui;
    if (targetHost) {
      const panel = createProcessPanel(targetHost, { onCancel: cancelChat });
      activePanel = panel;
      ui = {
        panel,
        details: panel.details,
        body: opts.bodyEl || document.createElement("div"),
        conclusion: opts.conclusionEl || null,
        reportSlot: opts.reportSlot || document.createElement("div"),
        stopTimer: (s) => panel.stopTimer(s),
      };
    } else {
      ui = addAssistantShell({ onCancel: cancelChat });
    }

    abortCtrl = new AbortController();
    try {
      const body = {
        message,
        mode: runMode,
        verify: !!opts.verify,
        async: false,
      };
      if (images.length) {
        body.images = images.map((img) => ({
          data_url: img.data_url,
          name: img.name,
        }));
      }
      if (conversationId) body.conversation_id = conversationId;
      window.__lcChatWait = { ui };
      const resp = await fetch(`${API_BASE}/api/chat/stream`, {
        method: "POST",
        headers: { "Content-Type": "application/json", Accept: "text/event-stream" },
        body: JSON.stringify(body),
        signal: abortCtrl.signal,
      });
      if (!resp.ok || !resp.body) {
        throw new Error(`HTTP ${resp.status}`);
      }
      const reader = resp.body.getReader();
      const decoder = new TextDecoder();
      let buf = "";
      let result = null;
      let failed = null;
      while (true) {
        const { done, value } = await reader.read();
        if (done) break;
        buf += decoder.decode(value, { stream: true });
        const chunks = buf.split("\n\n");
        buf = chunks.pop() || "";
        for (const chunk of chunks) {
          const lines = chunk.split("\n");
          let ev = "message";
          let data = "";
          for (const line of lines) {
            if (line.startsWith("event:")) ev = line.slice(6).trim();
            if (line.startsWith("data:")) data += line.slice(5).trim();
          }
          if (!data) continue;
          let payload;
          try {
            payload = JSON.parse(data);
          } catch {
            continue;
          }
          if (payload.conversation_id) {
            conversationId = payload.conversation_id;
            localStorage.setItem("luckycat.conversation_id", conversationId);
          }
          if (ev === "step") {
            if (firstTokenMs == null) firstTokenMs = Date.now() - t0;
            activePanel && activePanel.upsertStep(payload);
          } else if (ev === "llm") {
            if (firstTokenMs == null) firstTokenMs = Date.now() - t0;
            activePanel && activePanel.appendStream(payload);
          } else if (ev === "result") {
            result = payload;
          } else if (ev === "error") {
            failed = payload;
            activePanel &&
              activePanel.upsertStep({
                step: payload.step || "error",
                label: "失败",
                status: "failed",
                summary: payload.message || "错误",
              });
          }
        }
      }
      if (failed && !result) {
        ui.panel.hideCancel();
        ui.stopTimer(((Date.now() - t0) / 1000).toFixed(1));
        ui.body.textContent =
          "执行失败" +
          (failed.step ? `（步骤 ${failed.step}）` : "") +
          "：" +
          (failed.message || "");
        setStatus("err", "出错");
      } else if (result) {
        if (firstTokenMs != null) {
          result.first_token_ms = firstTokenMs;
        }
        result.wall_s = ((Date.now() - t0) / 1000).toFixed(1);
        finishAssistant(ui, result);
        setStatus(
          "live",
          `完成 · 首事件 ${firstTokenMs != null ? (firstTokenMs / 1000).toFixed(1) : "—"}s · 总 ${
            result.elapsed_s ?? result.wall_s
          }s`
        );
      }
    } catch (e) {
      if (e.name === "AbortError") {
        ui.stopTimer();
        ui.body.textContent = "已取消。";
        upsertStep("cancelled", "已取消", "failed", "用户取消");
      } else {
        ui.stopTimer();
        ui.body.textContent = "执行失败：" + (e.message || e);
        upsertStep("error", "失败", "failed", String(e.message || e));
        setStatus("err", "出错");
      }
    } finally {
      setBusy(false);
      window.__lcChatWait = null;
      if (activePanel && activePanel === ui.panel) activePanel = null;
      abortCtrl = null;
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
      // SSE 主路径已消费 step/llm；勿再叠 WS 广播，否则思考/正文会双倍拼接
      const sseActive = !!(abortCtrl || window.__lcChatWait);
      if (msg.type === "chat_step" && msg.data) {
        if (sseActive) return;
        const d = msg.data;
        if (conversationId && d.conversation_id && d.conversation_id !== conversationId) return;
        if (activePanel) activePanel.upsertStep(d);
      }
      if (msg.type === "chat_llm" && msg.data) {
        if (sseActive) return;
        const d = msg.data;
        if (conversationId && d.conversation_id && d.conversation_id !== conversationId) return;
        if (activePanel) activePanel.appendStream(d);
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
    selectedKey = "";
    thread.innerHTML = "";
    closeAllFileTabs();
    refreshFileTree();
  };
  const btnRefreshTree = document.getElementById("btnRefreshTree");
  if (btnRefreshTree) btnRefreshTree.onclick = () => refreshFileTree();
  const imgInput = document.getElementById("imgInput");
  if (imgInput) {
    imgInput.addEventListener("change", async () => {
      const files = Array.from(imgInput.files || []);
      imgInput.value = "";
      for (const f of files) {
        if (pendingImages.length >= 3) break;
        if (!/^image\/(jpeg|png|gif|webp)$/i.test(f.type)) continue;
        if (f.size > 4 * 1024 * 1024) {
          setStatus("err", "图片超过 4MB，请压缩后重试");
          continue;
        }
        try {
          const data_url = await fileToDataUrl(f);
          pendingImages.push({ name: f.name || "upload.png", data_url, mime: f.type });
        } catch (_) {
          setStatus("err", "读取图片失败");
        }
      }
      renderAttachRow();
    });
  }
  document.getElementById("btnClosePreview").onclick = () => {
    if (activeTabId !== "files") closeTab(activeTabId);
    else closeAllFileTabs();
  };

  async function restoreConversation() {
    if (!conversationId) return;
    try {
      const data = await api(
        `/api/conversations/${encodeURIComponent(conversationId)}/messages`
      );
      const msgs = data.messages || [];
      if (!msgs.length) return;
      thread.innerHTML = "";
      for (const m of msgs) {
        if (m.role === "user") addUser(m.content || "");
        else {
          const el = document.createElement("div");
          el.className = "msg assistant";
          el.innerHTML = `
            <div class="meta-line">LuckyCat · 研究助手${
              m.run_id ? ` · run ${esc(m.run_id)}` : ""
            }</div>
            <div class="bubble">
              <div class="conclusion-first"><div class="kicker">结论</div><div>${esc(
                m.content || ""
              )}</div></div>
              <div class="exec-wrap"></div>
              <div class="disclaimer">研究信号 ≠ 投资建议；可能错误或过时；盈亏自负。</div>
            </div>`;
          thread.appendChild(el);
          if (m.run_id) {
            const host = el.querySelector(".exec-wrap");
            api(`/api/runs/${encodeURIComponent(m.run_id)}`)
              .then((run) => {
                const panel = createProcessPanel(host);
                panel.details.open = false;
                panel.replaySteps(run.steps || []);
                panel.stopTimer((run.meta || {}).elapsed_s);
              })
              .catch(() => {});
          }
        }
      }
      thread.scrollTop = thread.scrollHeight;
    } catch (_) {
      /* ignore */
    }
  }

  let dashCache = null;

  function setBoardStatus(kind, text) {
    const dot = document.getElementById("boardStatusDot");
    const el = document.getElementById("boardStatusText");
    if (dot) dot.className = "dot " + kind;
    if (el) el.textContent = text;
  }

  function money(n, digits) {
    if (n == null || Number.isNaN(Number(n))) return "—";
    if (digits === 3) return fmt3.format(Number(n));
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
          <span class="pill gate-${esc(sig.liquidity_gate || "")}" title="${esc(GATE_HELP)}">${esc(gateDisplay(sig.liquidity_gate))}</span>
        </div>
        <p style="margin:0;font-size:0.9rem">${esc(sig.one_liner || "")}</p>
        <div class="sec"><h4>价位 / 止损 / 仓位</h4>
          <div class="mono">价位 ${esc(priceBandText(sig.price_band))}
止盈 ${esc(sig.take_profit != null ? String(sig.take_profit) : "—")}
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
        const q = `请对 ${row.name || row.code}（${row.code}）的「${sig.action || "观望"}」信号做求证复核。`;
        openDeepConsole(q, `${row.name || row.code} · 求证深析`);
      };
    }
  }

  function openDeepConsole(query, title) {
    // 过程进对话控制台，可追问；报告进右侧栏，不再依赖弹层
    showView("chat");
    const suggest = document.getElementById("suggestBox");
    if (suggest) {
      suggest.textContent =
        (title || "求证 · 深析") + " · 过程在下方，报告在右侧；可继续追问。";
    }
    sendMessage(query, { verify: true });
  }

  function renderDashboard(data) {
    dashCache = data;
    const t = data.totals || {};
    const stats = document.getElementById("holdStats");
    stats.innerHTML = `
      <div class="stat"><div class="label">总市值</div><div class="value">${money(t.market_value)}</div></div>
      <div class="stat"><div class="label">总成本</div><div class="value">${money(t.cost_value)}</div></div>
      <div class="stat stat-pnl">
        <div class="label">相对成本盈亏</div>
        <div class="value ${tone(t.pnl_vs_cost)}">${money(t.pnl_vs_cost)}</div>
        <div class="sub ${tone(t.pnl_vs_cost_pct)}">${pct(t.pnl_vs_cost_pct)}</div>
      </div>
      <div class="stat stat-pnl">
        <div class="label">当日盈亏</div>
        <div class="value ${tone(t.day_pnl)}">${money(t.day_pnl)}</div>
        <div class="sub ${tone(t.day_pnl_pct)}">${pct(t.day_pnl_pct)}</div>
      </div>
      <div class="stat"><div class="label">大环境风险</div><div class="value"><span class="pill gate-${esc(data.liquidity_gate || "")}" title="${esc(GATE_HELP)}">${esc(gateLabel(data.liquidity_gate))}</span></div></div>`;
    const disc = document.getElementById("dashDisclaimer");
    if (disc) disc.textContent = data.disclaimer || disc.textContent;
    const meta = document.getElementById("dashMeta");
    if (meta) {
      const c = data.board_counts || {};
      meta.textContent = `持仓 as_of ${data.as_of || "—"} · 信号 ${data.signals_as_of || "—"} · 行情快照 ${data.fetched_at || "—"} · 卖/减 ${c.sell || 0} · 加仓 ${c.add || 0} · 持有 ${c.hold || 0} · 当日盈亏口径=(最新−昨收)×股数`;
    }
    const body = document.getElementById("holdBody");
    const rows = data.rows || [];
    if (!rows.length) {
      body.innerHTML = `<tr><td colspan="9">暂无持仓。请检查 configs/portfolio.yaml。</td></tr>`;
      return;
    }
    body.innerHTML = rows
      .map((row, idx) => {
        const sig = row.signal || {};
        const action = sig.action || "观望";
        const take =
          sig.take_profit != null ? String(sig.take_profit) : "—";
        const stop =
          sig.stop_loss != null ? String(sig.stop_loss) : "—";
        const dig = row.is_etf ? 3 : 2;
        const costAmt =
          row.pnl_vs_cost != null
            ? row.pnl_vs_cost
            : row.last != null && row.cost != null && row.shares != null
              ? Number(row.last) * Number(row.shares) - Number(row.cost) * Number(row.shares)
              : null;
        return `<tr data-idx="${idx}">
          <td><div class="name">${esc(row.name || "")}</div><div class="code">${esc(row.code || "")}</div></td>
          <td>${money(row.cost, dig)}</td>
          <td>${money(row.last, dig)}</td>
          <td>
            <div class="pnl-stack">
              <div class="value ${tone(costAmt)}">${money(costAmt)}</div>
              <div class="sub ${tone(row.pnl_pct_vs_cost)}">${pct(row.pnl_pct_vs_cost)}</div>
            </div>
          </td>
          <td>
            <div class="pnl-stack">
              <div class="value ${tone(row.day_pnl)}">${money(row.day_pnl)}</div>
              <div class="sub ${tone(row.day_pnl_pct)}">${pct(row.day_pnl_pct)}</div>
            </div>
          </td>
          <td>${row.weight_pct != null ? money(row.weight_pct) + "%" : "—"}</td>
          <td><span class="pill ${actionClass(action)}">${esc(action)}</span>
            <div class="one-liner">${esc(sig.one_liner || "")}</div></td>
          <td>
            <div>${esc(priceBandText(sig.price_band))}</div>
            <div class="code">止盈 ${esc(take)}</div>
            <div class="code">止损 ${esc(stop)}</div>
          </td>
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
    const isChat = view === "chat";
    const isHoldings = view === "holdings";
    if (whyHead) whyHead.classList.toggle("hidden", !isHoldings);
    if (whyPanel) whyPanel.classList.toggle("hidden", !isHoldings);
    if (ideShell) ideShell.classList.toggle("hidden", !isChat);
    if (!isHoldings && whyPanel) {
      const empty = whyPanel.querySelector(".empty");
      if (!empty) {
        whyPanel.innerHTML = `<div class="empty">点持仓行的「为何」查看 FACT、推理与失效条件。</div>`;
      }
    }
    if (isChat) {
      requestAnimationFrame(() => {
        if (activeTabId !== "files") resizeCodePreview();
      });
    }
  }

  function showView(view) {
    document.querySelectorAll(".nav-item[data-view]").forEach((b) => {
      b.classList.toggle("active", b.dataset.view === view);
    });
    document.getElementById("view-chat").classList.toggle("hidden", view !== "chat");
    document.getElementById("view-holdings").classList.toggle("hidden", view !== "holdings");
    document.getElementById("view-daily").classList.toggle("hidden", view !== "daily");
    const shell = document.getElementById("shell");
    if (shell) shell.classList.toggle("chat-mode", view === "chat");
    syncSidePanel(view);
    if (view === "holdings") loadHoldings();
    if (view === "daily") loadDaily();
    if (view === "chat") refreshFileTree();
    try {
      const url = new URL(location.href);
      if (view === "holdings") url.searchParams.delete("view");
      else url.searchParams.set("view", view);
      history.replaceState({}, "", url);
    } catch (_) {
      /* ignore */
    }
  }

  document.querySelectorAll(".nav-item[data-view]").forEach((btn) => {
    btn.addEventListener("click", () => showView(btn.dataset.view));
  });

  function dailyMetaHtml(items) {
    return (items || [])
      .filter((x) => x && x.label)
      .map(
        (x) =>
          `<span class="kv">${esc(x.label)} <strong>${esc(String(x.value ?? "—"))}</strong></span>`
      )
      .join("");
  }

  function actionClass(action) {
    const a = String(action || "");
    if (/卖|减仓/.test(a)) return "warn";
    if (/加仓|买入/.test(a)) return "ok";
    return "";
  }

  function loadDaily() {
    const alertBox = document.getElementById("alertBox");
    const alertMeta = document.getElementById("alertMeta");
    const alertPill = document.getElementById("alertPill");
    const ledgerPill = document.getElementById("ledgerPill");
    const ledgerMeta = document.getElementById("ledgerMeta");
    const ledgerBody = document.getElementById("ledgerBody");
    const alertMd = document.getElementById("alertMd");
    const windowBox = document.getElementById("windowBox");
    const windowMeta = document.getElementById("windowMeta");
    const windowPill = document.getElementById("windowPill");
    alertBox.textContent = "加载中…";
    if (ledgerBody) ledgerBody.innerHTML = `<tr><td colspan="7" class="empty">加载中…</td></tr>`;
    if (windowBox) windowBox.textContent = "加载中…";
    Promise.all([api("/api/alerts"), api("/api/ledger"), api("/api/release-window")])
      .then(([alerts, ledger, windowRes]) => {
        const a = alerts.alert;
        if (!a) {
          alertPill.textContent = "暂无";
          alertPill.className = "pill";
          if (alertMeta) alertMeta.innerHTML = "";
          alertBox.innerHTML = `<div class="empty">还没有 alerts。点「跑日更」生成。</div>`;
        } else {
          const n = a.n_changes != null ? a.n_changes : (a.changes || []).length;
          const notify = !!a.should_notify;
          alertPill.textContent = notify ? `${n} 条需关注` : "无卖/加仓变化";
          alertPill.className = "pill " + (notify ? "warn" : "ok");
          if (alertMeta) {
            alertMeta.innerHTML = dailyMetaHtml([
              { label: "日期", value: a.as_of || alerts.as_of },
              { label: "大环境风险", value: gateLabel(a.liquidity_gate) },
              { label: "推送", value: notify ? "是" : "否" },
              { label: "落盘", value: (a.saved_at || "").replace("T", " ").slice(0, 19) },
            ]);
          }
          const lines = a.lines || [];
          if (!lines.length) {
            alertBox.innerHTML = `<div class="daily-item ok"><div class="t">今日无卖出/加仓类变化</div><div class="m">${esc(
              a.gate_note || a.disclaimer || ""
            )}</div></div>`;
          } else {
            alertBox.innerHTML = lines
              .map((line) => {
                const cls = /卖|减仓|加仓|买入/.test(line) ? "warn" : "ok";
                return `<div class="daily-item ${cls}"><div class="t">${esc(
                  line
                )}</div></div>`;
              })
              .join("");
            if (a.gate_note) {
              alertBox.innerHTML += `<div class="daily-item"><div class="m">${esc(
                a.gate_note
              )}</div></div>`;
            }
          }
        }
        if (alertMd) {
          alertMd.className = "daily-md md-body";
          alertMd.innerHTML = renderMarkdown(alerts.latest_md || "_暂无告警原文_");
        }

        const L = ledger.ledger;
        if (!L) {
          ledgerPill.textContent = "暂无";
          ledgerPill.className = "pill";
          if (ledgerMeta) ledgerMeta.innerHTML = "";
          if (ledgerBody) {
            ledgerBody.innerHTML = `<tr><td colspan="7" class="empty">还没有纸面台账。点「跑日更」生成。</td></tr>`;
          }
        } else {
          const rows = L.rows || [];
          ledgerPill.textContent = `${rows.length} 行`;
          ledgerPill.className = "pill ok";
          if (ledgerMeta) {
            ledgerMeta.innerHTML = dailyMetaHtml([
              { label: "日期", value: L.as_of || ledger.as_of },
              { label: "大环境风险", value: gateLabel(L.liquidity_gate) },
              { label: "模式", value: L.mode || "—" },
            ]);
          }
          if (ledgerBody) {
            if (!rows.length) {
              ledgerBody.innerHTML = `<tr><td colspan="7" class="empty">（空台账）</td></tr>`;
            } else {
              ledgerBody.innerHTML = rows
                .map((r) => {
                  const pnl =
                    r.pnl_pct != null && !Number.isNaN(Number(r.pnl_pct))
                      ? Number(r.pnl_pct)
                      : null;
                  const pnlCls = pnl == null ? "" : pnl >= 0 ? "up" : "down";
                  const pnlTxt = pnl == null ? "—" : `${pnl.toFixed(2)}%`;
                  const act = r.action || "—";
                  return `<tr>
                    <td><div>${esc(r.name || r.code || "—")}</div><div class="m" style="color:var(--muted);font-size:0.75rem">${esc(
                      r.code || ""
                    )}</div></td>
                    <td><span class="pill ${actionClass(act)}">${esc(act)}</span></td>
                    <td>${esc(r.cost != null ? Number(r.cost).toFixed(3) : "—")}</td>
                    <td>${esc(r.last != null ? Number(r.last).toFixed(3) : "—")}</td>
                    <td class="${pnlCls}">${esc(pnlTxt)}</td>
                    <td>${esc(r.shares != null ? String(r.shares) : "—")}</td>
                    <td>${esc(r.confidence || "—")}</td>
                  </tr>`;
                })
                .join("");
            }
          }
        }

        const st = (windowRes && windowRes.state) || {};
        const count = st.trading_day_count || 0;
        const target = st.target_trading_days || 3;
        if (windowPill) {
          windowPill.textContent = st.complete ? `完成 ${count}/${target}` : `${count}/${target} 交易日`;
          windowPill.className = "pill " + (st.complete ? "ok" : "warn");
        }
        if (windowMeta) {
          windowMeta.innerHTML = dailyMetaHtml([
            { label: "目标", value: `${target} 交易日` },
            { label: "已记录", value: String(count) },
            {
              label: "更新",
              value: String(st.updated_at || "").replace("T", " ").slice(0, 19) || "—",
            },
          ]);
        }
        if (windowBox) {
          const days = st.days || [];
          if (!days.length) {
            windowBox.innerHTML = `<div class="empty">尚无观察记录</div>`;
          } else {
            windowBox.innerHTML = days
              .map((d) => {
                const c = d.checks || {};
                const flags = [
                  c.board_ok ? "board✓" : "board✗",
                  c.ledger_ok ? "ledger✓" : "ledger✗",
                  c.alerts_ok ? "alerts✓" : "alerts✗",
                ].join(" · ");
                return `<div class="daily-item ${d.n_alert_changes ? "warn" : "ok"}">
                  <div class="t">${esc(d.as_of || "—")} · 大环境风险 ${esc(gateLabel(d.gate))}</div>
                  <div class="m">变化 ${esc(String(d.n_alert_changes ?? 0))} · ${esc(flags)}</div>
                </div>`;
              })
              .join("");
          }
        }
      })
      .catch((e) => {
        alertBox.innerHTML = `<div class="empty">${esc(String(e.message || e))}</div>`;
        if (ledgerBody) {
          ledgerBody.innerHTML = `<tr><td colspan="7" class="empty">${esc(
            String(e.message || e)
          )}</td></tr>`;
        }
        if (windowBox) windowBox.innerHTML = `<div class="empty">${esc(String(e.message || e))}</div>`;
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
  const btnRefreshDaily = document.getElementById("btnRefreshDaily");
  if (btnRefreshDaily) btnRefreshDaily.onclick = () => loadDaily();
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
      let initial = "holdings";
      try {
        const v = new URL(location.href).searchParams.get("view");
        if (v === "chat" || v === "daily" || v === "holdings") initial = v;
      } catch (_) {
        /* ignore */
      }
      showView(initial);
      refreshFileTree();
      if (conversationId) restoreConversation();
    });
})();
