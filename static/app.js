/* Symphony 控制台 SPA */

const $ = (s, el = document) => el.querySelector(s);
const $$ = (s, el = document) => [...el.querySelectorAll(s)];

const state = { route: "dashboard", agents: [], runs: [], skills: [], config: loadConfig() };

function loadConfig() {
  try { return JSON.parse(localStorage.getItem("symphony") || "{}"); } catch { return {}; }
}
function saveConfig() {
  const cfg = { tenant: $("#tenantInput").value.trim() || "demo-tenant", apikey: $("#apikeyInput").value.trim() };
  localStorage.setItem("symphony", JSON.stringify(cfg));
  state.config = cfg;
  toast("配置已保存", "success");
}
function headers() {
  const h = { "Content-Type": "application/json", "X-Tenant-ID": state.config.tenant || "demo-tenant" };
  if (state.config.apikey) h["X-API-Key"] = state.config.apikey;
  return h;
}

async function api(method, path, body) {
  const opts = { method, headers: headers() };
  if (body) opts.body = JSON.stringify(body);
  const resp = await fetch(path, opts);
  if (resp.status === 401) { toast("认证失败：检查 API Key", "error"); throw new Error("auth"); }
  let m = resp.statusText;
  try { const d = await resp.json(); m = d.detail || m; } catch {}
  if (!resp.ok) { toast(m, "error"); throw new Error(m); }
  return resp.json();
}

function esc(s) { return String(s ?? "").replace(/[&<>"']/g, c => ({ "&":"&amp;","<":"&lt;",">":"&gt;","\"":"&quot;","'":"&#39;" }[c])); }
function short(id) { return id ? id.slice(0, 8) + "…" : ""; }
function fmtTime(s) { if (!s) return "-"; return new Date(s).toLocaleString("zh-CN", { month:"2-digit", day:"2-digit", hour:"2-digit", minute:"2-digit", second:"2-digit" }); }
function badge(status) { return `<span class="badge badge-${status}">${status}</span>`; }
function modelBadge(m) { return `<span class="badge badge-${m}">${m}</span>`; }
function toast(msg, type = "") {
  const el = document.createElement("div"); el.className = "toast " + type; el.textContent = msg;
  $("#toasts").appendChild(el); setTimeout(() => el.remove(), 3000);
}
function modal(title, html) { $("#modalTitle").textContent = title; $("#modalBody").innerHTML = html; $("#modal").classList.remove("hidden"); }
function closeModal() { $("#modal").classList.add("hidden"); }
function copy(text) { navigator.clipboard.writeText(text); toast("已复制", "success"); }
function jsonViewer(obj) {
  const json = JSON.stringify(obj, null, 2);
  const colored = esc(json)
    .replace(/(&quot;[^&]*?&quot;)(\s*:)/g, '<span class="json-key">$1</span>$2')
    .replace(/: (&quot;[^&]*?&quot;)/g, ': <span class="json-str">$1</span>')
    .replace(/: (-?\d+\.?\d*)/g, ': <span class="json-num">$1</span>')
    .replace(/: (true|false|null)/g, ': <span class="json-bool">$1</span>');
  return `<div class="json-viewer">${colored}</div>`;
}
function emptyState(title, sub) {
  return `<div class="empty"><div class="empty-icon">📭</div><p>${esc(title)}</p><div class="sub">${esc(sub)}</div></div>`;
}
function runsTable(runs) {
  return `<table class="table"><thead><tr><th>ID</th><th>类型</th><th>输入</th><th>状态</th><th>时间</th></tr></thead><tbody>${runs.map(r => `<tr style="cursor:pointer" onclick="showRun('${r.id}')"><td class="id-cell">${short(r.id)}</td><td>${esc(r.agent_id)}</td><td>${esc((r.input||"").slice(0,40))}</td><td>${badge(r.status)}</td><td class="mono-sm">${fmtTime(r.created_at)}</td></tr>`).join("")}</tbody></table>`;
}

const routes = {
  dashboard: { title: "Dashboard", sub: "平台总览", render: renderDashboard },
  agents: { title: "Agents", sub: "管理 agent 配置", render: renderAgents },
  skills: { title: "Skills", sub: "管理可复用能力包", render: renderSkills },
  runs: { title: "Runs", sub: "运行记录与步骤追踪", render: renderRuns },
  collaborate: { title: "协作", sub: "多 agent 编排", render: renderCollaborate },
  settings: { title: "设置", sub: "平台配置", render: renderSettings },
};

function navigate(route) {
  state.route = route;
  $$(".nav-item").forEach(n => n.classList.toggle("active", n.dataset.route === route));
  const r = routes[route];
  $("#pageTitle").textContent = r.title;
  $("#pageSub").textContent = r.sub;
  r.render();
}

async function renderDashboard() {
  $("#view").innerHTML = `<div class="stats-grid">
    <div class="stat-card"><div class="label">Agents</div><div class="value" id="stA">-</div></div>
    <div class="stat-card"><div class="label">Runs</div><div class="value" id="stR">-</div></div>
    <div class="stat-card"><div class="label">完成</div><div class="value" id="stD">-</div></div>
    <div class="stat-card"><div class="label">失败</div><div class="value" id="stF">-</div></div>
  </div><div class="card"><div class="card-head"><h3>近期 Runs</h3><button class="btn btn-ghost btn-sm" onclick="renderDashboard()">刷新</button></div><div id="recent" class="card-body">加载中…</div></div>`;
  try {
    const [agents, runs] = await Promise.all([api("GET", "/agents"), api("GET", "/runs")]);
    state.agents = agents; state.runs = runs;
    $("#stA").textContent = agents.length; $("#stR").textContent = runs.length;
    $("#stD").textContent = runs.filter(r => r.status === "completed").length;
    $("#stF").textContent = runs.filter(r => r.status === "failed").length;
    const recent = runs.slice(-8).reverse();
    $("#recent").innerHTML = recent.length ? runsTable(recent) : emptyState("暂无运行记录", "提交任务后将在此显示");
  } catch {}
}

async function renderAgents() {
  $("#view").innerHTML = `<div class="toolbar"><div class="toolbar-left"><input class="search" id="agentSearch" placeholder="搜索 agent…"></div><button class="btn btn-primary" onclick="showCreateAgent()">+ 创建 Agent</button></div><div class="card"><div id="agentsList" class="card-body">加载中…</div></div>`;
  try {
    state.agents = await api("GET", "/agents");
    drawAgents();
    $("#agentSearch").oninput = drawAgents;
  } catch {}
}

function drawAgents() {
  const q = ($("#agentSearch")?.value || "").toLowerCase();
  const list = state.agents.filter(a => a.name.toLowerCase().includes(q) || a.id.includes(q));
  const el = $("#agentsList");
  if (!list.length) { el.innerHTML = emptyState("暂无 Agent", "点击「创建 Agent」开始"); return; }
  el.innerHTML = `<table class="table"><thead><tr><th>ID</th><th>名称</th><th>模型</th><th>工具</th><th>创建时间</th><th></th></tr></thead><tbody>${list.map(a => `<tr><td class="id-cell">${short(a.id)} <button class="icon-btn copy-btn" title="复制" onclick="copy('${a.id}')">⧉</button></td><td><b>${esc(a.name)}</b></td><td>${modelBadge(a.model)}</td><td class="mono-sm">${(a.tools||[]).join(", ") || "-"}</td><td class="mono-sm">${fmtTime(a.created_at)}</td><td><button class="btn btn-ghost btn-sm" onclick="showAgent('${a.id}')">详情</button> <button class="btn btn-ghost btn-sm" onclick="quickRun('${a.id}')">运行</button></td></tr>`).join("")}</tbody></table>`;
}

async function showCreateAgent() {
  if (!state.skills.length) {
    try { state.skills = await api("GET", "/skills"); } catch {}
  }
  const skillOpts = state.skills.map(s => `<option value="${s.id}">${esc(s.name)} · ${esc(s.namespace)}</option>`).join("");
  modal("创建 Agent", `<div class="form-grid">
    <div class="form-field"><label>名称 *</label><input id="agName" placeholder="my-agent"></div>
    <div class="form-field"><label>模型</label><select id="agModel"><option value="mock">mock</option><option value="openai">openai</option><option value="anthropic">anthropic</option><option value="openai_compatible">openai_compatible</option><option value="qwen3.6-plus">qwen3.6-plus</option><option value="kimi-k2.5">kimi-k2.5</option><option value="glm-5">glm-5</option><option value="deepseek-v4-flash">deepseek-v4-flash</option><option value="doubao-seed-1.8">doubao-seed-1.8</option></select></div>
    <div class="form-field full"><label>System Prompt</label><textarea id="agPrompt">You are a helpful assistant.</textarea></div>
    <div class="form-field full"><label>工具（逗号分隔）</label><input id="agTools" value="calculator, echo"></div>
    <div class="form-field full"><label>Skills（按住 Ctrl/Cmd 多选）</label><select id="agSkills" multiple style="min-height:90px">${skillOpts}</select></div>
  </div><div class="divider"></div><div class="row"><div class="spacer"></div><button class="btn btn-ghost" onclick="closeModal()">取消</button><button class="btn btn-primary" onclick="createAgent()">创建</button></div>`);
}

async function createAgent() {
  const tools = $("#agTools").value.split(",").map(s => s.trim()).filter(Boolean);
  const skill_ids = [...($("#agSkills")?.selectedOptions || [])].map(o => o.value);
  try {
    await api("POST", "/agents", { name: $("#agName").value, system_prompt: $("#agPrompt").value, tools, skill_ids, model: $("#agModel").value });
    closeModal(); toast("Agent 已创建", "success"); renderAgents();
  } catch {}
}

function showAgent(id) {
  const a = state.agents.find(x => x.id === id);
  if (!a) return;
  const skillNames = (a.skill_ids || []).map(sid => {
    const s = state.skills.find(x => x.id === sid);
    return s ? esc(s.name) : short(sid);
  }).join(", ") || "-";
  modal(a.name, `<div class="kv-list">
    <div class="row"><span class="muted">ID</span><span class="mono">${esc(a.id)} <button class="copy-btn" onclick="copy('${a.id}')">复制</button></span></div>
    <div class="row"><span class="muted">模型</span>${modelBadge(a.model)}</div>
    <div class="row"><span class="muted">创建时间</span><span class="mono-sm">${fmtTime(a.created_at)}</span></div>
    <div class="row"><span class="muted">工具</span><span class="mono-sm">${(a.tools||[]).join(", ") || "-"}</span></div>
    <div class="row"><span class="muted">Skills</span><span class="mono-sm">${skillNames}</span></div>
  </div><div class="section-title">System Prompt</div><div class="json-viewer" style="background:#f8fafc;color:#0f172a">${esc(a.system_prompt)}</div>`);
}

async function renderSkills() {
  $("#view").innerHTML = `<div class="toolbar"><div class="toolbar-left"><input class="search" id="skillSearch" placeholder="搜索 skill…"></div><button class="btn btn-primary" onclick="showCreateSkill()">+ 创建 Skill</button></div><div class="card"><div id="skillsList" class="card-body">加载中…</div></div>`;
  try {
    state.skills = await api("GET", "/skills");
    drawSkills();
    $("#skillSearch").oninput = drawSkills;
  } catch {}
}

function drawSkills() {
  const q = ($("#skillSearch")?.value || "").toLowerCase();
  const list = state.skills.filter(s => s.name.toLowerCase().includes(q) || s.namespace.toLowerCase().includes(q));
  const el = $("#skillsList");
  if (!list.length) { el.innerHTML = emptyState("暂无 Skill", "点击「创建 Skill」开始"); return; }
  el.innerHTML = `<table class="table"><thead><tr><th>ID</th><th>名称</th><th>Namespace</th><th>工具</th><th>优先级</th><th>内置</th><th></th></tr></thead><tbody>${list.map(s => `<tr><td class="id-cell">${short(s.id)} <button class="icon-btn copy-btn" title="复制" onclick="copy('${s.id}')">⧉</button></td><td><b>${esc(s.name)}</b></td><td class="mono-sm">${esc(s.namespace)}</td><td class="mono-sm">${(s.tools||[]).join(", ") || "-"}</td><td>${s.priority}</td><td>${s.builtin ? "是" : "否"}</td><td><button class="btn btn-ghost btn-sm" onclick="showSkill('${s.id}')">详情</button>${s.builtin ? "" : ` <button class="btn btn-ghost btn-sm" onclick="deleteSkill('${s.id}')">删除</button>`}</td></tr>`).join("")}</tbody></table>`;
}

function showCreateSkill() {
  modal("创建 Skill", `<div class="form-grid">
    <div class="form-field"><label>名称 *</label><input id="skName" placeholder="my-skill"></div>
    <div class="form-field"><label>Namespace</label><input id="skNamespace" placeholder="留空自动生成"></div>
    <div class="form-field"><label>优先级</label><input id="skPriority" type="number" value="0"></div>
    <div class="form-field full"><label>描述</label><input id="skDesc" placeholder="简述能力"></div>
    <div class="form-field full"><label>Prompt 片段</label><textarea id="skPrompt">You are a specialized assistant.</textarea></div>
    <div class="form-field full"><label>工具（逗号分隔）</label><input id="skTools" value="calculator, echo"></div>
  </div><div class="divider"></div><div class="row"><div class="spacer"></div><button class="btn btn-ghost" onclick="closeModal()">取消</button><button class="btn btn-primary" onclick="createSkill()">创建</button></div>`);
}

async function createSkill() {
  const tools = $("#skTools").value.split(",").map(s => s.trim()).filter(Boolean);
  const body = {
    name: $("#skName").value,
    namespace: $("#skNamespace").value.trim(),
    priority: parseInt($("#skPriority").value || "0", 10),
    description: $("#skDesc").value,
    prompt_fragment: $("#skPrompt").value,
    tools,
  };
  try {
    await api("POST", "/skills", body);
    closeModal(); toast("Skill 已创建", "success"); renderSkills();
  } catch {}
}

function showSkill(id) {
  const s = state.skills.find(x => x.id === id);
  if (!s) return;
  modal(s.name, `<div class="kv-list">
    <div class="row"><span class="muted">ID</span><span class="mono">${esc(s.id)} <button class="copy-btn" onclick="copy('${s.id}')">复制</button></span></div>
    <div class="row"><span class="muted">Namespace</span><span class="mono-sm">${esc(s.namespace)}</span></div>
    <div class="row"><span class="muted">优先级</span><span>${s.priority}</span></div>
    <div class="row"><span class="muted">内置</span><span>${s.builtin ? "是" : "否"}</span></div>
    <div class="row"><span class="muted">工具</span><span class="mono-sm">${(s.tools||[]).join(", ") || "-"}</span></div>
  </div><div class="section-title">描述</div><div class="json-viewer" style="background:#f8fafc;color:#0f172a">${esc(s.description || "（空）")}</div><div class="section-title">Prompt 片段</div><div class="json-viewer" style="background:#f8fafc;color:#0f172a">${esc(s.prompt_fragment || "（空）")}</div>`);
}

async function deleteSkill(id) {
  if (!confirm("确定删除该 Skill？")) return;
  try {
    await api("DELETE", `/skills/${id}`);
    toast("Skill 已删除", "success"); renderSkills();
  } catch {}
}

function quickRun(id) { navigate("runs"); setTimeout(() => { $("#runAgent").value = id; }, 80); }

async function renderRuns() {
  $("#view").innerHTML = `<div class="card" style="margin-bottom:20px"><div class="card-head"><h3>提交任务</h3></div><div class="card-body">
    <div class="form-grid">
      <div class="form-field"><label>Agent ID</label><input id="runAgent" placeholder="选择 agent 或粘贴 ID"></div>
      <div class="form-field"><label>模式</label><select id="runMode"><option value="sync">sync（同步）</option><option value="async">async（异步）</option></select></div>
      <div class="form-field full"><label>输入</label><textarea id="runInput">算一下 2+3</textarea></div>
    </div><div class="divider"></div><div class="row"><button class="btn btn-primary" onclick="submitRun()">提交</button><span class="muted mono-sm" id="runHint"></span></div>
  </div></div><div class="card"><div class="card-head"><h3>运行记录</h3><button class="btn btn-ghost btn-sm" onclick="renderRuns()">刷新</button></div><div id="runsList" class="card-body">加载中…</div></div>`;
  try { state.runs = await api("GET", "/runs"); drawRuns(); } catch {}
}

function drawRuns() {
  const list = state.runs.slice().reverse();
  const el = $("#runsList");
  if (!list.length) { el.innerHTML = emptyState("暂无运行记录", "提交任务后将在此显示"); return; }
  el.innerHTML = runsTable(list);
}

async function submitRun() {
  const agentId = $("#runAgent").value.trim();
  if (!agentId) { toast("请填写 Agent ID", "error"); return; }
  try {
    const run = await api("POST", `/agents/${agentId}/runs`, { input: $("#runInput").value, mode: $("#runMode").value });
    $("#runHint").textContent = `已提交：${short(run.id)}`;
    if (run.status === "queued" || run.status === "running") { toast("已提交，轮询中…"); pollRun(run.id); }
    else { showRun(run.id); }
    state.runs.push(run); drawRuns();
  } catch {}
}

async function pollRun(id) {
  for (let i = 0; i < 40; i++) {
    await new Promise(r => setTimeout(r, 500));
    try {
      const r = await api("GET", `/runs/${id}`);
      const idx = state.runs.findIndex(x => x.id === id);
      if (idx >= 0) state.runs[idx] = r;
      if (r.status === "completed" || r.status === "failed") { drawRuns(); showRun(id); return; }
    } catch { return; }
  }
}

function showRun(id) {
  let r = state.runs.find(x => x.id === id);
  if (r) drawRunModal(r);
  api("GET", `/runs/${id}`).then(full => {
    const idx = state.runs.findIndex(x => x.id === id);
    if (idx >= 0) state.runs[idx] = full; else state.runs.push(full);
    drawRunModal(full);
  }).catch(() => {});
}

function drawRunModal(r) {
  const steps = (r.steps || []).map(s => {
    if (s.role === "ai" && s.tool_calls && s.tool_calls.length) {
      const tcs = s.tool_calls.map(tc => JSON.stringify({ name: tc.name, args: tc.args })).join("\n");
      return `<div class="timeline-item"><div class="tl-dot ai">AI</div><div class="tl-body"><div class="tl-head"><span class="tl-role">AI 决策</span></div><div class="tl-content">发起工具调用</div><div class="tl-toolcall">${esc(tcs)}</div></div></div>`;
    }
    if (s.role === "tool") {
      return `<div class="timeline-item"><div class="tl-dot tool">T</div><div class="tl-body"><div class="tl-head"><span class="tl-role">工具结果</span>${s.name ? `<span class="tl-name">${esc(s.name)}</span>` : ""}</div><div class="tl-content">${esc(s.content)}</div></div></div>`;
    }
    return `<div class="timeline-item"><div class="tl-dot ${s.role}">${s.role === "ai" ? "AI" : "·"}</div><div class="tl-body"><div class="tl-head"><span class="tl-role">${esc(s.role)}</span></div><div class="tl-content">${esc(s.content)}</div></div></div>`;
  }).join("");
  const dur = r.started_at && r.finished_at ? (new Date(r.finished_at) - new Date(r.started_at)) + " ms" : "-";
  modal(`Run ${short(r.id)}`, `<div class="kv-list">
    <div class="row"><span class="muted">状态</span>${badge(r.status)}</div>
    <div class="row"><span class="muted">Run ID</span><span class="mono">${esc(r.id)} <button class="copy-btn" onclick="copy('${r.id}')">复制</button></span></div>
    <div class="row"><span class="muted">Agent</span><span class="mono-sm">${esc(r.agent_id)}</span></div>
    <div class="row"><span class="muted">创建</span><span class="mono-sm">${fmtTime(r.created_at)}</span></div>
    <div class="row"><span class="muted">耗时</span><span class="mono-sm">${dur}</span></div>
  </div>${r.error ? `<div class="section-title" style="color:var(--danger)">错误</div><div class="json-viewer" style="background:var(--danger-bg);color:var(--danger)">${esc(r.error)}</div>` : ""}
  <div class="section-title">输入</div><div class="json-viewer" style="background:#f8fafc;color:#0f172a">${esc(r.input)}</div>
  <div class="section-title">输出</div><div class="json-viewer" style="background:#f0fdf4;color:#065f46">${esc(r.output || "（空）")}</div>
  <div class="section-title">执行步骤（${(r.steps||[]).length}）</div><div class="timeline">${steps || emptyState("无步骤", "")}</div>
  <div class="section-title">原始数据</div>${jsonViewer(r)}`);
}

let collabMode = "team";
function renderCollaborate() {
  $("#view").innerHTML = `<div class="mode-grid">
    <div class="mode-card ${collabMode==="team"?"active":""}" onclick="setMode('team')"><div class="mode-title">Supervisor 团队</div><div class="mode-desc">supervisor 决策调用各 worker，子任务委派与汇总</div></div>
    <div class="mode-card ${collabMode==="pipeline"?"active":""}" onclick="setMode('pipeline')"><div class="mode-title">Pipeline 串行</div><div class="mode-desc">前一个 agent 输出作为后一个输入，链式处理</div></div>
    <div class="mode-card ${collabMode==="fanout"?"active":""}" onclick="setMode('fanout')"><div class="mode-title">Fan-out 并行</div><div class="mode-desc">同一输入并行分发，聚合各 agent 输出</div></div>
  </div><div class="card"><div class="card-head"><h3 id="collabTitle">Supervisor 团队</h3></div><div class="card-body" id="collabBody"></div></div>`;
  if (!state.agents.length) api("GET", "/agents").then(a => { state.agents = a; drawCollabForm(); }).catch(()=>{});
  drawCollabForm();
}
function setMode(m) { collabMode = m; renderCollaborate(); }
function drawCollabForm() {
  const titles = { team: "Supervisor 团队", pipeline: "Pipeline 串行", fanout: "Fan-out 并行" };
  const t = $("#collabTitle"); if (t) t.textContent = titles[collabMode];
  const opts = state.agents.map(a => `<option value="${a.id}">${esc(a.name)} · ${a.model}</option>`).join("");
  const body = `<div class="form-grid">
    ${collabMode === "team" ? `
      <div class="form-field"><label>Supervisor</label><select id="cSup">${opts}</select></div>
      <div class="form-field"><label>Workers</label><select id="cWorkers" multiple style="min-height:100px">${opts}</select></div>
    ` : `
      <div class="form-field full"><label>Agents（顺序即处理顺序，至少 2 个）</label><select id="cAgents" multiple style="min-height:110px">${opts}</select><div class="muted mono-sm">按住 Ctrl/Cmd 多选</div></div>
    `}
    <div class="form-field full"><label>输入</label><textarea id="cInput" rows="2">帮我分析并处理这个任务</textarea></div>
  </div><div class="divider"></div><div class="row"><button class="btn btn-primary" onclick="submitCollab()">提交协作任务</button><span class="muted mono-sm" id="collabHint"></span></div>`;
  const b = $("#collabBody"); if (b) b.innerHTML = body;
}

async function submitCollab() {
  let path, body;
  const input = $("#cInput").value;
  if (collabMode === "team") {
    const sup = $("#cSup").value;
    const workers = [...$("#cWorkers").selectedOptions].map(o => o.value);
    if (!sup || !workers.length) { toast("请选择 supervisor 和 worker", "error"); return; }
    path = "/teams/runs"; body = { supervisor_id: sup, worker_ids: workers, input, mode: "sync" };
  } else {
    const agents = [...$("#cAgents").selectedOptions].map(o => o.value);
    if (agents.length < 2) { toast("至少选择 2 个 agent", "error"); return; }
    path = `/orchestration/${collabMode}`; body = { agent_ids: agents, input, mode: "sync" };
  }
  try {
    const run = await api("POST", path, body);
    $("#collabHint").textContent = `已提交：${short(run.id)}`;
    showRun(run.id);
  } catch {}
}

async function renderSettings() {
  $("#view").innerHTML = `<div class="card"><div class="card-head"><h3>当前配置</h3></div><div class="card-body" id="settingsBody">加载中…</div></div>
    <div class="card" style="margin-top:20px"><div class="card-head"><h3>本地配置</h3></div><div class="card-body"><p class="muted">在顶部栏配置 Tenant 与 API Key，点击「保存配置」持久化到浏览器 localStorage。</p></div></div>`;
  try {
    const h = await api("GET", "/health");
    $("#settingsBody").innerHTML = `<div class="kv-list">
      <div class="row"><span class="muted">状态</span><span class="badge badge-completed">${h.status}</span></div>
      <div class="row"><span class="muted">LLM 模式</span>${modelBadge(h.llm_mode)}</div>
      <div class="row"><span class="muted">存储后端</span><span class="badge badge-mock">${h.storage}</span></div>
      <div class="row"><span class="muted">认证</span><span class="badge ${h.auth_enabled==="on"?"badge-completed":"badge-queued"}">${h.auth_enabled}</span></div>
      <div class="row"><span class="muted">当前 Tenant</span><span class="mono">${esc(state.config.tenant || "demo-tenant")}</span></div>
    </div>`;
  } catch {}
}

async function init() {
  $("#tenantInput").value = state.config.tenant || "demo-tenant";
  $("#apikeyInput").value = state.config.apikey || "";
  $("#saveConfigBtn").onclick = saveConfig;
  $("#modalClose").onclick = closeModal;
  $("#modal").onclick = (e) => { if (e.target.id === "modal") closeModal(); };
  $$(".nav-item").forEach(n => n.onclick = () => navigate(n.dataset.route));
  try {
    const h = await api("GET", "/health");
    $("#sbLLM").textContent = h.llm_mode; $("#sbStorage").textContent = h.storage; $("#sbAuth").textContent = h.auth_enabled;
  } catch {}
  navigate("dashboard");
}

Object.assign(window, { navigate, showCreateAgent, createAgent, showAgent, quickRun, submitRun, showRun, pollRun, renderRuns, renderDashboard, renderSkills, showCreateSkill, createSkill, showSkill, deleteSkill, setMode, submitCollab, closeModal, copy });
init();
