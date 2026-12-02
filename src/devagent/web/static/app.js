/* DevAgent Web UI —— 原生 JS，无构建步骤。
 *
 * 数据来源只有两个：
 *   1. /api/runs/<id>          快照（阶段、预算、计划、DoD、产物）
 *   2. /api/runs/<id>/stream   事件流（SSE，增量）
 * 事件是唯一的事实来源，快照只用来渲染侧栏——两者都来自 runs/<id>/ 下的文件，
 * 所以命令行启动的运行也能在这里看。
 */

const $ = (id) => document.getElementById(id);
const state = {
  runId: null,
  lastSeq: 0,
  source: null,
  phaseCard: null,
  phaseKey: null,
  pendingTool: null,
  autoScroll: true,
  questionAnswered: false,
};

const PHASE_LABEL = {
  clarify: "澄清需求",
  design: "方案设计",
  plan: "任务拆解",
  implement: "编码实现",
  verify: "运行验证",
  fix: "调试修复",
  review: "代码审查",
  deliver: "交付",
  done: "完成",
  failed: "失败",
  blocked: "阻塞",
};

const STATUS_LABEL = { done: "已完成", pending: "待办", doing: "进行中", blocked: "阻塞" };

/* ---------------- 工具函数 ---------------- */
function el(tag, cls, text) {
  const node = document.createElement(tag);
  if (cls) node.className = cls;
  if (text !== undefined) node.textContent = text;
  return node;
}

function fmtTokens(n) {
  if (!n) return "0 tok";
  if (n >= 1000) return `${(n / 1000).toFixed(1)}k tok`;
  return `${n} tok`;
}

function shortArgs(args) {
  if (!args || typeof args !== "object") return "";
  const parts = [];
  for (const [key, value] of Object.entries(args)) {
    if (value === null || value === undefined) continue;
    let text = typeof value === "string" ? value : JSON.stringify(value);
    if (text.length > 70) text = text.slice(0, 70) + "…";
    parts.push(`${key}=${text}`);
  }
  return parts.join("  ");
}

function scrollIfNeeded() {
  const box = $("messages");
  if (state.autoScroll) box.scrollTop = box.scrollHeight;
}

/* ---------------- 渲染 ---------------- */
function clearMessages() {
  $("messages").innerHTML = "";
  state.phaseCard = null;
  state.phaseKey = null;
  state.pendingTool = null;
}

function addUserMessage(text) {
  const wrap = el("div", "msg user");
  const bubble = el("div", "bubble", text);
  wrap.appendChild(bubble);
  $("messages").appendChild(wrap);
  scrollIfNeeded();
}

function addAgentNote(text, cls = "") {
  const wrap = el("div", "msg agent");
  const bubble = el("div", "bubble");
  const line = el("div", cls, text);
  bubble.appendChild(line);
  wrap.appendChild(bubble);
  $("messages").appendChild(wrap);
  scrollIfNeeded();
}

function ensurePhaseCard(phase, step) {
  const key = `${phase}#${step}`;
  if (state.phaseKey === key && state.phaseCard) return state.phaseCard;
  const card = el("div", "phase-card");
  const head = el("div", "phase-head");
  head.appendChild(el("span", "dot"));
  head.appendChild(el("strong", null, PHASE_LABEL[phase] || phase));
  head.appendChild(el("span", "step", `step ${step}`));
  const body = el("div", "phase-body");
  card.appendChild(head);
  card.appendChild(body);
  $("messages").appendChild(card);
  state.phaseCard = body;
  state.phaseKey = key;
  state.pendingTool = null;
  scrollIfNeeded();
  return body;
}

function addEventLine(phase, step, kind, text, cls = "") {
  const body = ensurePhaseCard(phase, step);
  const line = el("div", `event ${cls}`);
  line.appendChild(el("span", "k", kind));
  line.appendChild(el("span", null, text));
  body.appendChild(line);
  scrollIfNeeded();
}

function addToolCall(phase, step, payload) {
  const body = ensurePhaseCard(phase, step);
  const details = el("details", "tool");
  const summary = el("summary", null, `${payload.tool || "tool"}  ${shortArgs(payload.args)}`);
  details.appendChild(summary);
  const pre = el("pre", null, JSON.stringify(payload.args || {}, null, 2));
  details.appendChild(pre);
  body.appendChild(details);
  state.pendingTool = { details, pre, body };
  scrollIfNeeded();
}

function addToolResult(phase, step, payload) {
  const body = state.pendingTool ? state.pendingTool.body : ensurePhaseCard(phase, step);
  const ok = payload.ok !== false;
  const line = el("div", `event tool ${ok ? "ok" : "bad"}`);
  line.appendChild(el("span", "k", ok ? "✓" : "✗"));
  line.appendChild(el("span", "res", String(payload.summary || "")));
  body.appendChild(line);
  if (state.pendingTool) {
    state.pendingTool.pre.textContent +=
      "\n\n── 结果 ──\n" + String(payload.summary || "") +
      (payload.stdout ? "\n\n" + String(payload.stdout).slice(0, 4000) : "") +
      (payload.stderr ? "\n\n[stderr]\n" + String(payload.stderr).slice(0, 2000) : "");
    state.pendingTool = null;
  }
  scrollIfNeeded();
}

function showQuestion(text) {
  if (document.getElementById("question-card")) return;
  const card = el("div", "question");
  card.id = "question-card";
  card.appendChild(el("div", "q", `需要你确认：${text}`));
  const row = el("div", "row");
  const input = el("input");
  input.placeholder = "输入你的决定，Enter 提交";
  const btn = el("button", "btn primary", "回答");
  const submit = async () => {
    const value = input.value.trim();
    if (!value) return;
    await fetch(`/api/runs/${state.runId}/answer`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ answer: value }),
    });
    addUserMessage(value);
    card.remove();
  };
  btn.addEventListener("click", submit);
  input.addEventListener("keydown", (event) => {
    if (event.key === "Enter") submit();
  });
  row.appendChild(input);
  row.appendChild(btn);
  card.appendChild(row);
  $("messages").appendChild(card);
  input.focus();
  scrollIfNeeded();
}

/* ---------------- 事件分发 ---------------- */
function describeDecision(payload) {
  const name = payload.decision || "";
  if (name === "dod_check") {
    return {
      text: `${payload.check} ${payload.ok ? "通过" : "未通过"}${payload.command ? " · " + payload.command : ""}`,
      ok: Boolean(payload.ok),
    };
  }
  if (name === "dod_result" || name === "dod_clean_room") {
    const checks = payload.checks || {};
    const bad = Object.entries(checks).filter(([, v]) => v === false).map(([k]) => k);
    return { text: bad.length ? `未通过：${bad.join(", ")}` : "全部通过", ok: bad.length === 0 };
  }
  if (name === "review_done") {
    return { text: `verdict=${payload.verdict}，blocker ${payload.blockers ?? 0} 个`, ok: payload.verdict !== "fail" };
  }
  if (name === "task_done") {
    return { text: `${payload.task} 完成（${(payload.files || []).length} 个文件）`, ok: true };
  }
  if (name === "task_no_change") {
    return { text: `${payload.task} 无需改动`, ok: true };
  }
  if (name === "transition") {
    return { text: `${payload.from || ""} → ${payload.to || ""}：${payload.reason || ""}` };
  }
  if (name === "green_point") {
    return { text: `绿点 ${String(payload.commit || "").slice(0, 7)}`, ok: true };
  }
  if (name === "question_to_assumption") {
    return { text: `${payload.question}（按默认方案处理）` };
  }
  const detail =
    payload.summary || payload.reason || payload.task ||
    (payload.verdict ? `verdict=${payload.verdict}` : "") ||
    (payload.ok !== undefined ? `ok=${payload.ok}` : "");
  return { text: String(detail).slice(0, 220), ok: payload.ok };
}

function handleEvent(event) {
  if (event.seq) state.lastSeq = Math.max(state.lastSeq, event.seq);
  const { phase, step, kind, payload = {} } = event;

  switch (kind) {
    case "run_started":
      ensurePhaseCard(phase, step);
      addEventLine(phase, step, "需求", String(payload.requirement || "").slice(0, 200), "ok");
      break;
    case "phase_entered":
      ensurePhaseCard(phase, step);
      break;
    case "phase_exited":
      addEventLine(phase, step, "阶段完成", String(payload.summary || ""), "ok");
      break;
    case "llm_call":
      addEventLine(phase, step, "模型", `调用 ${payload.role || ""}`.trim());
      break;
    case "llm_response": {
      const usage = payload.prompt_tokens || payload.completion_tokens
        ? ` · ${payload.prompt_tokens || 0}/${payload.completion_tokens || 0} tok`
        : "";
      addEventLine(phase, step, "响应", `${payload.finish_reason || ""}${usage}`);
      break;
    }
    case "llm_degraded":
      addEventLine(phase, step, "降级", String(payload.error || "").slice(0, 200), "bad");
      break;
    case "tool_call":
      addToolCall(phase, step, payload);
      break;
    case "tool_result":
      addToolResult(phase, step, payload);
      break;
    case "decision": {
      const { text, ok } = describeDecision(payload);
      addEventLine(phase, step, payload.decision || "决策", text, ok === false ? "bad" : ok ? "ok" : "");
      break;
    }
    case "strategy_switch":
      addEventLine(phase, step, "策略切换", `${payload.action}（第 ${payload.attempts} 次）`, "bad");
      break;
    case "error":
      addEventLine(phase, step, "错误", String(payload.reason || payload.error || "").slice(0, 240), "bad");
      break;
    case "human_question":
      showQuestion(String(payload.question || ""));
      break;
    case "human_answer":
      addEventLine(phase, step, "回答", String(payload.answer || ""), "ok");
      break;
    default:
      break;
  }
}

/* ---------------- 快照与侧栏 ---------------- */
function renderSnapshot(snap) {
  $("chip-phase").textContent = PHASE_LABEL[snap.phase] || snap.phase || "空闲";
  $("chip-phase").className = "chip on";
  $("chip-steps").textContent = `${snap.step || 0} 步`;
  const usage = snap.usage || {};
  const tokens = usage.total_tokens ?? ((usage.prompt_tokens || 0) + (usage.completion_tokens || 0));
  $("chip-tokens").textContent = fmtTokens(tokens);
  const cost = usage.cost_usd || 0;
  $("chip-cost").textContent = usage.cost_known === false ? "成本未统计" : `$${cost.toFixed(4)}`;

  const order = snap.phase_order || [];
  const finished = ["done", "failed", "blocked"].includes(snap.phase);
  const current = order.indexOf(snap.phase);
  const list = $("phases");
  list.innerHTML = "";
  for (const [index, phase] of order.entries()) {
    const li = el("li");
    li.appendChild(el("span", "b"));
    li.appendChild(el("span", null, PHASE_LABEL[phase] || phase));
    if (finished || current > index) li.className = "done";
    else if (current === index) li.className = "active";
    list.appendChild(li);
  }
  if (finished) {
    const li = el("li", snap.phase === "done" ? "done" : "active");
    li.appendChild(el("span", "b"));
    li.appendChild(el("span", null, PHASE_LABEL[snap.phase]));
    list.appendChild(li);
  }

  const tasks = $("tasks");
  tasks.innerHTML = "";
  if (!snap.plan || !snap.plan.length) {
    tasks.appendChild(el("li", "muted", "还没有计划"));
  } else {
    for (const task of snap.plan) {
      const li = el("li", task.status === "done" ? "done" : "pending");
      li.appendChild(el("span", "st", STATUS_LABEL[task.status] || task.status || "?"));
      li.appendChild(el("span", null, `${task.id} ${task.title || ""}`));
      tasks.appendChild(li);
    }
  }

  const dod = $("dod");
  dod.innerHTML = "";
  const entries = Object.entries(snap.dod || {});
  if (!entries.length) {
    dod.appendChild(el("li", "muted", "未计算"));
  } else {
    for (const [key, value] of entries) {
      const mark = value === true ? "✓" : value === false ? "✗" : "–";
      const li = el("li", value === false ? "bad" : "");
      li.appendChild(el("span", "st", mark));
      li.appendChild(el("span", null, key));
      dod.appendChild(li);
    }
  }

  renderFileList($("artifacts"), snap.artifacts || [], (name) => openArtifact(name));
  loadWorkspaceFiles();
}

async function loadWorkspaceFiles() {
  if (!state.runId) return;
  try {
    const files = await (await fetch(`/api/runs/${state.runId}/files`)).json();
    renderFileList($("files"), files, (path) => openFile(path));
  } catch { /* 运行还没建工作区，忽略 */ }
}

function renderFileList(container, items, onClick) {
  container.innerHTML = "";
  if (!items.length) {
    container.appendChild(el("li", "muted", "暂无"));
    return;
  }
  for (const item of items) {
    const li = el("li", null, item);
    li.title = item;
    li.addEventListener("click", () => onClick(item));
    container.appendChild(li);
  }
}

async function openArtifact(name) {
  const data = await (await fetch(`/api/runs/${state.runId}/artifacts/${encodeURIComponent(name)}`)).json();
  openDrawer(name, data.text);
}

async function openFile(path) {
  const data = await (await fetch(`/api/runs/${state.runId}/file?path=${encodeURIComponent(path)}`)).json();
  openDrawer(path, data.text);
}

function openDrawer(title, text) {
  $("drawer-title").textContent = title;
  $("drawer-body").textContent = text;
  $("drawer").hidden = false;
}

/* ---------------- 数据流 ---------------- */
function closeStream() {
  if (state.source) {
    state.source.close();
    state.source = null;
  }
}

function startStream() {
  closeStream();
  const source = new EventSource(`/api/runs/${state.runId}/stream?after=${state.lastSeq}`);
  state.source = source;
  source.onmessage = (message) => {
    try {
      handleEvent(JSON.parse(message.data));
    } catch (error) {
      console.warn("事件解析失败", error);
    }
  };
  source.addEventListener("done", () => {
    closeStream();
    setRunning(false);
    refreshSnapshot();
  });
  source.onerror = () => {
    /* 浏览器会自动重连；如果是终态，后端会发 done 并关闭 */
  };
}

async function refreshSnapshot() {
  if (!state.runId) return null;
  try {
    const snap = await (await fetch(`/api/runs/${state.runId}`)).json();
    renderSnapshot(snap);
    // 阶段变成终态时刷新一次运行列表，否则下拉框里会一直显示"运行中"
    const terminal = ["done", "failed", "blocked"].includes(snap.phase);
    if (terminal && state.lastPhase !== snap.phase) await loadRuns();
    state.lastPhase = snap.phase;
    return snap;
  } catch { return null; }
}

async function loadRun(runId) {
  state.runId = runId;
  state.lastSeq = 0;
  clearMessages();
  const snap = await refreshSnapshot();
  if (!snap) return;
  addUserMessage(snap.requirement || "");
  const events = await (await fetch(`/api/runs/${runId}/events?after=0&limit=2000`)).json();
  state.autoScroll = false;
  for (const event of events) handleEvent(event);
  $("messages").scrollTop = 0;
  const finished = ["done", "failed", "blocked"].includes(snap.phase);
  setRunning(!finished);
  if (!finished || snap.live) startStream();
  if (finished) {
    addAgentNote(`本次运行结束：${PHASE_LABEL[snap.phase] || snap.phase}`, "ok");
  }
  history.replaceState(null, "", `#${runId}`);
  await loadRuns();
  $("run-select").value = runId;
}

function setRunning(running) {
  $("send-btn").disabled = running;
  $("send-btn").textContent = running ? "运行中…" : "开始";
  $("cancel-btn").hidden = !running;
}

async function submitRequirement(text) {
  const payload = {
    requirement: text,
    provider: $("opt-provider").value,
    dry_run: $("opt-dry").checked,
    max_steps: Number($("opt-steps").value) || 60,
    budget_cost: Number($("opt-cost").value) || 1.5,
    interactive: true,
    // local 闸门由服务端按 DEVAGENT_ALLOW_LOCAL 判定，前端不再声称"允许"
    allow_local: false,
  };
  addUserMessage(text);
  $("empty-state")?.remove();
  setRunning(true);
  const response = await fetch("/api/runs", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  if (!response.ok) {
    const detail = await response.json().catch(() => ({}));
    addAgentNote(`启动失败：${detail.detail || response.status}`, "bad");
    setRunning(false);
    return;
  }
  const { run_id: runId } = await response.json();
  state.runId = runId;
  state.lastSeq = 0;
  clearMessages();
  addUserMessage(text);
  history.replaceState(null, "", `#${runId}`);
  startStream();
  await refreshSnapshot();
  await loadRuns();
}

async function loadRuns() {
  const select = $("run-select");
  const current = state.runId;
  try {
    const runs = await (await fetch("/api/runs?limit=40")).json();
    select.innerHTML = '<option value="">（新对话）</option>';
    for (const run of runs) {
      const option = el("option", null, `${run.run_id.slice(-13)} · ${PHASE_LABEL[run.phase] || run.phase}`);
      option.value = run.run_id;
      if (run.live) option.textContent += " · 运行中";
      select.appendChild(option);
    }
    if (current) select.value = current;
  } catch { /* 忽略 */ }
}

/* ---------------- 初始化 ---------------- */
function renderIdlePhases() {
  const list = $("phases");
  list.innerHTML = "";
  for (const phase of Object.keys(PHASE_LABEL).slice(0, 8)) {
    const li = el("li");
    li.appendChild(el("span", "b"));
    li.appendChild(el("span", null, PHASE_LABEL[phase]));
    list.appendChild(li);
  }
}

function initTheme() {
  const saved = localStorage.getItem("devagent-theme");
  const prefersLight = window.matchMedia("(prefers-color-scheme: light)").matches;
  document.documentElement.dataset.theme = saved || (prefersLight ? "light" : "dark");
  $("theme-toggle").addEventListener("click", () => {
    const next = document.documentElement.dataset.theme === "dark" ? "light" : "dark";
    document.documentElement.dataset.theme = next;
    localStorage.setItem("devagent-theme", next);
  });
}

function init() {
  initTheme();

  $("messages").addEventListener("scroll", () => {
    const box = $("messages");
    state.autoScroll = box.scrollHeight - box.scrollTop - box.clientHeight < 80;
  });

  $("composer").addEventListener("submit", async (event) => {
    event.preventDefault();
    const input = $("input");
    const text = input.value.trim();
    if (!text) return;
    input.value = "";
    await submitRequirement(text);
  });

  $("input").addEventListener("keydown", (event) => {
    if (event.key === "Enter" && !event.shiftKey) {
      event.preventDefault();
      $("composer").requestSubmit();
    }
  });

  $("cancel-btn").addEventListener("click", async () => {
    if (!state.runId) return;
    await fetch(`/api/runs/${state.runId}/cancel`, { method: "POST" });
    addAgentNote("已请求停止", "bad");
  });

  $("run-select").addEventListener("change", async (event) => {
    const value = event.target.value;
    closeStream();
    if (!value) {
      state.runId = null;
      state.lastSeq = 0;
      closeStream();
      clearMessages();
      $("messages").innerHTML =
        '<div class="empty" id="empty-state"><h2>说说你想做什么</h2>' +
        "<p>例如：<em>做一个待办事项 Web 应用，FastAPI + SQLite，带 pytest 测试和 README</em></p>" +
        '<p class="hint">运行时会实时显示阶段、工具调用、测试结果与审查结论；需要澄清时我会在这里提问。</p></div>';
      setRunning(false);
      history.replaceState(null, "", " ");
      return;
    }
    await loadRun(value);
  });

  $("drawer-close").addEventListener("click", () => {
    $("drawer").hidden = true;
  });

  renderIdlePhases();

  loadRuns().then(async () => {
    const fromHash = window.location.hash.replace("#", "");
    if (fromHash) await loadRun(fromHash);
  });

  // 同一文档内只改 hash 不会重新执行 init，必须自己监听
  window.addEventListener("hashchange", async () => {
    const runId = window.location.hash.replace("#", "");
    if (!runId || runId === state.runId) return;
    closeStream();
    await loadRun(runId);
    await loadRuns();
  });

  setInterval(() => {
    if (state.runId) refreshSnapshot();
  }, 3000);
}

init();
