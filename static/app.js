/* Symphony 控制台 SPA */

const $ = (s, el = document) => el.querySelector(s);
const $$ = (s, el = document) => [...el.querySelectorAll(s)];

const state = { route: "dashboard", agents: [], runs: [], skills: [], mcpServers: [], webhookTools: [], builtinTools: [], config: loadConfig(), user: null, memberships: [] };

// tenant 持久化于 localStorage（长期有效）；API Key 仅存 sessionStorage，
// 标签页关闭即清除，降低被 XSS 窃取后的持久泄露面
function loadConfig() {
  let cfg = {};
  try { cfg = JSON.parse(localStorage.getItem("symphony") || "{}"); } catch { cfg = {}; }
  try { cfg.apikey = sessionStorage.getItem("symphony_apikey") || ""; } catch { /* ignore */ }
  try { cfg.token = sessionStorage.getItem("symphony_token") || ""; } catch { /* ignore */ }
  return cfg;
}
// 租户历史：localStorage 记忆访问过的租户，供下拉切换（默认含 demo-tenant）
function loadTenantHistory() {
  try {
    const arr = JSON.parse(localStorage.getItem("symphony_tenants") || "[]");
    if (Array.isArray(arr) && arr.length) return arr;
  } catch { /* ignore */ }
  return ["demo-tenant", "real-demo"];
}
function pushTenantHistory(tenant) {
  if (!tenant) return;
  const arr = loadTenantHistory().filter(t => t !== tenant);
  arr.unshift(tenant);
  localStorage.setItem("symphony_tenants", JSON.stringify(arr.slice(0, 20)));
  renderTenantHistory();
}
function renderTenantHistory() {
  const dl = $("#tenantHistory");
  if (!dl) return;
  dl.innerHTML = loadTenantHistory().map(t => `<option value="${esc(t)}">`).join("");
}
// 严格准入：租户下拉候选优先来自已注册租户（GET /tenants），与历史合并。
// 开发模式（无 key）免认证可拉；管理 key 启用导致 403 时回退到仅历史候选，不阻塞使用。
async function loadRegisteredTenants() {
  try {
    const tenants = await api("GET", "/tenants");
    const dl = $("#tenantHistory");
    if (!dl) return;
    const hist = loadTenantHistory();
    const seen = new Set();
    const opts = [];
    for (const t of [...tenants.map(t => t.id), ...hist]) {
      if (seen.has(t)) continue;
      seen.add(t);
      opts.push(`<option value="${esc(t)}">`);
    }
    dl.innerHTML = opts.join("");
  } catch { renderTenantHistory(); }
}
function saveConfig() {
  const tenant = $("#tenantInput").value.trim() || "demo-tenant";
  const apikey = $("#apikeyInput")?.value.trim() || "";
  localStorage.setItem("symphony", JSON.stringify({ tenant }));
  try { sessionStorage.setItem("symphony_apikey", apikey); } catch { /* ignore */ }
  state.config = { tenant, apikey, token: state.config.token || "" };
  pushTenantHistory(tenant);
  toast(`已切换到租户「${tenant}」`, "success");
  // 切换租户后刷新 nav（owner 状态可能变）+ 当前页数据
  renderNav();
  if (typeof navigate === "function") navigate(state.route);
}

function showLogin() { $("#loginView").style.display = "flex"; }
function hideLogin() { $("#loginView").style.display = "none"; }

async function doLogin() {
  const email = $("#loginEmail").value.trim();
  const password = $("#loginPassword").value;
  if (!email || !password) { toast("请输入邮箱和密码", "error"); return; }
  try {
    const resp = await fetch("/auth/login", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ email, password }),
    });
    const data = await resp.json().catch(() => null);
    if (!resp.ok) { toast(data?.detail || "登录失败", "error"); return; }
    sessionStorage.setItem("symphony_token", data.token);
    state.config.token = data.token;
    state.user = data.user;
    state.memberships = data.memberships || [];
    hideLogin();
    renderUser();
    renderNav();
    navigate("dashboard");
    toast(`欢迎，${data.user.email}`, "success");
  } catch (e) { toast("登录请求失败", "error"); }
}

function doLogout() {
  api("POST", "/auth/logout").catch(() => {});
  sessionStorage.removeItem("symphony_token");
  state.config.token = "";
  state.user = null;
  state.memberships = [];
  renderUser();
  renderNav();
  showLogin();
}

function renderUser() {
  const badge = $("#userBadge");
  const logoutBtn = $("#logoutBtn");
  if (state.user) {
    badge.textContent = state.user.email + (state.user.is_platform_admin ? " · 超管" : "");
    logoutBtn.style.display = "";
  } else {
    badge.textContent = "未登录（开发模式）";
    logoutBtn.style.display = "none";
  }
}

async function refreshMemberships() {
  // 已登录则用 /auth/me 刷新可切换租户；驱动租户下拉
  if (!state.config.token) { loadRegisteredTenants(); renderNav(); return; }
  try {
    const me = await api("GET", "/auth/me");
    state.user = me.user;
    state.memberships = me.memberships || [];
    renderUser();
    renderNav();
    const dl = $("#tenantHistory");
    const opts = (me.memberships || []).map(m => `<option value="${esc(m.tenant_id)}">`).join("");
    dl.innerHTML = opts || loadTenantHistory().map(t => `<option value="${esc(t)}">`).join("");
  } catch { loadRegisteredTenants(); renderNav(); }
}

// ---------- 角色门控（L3 管理面）----------
// 前端门控仅为 UX；安全由后端依赖（PlatformAdminDep / OwnerDep）强制。
function isPlatformAdmin() { return !!state.user?.is_platform_admin; }
function currentTenant() { return state.config.tenant || "demo-tenant"; }
function isOwnerOfCurrentTenant() {
  const t = currentTenant();
  return (state.memberships || []).some(m => m.tenant_id === t && m.role === "owner");
}
function canAccess(route) {
  if (route === "tenants" || route === "users") return isPlatformAdmin();
  if (route === "members") return isOwnerOfCurrentTenant();
  if (route === "profile") return !!state.user;
  return true;
}
function renderNav() {
  // 按角色 show/hide 带数据角色的 nav 项；未登录（devmode）管理面一律隐藏
  const loggedIn = !!state.user;
  $$(".nav-item[data-role]").forEach(el => {
    const role = el.dataset.role;
    let show = false;
    if (role === "admin") show = isPlatformAdmin();
    else if (role === "owner") show = loggedIn && isOwnerOfCurrentTenant();
    else if (role === "user") show = loggedIn;
    el.style.display = show ? "" : "none";
  });
}
function headers() {
  const h = { "Content-Type": "application/json", "X-Tenant-ID": state.config.tenant || "demo-tenant" };
  if (state.config.token) h["Authorization"] = `Bearer ${state.config.token}`;
  else if (state.config.apikey) h["X-API-Key"] = state.config.apikey;
  return h;
}

async function api(method, path, body) {
  const opts = { method, headers: headers() };
  if (body) opts.body = JSON.stringify(body);
  const resp = await fetch(path, opts);
  if (resp.status === 401) {
    // 有 token 却 401 → session 过期/失效，提示重登；无 token 的 401 是首屏未登录的预期行为，静默
    // （避免 init 阶段 loadRegisteredTenants 等异步请求触发「认证失败」toast 闪现）
    if (state.config.token) { toast("认证失败：请重新登录", "error"); }
    throw new Error("auth");
  }
  // response body 只能读取一次：先取出，再判断状态，避免二次读取抛错
  const data = await resp.json().catch(() => null);
  if (!resp.ok) { toast(data?.detail || resp.statusText, "error"); throw new Error(data?.detail || resp.statusText); }
  return data;
}

function esc(s) { return String(s ?? "").replace(/[&<>"']/g, c => ({ "&":"&amp;","<":"&lt;",">":"&gt;","\"":"&quot;","'":"&#39;" }[c])); }
function short(id) { return id ? id.slice(0, 8) + "…" : ""; }
function fmtTime(s) { if (!s) return "-"; return new Date(s).toLocaleString("zh-CN", { month:"2-digit", day:"2-digit", hour:"2-digit", minute:"2-digit", second:"2-digit" }); }
function badge(status) { return `<span class="badge badge-${safeClass(status)}">${esc(status)}</span>`; }
function modelBadge(m) { return `<span class="badge badge-${safeClass(m)}">${esc(m)}</span>`; }
// 归一化为合法 CSS 类名片段，杜绝通过 model/status 注入属性或换行
function safeClass(s) {
  const c = String(s ?? "").replace(/[^a-zA-Z0-9_-]/g, "").toLowerCase();
  return c || "unknown";
}
function toast(msg, type = "") {
  const el = document.createElement("div"); el.className = "toast " + type; el.textContent = msg;
  $("#toasts").appendChild(el); setTimeout(() => el.remove(), 3000);
}
let _lastFocus = null;
function modal(title, html) {
  $("#modalTitle").textContent = title;
  $("#modalBody").innerHTML = html;
  _lastFocus = document.activeElement;
  document.body.style.overflow = "hidden";
  $("#modal").classList.remove("hidden");
  // 焦点移入弹窗，便于键盘操作与屏幕阅读器
  setTimeout(() => $("#modalClose")?.focus(), 0);
}
function closeModal() {
  $("#modal").classList.add("hidden");
  document.body.style.overflow = "";
  // 焦点还原到触发元素
  if (_lastFocus && typeof _lastFocus.focus === "function") _lastFocus.focus();
  _lastFocus = null;
}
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
function failState(msg) {
  return `<div class="empty"><div class="empty-icon">⚠️</div><p>加载失败</p><div class="sub">${esc(msg || "请检查服务状态或刷新重试")}</div></div>`;
}
function runsTable(runs) {
  return `<table class="table"><thead><tr><th>ID</th><th>类型</th><th>输入</th><th>状态</th><th>时间</th></tr></thead><tbody>${runs.map(r => `<tr style="cursor:pointer" data-fn="showRun" data-arg="${r.id}"><td class="id-cell">${short(r.id)}</td><td>${esc(r.agent_id)}</td><td>${esc((r.input||"").slice(0,40))}</td><td>${badge(r.status)}</td><td class="mono-sm">${fmtTime(r.created_at)}</td></tr>`).join("")}</tbody></table>`;
}

const routes = {
  dashboard: { title: "Dashboard", sub: "平台总览", render: renderDashboard },
  agents: { title: "Agents", sub: "管理 agent 配置", render: renderAgents },
  skills: { title: "Skills", sub: "管理可复用能力包", render: renderSkills },
  tools: { title: "工具", sub: "内置工具 / MCP Servers / Webhook 工具", render: renderTools },
  runs: { title: "Runs", sub: "运行记录与步骤追踪", render: renderRuns },
  collaborate: { title: "协作", sub: "多 agent 编排", render: renderCollaborate },
  tenants: { title: "租户管理", sub: "平台租户（超管）", render: renderTenants },
  users: { title: "用户管理", sub: "平台用户（超管）", render: renderUsers },
  members: { title: "成员管理", sub: "当前租户成员（owner）", render: renderMembers },
  profile: { title: "个人中心", sub: "账号信息与改密", render: renderProfile },
  settings: { title: "设置", sub: "平台配置", render: renderSettings },
};

function navigate(route) {
  state.route = route;
  $$(".nav-item").forEach(n => {
    const active = n.dataset.route === route;
    n.classList.toggle("active", active);
    if (active) n.setAttribute("aria-current", "page");
    else n.removeAttribute("aria-current");
  });
  const r = routes[route];
  $("#pageTitle").textContent = r.title;
  $("#pageSub").textContent = r.sub;
  // 角色门控：无权路由显示空态（后端亦 403 兜底）
  if (!canAccess(route)) {
    $("#view").innerHTML = emptyState("无权限", "当前账号无权访问此页面");
    return;
  }
  r.render();
}

async function renderDashboard() {
  $("#view").innerHTML = `<div class="stats-grid">
    <div class="stat-card"><div class="label">Agents</div><div class="value" id="stA">-</div></div>
    <div class="stat-card"><div class="label">Runs</div><div class="value" id="stR">-</div></div>
    <div class="stat-card"><div class="label">完成</div><div class="value" id="stD">-</div></div>
    <div class="stat-card"><div class="label">失败</div><div class="value" id="stF">-</div></div>
  </div><div class="card"><div class="card-head"><h3>近期 Runs</h3><button class="btn btn-ghost btn-sm" data-fn="renderDashboard">刷新</button></div><div id="recent" class="card-body">加载中…</div></div>`;
  try {
    const [agents, runs] = await Promise.all([api("GET", "/agents"), api("GET", "/runs")]);
    state.agents = agents; state.runs = runs;
    $("#stA").textContent = agents.length; $("#stR").textContent = runs.length;
    $("#stD").textContent = runs.filter(r => r.status === "completed").length;
    $("#stF").textContent = runs.filter(r => r.status === "failed").length;
    const recent = runs.slice(-8).reverse();
    $("#recent").innerHTML = recent.length ? runsTable(recent) : emptyState("暂无运行记录", "提交任务后将在此显示");
  } catch (e) { $("#recent").innerHTML = failState(e?.message); }
}

async function renderAgents() {
  $("#view").innerHTML = `<div class="toolbar"><div class="toolbar-left"><input class="search" id="agentSearch" placeholder="搜索 agent…"></div><button class="btn btn-primary" data-fn="showCreateAgent">+ 创建 Agent</button></div><div class="card"><div id="agentsList" class="card-body">加载中…</div></div>`;
  try {
    state.agents = await api("GET", "/agents");
    drawAgents();
    $("#agentSearch").oninput = drawAgents;
  } catch (e) { $("#agentsList").innerHTML = failState(e?.message); }
}

function drawAgents() {
  const q = ($("#agentSearch")?.value || "").toLowerCase();
  const list = state.agents.filter(a => a.name.toLowerCase().includes(q) || a.id.includes(q));
  const el = $("#agentsList");
  if (!list.length) { el.innerHTML = emptyState("暂无 Agent", "点击「创建 Agent」开始"); return; }
  el.innerHTML = `<table class="table"><thead><tr><th>ID</th><th>名称</th><th>模型</th><th>工具</th><th>创建时间</th><th></th></tr></thead><tbody>${list.map(a => `<tr><td class="id-cell">${short(a.id)} <button class="icon-btn copy-btn" title="复制" data-fn="copy" data-arg="${a.id}">⧉</button></td><td><b>${esc(a.name)}</b></td><td>${modelBadge(a.model)}</td><td class="mono-sm">${esc((a.tools||[]).join(", ")) || "-"}</td><td class="mono-sm">${fmtTime(a.created_at)}</td><td><button class="btn btn-ghost btn-sm" data-fn="showAgent" data-arg="${a.id}">详情</button> <button class="btn btn-ghost btn-sm" data-fn="showEditAgent" data-arg="${a.id}">编辑</button> <button class="btn btn-ghost btn-sm" data-fn="quickRun" data-arg="${a.id}">运行</button></td></tr>`).join("")}</tbody></table>`;
}

// agent 表单（创建/编辑共用）：编辑时预填，提交走 createAgent/updateAgent
async function _agentFormHtml(agent) {
  const a = agent || {};
  const [skills, builtin, mcp, webhooks] = await Promise.all([
    state.skills.length ? Promise.resolve(state.skills) : api("GET", "/skills").then(s => { state.skills = s; return s; }).catch(() => []),
    state.builtinTools.length ? Promise.resolve(state.builtinTools) : api("GET", "/tools").then(t => { state.builtinTools = t; return t; }).catch(() => []),
    api("GET", "/mcp-servers").then(s => { state.mcpServers = s; return s; }).catch(() => []),
    api("GET", "/webhook-tools").then(t => { state.webhookTools = t; return t; }).catch(() => []),
  ]);
  const sel = (vals, id) => (vals || []).includes(id) ? "selected" : "";
  const toolOpts = builtin.map(t => `<option value="${esc(t.name)}" ${sel(a.tools, t.name)}>${esc(t.name)} · ${esc(t.description)}</option>`).join("");
  const skillOpts = skills.map(s => `<option value="${s.id}" ${sel(a.skill_ids, s.id)}>${esc(s.name)} · ${esc(s.namespace)}</option>`).join("");
  const mcpOpts = mcp.map(s => `<option value="${s.id}" ${sel(a.mcp_server_ids, s.id)}>${esc(s.name)} · ${esc(s.transport)}</option>`).join("");
  const whOpts = webhooks.map(t => `<option value="${t.id}" ${sel(a.webhook_tool_ids, t.id)}">${esc(t.name)} · ${esc(t.method)}</option>`).join("");
  const modelOpts = ["mock", "openai", "anthropic", "openai_compatible"].map(m => `<option value="${m}" ${a.model === m ? "selected" : ""}>${m}</option>`).join("");
  const submit = agent ? `data-fn="updateAgent" data-arg="${agent.id}"` : `data-fn="createAgent"`;
  const title = agent ? `编辑 Agent：${esc(agent.name)}` : "创建 Agent";
  modal(title, `<div class="form-grid">
    <div class="form-field"><label>名称 *</label><input id="agName" value="${esc(a.name || "")}"></div>
    <div class="form-field"><label>模型</label><select id="agModel">${modelOpts}</select></div>
    <div class="form-field full"><label>System Prompt</label><textarea id="agPrompt">${esc(a.system_prompt || "You are a helpful assistant.")}</textarea></div>
    <div class="form-field full"><label>内置工具（按住 Ctrl/Cmd 多选）</label><select id="agTools" multiple style="min-height:70px">${toolOpts}</select></div>
    <div class="form-field full"><label>Skills（按住 Ctrl/Cmd 多选）</label><select id="agSkills" multiple style="min-height:70px">${skillOpts}</select></div>
    <div class="form-field full"><label>MCP Servers（引用已注册资源）</label><select id="agMcp" multiple style="min-height:70px">${mcpOpts}</select></div>
    <div class="form-field full"><label>Webhook 工具（引用已注册资源）</label><select id="agWebhooks" multiple style="min-height:70px">${whOpts}</select></div>
  </div><div class="divider"></div><div class="row"><div class="spacer"></div><button class="btn btn-ghost" data-fn="closeModal">取消</button><button class="btn btn-primary" ${submit}>${agent ? "保存" : "创建"}</button></div>`);
  // 创建时默认选中 calculator / echo（保证 mock 闭环可跑通）
  if (!agent) {
    [...(($("#agTools")?.options) || [])].forEach(o => { if (["calculator", "echo"].includes(o.value)) o.selected = true; });
  }
}

function showCreateAgent() { _agentFormHtml(null); }
function showEditAgent(id) { const a = state.agents.find(x => x.id === id); if (a) _agentFormHtml(a); }

function _agentFormBody() {
  return {
    name: $("#agName").value.trim(),
    system_prompt: $("#agPrompt").value,
    tools: [...(($("#agTools")?.selectedOptions) || [])].map(o => o.value),
    skill_ids: [...(($("#agSkills")?.selectedOptions) || [])].map(o => o.value),
    mcp_server_ids: [...(($("#agMcp")?.selectedOptions) || [])].map(o => o.value),
    webhook_tool_ids: [...(($("#agWebhooks")?.selectedOptions) || [])].map(o => o.value),
    model: $("#agModel").value,
  };
}

async function createAgent() {
  if (!$("#agName").value.trim()) { toast("请填写 Agent 名称", "error"); return; }
  try { await api("POST", "/agents", _agentFormBody()); closeModal(); toast("Agent 已创建", "success"); renderAgents(); } catch {}
}

async function updateAgent(id) {
  if (!$("#agName").value.trim()) { toast("请填写 Agent 名称", "error"); return; }
  try { await api("PATCH", `/agents/${id}`, _agentFormBody()); closeModal(); toast("Agent 已更新", "success"); renderAgents(); } catch {}
}

function showAgent(id) {
  const a = state.agents.find(x => x.id === id);
  if (!a) return;
  const skillNames = (a.skill_ids || []).map(sid => {
    const s = state.skills.find(x => x.id === sid);
    return s ? esc(s.name) : short(sid);
  }).join(", ") || "-";
  modal(a.name, `<div class="kv-list">
    <div class="row"><span class="muted">ID</span><span class="mono">${esc(a.id)} <button class="copy-btn" data-fn="copy" data-arg="${a.id}">复制</button></span></div>
    <div class="row"><span class="muted">模型</span>${modelBadge(a.model)}</div>
    <div class="row"><span class="muted">创建时间</span><span class="mono-sm">${fmtTime(a.created_at)}</span></div>
    <div class="row"><span class="muted">工具</span><span class="mono-sm">${(a.tools||[]).join(", ") || "-"}</span></div>
    <div class="row"><span class="muted">Skills</span><span class="mono-sm">${skillNames}</span></div>
    <div class="row"><span class="muted">MCP Servers</span><span class="mono-sm">${(a.mcp_server_ids||[]).map(id => short(id)).join(", ") || "-"}</span></div>
    <div class="row"><span class="muted">Webhook 工具</span><span class="mono-sm">${(a.webhook_tool_ids||[]).map(id => short(id)).join(", ") || "-"}</span></div>
  </div><div class="section-title">System Prompt</div><div class="json-viewer" style="background:#f8fafc;color:#0f172a">${esc(a.system_prompt)}</div>`);
}

async function renderSkills() {
  $("#view").innerHTML = `<div class="toolbar"><div class="toolbar-left"><input class="search" id="skillSearch" placeholder="搜索 skill…"></div><button class="btn btn-primary" data-fn="showCreateSkill">+ 创建 Skill</button></div><div class="card"><div id="skillsList" class="card-body">加载中…</div></div>`;
  try {
    state.skills = await api("GET", "/skills");
    drawSkills();
    $("#skillSearch").oninput = drawSkills;
  } catch (e) { $("#skillsList").innerHTML = failState(e?.message); }
}

function drawSkills() {
  const q = ($("#skillSearch")?.value || "").toLowerCase();
  const list = state.skills.filter(s => s.name.toLowerCase().includes(q) || s.namespace.toLowerCase().includes(q));
  const el = $("#skillsList");
  if (!list.length) { el.innerHTML = emptyState("暂无 Skill", "点击「创建 Skill」开始"); return; }
  el.innerHTML = `<table class="table"><thead><tr><th>ID</th><th>名称</th><th>Namespace</th><th>工具</th><th>优先级</th><th>内置</th><th></th></tr></thead><tbody>${list.map(s => `<tr><td class="id-cell">${short(s.id)} <button class="icon-btn copy-btn" title="复制" data-fn="copy" data-arg="${s.id}">⧉</button></td><td><b>${esc(s.name)}</b></td><td class="mono-sm">${esc(s.namespace)}</td><td class="mono-sm">${esc((s.tools||[]).join(", ")) || "-"}</td><td>${s.priority}</td><td>${s.builtin ? "是" : "否"}</td><td><button class="btn btn-ghost btn-sm" data-fn="showSkill" data-arg="${s.id}">详情</button>${s.builtin ? "" : ` <button class="btn btn-ghost btn-sm" data-fn="showEditSkill" data-arg="${s.id}">编辑</button> <button class="btn btn-ghost btn-sm" data-fn="deleteSkill" data-arg="${s.id}">删除</button>`}</td></tr>`).join("")}</tbody></table>`;
}

function _skillFormHtml(s) {
  // 创建（s=null）与编辑（s=skill）共用同一表单，编辑时预填
  const v = s || {};
  const submit = s ? `data-fn="updateSkill" data-arg="${s.id}"` : `data-fn="createSkill"`;
  const title = s ? `编辑 Skill：${esc(s.name)}` : "创建 Skill";
  return [title, `<div class="form-grid">
    <div class="form-field"><label>名称 *</label><input id="skName" placeholder="my-skill" value="${esc(v.name || "")}"></div>
    <div class="form-field"><label>Namespace</label><input id="skNamespace" placeholder="留空自动生成" value="${esc(v.namespace || "")}"></div>
    <div class="form-field"><label>优先级</label><input id="skPriority" type="number" value="${v.priority ?? 0}"></div>
    <div class="form-field full"><label>描述</label><input id="skDesc" placeholder="简述能力" value="${esc(v.description || "")}"></div>
    <div class="form-field full"><label>Prompt 片段</label><textarea id="skPrompt">${esc(v.prompt_fragment || "You are a specialized assistant.")}</textarea></div>
    <div class="form-field full"><label>工具（逗号分隔）</label><input id="skTools" value="${esc((v.tools || ["calculator", "echo"]).join(", "))}"></div>
  </div><div class="divider"></div><div class="row"><div class="spacer"></div><button class="btn btn-ghost" data-fn="closeModal">取消</button><button class="btn btn-primary" ${submit}>${s ? "保存" : "创建"}</button></div>`];
}

function showCreateSkill() {
  const [title, html] = _skillFormHtml(null);
  modal(title, html);
}

function showEditSkill(id) {
  const s = state.skills.find(x => x.id === id);
  if (!s) return;
  const [title, html] = _skillFormHtml(s);
  modal(title, html);
}

function _skillFormBody() {
  const tools = $("#skTools").value.split(",").map(s => s.trim()).filter(Boolean);
  return {
    name: $("#skName").value.trim(),
    namespace: $("#skNamespace").value.trim(),
    priority: parseInt($("#skPriority").value || "0", 10),
    description: $("#skDesc").value,
    prompt_fragment: $("#skPrompt").value,
    tools,
  };
}

async function createSkill() {
  if (!$("#skName").value.trim()) { toast("请填写 Skill 名称", "error"); return; }
  try {
    await api("POST", "/skills", _skillFormBody());
    closeModal(); toast("Skill 已创建", "success"); renderSkills();
  } catch {}
}

async function updateSkill(id) {
  if (!$("#skName").value.trim()) { toast("请填写 Skill 名称", "error"); return; }
  try {
    await api("PATCH", `/skills/${id}`, _skillFormBody());
    closeModal(); toast("Skill 已更新", "success"); renderSkills();
  } catch {}
}

function showSkill(id) {
  const s = state.skills.find(x => x.id === id);
  if (!s) return;
  modal(s.name, `<div class="kv-list">
    <div class="row"><span class="muted">ID</span><span class="mono">${esc(s.id)} <button class="copy-btn" data-fn="copy" data-arg="${s.id}">复制</button></span></div>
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

// ---- 工具管理页（内置工具只读 / MCP Servers CRUD / Webhook 工具 CRUD）----
// 工具与 MCP server 为独立公共资源，多 agent 经 id 引用（见 Agent 表单多选）

async function renderTools() {
  $("#view").innerHTML = `<div class="card" style="margin-bottom:20px"><div class="card-head"><h3>内置工具</h3></div><div id="builtinTools" class="card-body">加载中…</div></div>
    <div class="card" style="margin-bottom:20px"><div class="card-head"><h3>MCP Servers</h3><button class="btn btn-primary btn-sm" data-fn="showCreateMcpServer">+ 创建</button></div><div id="mcpList" class="card-body">加载中…</div></div>
    <div class="card"><div class="card-head"><h3>Webhook 工具</h3><button class="btn btn-primary btn-sm" data-fn="showCreateWebhookTool">+ 创建</button></div><div id="webhookList" class="card-body">加载中…</div></div>`;
  try {
    const [builtin, mcp, webhooks] = await Promise.all([
      api("GET", "/tools"), api("GET", "/mcp-servers"), api("GET", "/webhook-tools"),
    ]);
    state.builtinTools = builtin; state.mcpServers = mcp; state.webhookTools = webhooks;
    drawBuiltinTools(); drawMcpServers(); drawWebhookTools();
  } catch (e) { $("#builtinTools").innerHTML = failState(e?.message); }
}

function drawBuiltinTools() {
  const el = $("#builtinTools");
  if (!state.builtinTools.length) { el.innerHTML = emptyState("无内置工具", ""); return; }
  el.innerHTML = `<table class="table"><thead><tr><th>名称</th><th>描述</th></tr></thead><tbody>${state.builtinTools.map(t => `<tr><td class="mono-sm"><b>${esc(t.name)}</b></td><td>${esc(t.description)}</td></tr>`).join("")}</tbody></table>`;
}

function drawMcpServers() {
  const el = $("#mcpList");
  if (!state.mcpServers.length) { el.innerHTML = emptyState("暂无 MCP Server", "点击「+ 创建」接入外部 MCP server"); return; }
  el.innerHTML = `<table class="table"><thead><tr><th>名称</th><th>Transport</th><th>URL</th><th>创建时间</th><th></th></tr></thead><tbody>${state.mcpServers.map(s => `<tr><td><b>${esc(s.name)}</b></td><td class="mono-sm">${esc(s.transport)}</td><td class="mono-sm">${esc(s.url)}</td><td class="mono-sm">${fmtTime(s.created_at)}</td><td><button class="btn btn-ghost btn-sm" data-fn="showMcpServer" data-arg="${s.id}">详情</button> <button class="btn btn-ghost btn-sm" data-fn="showEditMcpServer" data-arg="${s.id}">编辑</button> <button class="btn btn-ghost btn-sm" data-fn="deleteMcpServer" data-arg="${s.id}">删除</button></td></tr>`).join("")}</tbody></table>`;
}

function drawWebhookTools() {
  const el = $("#webhookList");
  if (!state.webhookTools.length) { el.innerHTML = emptyState("暂无 Webhook 工具", "点击「+ 创建」把 HTTP 接口包装成工具"); return; }
  el.innerHTML = `<table class="table"><thead><tr><th>名称</th><th>Method</th><th>URL</th><th>创建时间</th><th></th></tr></thead><tbody>${state.webhookTools.map(t => `<tr><td><b>${esc(t.name)}</b></td><td class="mono-sm">${esc(t.method)}</td><td class="mono-sm">${esc(t.url)}</td><td class="mono-sm">${fmtTime(t.created_at)}</td><td><button class="btn btn-ghost btn-sm" data-fn="showWebhookTool" data-arg="${t.id}">详情</button> <button class="btn btn-ghost btn-sm" data-fn="showEditWebhookTool" data-arg="${t.id}">编辑</button> <button class="btn btn-ghost btn-sm" data-fn="deleteWebhookTool" data-arg="${t.id}">删除</button></td></tr>`).join("")}</tbody></table>`;
}

// 键值对编辑器：headers（string 值）与 webhook params（{type, description?} schema）
function kvHtml(containerId, entries, valType) {
  const rows = entries && entries.length ? entries : [["", ""]];
  return `<div id="${containerId}" class="kv-editor">${rows.map(([k, v], i) => kvRowHtml(k, v, valType, i)).join("")}</div><button type="button" class="btn btn-ghost btn-sm" data-fn="_kvAddRow" data-container="${containerId}" data-valtype="${valType}">+ 添加</button>`;
}
function kvRowHtml(k, v, valType) {
  if (valType === "schema") {
    const sv = v || {};
    return `<div class="kv-row"><input class="kv-k" placeholder="字段名" value="${esc(k)}"><select class="kv-type"><option value="string" ${sv.type==="string"?"selected":""}>string</option><option value="number" ${sv.type==="number"?"selected":""}>number</option><option value="integer" ${sv.type==="integer"?"selected":""}>integer</option><option value="boolean" ${sv.type==="boolean"?"selected":""}>boolean</option></select><input class="kv-desc" placeholder="描述（可选）" value="${esc(sv.description||"")}"><button type="button" class="icon-btn" data-fn="_kvRemoveRow">×</button></div>`;
  }
  return `<div class="kv-row"><input class="kv-k" placeholder="键" value="${esc(k)}"><input class="kv-v" placeholder="值" value="${esc(v ?? "")}"><button type="button" class="icon-btn" data-fn="_kvRemoveRow">×</button></div>`;
}
function kvAdd(containerId, valType) {
  const c = document.getElementById(containerId);
  if (!c) return;
  const wrap = document.createElement("div");
  wrap.innerHTML = kvRowHtml("", "", valType).trim();
  c.appendChild(wrap.firstChild);
}
function kvRead(containerId, valType) {
  const c = document.getElementById(containerId);
  if (!c) return {};
  const obj = {};
  for (const r of c.querySelectorAll(".kv-row")) {
    const k = r.querySelector(".kv-k")?.value.trim();
    if (!k) continue;
    if (valType === "schema") {
      obj[k] = { type: r.querySelector(".kv-type")?.value || "string" };
      const desc = r.querySelector(".kv-desc")?.value.trim();
      if (desc) obj[k].description = desc;
    } else {
      obj[k] = r.querySelector(".kv-v")?.value ?? "";
    }
  }
  return obj;
}

// ---- MCP server CRUD ----
function _mcpFormHtml(s) {
  const v = s || {};
  const submit = s ? `data-fn="updateMcpServer" data-arg="${s.id}"` : `data-fn="createMcpServer"`;
  const title = s ? `编辑 MCP Server：${esc(s.name)}` : "创建 MCP Server";
  return [title, `<div class="form-grid">
    <div class="form-field"><label>名称 *</label><input id="msName" value="${esc(v.name || "")}"></div>
    <div class="form-field"><label>Transport</label><select id="msTransport"><option value="streamable_http" ${v.transport==="streamable_http"?"selected":""}>streamable_http</option><option value="sse" ${v.transport==="sse"?"selected":""}>sse</option></select></div>
    <div class="form-field full"><label>URL *</label><input id="msUrl" placeholder="https://mcp.example.com/mcp" value="${esc(v.url || "")}"></div>
    <div class="form-field"><label>超时（秒，可选）</label><input id="msTimeout" type="number" placeholder="默认" value="${v.timeout ?? ""}"></div>
    <div class="form-field full"><label>Headers（如 Authorization）</label>${kvHtml("msHeaders", Object.entries(v.headers || {}), "string")}</div>
  </div><div class="divider"></div><div class="row"><div class="spacer"></div><button class="btn btn-ghost" data-fn="closeModal">取消</button><button class="btn btn-primary" ${submit}>${s ? "保存" : "创建"}</button></div>`];
}
function _mcpFormBody() {
  const tStr = $("#msTimeout").value.trim();
  const body = { name: $("#msName").value.trim(), transport: $("#msTransport").value, url: $("#msUrl").value.trim(), headers: kvRead("msHeaders", "string") };
  if (tStr) body.timeout = parseFloat(tStr);
  return body;
}
function showCreateMcpServer() { const [t, h] = _mcpFormHtml(null); modal(t, h); }
function showEditMcpServer(id) { const s = state.mcpServers.find(x => x.id === id); if (!s) return; const [t, h] = _mcpFormHtml(s); modal(t, h); }
async function createMcpServer() {
  if (!$("#msName").value.trim() || !$("#msUrl").value.trim()) { toast("请填写名称和 URL", "error"); return; }
  try { await api("POST", "/mcp-servers", _mcpFormBody()); closeModal(); toast("MCP Server 已创建", "success"); renderTools(); } catch {}
}
async function updateMcpServer(id) {
  if (!$("#msName").value.trim() || !$("#msUrl").value.trim()) { toast("请填写名称和 URL", "error"); return; }
  try { await api("PATCH", `/mcp-servers/${id}`, _mcpFormBody()); closeModal(); toast("MCP Server 已更新", "success"); renderTools(); } catch {}
}
function showMcpServer(id) {
  const s = state.mcpServers.find(x => x.id === id); if (!s) return;
  modal(s.name, `<div class="kv-list">
    <div class="row"><span class="muted">ID</span><span class="mono">${esc(s.id)} <button class="copy-btn" data-fn="copy" data-arg="${s.id}">复制</button></span></div>
    <div class="row"><span class="muted">Transport</span><span class="mono-sm">${esc(s.transport)}</span></div>
    <div class="row"><span class="muted">URL</span><span class="mono-sm">${esc(s.url)}</span></div>
    <div class="row"><span class="muted">超时</span><span class="mono-sm">${s.timeout ?? "-"}</span></div>
  </div><div class="section-title">Headers</div>${jsonViewer(s.headers)}`);
}
async function deleteMcpServer(id) {
  if (!confirm("确定删除该 MCP Server？引用它的 agent 将降级跳过。")) return;
  try { await api("DELETE", `/mcp-servers/${id}`); toast("MCP Server 已删除", "success"); renderTools(); } catch {}
}

// ---- Webhook 工具 CRUD ----
function _webhookFormHtml(t) {
  const v = t || {};
  const submit = t ? `data-fn="updateWebhookTool" data-arg="${t.id}"` : `data-fn="createWebhookTool"`;
  const title = t ? `编辑 Webhook 工具：${esc(t.name)}` : "创建 Webhook 工具";
  return [title, `<div class="form-grid">
    <div class="form-field"><label>名称 *</label><input id="wtName" value="${esc(v.name || "")}"></div>
    <div class="form-field"><label>Method</label><select id="wtMethod"><option value="POST" ${v.method==="POST"?"selected":""}>POST</option><option value="GET" ${v.method==="GET"?"selected":""}>GET</option></select></div>
    <div class="form-field full"><label>URL *</label><input id="wtUrl" placeholder="http://example.com/api" value="${esc(v.url || "")}"></div>
    <div class="form-field full"><label>描述</label><input id="wtDesc" value="${esc(v.description || "")}"></div>
    <div class="form-field full"><label>Headers</label>${kvHtml("wtHeaders", Object.entries(v.headers || {}), "string")}</div>
    <div class="form-field full"><label>参数 Schema（LLM 据此结构化调用）</label>${kvHtml("wtParams", Object.entries(v.params || {}), "schema")}</div>
  </div><div class="divider"></div><div class="row"><div class="spacer"></div><button class="btn btn-ghost" data-fn="closeModal">取消</button><button class="btn btn-primary" ${submit}>${t ? "保存" : "创建"}</button></div>`];
}
function _webhookFormBody() {
  return { name: $("#wtName").value.trim(), method: $("#wtMethod").value, url: $("#wtUrl").value.trim(), description: $("#wtDesc").value, headers: kvRead("wtHeaders", "string"), params: kvRead("wtParams", "schema") };
}
function showCreateWebhookTool() { const [t, h] = _webhookFormHtml(null); modal(t, h); }
function showEditWebhookTool(id) { const t = state.webhookTools.find(x => x.id === id); if (!t) return; const [ti, h] = _webhookFormHtml(t); modal(ti, h); }
async function createWebhookTool() {
  if (!$("#wtName").value.trim() || !$("#wtUrl").value.trim()) { toast("请填写名称和 URL", "error"); return; }
  try { await api("POST", "/webhook-tools", _webhookFormBody()); closeModal(); toast("Webhook 工具已创建", "success"); renderTools(); } catch {}
}
async function updateWebhookTool(id) {
  if (!$("#wtName").value.trim() || !$("#wtUrl").value.trim()) { toast("请填写名称和 URL", "error"); return; }
  try { await api("PATCH", `/webhook-tools/${id}`, _webhookFormBody()); closeModal(); toast("Webhook 工具已更新", "success"); renderTools(); } catch {}
}
function showWebhookTool(id) {
  const t = state.webhookTools.find(x => x.id === id); if (!t) return;
  modal(t.name, `<div class="kv-list">
    <div class="row"><span class="muted">ID</span><span class="mono">${esc(t.id)} <button class="copy-btn" data-fn="copy" data-arg="${t.id}">复制</button></span></div>
    <div class="row"><span class="muted">Method</span><span class="mono-sm">${esc(t.method)}</span></div>
    <div class="row"><span class="muted">URL</span><span class="mono-sm">${esc(t.url)}</span></div>
  </div><div class="section-title">描述</div><div class="json-viewer" style="background:#f8fafc;color:#0f172a">${esc(t.description || "（空）")}</div><div class="section-title">Headers</div>${jsonViewer(t.headers)}<div class="section-title">参数 Schema</div>${jsonViewer(t.params)}`);
}
async function deleteWebhookTool(id) {
  if (!confirm("确定删除该 Webhook 工具？引用它的 agent 将降级跳过。")) return;
  try { await api("DELETE", `/webhook-tools/${id}`); toast("Webhook 工具已删除", "success"); renderTools(); } catch {}
}

function quickRun(id) { navigate("runs"); setTimeout(() => { $("#runAgent").value = id; }, 80); }

async function renderRuns() {
  // 每次拉当前租户 agents（切换租户后下拉需刷新，避免显示旧租户缓存）
  try { state.agents = await api("GET", "/agents"); } catch {}
  const agentOpts = `<option value="">选择 agent…</option>` + state.agents.map(a => `<option value="${a.id}">${esc(a.name)} · ${a.model}</option>`).join("");
  $("#view").innerHTML = `<div class="card" style="margin-bottom:20px"><div class="card-head"><h3>提交任务</h3></div><div class="card-body">
    <div class="form-grid">
      <div class="form-field"><label>Agent</label><select id="runAgent">${agentOpts}</select></div>
      <div class="form-field"><label>模式</label><select id="runMode"><option value="sync">sync（同步）</option><option value="async">async（异步）</option><option value="stream">stream（流式）</option></select></div>
      <div class="form-field full"><label>输入</label><textarea id="runInput">算一下 2+3</textarea></div>
    </div><div class="divider"></div><div class="row"><button class="btn btn-primary" data-fn="submitRun">提交</button><span class="muted mono-sm" id="runHint"></span></div>
  </div></div><div class="card"><div class="card-head"><h3>运行记录</h3><button class="btn btn-ghost btn-sm" data-fn="renderRuns">刷新</button></div><div id="runsList" class="card-body">加载中…</div></div>`;
  try { state.runs = await api("GET", "/runs"); drawRuns(); } catch (e) { $("#runsList").innerHTML = failState(e?.message); }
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
  if ($("#runMode").value === "stream") { return submitRunStream(agentId, $("#runInput").value); }
  try {
    const run = await api("POST", `/agents/${agentId}/runs`, { input: $("#runInput").value, mode: $("#runMode").value });
    $("#runHint").textContent = `已提交：${short(run.id)}`;
    if (run.status === "queued" || run.status === "running") { toast("已提交，轮询中…"); pollRun(run.id); }
    else { showRun(run.id); }
    state.runs.push(run); drawRuns();
  } catch {}
}

// 流式执行：fetch ReadableStream 读 SSE，实时渲染 token（真实 LLM 逐字流出）
async function submitRunStream(agentId, input) {
  $("#runHint").textContent = "流式输出中…";
  modal("流式输出", `<div class="muted mono-sm" id="streamStatus">连接中…</div><pre id="streamOutput" class="stream-output"></pre>`);
  const out = $("#streamOutput");
  const status = $("#streamStatus");
  try {
    const resp = await fetch(`/agents/${agentId}/runs/stream`, {
      method: "POST",
      headers: headers(),
      body: JSON.stringify({ input, mode: "sync" })
    });
    if (!resp.ok) {
      const msg = await resp.json().catch(() => ({ detail: resp.statusText }));
      throw new Error(msg.detail || "stream failed");
    }
    status.textContent = "生成中…";
    const reader = resp.body.getReader();
    const dec = new TextDecoder();
    let buf = "";
    while (true) {
      const { done, value } = await reader.read();
      if (done) break;
      buf += dec.decode(value, { stream: true });
      const lines = buf.split("\n");
      buf = lines.pop(); // 保留最后不完整行
      for (const line of lines) {
        if (!line.startsWith("data: ")) continue;
        let evt;
        try { evt = JSON.parse(line.slice(6)); } catch { continue; }
        if (evt.token) { out.textContent += evt.token; out.scrollTop = out.scrollHeight; }
        if (evt.done) { status.textContent = `完成（run: ${short(evt.run_id)}）`; await refreshRuns(); }
        if (evt.error) { status.textContent = "失败"; out.textContent += `\n[错误] ${evt.error}`; }
      }
    }
  } catch (e) {
    status.textContent = "连接失败";
    out.textContent += `\n[错误] ${e?.message || e}`;
  }
}

async function refreshRuns() {
  try { state.runs = await api("GET", "/runs"); drawRuns(); } catch {}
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
    return `<div class="timeline-item"><div class="tl-dot ${safeClass(s.role)}">${s.role === "ai" ? "AI" : "·"}</div><div class="tl-body"><div class="tl-head"><span class="tl-role">${esc(s.role)}</span></div><div class="tl-content">${esc(s.content)}</div></div></div>`;
  }).join("");
  const dur = r.started_at && r.finished_at ? (new Date(r.finished_at) - new Date(r.started_at)) + " ms" : "-";
  modal(`Run ${short(r.id)}`, `<div class="kv-list">
    <div class="row"><span class="muted">状态</span>${badge(r.status)}</div>
    <div class="row"><span class="muted">Run ID</span><span class="mono">${esc(r.id)} <button class="copy-btn" data-fn="copy" data-arg="${r.id}">复制</button></span></div>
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
    <div class="mode-card ${collabMode==="team"?"active":""}" data-fn="setMode" data-arg="team"><div class="mode-title">Supervisor 团队</div><div class="mode-desc">supervisor 决策调用各 worker，子任务委派与汇总</div></div>
    <div class="mode-card ${collabMode==="pipeline"?"active":""}" data-fn="setMode" data-arg="pipeline"><div class="mode-title">Pipeline 串行</div><div class="mode-desc">前一个 agent 输出作为后一个输入，链式处理</div></div>
    <div class="mode-card ${collabMode==="fanout"?"active":""}" data-fn="setMode" data-arg="fanout"><div class="mode-title">Fan-out 并行</div><div class="mode-desc">同一输入并行分发，聚合各 agent 输出</div></div>
  </div><div class="card"><div class="card-head"><h3 id="collabTitle">Supervisor 团队</h3></div><div class="card-body" id="collabBody"></div></div>`;
  if (!state.agents.length) api("GET", "/agents").then(a => { state.agents = a; drawCollabForm(); }).catch(()=>{});
  drawCollabForm();
}
function setMode(m) { collabMode = m; renderCollaborate(); }
function drawCollabForm() {
  const titles = { team: "Supervisor 团队", pipeline: "Pipeline 串行", fanout: "Fan-out 并行" };
  const t = $("#collabTitle"); if (t) t.textContent = titles[collabMode];
  const opts = state.agents.map(a => `<option value="${a.id}">${esc(a.name)} · ${esc(a.model)}</option>`).join("");
  const body = `<div class="form-grid">
    ${collabMode === "team" ? `
      <div class="form-field"><label>Supervisor</label><select id="cSup">${opts}</select></div>
      <div class="form-field"><label>Workers</label><select id="cWorkers" multiple style="min-height:100px">${opts}</select></div>
    ` : `
      <div class="form-field full"><label>Agents（顺序即处理顺序，至少 2 个）</label><select id="cAgents" multiple style="min-height:110px">${opts}</select><div class="muted mono-sm">按住 Ctrl/Cmd 多选</div></div>
    `}
    <div class="form-field full"><label>输入</label><textarea id="cInput" rows="2">帮我分析并处理这个任务</textarea></div>
  </div><div class="divider"></div><div class="row"><button class="btn btn-primary" data-fn="submitCollab">提交协作任务</button><span class="muted mono-sm" id="collabHint"></span></div>`;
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

// ==================== L3 管理面 ====================
// 危险操作统一确认模态
function confirmAction(title, bodyHtml, onConfirm) {
  modal(title, `${bodyHtml}<div class="form-actions" style="margin-top:14px"><button class="btn btn-ghost" data-fn="closeModal">取消</button> <button class="btn btn-primary" id="_confirmOk">确认</button></div>`);
  $("#_confirmOk").onclick = () => { closeModal(); onConfirm(); };
}

// ---------- 个人中心 ----------
async function renderProfile() {
  $("#view").innerHTML = `<div class="card"><div class="card-head"><h3>账号信息</h3></div><div id="profInfo" class="card-body">加载中…</div></div>
    <div class="card"><div class="card-head"><h3>修改密码</h3></div><div class="card-body"><form id="pwForm" data-submit="doChangePassword">
      <div class="form-field"><label>当前密码</label><input id="pwOld" type="password" autocomplete="current-password" required></div>
      <div class="form-field"><label>新密码（≥8 位）</label><input id="pwNew" type="password" autocomplete="new-password" required minlength="8"></div>
      <div class="form-field"><label>确认新密码</label><input id="pwNew2" type="password" autocomplete="new-password" required minlength="8"></div>
      <div class="form-actions"><button class="btn btn-primary" type="submit">更新密码</button></div>
      <p class="muted" style="margin-top:8px;font-size:12px">改密后其他设备的登录将立即失效；当前会话自动续期，无需重登。</p>
    </form></div></div>`;
  try {
    const me = await api("GET", "/auth/me");
    const u = me.user;
    const ms = me.memberships || [];
    $("#profInfo").innerHTML = `<div class="kv"><span>邮箱</span><b>${esc(u.email)}</b></div>
      <div class="kv"><span>角色</span><b>${u.is_platform_admin ? "平台超管" : "普通用户"}</b></div>
      <div class="kv"><span>状态</span><b>${badge(u.status)}</b></div>
      <div class="kv" style="flex-direction:column;align-items:stretch"><span>所属租户</span>
        ${ms.length ? `<table class="table"><thead><tr><th>租户</th><th>角色</th></tr></thead><tbody>${ms.map(m => `<tr><td class="mono">${esc(m.tenant_id)}</td><td>${badge(m.role)}</td></tr>`).join("")}</tbody></table>` : `<span class="muted">无</span>`}
      </div>`;
  } catch (e) { $("#profInfo").innerHTML = failState(e?.message); }
}

async function doChangePassword(form, e) {
  const oldP = $("#pwOld").value, newP = $("#pwNew").value, new2 = $("#pwNew2").value;
  if (newP !== new2) { toast("两次新密码不一致", "error"); return; }
  if (newP.length < 8) { toast("新密码至少 8 位", "error"); return; }
  try {
    const data = await api("POST", "/auth/password", { old_password: oldP, new_password: newP });
    sessionStorage.setItem("symphony_token", data.token);
    state.config.token = data.token;
    state.user = data.user;
    renderUser();
    $("#pwForm").reset();
    toast("密码已更新", "success");
  } catch (e) { /* api 已 toast */ }
}

// ---------- 租户管理（超管）----------
async function renderTenants() {
  $("#view").innerHTML = `<div class="toolbar"><div class="toolbar-left"></div><button class="btn btn-primary" data-fn="showCreateTenant">+ 创建租户</button></div><div class="card"><div id="tenantsList" class="card-body">加载中…</div></div>`;
  try {
    const list = await api("GET", "/tenants");
    if (!list.length) { $("#tenantsList").innerHTML = emptyState("暂无租户", "点击「创建租户」"); return; }
    $("#tenantsList").innerHTML = `<table class="table"><thead><tr><th>ID</th><th>名称</th><th>状态</th><th>创建时间</th><th></th></tr></thead><tbody>${list.map(t => `<tr><td class="id-cell">${short(t.id)} <button class="icon-btn copy-btn" title="复制" data-fn="copy" data-arg="${t.id}">⧉</button></td><td><b>${esc(t.name)}</b></td><td>${badge(t.status)}</td><td class="mono-sm">${fmtTime(t.created_at)}</td><td>${t.status === "disabled" ? `<button class="btn btn-ghost btn-sm" data-fn="_toggleTenant" data-uid="${t.id}" data-status="active">启用</button>` : `<button class="btn btn-ghost btn-sm" data-fn="_toggleTenant" data-uid="${t.id}" data-status="disabled">禁用</button>`}</td></tr>`).join("")}</tbody></table>`;
  } catch (e) { $("#tenantsList").innerHTML = failState(e?.message); }
}
function showCreateTenant() {
  modal("创建租户", `<div class="form-field"><label>ID（可选，留空自动生成）</label><input id="tnId" placeholder="如 acme"></div>
    <div class="form-field"><label>名称</label><input id="tnName" placeholder="Acme Ltd."></div>
    <div class="form-actions"><button class="btn btn-ghost" data-fn="closeModal">取消</button> <button class="btn btn-primary" data-fn="createTenant">创建</button></div>`);
}
async function createTenant() {
  const id = $("#tnId").value.trim(), name = $("#tnName").value.trim();
  if (!name) { toast("请填名称", "error"); return; }
  try {
    const body = { name };
    if (id) body.id = id;
    await api("POST", "/tenants", body);
    closeModal(); toast("租户已创建", "success"); renderTenants();
  } catch (e) {}
}
function toggleTenant(id, status) {
  const verb = status === "disabled" ? "禁用" : "启用";
  confirmAction(`${verb}租户`, `<p>确认${verb}租户 <b>${esc(id)}</b>？</p>${status === "disabled" ? '<p class="muted">禁用后该租户的请求将被拒绝（403）。</p>' : ""}`, async () => {
    try { await api("PATCH", `/tenants/${id}`, { name: id, status }); toast(`已${verb}`, "success"); renderTenants(); } catch (e) {}
  });
}

// ---------- 用户管理（超管）----------
async function renderUsers() {
  $("#view").innerHTML = `<div class="toolbar"><div class="toolbar-left"></div><button class="btn btn-primary" data-fn="showCreateUser">+ 创建用户</button></div><div class="card"><div id="usersList" class="card-body">加载中…</div></div>`;
  try {
    const list = await api("GET", "/users");
    if (!list.length) { $("#usersList").innerHTML = emptyState("暂无用户", "点击「创建用户」"); return; }
    $("#usersList").innerHTML = `<table class="table"><thead><tr><th>邮箱</th><th>角色</th><th>状态</th><th>创建时间</th><th></th></tr></thead><tbody>${list.map(u => `<tr><td><b>${esc(u.email)}</b></td><td>${u.is_platform_admin ? '<span class="badge badge-completed">超管</span>' : '<span class="badge badge-queued">用户</span>'}</td><td>${badge(u.status)}</td><td class="mono-sm">${fmtTime(u.created_at)}</td><td>${u.status === "disabled" ? `<button class="btn btn-ghost btn-sm" data-fn="_toggleUser" data-uid="${u.id}" data-status="active">启用</button>` : `<button class="btn btn-ghost btn-sm" data-fn="_toggleUser" data-uid="${u.id}" data-status="disabled">禁用</button>`} <button class="btn btn-ghost btn-sm" data-fn="showResetPassword" data-arg="${u.id}">重置密码</button></td></tr>`).join("")}</tbody></table>`;
  } catch (e) { $("#usersList").innerHTML = failState(e?.message); }
}
function showCreateUser() {
  modal("创建用户", `<div class="form-field"><label>邮箱</label><input id="usEmail" placeholder="user@x.com"></div>
    <div class="form-field"><label>密码（≥8 位）</label><input id="usPassword" type="password" minlength="8"></div>
    <div class="form-field"><label><input type="checkbox" id="usAdmin"> 平台超管</label></div>
    <div class="form-actions"><button class="btn btn-ghost" data-fn="closeModal">取消</button> <button class="btn btn-primary" data-fn="createUser">创建</button></div>`);
}
async function createUser() {
  const email = $("#usEmail").value.trim(), password = $("#usPassword").value;
  if (!email || password.length < 8) { toast("邮箱必填且密码 ≥8 位", "error"); return; }
  try {
    await api("POST", "/users", { email, password, is_platform_admin: $("#usAdmin").checked });
    closeModal(); toast("用户已创建", "success"); renderUsers();
  } catch (e) {}
}
function toggleUser(id, status) {
  const verb = status === "disabled" ? "禁用" : "启用";
  confirmAction(`${verb}用户`, `<p>确认${verb}用户 <b>${esc(id)}</b>？</p>${status === "disabled" ? '<p class="muted">禁用后该用户的全部 session 立即失效。</p>' : ""}`, async () => {
    try { await api("PATCH", `/users/${id}`, { status }); toast(`已${verb}`, "success"); renderUsers(); } catch (e) {}
  });
}
function showResetPassword(id) {
  modal("重置密码", `<p>为用户 <b>${esc(id)}</b> 设置新密码（≥8 位）：</p>
    <div class="form-field"><input id="rpNew" type="password" placeholder="新密码" minlength="8"></div>
    <p class="muted" style="font-size:12px">重置后该用户全部 session 立即失效。</p>
    <div class="form-actions"><button class="btn btn-ghost" data-fn="closeModal">取消</button> <button class="btn btn-primary" data-fn="resetPassword" data-arg="${id}">重置</button></div>`);
}
async function resetPassword(id) {
  const pw = $("#rpNew").value;
  if (pw.length < 8) { toast("新密码至少 8 位", "error"); return; }
  try { await api("PATCH", `/users/${id}`, { password: pw }); closeModal(); toast("密码已重置", "success"); } catch (e) {}
}

// ---------- 成员管理（owner）----------
async function renderMembers() {
  const tid = currentTenant();
  $("#view").innerHTML = `<div class="toolbar"><div class="toolbar-left"><span class="muted">租户：${esc(tid)}</span></div><button class="btn btn-primary" data-fn="showAddMember">+ 邀请成员</button></div><div class="card"><div id="membersList" class="card-body">加载中…</div></div>`;
  try {
    const list = await api("GET", `/tenants/${tid}/memberships`);
    if (!list.length) { $("#membersList").innerHTML = emptyState("暂无成员", "点击「邀请成员」"); return; }
    $("#membersList").innerHTML = `<table class="table"><thead><tr><th>邮箱</th><th>角色</th><th>加入时间</th><th></th></tr></thead><tbody>${list.map(m => `<tr><td><b>${esc(m.user_email || m.user_id)}</b></td><td>${badge(m.role)}</td><td class="mono-sm">${fmtTime(m.created_at)}</td><td><button class="btn btn-ghost btn-sm" data-fn="_showChangeRole" data-uid="${m.user_id}" data-role="${m.role}">改角色</button> <button class="btn btn-ghost btn-sm" data-fn="removeMember" data-arg="${m.user_id}">移除</button></td></tr>`).join("")}</tbody></table>`;
  } catch (e) { $("#membersList").innerHTML = failState(e?.message); }
}
function showAddMember() {
  const tid = currentTenant();
  modal("邀请成员", `<p>将已有用户加入租户 <b>${esc(tid)}</b>：</p>
    <div class="form-field"><label>用户邮箱</label><input id="amEmail" placeholder="user@x.com"></div>
    <div class="form-field"><label>角色</label><select id="amRole"><option value="member">member</option><option value="owner">owner</option></select></div>
    <div class="form-actions"><button class="btn btn-ghost" data-fn="closeModal">取消</button> <button class="btn btn-primary" data-fn="addMember">邀请</button></div>`);
}
async function addMember() {
  const user_email = $("#amEmail").value.trim(), role = $("#amRole").value;
  if (!user_email) { toast("请填邮箱", "error"); return; }
  try { await api("POST", `/tenants/${currentTenant()}/memberships`, { user_email, role }); closeModal(); toast("成员已加入", "success"); renderMembers(); } catch (e) {}
}
function showChangeRole(uid, cur) {
  modal("修改角色", `<div class="form-field"><label>角色</label><select id="crRole"><option value="member" ${cur === "member" ? "selected" : ""}>member</option><option value="owner" ${cur === "owner" ? "selected" : ""}>owner</option></select></div>
    <div class="form-actions"><button class="btn btn-ghost" data-fn="closeModal">取消</button> <button class="btn btn-primary" data-fn="changeRole" data-arg="${uid}">保存</button></div>`);
}
async function changeRole(uid) {
  const role = $("#crRole").value;
  try { await api("PATCH", `/tenants/${currentTenant()}/memberships/${uid}`, { role }); closeModal(); toast("角色已更新", "success"); renderMembers(); } catch (e) {}
}
function removeMember(uid) {
  confirmAction("移除成员", `<p>确认从当前租户移除成员 <b>${esc(uid)}</b>？</p>`, async () => {
    try { await api("DELETE", `/tenants/${currentTenant()}/memberships/${uid}`); toast("已移除", "success"); renderMembers(); } catch (e) {}
  });
}

async function init() {
  $("#tenantInput").value = state.config.tenant || "demo-tenant";
  const apikeyEl = $("#apikeyInput");
  if (apikeyEl) apikeyEl.value = state.config.apikey || "";
  renderTenantHistory();
  loadRegisteredTenants();  // 异步补充已注册租户候选（严格准入）
  pushTenantHistory(state.config.tenant || "demo-tenant");
  $("#saveConfigBtn").onclick = saveConfig;
  $("#loginSubmit").onclick = doLogin;
  $("#loginSkip").onclick = () => { hideLogin(); renderUser(); navigate("dashboard"); };
  $("#logoutBtn").onclick = doLogout;
  // 登录态判定：有 token 则刷新用户信息，否则开发模式放行（无 key 时）/ 要求登录（开启认证时）
  if (state.config.token) {
    refreshMemberships();
  } else {
    try {
      const h = await api("GET", "/health");
      $("#sbLLM").textContent = h.llm_mode; $("#sbStorage").textContent = h.storage; $("#sbAuth").textContent = h.auth_enabled;
      if (h.auth_enabled === "on") { showLogin(); renderUser(); return; }  // 认证开启且未登录
    } catch {}
    renderUser();
  }
  $("#modalClose").onclick = closeModal;
  $("#modal").onclick = (e) => { if (e.target.id === "modal") closeModal(); };
  // nav 现为带 href 的 <a>：拦截默认跳转，走 SPA 路由
  $$(".nav-item").forEach(n => n.addEventListener("click", (e) => {
    e.preventDefault();
    navigate(n.dataset.route);
    $(".sidebar")?.classList.remove("open"); // 窄屏点击后收起 drawer
  }));
  // 移动端 drawer 切换
  $("#menuToggle")?.addEventListener("click", () => $(".sidebar")?.classList.toggle("open"));
  // Esc 关闭弹窗；Tab 在弹窗内循环（简易焦点陷阱）
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape" && !$("#modal").classList.contains("hidden")) { closeModal(); return; }
    if (e.key !== "Tab" || $("#modal").classList.contains("hidden")) return;
    const focusable = $$("#modal button, #modal input, #modal select, #modal textarea, #modal a[href]")
      .filter(el => !el.disabled && el.offsetParent !== null);
    if (!focusable.length) return;
    const first = focusable[0], last = focusable[focusable.length - 1];
    if (e.shiftKey && document.activeElement === first) { e.preventDefault(); last.focus(); }
    else if (!e.shiftKey && document.activeElement === last) { e.preventDefault(); first.focus(); }
  });
  navigate("dashboard");
}

// ==================== 事件委托（消除 inline handler，兼容 CSP script-src 'self'）====================
// kv 编辑器删行：委托在无 data-arg 时会把元素本身作为参数传入，故此处收到 el
window._kvRemoveRow = (el) => { el.parentElement.remove(); };
// kv 编辑器加行：携带 data-container / data-valtype 两个属性
window._kvAddRow = (el) => { kvAdd(el.dataset.container, el.dataset.valtype); };
// 租户/用户启用-禁用（toggleTenant / toggleUser 需 2 个参数）
window._toggleTenant = (el) => { toggleTenant(el.dataset.uid, el.dataset.status); };
window._toggleUser = (el) => { toggleUser(el.dataset.uid, el.dataset.status); };
// 修改成员角色弹窗（showChangeRole 需 uid + 当前角色）
window._showChangeRole = (el) => { showChangeRole(el.dataset.uid, el.dataset.role); };

// 按钮用 data-fn="函数名" + 可选 data-arg="参数"；表单用 data-submit="函数名"。
document.addEventListener("click", (e) => {
  const el = e.target.closest("[data-fn]");
  if (!el) return;
  const fn = window[el.dataset.fn];
  if (typeof fn !== "function") return;
  e.preventDefault();
  fn(el.dataset.arg !== undefined ? el.dataset.arg : el);
});
document.addEventListener("submit", (e) => {
  const form = e.target.closest("form[data-submit]");
  if (!form) return;
  const fn = window[form.dataset.submit];
  if (typeof fn !== "function") return;
  e.preventDefault();
  fn(form, e);
});

Object.assign(window, { navigate, showCreateAgent, showEditAgent, createAgent, updateAgent, showAgent, quickRun, submitRun, showRun, pollRun, renderRuns, renderDashboard, renderSkills, renderTools, drawBuiltinTools, drawMcpServers, drawWebhookTools, showCreateSkill, createSkill, showEditSkill, updateSkill, showSkill, deleteSkill, showCreateMcpServer, createMcpServer, showEditMcpServer, updateMcpServer, showMcpServer, deleteMcpServer, showCreateWebhookTool, createWebhookTool, showEditWebhookTool, updateWebhookTool, showWebhookTool, deleteWebhookTool, kvAdd, setMode, submitCollab, closeModal, copy, doLogin, doLogout, refreshMemberships, renderTenants, showCreateTenant, createTenant, toggleTenant, _toggleTenant, renderUsers, showCreateUser, createUser, toggleUser, _toggleUser, showResetPassword, resetPassword, renderMembers, showAddMember, addMember, showChangeRole, _showChangeRole, changeRole, removeMember, doChangePassword, _kvRemoveRow, _kvAddRow });
init();
