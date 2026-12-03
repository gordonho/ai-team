/* 短剧制作平台 —— 前端
 * 三层结构：项目 → 剧集 → 工作台（十页 + 剧本页的四个二级视图）
 * 所有动作都走服务端真实接口，前端不做任何假数据。
 */
const $ = (s) => document.querySelector(s);
const $$ = (s) => Array.from(document.querySelectorAll(s));
const esc = (s) => String(s ?? "").replace(/[&<>"]/g,
  (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
const kb = (n) => n < 1024 ? n + " B" : n < 1048576
  ? (n / 1024).toFixed(1) + " KB" : (n / 1048576).toFixed(1) + " MB";
// UI 在 ui.js 里挂在 window.UI 上；这里补一个全局别名 ——
// 之前 app.js 到处直接写 toast(...)，而全局没有这个函数，
// 每次提示都会抛 ReferenceError 把后续逻辑一起打断。
const toast = (m, k, ms) => window.UI && UI.toast(m, k, ms);

const S = { projects: [], cur: { project: null, episode: null }, ledgerTab: "assets", page: "script",
            sub: "outline", wfName: null, wf: null, modal: null, treeOpen: {} };
let pollTimer = null;

function ctxQS() {
  const q = new URLSearchParams();
  if (S.cur.project) q.set("project", S.cur.project);
  if (S.cur.episode) q.set("episode", S.cur.episode);
  const s = q.toString();
  return s ? "&" + s : "";
}
async function api(p) {
  try {
    const url = p.indexOf("?") >= 0 ? p + ctxQS() : p + "?" + ctxQS().slice(1);
    const r = await fetch(url); return await r.json();
  } catch (e) { return { error: String(e) }; }
}
async function post(p, b) {
  try {
    const body = Object.assign({}, b || {});
    if (body.project == null && S.cur.project) body.project = S.cur.project;
    if (body.episode == null && S.cur.episode) body.episode = S.cur.episode;
    const r = await fetch(p, { method: "POST",
      headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
    return await r.json();
  } catch (e) { return { error: String(e) }; }
}
function showView(id) {
  $$(".view").forEach((v) => v.classList.toggle("active", v.id === id));
  // 只有项目概览与本集工作台有「左侧树」；其余都是全局页。
  setSidebarVisible(id === "v-project" || id === "v-work");
  window.scrollTo(0, 0);
}

/* ================= 输入框旁的「AI」按钮 =================
 * 规则在服务端（/api/ai/fill）：前端只报「哪个字段 + 当前值 + 附近上下文」，
 * 拿回一段文本直接填入，用户再决定保存。AI 不直接写 episode.json。
 */
const AI_KIND_BY_ID = {
  edTitle: "title", edSyn: "synopsis", edHook: "hook", edCliff: "cliffhanger",
  neCode: "episode_code", neTitle: "episode_title", neStory: "synopsis",
  wzTitle: "series_title", wzStory: "story", wzExtra: "extra",
  pjTitle: "series_title", pjStory: "story", pjLogline: "logline",
  reviewComment: "note",
};
const AI_KIND_BY_SE = {
  text: "line", prompt: "prompt", character_id: "character", emotion: "emotion",
};
function aiKind(el) {
  if (el.dataset.ai) return el.dataset.ai;
  if (el.id && AI_KIND_BY_ID[el.id]) return AI_KIND_BY_ID[el.id];
  if (el.dataset.se && AI_KIND_BY_SE[el.dataset.se]) return AI_KIND_BY_SE[el.dataset.se];
  if (el.classList.contains("line-edit")) return "line";
  return "generic";
}
function aiLabel(el) {
  const lab = el.closest("label");
  const s = lab && lab.querySelector("span");
  return ((s ? s.textContent : el.placeholder) || "").trim();
}
function aiExtra(el) {
  const ex = {};
  // 弹窗（新建项目/新建剧集）里只取弹窗自己的字段：
  // 之前会顺手读到背景页面的 edSyn/edTitle/pjTitle，把当前项目的
  // 梗概、标题、剧名塞进新项目请求，AI 生成的内容全跑偏。
  const modal = el.closest("#modalBody");
  if (modal) {
    const st = modal.querySelector("#wzStory");
    if (st && st !== el) ex.story = st.value;
    const exr = modal.querySelector("#wzExtra");
    if (exr && exr !== el) ex.extra = exr.value;
    return ex;
  }
  const card = el.closest(".scard");
  if (card) {
    const t = card.querySelector('[data-se="text"]');
    const c = card.querySelector('[data-se="character_id"]');
    const m = card.querySelector('[data-se="emotion"]');
    if (t && t !== el) ex.shot = t.value;
    if (c) ex.character = c.value;
    if (m) ex.emotion = m.value;
  }
  // 只取**当前视图**里的字段：页签切走后 DOM 还在，之前会把上一部剧
  // 残留在 v-work 里的梗概/标题当成当前项目上下文带进请求。
  const view = el.closest(".view");
  const own = (n) => n && (!view || n.closest(".view") === view) ? n : null;
  const syn = own($("#edSyn")); if (syn && syn !== el) ex.synopsis = syn.value;
  const et = own($("#edTitle")); if (et && et !== el) ex.title = et.value;
  const eh = own($("#edHook")); if (eh && eh !== el) ex.hook = eh.value;
  const story = own($("#wzStory")); if (story && story !== el) ex.story = story.value;
  const pjStory = own($("#pjStory")); if (pjStory && pjStory !== el) ex.story = pjStory.value;
  const pjTitle = own($("#pjTitle")); if (pjTitle && pjTitle !== el) ex.series = pjTitle.value;
  if (card) {
    const pr = card.querySelector('[data-se="prompt"]');
    if (pr && pr !== el) ex.shot_prompt = pr.value;
  }
  return ex;
}
async function aiFill(el, btn) {
  const kind = aiKind(el);
  const label = aiLabel(el) || "这段内容";
  // 新建项目向导里还不能带旧项目背景：此时项目还没建出来，
  // 拿「上次打开的项目」当上下文会让 AI 写出跟新项目无关的剧名/剧情。
  const wizard = el.closest("#modalBody") && el.id && /^wz/.test(el.id);
  // 项目概览页只有项目、没有具体集：不要带上一次打开的集，
  // 否则后端会去读「当前项目/旧集号」这份并不存在的文件。
  const projView = !!el.closest("#v-project");
  const scopeEp = (wizard || projView) ? "" : (S.cur.episode || "");
  // 先取一份默认背景，展示在提示词下方：用户能看见、能删改，
  // 清空则完全不使用背景。之前背景是暗中拼进去的，用户看不到。
  let ctxText = "";
  try {
    const c = await post("/api/ai/context", {
      kind, label, current: el.value || "",
      extra: aiExtra(el),
      project: wizard ? "" : (S.cur.project || ""),
      episode: wizard ? "" : scopeEp,
    });
    if (c && c.ok) ctxText = c.text || "";
  } catch (e) { /* 取不到背景就空着，不影响生成 */ }
  const asked = await UI.promptBox(
    "想让 AI 怎么写？留空就按下面的背景自动写；改背景或清空都可以。",
    { title: "AI 生成 · " + label, okText: "生成",
      placeholder: "例如：突出保单被改的反转，台词更狠一点", value: "",
      contextLabel: "AI 会参考的背景（可修改；清空 = 不带任何上下文）",
      contextPlaceholder: "留空则完全不用背景",
      contextValue: ctxText });
  if (asked === null) return;
  const req = typeof asked === "string" ? asked : (asked.value || "");
  const ctx = typeof asked === "string" ? ctxText : (asked.context || "");
  const old = btn.textContent;
  UI.busy(btn, true);
  btn.textContent = "生成中…";
  try {
    // 新建剧集弹窗：必须按「插入位置/前后集」生成，
    // 不能走通用接口拿第一集当背景（那会写出一段跟新集无关的剧情）。
    const modeEl = $("#neMode");
    if (modeEl && (el.id === "neTitle" || el.id === "neStory")) {
      const mode = modeEl.value || "append";
      const after = mode === "insert" ? ($("#neAfter") && $("#neAfter").value) : "";
      if (mode === "insert" && !after) {
        toast("先选择插在哪一集之后", "warn");
        return;
      }
      const r = await post("/api/episode/preview",
        { mode, after, instruction: req });
      if (!r.ok) { toast("AI 生成失败：" + (r.error || ""), "err", 8000); return; }
      if ($("#neTitle")) $("#neTitle").value = r.title || $("#neTitle").value;
      if ($("#neStory")) $("#neStory").value = r.synopsis || $("#neStory").value;
      // 已经生成过一次：创建时直接带上钩子，不再重复调用 AI
      S._nePreview = { hook_3s: r.hook_3s || "", cliffhanger: r.cliffhanger || "" };
      const box = $("#neAi"); if (box) box.checked = false;
      toast(`已按前后剧情生成：${r.title || "新剧集"}（创建时会带上本集剧情）`,
        "ok", 6000);
      return;
    }
    const body = {
      kind, label, current: el.value || "", extra: aiExtra(el),
      instruction: req, context: ctx,
    };
    if (wizard) { body.project = ""; body.episode = ""; }
    else if (projView) { body.episode = ""; }
    const r = await post("/api/ai/fill", body);
    if (!r.ok) { toast("AI 生成失败：" + (r.error || ""), "err", 8000); return; }
    el.value = r.text;
    el.dispatchEvent(new Event("input", { bubbles: true }));
    el.focus();
    try { el.setSelectionRange(el.value.length, el.value.length); } catch (e) {}
    toast("AI 已按项目背景填入，可继续修改或再生成", "ok");
  } catch (e) {
    toast("AI 生成失败：" + String(e), "err");
  } finally {
    btn.textContent = old;
    UI.busy(btn, false);
  }
}
function aiSkip(el) {
  const t = (el.type || "text").toLowerCase();
  if (["number", "file", "checkbox", "radio", "search", "password", "hidden",
       "color", "range", "date", "time"].includes(t)) return true;
  if (el.readOnly || el.disabled || el.dataset.ai === "off") return true;
  if (el.closest(".top, .sidebar, #navg, #wfParams, .confirm-box")) return true;
  if (el.placeholder && /搜索/.test(el.placeholder)) return true;
  return false;
}
function decorateAI(root) {
  (root || document).querySelectorAll("input, textarea").forEach((el) => {
    if (aiSkip(el)) return;
    if (el._aiBtn && el._aiBtn.isConnected) return;
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "ai-btn";
    btn.textContent = "✦ AI";
    btn.title = "让 AI 结合当前项目生成（可输入提示词；只填不保存）";
    btn.onclick = (e) => {
      e.preventDefault(); e.stopPropagation(); aiFill(el, btn);
    };
    el.insertAdjacentElement("afterend", btn);
    el._aiBtn = btn;
  });
}
let _aiScheduled = false;
new MutationObserver(() => {
  if (_aiScheduled) return;
  _aiScheduled = true;
  requestAnimationFrame(() => { _aiScheduled = false; decorateAI(document); });
}).observe(document.body, { childList: true, subtree: true });

/* ================= 音频播放条 + 波形 ================= */
function audioPlayer(url, file) {
  if (!url) return `<span class="badge">缺文件</span>`;
  const u = esc(url);
  return `<div class="aplayer">
    <audio controls preload="none" src="${u}" data-wave="${u}"></audio>
    <span class="ap-file" title="${esc(file)}">${esc(file)}</span>
  </div><canvas class="wave" data-wave="${u}" width="240" height="26"></canvas>`;
}
// 懒画波形：点播放时才 fetch+解码，避免一次加载几十条 WAV
async function drawWave(canvas) {
  if (canvas.dataset.drawn) return;
  canvas.dataset.drawn = "1";
  try {
    const buf = await (await fetch(canvas.dataset.wave)).arrayBuffer();
    const AC = window.AudioContext || window.webkitAudioContext;
    if (!AC) return;
    const ctx = new AC();
    const audio = await ctx.decodeAudioData(buf);
    const data = audio.getChannelData(0);
    const w = canvas.width, h = canvas.height, step = Math.max(1, Math.floor(data.length / w));
    const d = ctx2d(canvas);
    d.fillStyle = "#152238"; d.fillRect(0, 0, w, h);
    d.fillStyle = "#4a9eff";
    for (let x = 0; x < w; x++) {
      let peak = 0;
      const seg = data.subarray(x * step, (x + 1) * step);
      for (let i = 0; i < seg.length; i++) peak = Math.max(peak, Math.abs(seg[i]));
      const bh = Math.max(1, peak * h);
      d.fillRect(x, (h - bh) / 2, 1, bh);
    }
    ctx.close();
  } catch (e) { /* 解码失败不影响播放条 */ }
}
function ctx2d(canvas) { return canvas.getContext("2d"); }
function bindWaves() {
  $$("canvas.wave").forEach((c) => {
    if (c._bound) return; c._bound = true;
    const audio = document.querySelector(`audio[data-wave="${c.dataset.wave}"]`);
    if (audio) audio.addEventListener("play", () => drawWave(c), { once: true });
    c.addEventListener("click", () => drawWave(c), { once: true });
  });
}

/* ================= 表格helper ================= */
function tbl(cols, rows, empty) {
  if (!rows || !rows.length) return `<div class="empty">${esc(empty || "暂无数据")}</div>`;
  return `<table><thead><tr>${cols.map((c) => `<th>${esc(c.h)}</th>`).join("")}</tr></thead>
    <tbody>${rows.map((r) => `<tr>${cols.map((c) =>
      `<td class="${c.cls || ""}">${c.f ? c.f(r) : esc(r[c.k] ?? "—")}</td>`).join("")}</tr>`).join("")}
    </tbody></table>`;
}

/* ================= 视图 A：项目列表 ================= */
async function loadProjects() {
  const d = await api("/api/projects");
  S.projects = d.projects || [];
  renderProjects();
  renderTree();
  renderHome();
}
function renderProjects() {
  const q = ($("#projSearch").value || "").trim().toLowerCase();
  const list = S.projects.filter((p) =>
    !q || (p.project + " " + (p.title || "")).toLowerCase().includes(q));
  const eps = S.projects.reduce((a, p) => a + (p.episode_count || 0), 0);
  $("#projStat").textContent = `${S.projects.length} 个项目 · ${eps} 集`;
  const none = list.length === 0;
  $("#projEmpty").hidden = !none;
  if (none) {
    // 第一次来的人看到的是空白 + 一个「从这里开始」的按钮，
    // 而不是一句干巴巴的「还没有项目」。
    $("#projEmpty").innerHTML = q
      ? `<div class="empty-lead">没有匹配「${esc(q)}」的项目</div>
         <button class="btn ghost" id="projEmptyNew">+ 做一部新短剧</button>`
      : `<div class="empty-lead">还没有做过短剧</div>
         <div class="empty-sub">从一个故事开始，AI 帮你写大纲、拆分镜、配音、出画面</div>
         <button class="btn primary lg" id="projEmptyNew">+ 做第一部短剧</button>`;
    const b = $("#projEmptyNew");
    if (b) b.onclick = () => openModal("project");
  }
  $("#projGrid").innerHTML = list.map((p) => {
    const es = p.episodes || [];
    const shots = es.reduce((a, e) => a + (e.shots || 0), 0);
    const done = es.reduce((a, e) => a + (e.rendered || 0), 0);
    return `<div class="pcard" data-proj="${esc(p.project)}">
      <div class="pcard-top"><span class="pcode">${esc(p.project)}</span>
        <span class="badge">${es.length} 集</span>
        <button class="card-x" data-del-proj="${esc(p.project)}" title="删除项目（软删除，可在回收站恢复）">✕</button></div>
      <div class="ptitle">${esc(p.title || p.project)}</div>
      <div class="pmeta">${shots} 个镜头 · 已渲 ${done} 段</div>
      <div class="pfoot">查看剧集 →</div>
    </div>`;
  }).join("");
  $$("#projGrid .pcard").forEach((c) => c.onclick = () => openProject(c.dataset.proj));
  $$("#projGrid [data-del-proj]").forEach((b) => b.onclick = (e) => {
    e.stopPropagation();
    deleteProject(b.dataset.delProj);
  });
}

/* ================= 左侧树：项目 → 剧集 ================= */
function renderHome() {
  const box = $("#homeStats"); if (!box) return;
  const eps = S.projects.reduce((a, p) => a + (p.episode_count || 0), 0);
  const shots = S.projects.reduce((a, p) => a + (p.episodes || [])
    .reduce((x, e) => x + (e.shots || 0), 0), 0);
  box.innerHTML = `
    <div class="hstat"><b>${S.projects.length}</b><span>个项目</span></div>
    <div class="hstat"><b>${eps}</b><span>部剧集</span></div>
    <div class="hstat"><b>${shots}</b><span>个镜头</span></div>`;
  // 第一次来的人需要一句引导；做过的人直接进列表。
  const lead = $("#homeLead");
  if (lead) {
    lead.textContent = S.projects.length === 0
      ? "从一个故事开始，几步就能做出一条能发布的短剧。"
      : `你已经有 ${S.projects.length} 个项目、${eps} 集。可以继续做新的，也可以回去接着做。`;
  }
  const sel = $("#cloneSrc");
  if (sel) {
    const cur = sel.value;
    sel.innerHTML = `<option value="">选源项目…</option>` +
      S.projects.map((p) => `<option value="${esc(p.project)}">${esc(p.title || p.project)}</option>`).join("");
    sel.value = cur;
  }
}
function renderTree() {
  const box = $("#projTree"); if (!box) return;
  const q = ($("#treeSearch").value || "").trim().toLowerCase();
  // 侧栏只服务「当前选中的项目」：别的项目请回项目列表切换，
  // 树里再列一遍只会让「我现在在哪部剧」变模糊。
  const cur = S.projects.find((p) => p.project === S.cur.project);
  if (!cur) {
    $("#treeStat").textContent = "未选项目";
    box.innerHTML = `<div class="tempty">先在「项目」里选一部剧</div>`;
    return;
  }
  $("#treeStat").textContent = `${cur.episode_count || (cur.episodes || []).length} 集`;
  const key = cur.project;
  const kids = (cur.episodes || []).filter((e) =>
    !q || (e.code + " " + (e.title || "") + " " + (cur.title || ""))
      .toLowerCase().includes(q));
  if (q && !kids.length) {
    box.innerHTML = `<div class="tempty">没有匹配的剧集</div>`;
    return;
  }
  const open = true;          // 只有一部剧，默认展开，少点一次
  box.innerHTML = `<div class="tgroup tnode tnode-proj ${S.cur.episode ? "" : "active"}" data-proj="${esc(key)}">
    <div class="trow"><span class="tcaret open"></span>
      <span class="tlabel">${esc(cur.title || key)}</span>
      <span class="tcount">${kids.length}</span></div>
    <div class="tchildren open">${kids.map((e) => {
      const active = S.cur.episode === e.code;
      const done = (e.rendered || 0) > 0 && (e.rendered || 0) >= (e.shots || 0);
      return `<div class="tnode tnode-ep ${active ? "active" : ""} ${done ? "done" : ""}"
        data-proj="${esc(key)}" data-ep="${esc(e.code)}">
        <div class="trow"><span class="tcaret"></span><span class="tlabel">${esc(e.title || e.code)}</span>
          <span class="tcount">${esc(e.code)}</span></div>
      </div>`;
    }).join("") || '<div class="tempty">无剧集</div>'}</div>
  </div>`;

  $$("#projTree .tnode-proj > .trow").forEach((row) => {
    row.onclick = () => openProject(key);   // 点剧名回到项目概览
  });
  $$("#projTree .tnode-ep").forEach((node) => {
    node.onclick = () => openEpisode(node.dataset.proj, node.dataset.ep);
  });
}

/* ================= 视图 B：项目概览（整部剧的设定） ================= */
async function openProject(name) {
  S.cur = { project: name, episode: null };
  S.proj = null;
  $("#crumb").innerHTML = `<b>${esc(name)}</b>`;
  setGlobalNav("projects");
  setSidebarVisible(true);
  const d = await api("/api/project?project=" + encodeURIComponent(name));
  if (d.error) { toast("打开项目失败：" + d.error, "err"); showView("v-projects"); return; }
  S.proj = d;
  renderProjectPage();
  renderTree();
  showView("v-project");
}

function renderProjectPage() {
  const d = S.proj || {};
  const st = d.stats || {};
  $("#epProjTitle").textContent = d.title || d.project || "—";
  $("#epProjMeta").textContent = `${d.project || ""} · ${st.episodes || 0} 集`;
  $("#projStats").innerHTML = `
    <div class="stat-chip gold"><b>${st.episodes || 0}</b>集</div>
    <div class="stat-chip"><b>${st.shots || 0}</b>个镜头</div>
    <div class="stat-chip"><b>${st.rendered || 0}</b>段已渲染</div>
    <div class="stat-chip"><b>${st.characters || 0}</b>个角色</div>
    <div class="stat-chip"><b>${st.scenes || 0}</b>个场景</div>
    <div class="stat-chip"><b>${st.seconds || 0}</b>秒总时长</div>`;
  if ($("#pgEps") && (S._pgProj !== d.project || !$("#pgEps").value)) {
    $("#pgEps").value = d.total_episodes || (d.episodes || []).length || 10;
    S._pgProj = d.project;
  }

  $("#projForm").innerHTML = `
    <label class="fld wide"><span>剧名</span>
      <input id="pjTitle" value="${esc(d.title || "")}"></label>
    <div class="pf-row">
      <label class="fld"><span>题材</span>
        <input id="pjGenre" data-ai="off" value="${esc(d.genre || "")}" placeholder="如 都市悬疑"></label>
      <label class="fld"><span>平台</span>
        <input id="pjPlatform" data-ai="off" value="${esc(d.platform || "")}"></label>
      <label class="fld"><span>总集数</span>
        <input id="pjTotal" type="number" min="1" value="${esc(d.total_episodes ?? "")}"></label>
      <label class="fld"><span>每集时长(秒)</span>
        <input id="pjSec" type="number" min="10" value="${esc(d.target_seconds ?? "")}"></label>
    </div>
    <label class="fld wide"><span>一句话卖点</span>
      <input id="pjLogline" value="${esc(d.logline || "")}"
        placeholder="一句话说清最大的悬念或反差"></label>
    <label class="fld wide"><span>故事梗概</span>
      <textarea id="pjStory" rows="5"
        placeholder="主角是谁、想要什么、遇到什么阻力、最大反转是什么">${esc(d.story || "")}</textarea></label>
    <div class="pf-row">
      <div class="spacer"></div>
      <button class="btn primary" id="btnSaveProj">保存项目设定</button>
      <span class="stat" id="projSaveMsg">保存会写入本剧的每一集</span>
    </div>`;
  const btn = $("#btnSaveProj");
  if (btn) btn.onclick = saveProject;

  // 分集
  const eps = d.episodes || [];
  $("#projEpStat").textContent = `${eps.length} 集`;
  $("#epGrid").innerHTML = eps.length ? eps.map((e) => `
    <div class="ecard" data-ep="${esc(e.code)}">
      <div class="ecard-top"><span class="ecode">${esc(e.code)}</span>
        <span class="badge ${e.rendered ? "ok" : ""}">${e.rendered || 0}/${e.shots || 0} 已渲</span>
        <button class="card-x" data-del-ep="${esc(e.code)}" title="删除剧集（软删除，可在回收站恢复）">✕</button></div>
      <div class="etitle">${esc(e.title || e.code)}</div>
      <div class="emeta">${e.shots || 0} 镜 · ${e.seconds || 0}s · ${(e.stage || []).length} 阶段完成</div>
      <div class="pfoot">进入本集工作台 →</div>
    </div>`).join("") : `<div class="empty">还没有剧集，点右上「+ 新建剧集」。</div>`;
  $$("#epGrid .ecard").forEach((c) => c.onclick = () => openEpisode(d.project, c.dataset.ep));
  $$("#epGrid [data-del-ep]").forEach((b) => b.onclick = (e) => {
    e.stopPropagation();
    deleteEpisode(d.project, b.dataset.delEp);
  });

  // 分集大纲：AI 生成的内容可以直接改，改完点「保存」
  $("#projOutline").innerHTML = eps.length ? `<table>
    <thead><tr><th>集</th><th>标题</th><th>本集内容（可直接改）</th><th>开场钩子</th><th></th></tr></thead>
    <tbody>${eps.map((e) => `<tr data-plan-ep="${esc(e.code)}">
      <td class="mono">${esc(e.code)}</td>
      <td><input class="cell-in" data-pk="title" value="${esc(e.title || "")}"></td>
      <td><input class="cell-in" data-pk="synopsis" value="${esc(e.synopsis || "")}"></td>
      <td><input class="cell-in" data-pk="hook_3s" value="${esc(e.hook_3s || "")}"></td>
      <td><button class="btn ghost sm" data-save-plan>保存</button>
          <button class="btn ghost sm" data-open-ep="${esc(e.code)}">打开</button>
          <span class="stat" data-msg></span></td>
    </tr>`).join("")}</tbody></table>` : `<div class="empty">还没有剧集。</div>`;
  $$("#projOutline [data-open-ep]").forEach((b) => b.onclick = () => openEpisode(d.project, b.dataset.openEp));
  $$("#projOutline [data-save-plan]").forEach((b) => b.onclick = async () => {
    const tr = b.closest("tr"), body = { code: tr.dataset.planEp };
    tr.querySelectorAll("[data-pk]").forEach((i) => { body[i.dataset.pk] = i.value; });
    const msg = tr.querySelector("[data-msg]");
    msg.textContent = "保存中…";
    const r = await post("/api/episode/plan/edit", body);
    msg.textContent = r.ok ? "已保存 ✓" : "失败：" + (r.error || "");
    if (r.ok) S.proj = r.data || S.proj;
  });

  // 全剧角色
  const chars = d.characters || [];
  $("#projCharStat").textContent = chars.length ? `${chars.length} 个` : "";
  $("#projChars").innerHTML = chars.length ? tbl([
    { h: "角色", k: "name" },
    { h: "外貌 / 服装", f: (r) => esc(r.appearance || "—") },
    { h: "性格", f: (r) => esc(r.personality || "—") },
    { h: "音色", f: (r) => esc(r.voice_hint || "—") },
    { h: "出现集", f: (r) => esc((r.episodes || []).join("、") || "—") },
  ], chars, "") : `<div class="empty">还没有角色卡。在某一集跑「角色」阶段后，这里会汇总全剧角色。</div>`;

  // 场景
  const scenes = d.scenes || [];
  $("#projSceneStat").textContent = scenes.length ? `${scenes.length} 个` : "";
  $("#projScenes").innerHTML = scenes.length ? tbl([
    { h: "ID", k: "id", cls: "mono" },
    { h: "场景", f: (r) => esc(r.name || "—") },
    { h: "提示词", f: (r) => esc(r.prompt || "—") },
    { h: "出现集", f: (r) => esc((r.episodes || []).join("、") || "—") },
  ], scenes, "") : `<div class="empty">还没有场景卡。跑「角色」阶段后会一并生成。</div>`;
}

async function saveProject(e) {
  const btn = e.currentTarget;
  if (UI.isBusy(btn)) return;
  UI.busy(btn, true);
  $("#projSaveMsg").textContent = "保存中…";
  try {
    const r = await post("/api/project/edit", {
      title: $("#pjTitle").value,
      story: $("#pjStory").value,
      logline: $("#pjLogline").value,
      genre: $("#pjGenre").value,
      platform: $("#pjPlatform").value,
      total_episodes: parseInt($("#pjTotal").value || "0", 10),
      target_seconds: parseFloat($("#pjSec").value || "0"),
    });
    if (!r.ok) {
      $("#projSaveMsg").textContent = "保存失败：" + (r.error || "");
      toast("保存失败：" + (r.error || ""), "err");
      return;
    }
    S.proj = r.data || S.proj;
    renderProjectPage();
    await loadProjects();
    $("#projSaveMsg").textContent = `已写入 ${(r.episodes || []).length} 集`;
    toast("项目设定已保存", "ok");
  } finally { UI.busy(btn, false); }
}

/* ================= 项目页：AI 生成整部剧 ================= */
async function runProjectGenerate(e) {
  if (!S.cur.project) { toast("先选一个项目", "warn"); return; }
  const btn = (e && e.currentTarget) || $("#btnProjGen");
  if (UI.isBusy(btn)) return;
  const withShots = ($("#pgShots") && $("#pgShots").value) === "1";
  const overwrite = ($("#pgOverwrite") && $("#pgOverwrite").value) === "1";
  const eps = parseInt(($("#pgEps") && $("#pgEps").value) || "0", 10) || 10;
  const ok = await UI.confirmBox(
    `用 AI 生成《${S.proj && S.proj.title ? S.proj.title : S.cur.project}》的 ${eps} 集内容？`,
    { title: "AI 生成整部剧", okText: "开始生成",
      detail: "先生成每一集的标题与剧情，" +
        (withShots ? "再逐集拆成分镜。" : "不拆分镜。") +
        "<br>已有剧集只补空内容，不会覆盖你写过的标题和梗概。" +
        (overwrite ? "<br><b>注意：你选择了全部重新生成，已有镜头会被覆盖。</b>" : "") +
        "<br>会调用很多次 AI，时间较长；进度在右上角「执行中」里看。" });
  if (!ok) return;
  UI.busy(btn, true);
  const msg = $("#pgStat");
  if (msg) msg.textContent = "正在启动…";
  try {
    const r = await post("/api/project/generate", {
      episodes: eps, with_shots: withShots, overwrite,
      with_characters: true,
    });
    if (!r.ok) {
      if (msg) msg.textContent = "启动失败：" + (r.msg || r.error || "");
      toast("启动失败：" + (r.msg || r.error || ""), "err");
      return;
    }
    if (msg) msg.textContent = "已启动，进度见右上角「执行中」";
    toast("已开始生成整部剧", "ok");
    openDrawer("AI 生成整部剧");
    pollAction();
  } finally { UI.busy(btn, false); }
}
/* ================= 软删除 / 恢复 ================= */
function deleteProject(name) {
  UI.confirmBox(
    `确定删除项目「${name}」？`,
    { title: "删除项目", okText: "删除", danger: true,
      detail: "这是软删除：所有剧集与素材都还在，只是从列表隐藏。<br>想找回就去顶部「回收站」恢复。" })
    .then((ok) => {
      if (!ok) return null;
      return post("/api/project/delete", { name });
    })
    .then(async (r) => {
      if (!r) return;
      if (!r.ok) { toast("删除失败：" + (r.error || r.msg || ""), "err"); return; }
      toast(`项目「${name}」已移入回收站`, "ok");
      const wasHere = S.cur.project === name;
      if (wasHere) { S.cur = { project: null, episode: null }; S.page = "script"; }
      await loadProjects();
      if (wasHere) { showView("v-projects"); setGlobalNav("projects"); }
      loadTrash();
    });
}
function deleteEpisode(project, code) {
  UI.confirmBox(
    `确定删除剧集「${project}/${code}」？`,
    { title: "删除剧集", okText: "删除", danger: true,
      detail: "这是软删除：本集的剧本、分镜、音频与成片都还在，只是从列表隐藏。<br>想找回就去顶部「回收站」恢复。" })
    .then((ok) => {
      if (!ok) return null;
      return post("/api/episode/delete", { project, episode: code });
    })
    .then(async (r) => {
      if (!r) return;
      if (!r.ok) { toast("删除失败：" + (r.error || r.msg || ""), "err"); return; }
      toast(`剧集「${code}」已移入回收站`, "ok");
      const wasOpen = S.cur.project === project && S.cur.episode === code;
      if (wasOpen) { S.cur = { project, episode: null }; S.page = "script"; }
      await loadProjects();
      if (wasOpen) openProject(project);
      loadTrash();
    });
}
async function loadTrash() {
  const d = await api("/api/trash");
  const ps = d.projects || [], es = d.episodes || [];
  $("#trashStat").textContent = `${ps.length} 个项目 · ${es.length} 集`;
  $("#trashBody").innerHTML =
    (ps.length ? `<h3 class="sec">已删除的项目</h3>` + tbl(
      [{ h: "项目", k: "project" }, { h: "删除时间", k: "deleted_at", cls: "mono" },
       { h: "操作", f: (r) => `<button class="btn ghost sm" data-restore-proj="${esc(r.project)}">恢复</button>` }],
      ps, "") : "") +
    (es.length ? `<h3 class="sec">已删除的剧集</h3>` + tbl(
      [{ h: "项目", k: "project" }, { h: "剧集", k: "episode" },
       { h: "删除时间", k: "deleted_at", cls: "mono" },
       { h: "操作", f: (r) => `<button class="btn ghost sm" data-restore-ep="${esc(r.episode)}" data-project="${esc(r.project || "")}">恢复</button>` }],
      es, "") : "") ||
    `<div class="empty">回收站是空的。删除的项目 / 剧集会出现在这里，可随时恢复。</div>`;
  $$("[data-restore-proj]").forEach((b) => b.onclick = () => restoreTrash("project", { project: b.dataset.restoreProj }));
  $$("[data-restore-ep]").forEach((b) => b.onclick = () => restoreTrash("episode", { project: b.dataset.project, episode: b.dataset.restoreEp }));
}
async function restoreTrash(kind, scope) {
  const ok = await UI.confirmBox("恢复后回到原来的位置，素材一直没动过。", { title: "恢复", okText: "恢复" });
  if (!ok) return;
  const r = await post("/api/restore", Object.assign({ kind }, scope));
  if (!r.ok) { toast("恢复失败：" + (r.error || ""), "err"); return; }
  toast(r.restored || "已恢复", "ok");
  loadProjects(); loadTrash();
}

/* ================= 视图 C：工作台 ================= */
async function openEpisode(project, episode) {
  const r = await post("/api/select", { project, episode });
  if (!r.ok) { toast("打开失败：" + (r.error || ""), "err"); return; }
  S.cur = { project, episode, title: r.title };
  $("#crumb").innerHTML = `${esc(project)} / <b>${esc(episode)}</b>`;
  $("#workTitle").textContent = `${episode} · ${r.title || ""}`;
  showView("v-work");
  setGlobalNav("projects");
  renderTree();
  await loadOverview();
  await loadFlow();
  await loadPage(S.page);
}

/* ================= 制作流程（按页签分组的 8 个阶段） =================
 * 后端的 11 个「执行步骤」是流水线的原子动作，页签是人的工作区。
 * 专业做法是流程条只展示阶段、执行动作放回各页面，避免两套清单打架。
 */
let FLOW = [];
const FLOW_PHASES = [
  { name: "剧本", page: "script", stages: ["大纲"] },
  { name: "分镜", page: "storyboard", stages: ["拆镜头"] },
  { name: "角色美术", page: "cast", stages: ["角色"] },
  { name: "出图", page: "assets", stages: ["资产", "首帧"] },
  { name: "配音", page: "voice", stages: ["配音", "音轨母版"] },
  { name: "成片", page: "film", stages: ["渲染", "拼接"] },
  { name: "验收", page: "acceptance", stages: ["验收"] },
  { name: "发布", page: "delivery", stages: ["交付"] },
];
function markFlowActive() {
  $$("#flowSteps .flow-phase").forEach((b) =>
    b.classList.toggle("active", b.dataset.page === S.page));
}
async function loadFlow() {
  const d = await api("/api/stages");
  FLOW = d.status || [];
  const doneCount = FLOW.filter((x) => x.done).length;
  const nextStage = (FLOW.find((x) => !x.done) || {}).stage;
  $("#flowSteps").innerHTML = FLOW_PHASES.map((ph) => {
    const items = ph.stages.map((s) => FLOW.find((x) => x.stage === s))
      .filter(Boolean);
    const done = items.filter((x) => x.done).length;
    const total = items.length;
    const allDone = total > 0 && done === total;
    const isNext = items.some((x) => x.stage === nextStage);
    // 悬停能看到这个阶段底下具体哪几步、各自做到什么程度
    const tip = ph.name + "\n" + items.map((x) =>
      `${x.done ? "✓" : "○"} ${x.stage}：${x.evidence || (x.done ? "已完成" : "还没做")}` +
      (x.help ? "\n   " + x.help : "")
    ).join("\n") + "\n\n点这里跳到对应页签；具体执行用页内按钮或「跑下一步」。";
    return `<button class="flow-phase ${allDone ? "done" : ""} ${
      isNext && !allDone ? "next" : ""}" data-page="${esc(ph.page)}" title="${esc(tip)}">
      <span class="fp-name">${esc(ph.name)}</span>
      <span class="fp-sub">${esc(ph.stages.join(" · "))} · ${done}/${total}</span>
    </button>`;
  }).join("") + `<span class="stat">${doneCount}/${FLOW.length}</span>`;
  $$("#flowSteps .flow-phase").forEach((b) =>
    b.onclick = () => loadPage(b.dataset.page));
  markFlowActive();
}
async function runFlowNext() {
  const next = FLOW.find((x) => !x.done);
  if (!next) { toast("所有阶段均按产物判断已完成。", "info"); return; }
  if (next.stage === "交付") {
    const ok = await UI.confirmBox(
      "交付前需先在验收页通过人工审核。仍要尝试跑「交付」？");
    if (!ok) return;
  }
  await runStage(next.stage, "confirm");
}
async function runFlowAll() {
  const est = await loadEstimate();
  const ok = await UI.confirmBox(
    "会从「定妆照」一路做到「验收」，中间不重写剧本。",
    { title: "做到成片？", okText: "开始制作",
      detail: (est && est.pending
        ? `本次要渲染 <b>${est.pending}</b> 条对白，预计约 <b>${est.render_hours} 小时</b>。` +
          `<br>`
        : "") +
        "你改过的大纲、台词、镜头时长都不会被覆盖。<br>" +
        "跑到「验收」会停下来，让你看过片再决定是否交付。" });
  if (!ok) return;
  await runStage("制作成片", "work", { upto: "验收" });
}
async function loadOverview() {
  const ov = await api("/api/state");
  if (ov.error) return;
  const e = ov.engines || {}, p = e.phosphene || {}, c = e.comfyui || {};
  $("#engPhos").className = "eng " + (p.online ? "on" : "off");
  $("#engPhos").innerHTML = `<i></i>Phosphene ${p.online ? (p.running ? "渲染中" : "就绪") : "离线"}`;
  $("#engComfy").className = "eng " + (c.online ? "on" : "off");
  $("#engComfy").innerHTML = `<i></i>ComfyUI ${c.online ? "在线" : "未启动"}`;
  // 数据库挂了要显式说出来，而不是让用户以为「自己没数据」。
  const db = ov.db;
  const dbEl = $("#engDb");
  if (dbEl) {
    if (db && db.ok === false) {
      dbEl.hidden = false;
      dbEl.className = "eng off";
      dbEl.innerHTML = `<i></i>数据库异常`;
      dbEl.title = "数据库连不上，账本/任务页可能显示为空。" +
                   (db.error ? "\n" + db.error : "");
    } else {
      dbEl.hidden = true;
    }
  }
  const st = ov.stats || {};
  $("#workMeta").textContent =
    `${st.segments || 0} 段 · ${st.total_frames || 0} 帧 · ${st.seconds || 0}s · 已渲 ${st.rendered || 0}`;
}

/* ================= 参数表单 ================= */
const FORMS = {
  script: {
    // 总集数是「项目」级设定，在项目概览页统一改；
    // 放在每一集的剧本页会让人以为这一集要单独改集数。
    fields: [],
    btns: [
      { stage: "快速开始", label: "① 一键生成初稿（大纲+本集分镜+角色）", primary: true,
        tip: "不费显卡，1–3 分钟出初稿" },
      { stage: "大纲", label: "② 只生成整部剧大纲" },
      { stage: "拆镜头", label: "③ 只拆分镜" },
      { stage: "角色", label: "④ 只生成角色卡" },
    ],
    note: "第一次做就从「①」开始。集数取项目设定里的总集数，" +
          "要改总集数请回项目概览页；这几步都不占用显卡。",
  },
  storyboard: {
    fields: [],
    btns: [{ stage: "拆镜头", label: "重新拆分镜" }],
    note: "这里是 AI 拆出来的镜头表：台词、时长、角色、画面提示词都能直接改，" +
          "改完点镜头卡里的「保存本镜」。下方的执行段是这些镜头落到帧后的结果。",
  },
  film: {
    fields: [{ k: "tier", label: "渲染质量", type: "select",
               options: [["draft_3s", "草稿（快，3 秒/条）"],
                         ["draft_10s", "标准（细，10 秒/条）"]],
               value: "draft_10s",
               hint: "先用草稿跑通，满意了再换标准重跑" }],
    btns: [
      { stage: "渲染", label: "渲染对白（占显卡）", primary: true, map: { tier: "tier" } },
      { stage: "拼接", label: "合成成片" },
    ],
    note: "渲染 = 让每个镜头的画面动起来并配上口型（很慢）；拼接 = 把镜头和音轨合成一条成片。",
  },
  assets: {
    fields: [{ k: "tier", label: "出图质量", type: "select",
               options: [["draft_3s", "草稿（快）"], ["draft_10s", "标准（细）"]],
               value: "draft_3s" }],
    btns: [
      { stage: "资产", label: "生成定妆照", primary: true },
      { stage: "首帧", label: "生成场景首帧", map: { tier: "tier" } },
    ],
    note: "定妆照 = 每个角色的标准形象；场景首帧 = 每个镜头的第一画面。同一场景共用一个机位。",
  },
  voice: {
    fields: [],
    btns: [
      { stage: "配音", label: "生成配音", primary: true },
      { stage: "音轨母版", label: "合成完整音轨" },
    ],
    note: "按角色卡把每句台词念成音频，再拼成一条完整音轨。",
  },
  characters: {
    fields: [],
    btns: [{ stage: "角色", label: "生成 / 刷新角色卡", primary: true }],
    note: "角色名来自分镜；外形、性格、情绪由 AI 生成，定妆照会自动回填到这里。",
  },
  art: {
    fields: [],
    btns: [],
    note: "场景卡随「角色」阶段一起刷新，不需要单独运行。",
  },
  acceptance: {
    fields: [],
    btns: [{ stage: "验收", label: "自动验收", primary: true }],
    note: "脚本读数是辅助，成片放行仍以人眼逐条看片为准。",
  },
  delivery: {
    fields: [{ k: "out_name", label: "成片文件名（留空用默认）", type: "text", value: "" }],
    btns: [{ stage: "交付", label: "登记交付", primary: true }],
  },
};

function fieldHTML(x) {
  const hint = x.hint ? `<small class="fld-hint">${esc(x.hint)}</small>` : "";
  if (x.type === "select") {
    // 选项可以是 "值" 或 ["值", "给人看的名字"]
    const opts = x.options.map((o) => {
      const v = Array.isArray(o) ? o[0] : o;
      const t = Array.isArray(o) ? o[1] : o;
      return `<option value="${esc(v)}"${v === x.value ? " selected" : ""}>${esc(t)}</option>`;
    }).join("");
    return `<label class="fld"><span>${esc(x.label)}</span>
      <select data-f="${esc(x.k)}">${opts}</select>${hint}</label>`;
  }
  if (x.type === "readonly") {
    return `<label class="fld"><span>${esc(x.label)}</span><input data-f="${esc(x.k)}" value="${esc(x.value || "")}" readonly>${hint}</label>`;
  }
  return `<label class="fld"><span>${esc(x.label)}</span>
    <input data-f="${esc(x.k)}" type="${x.type || "text"}" value="${esc(x.value ?? "")}" placeholder="${esc(x.ph || "")}">${hint}</label>`;
}
function renderForm(page) {
  const host = $("#form-" + page);
  if (!host) return;
  const f = FORMS[page];
  if (!f) { host.innerHTML = ""; return; }
  host.innerHTML = `<div class="pf-row">
      ${(f.fields || []).map(fieldHTML).join("")}
      <div class="spacer"></div>
      ${(f.btns || []).map((b) => `<button class="btn ${b.primary ? "primary" : "ghost"}"
        data-stage="${esc(b.stage)}" title="${esc(b.tip || ("执行「" + b.stage + "」"))}">${esc(b.label)}</button>`).join("")}
    </div>${f.note ? `<div class="note">${esc(f.note)}</div>` : ""}`;
  host.querySelectorAll("button[data-stage]").forEach((btn) => {
    btn.onclick = () => runStage(btn.dataset.stage, page, null, btn);
  });
}
function formValues(page) {
  const host = $("#form-" + page), out = {};
  if (!host) return out;
  host.querySelectorAll("[data-f]").forEach((el) => { out[el.dataset.f] = el.value; });
  return out;
}
/* 需要花 GPU 的阶段：点之前必须先说清楚要花多久 */
const HEAVY_STAGES = {
  "渲染": "每条对白约 15 分钟，会占用显卡（GPU）",
  "首帧": "每张首帧约 15 分钟，会占用显卡（GPU）",
  "资产": "每张定妆照约 15 分钟，会占用显卡（GPU）",
  "全流程": "会依次执行所有阶段，包含耗时很长的渲染",
};

async function loadEstimate() {
  const d = await api("/api/estimate");
  return d && !d.error ? d : null;
}

async function runStage(stage, page, extra, btn) {
  // 昂贵动作先给预估，用户点确认后才真的提交。
  // 之前渲染按钮一点就开跑，烧掉几小时 GPU 才发现参数选错。
  if (HEAVY_STAGES[stage]) {
    const est = await loadEstimate();
    const detail = [];
    if (stage === "渲染" && est) {
      if (est.pending > 0) {
        detail.push(`本次要渲 <b>${est.pending}</b> 条对白，预计 <b>${est.render_hours} 小时</b>。`);
      } else {
        detail.push("所有对白都已渲过，本次会直接跳过。");
      }
    }
    if (stage === "首帧" && est && est.stills_pending > 0) {
      detail.push(`本次要出 <b>${est.stills_pending}</b> 张首帧，预计 <b>${
        Math.round(est.stills_pending * est.per_shot_minutes / 60 * 10) / 10} 小时</b>。`);
    }
    detail.push(HEAVY_STAGES[stage]);
    const ok = await UI.confirmBox(
      `确定要执行「${stage}」吗？`, { title: "这一步要花时间", okText: "开始" ,
        detail: detail.join("<br>") });
    if (!ok) return;
  }
  const f = FORMS[page] || {}, vals = formValues(page);
  const params = Object.assign({}, extra || {});
  (f.btns || []).forEach((b) => {
    if (b.stage !== stage) return;
    Object.entries(b.map || {}).forEach(([pk, fk]) => {
      if (vals[fk] !== "" && vals[fk] != null) params[pk] = vals[fk];
    });
  });
  if (btn && UI.isBusy(btn)) return;
  if (btn) UI.busy(btn, true);
  let r;
  try {
    r = await post("/api/stage",
      { stage, project: S.cur.project, episode: S.cur.episode, params });
  } finally {
    if (btn) UI.busy(btn, false);
  }
  if (!r.ok) {
    toast(r.error || r.msg || "启动失败", "err");
    return;
  }
  openDrawer(`执行 ${stage}`);
  pollAction();
}
$("#jobPill").onclick = () => { showActionDrawer(); };

/* ================= 日志抽屉 ================= */
function openDrawer(t) {
  $("#drawerTitle").textContent = t;
  $("#drawerLog").textContent = "启动中…";
  $("#drawer").classList.add("open");
}
function closeDrawer() {
  $("#drawer").classList.remove("open");
  if (pollTimer) { clearInterval(pollTimer); pollTimer = null; }
}

/** 打开抽屉并立刻灌入当前任务状态（不发这个请求，抽屉就一直是空白）。 */
async function showActionDrawer() {
  $("#drawerLog").textContent = "读取中…";
  $("#drawer").classList.add("open");
  const s = await api("/api/action");
  if (!s || s.running === undefined) {
    $("#drawerTitle").textContent = "任务状态不可用";
    $("#drawerLog").textContent = "无法读取任务状态，请稍后重试。";
    return;
  }
  if (s.running) {
    $("#drawerTitle").textContent = `执行中：${s.action || "任务"}（${s.started || ""}）`;
    $("#drawerLog").textContent = (s.log || []).join("\n") || "已启动，等待输出…";
    pollAction();
    return;
  }
  // 没在跑：把最近一次的结果显示出来，而不是留一片空白
  if (s.action) {
    $("#drawerTitle").textContent =
      `最近一次：${s.action}（${s.rc === 0 ? "成功" : "失败 rc=" + s.rc}）`;
    $("#drawerLog").textContent = (s.log || []).join("\n") || "这次没有输出。";
  } else {
    $("#drawerTitle").textContent = "当前没有任务在跑";
    $("#drawerLog").textContent = "点任意「生成 / 渲染」按钮后，这里会实时显示进度。";
  }
}
function pollAction() {
  if (pollTimer) clearInterval(pollTimer);
  pollTimer = setInterval(async () => {
    const s = await api("/api/action");
    updateJobPill(s);
    $("#drawerTitle").textContent = s.running
      ? `执行中 ${s.action}（${s.started}）` : `执行结束 ${s.action} rc=${s.rc}`;
    $("#drawerLog").textContent = (s.log || []).join("\n") || "…";
    $("#drawerLog").scrollTop = $("#drawerLog").scrollHeight;
    if (!s.running) {
      clearInterval(pollTimer); pollTimer = null;
      loadPage(S.page); loadOverview(); loadProjects(); loadFlow();
      // 项目页发起的整部剧生成：结束后刷新分集列表与大纲
      if (S.cur.project && !S.cur.episode
          && $("#v-project") && $("#v-project").classList.contains("active")) {
        openProject(S.cur.project);
      }
    }
  }, 1500);
}

/* 顶部任务胶囊：长任务（渲染十几分钟）进行中，用户随时能看到「还在跑」，
 * 不用一直开着日志抽屉。之前没有这个，用户只能盯着抽屉里一行日志。
 */
function updateJobPill(s) {
  const pill = $("#jobPill");
  if (!pill) return;
  if (s && s.running) {
    pill.classList.add("on");
    $("#jobPillText").textContent = `${s.action || "任务"} · 进行中`;
    pill.title = "点开看实时日志";
  } else {
    pill.classList.remove("on");
  }
}

/* ================= 页面调度 ================= */
/* ================= 页面调度 ================= */
/** 全局导航：项目 / 任务 / 工作流 / 回收站（不归属某一集）。 */
function setGlobalNav(g) {
  $$("#navg .ng").forEach((b) => b.classList.toggle("active", b.dataset.g === g));
  const scope = $("#navgScope");
  if (scope) {
    scope.textContent = S.cur.project
      ? `当前：${S.cur.project}${S.cur.episode ? " / " + S.cur.episode : ""}`
      : "未选项目";
  }
}
function showGlobal(g) {
  setGlobalNav(g);
  if (g === "projects") { $("#crumb").textContent = "全部项目"; showView("v-projects"); loadProjects(); return; }
  if (g === "jobs") { showView("v-jobs"); return loadJobsTab(); }
  if (g === "comfy") { showView("v-comfy"); return loadComfy(); }
  if (g === "trash") { showView("v-trash"); return loadTrash(); }
}
$("#navg").addEventListener("click", (e) => {
  const b = e.target.closest(".ng"); if (!b) return;
  showGlobal(b.dataset.g);
});
$("#jobsScope").onchange = loadJobsTab;
$("#jobsTabs").addEventListener("click", (e) => {
  const b = e.target.closest(".sn"); if (!b) return;
  S.jobsTab = b.dataset.j;
  loadJobsTab();
});
$("#btnTrashReload").onclick = loadTrash;
$("#btnEpProjJobs").onclick = () => { $("#jobsScope").value = "project"; showGlobal("jobs"); };
$("#btnEpProjWf").onclick = () => showGlobal("comfy");
$("#btnWorkJobs").onclick = () => { $("#jobsScope").value = "episode"; showGlobal("jobs"); };
$("#btnWorkWf").onclick = () => showGlobal("comfy");
$("#btnDeleteProject").onclick = () => { if (S.cur.project) deleteProject(S.cur.project); };
$("#btnDeleteEpisode").onclick = () => {
  if (S.cur.project && S.cur.episode) deleteEpisode(S.cur.project, S.cur.episode);
};

const PAGE_STAGE = {
  script: "大纲", storyboard: "拆镜头", cast: "角色", assets: "资产",
  voice: "配音", film: "渲染", acceptance: "验收", delivery: "交付",
};
function renderHint(p) {
  const box = $("#pageHint"); if (!box) return;
  const st = PAGE_STAGE[p];
  if (!st || !FLOW.length) { box.innerHTML = ""; return; }
  const cur = FLOW.find((x) => x.stage === st);
  const next = FLOW.find((x) => !x.done);
  box.innerHTML = `<b>${esc(st)}</b>：${cur && cur.done ? "按产物判断已完成" : "尚未完成"}
    （${esc((cur && cur.evidence) || "")}）　
    ${next ? `<span class="hint-next">下一步 → ${esc(next.stage)}</span>` : `<span class="hint-next">全部阶段已有产物，进入验收放行</span>`}`;
}
async function loadPage(p) {
  if (!PAGE_STAGE.hasOwnProperty(p) && p !== "ledger") p = "script";
  S.page = p;
  $$(".n1").forEach((b) => b.classList.toggle("active", b.dataset.p === p));
  $$(".page").forEach((s) => s.classList.toggle("active", s.id === "p-" + p));
  markFlowActive();
  renderHint(p);
  if (p === "script") return loadScript();
  if (p === "storyboard") return loadStoryboard();
  if (p === "cast") return loadCast();
  if (p === "assets") return loadAssets();
  if (p === "voice") return loadVoice();
  if (p === "film") return loadFilm();
  if (p === "acceptance") return loadAcceptance();
  if (p === "delivery") return loadDelivery();
  if (p === "ledger") return loadLedger(S.ledgerTab);
}

/* ================= 剧本页 ================= */
async function loadScript() {
  renderForm("script");
  const d = await api("/api/script");
  if (d.error) { $("#scriptBody").innerHTML = `<div class="empty">${esc(d.error)}</div>`; return; }
  const ep = d.episode || {}, sp = d.spec || {};
  $("#outlineBox").innerHTML = `<div class="kv">
    <span>集名</span><b>${esc(ep.id || S.cur.episode || "")}</b>
    <span>标题</span><b>${esc(ep.title || "—")}</b>
    <span>平台</span><b>${esc(ep.platform || "—")}</b>
    <span>总集数</span><b>${esc(ep.total_episodes ?? "—")}</b>
    <span>3 秒钩子</span><b>${esc(ep.hook_3s || sp.hook_3s || "—")}</b>
    <span>结尾悬念</span><b>${esc(ep.cliffhanger || sp.cliffhanger || "—")}</b>
    <span>规格</span><b>${sp.width || "?"}×${sp.height || "?"} · ${sp.fps || "?"}fps</b>
  </div>`;
  $("#outlineEdit").innerHTML = `
    <label class="fld wide"><span>标题</span><input id="edTitle" value="${esc(ep.title || "")}"></label>
    <label class="fld wide"><span>梗概</span><textarea id="edSyn" rows="3">${esc(ep.synopsis || "")}</textarea></label>
    <div class="pf-row">
      <label class="fld"><span>3 秒钩子</span><input id="edHook" value="${esc(ep.hook_3s || "")}"></label>
      <label class="fld"><span>结尾悬念</span><input id="edCliff" value="${esc(ep.cliffhanger || "")}"></label>
      <label class="fld"><span>目标时长(秒)</span><input id="edSec" type="number" value="${esc(sp.duration_sec || 60)}"></label>
      <div class="spacer"></div>
      <button class="btn primary" id="btnSaveEp">保存</button>
    </div>`;
  $("#btnSaveEp").onclick = async (e) => {
    if (UI.isBusy(e.currentTarget)) return;
    UI.busy(e.currentTarget, true);
    let r;
    try {
      r = await post("/api/episode/edit", {
        title: $("#edTitle").value, synopsis: $("#edSyn").value,
        hook_3s: $("#edHook").value, cliffhanger: $("#edCliff").value,
        target_seconds: parseFloat($("#edSec").value || 0),
      });
    } finally { UI.busy(e.currentTarget, false); }
    if (r.ok) { toast("已保存：" + (r.saved || ""), "ok"); loadScript(); }
    else toast("保存失败：" + (r.error || ""), "err");
  };

  const acts = d.acts || [];
  $("#scriptBody").innerHTML = acts.length ? acts.map((a) => {
    const rows = a.segments || a.shots || a.rows || [];
    return `<div class="panel"><h3>${esc(a.title || a.name || "")}
      ${a.meta ? `<span class="note">${esc(a.meta)}</span>` : ""}</h3>
      ${tbl([
        { h: "镜", f: (r) => esc(r.id || r.key || r.shot || "—") },
        { h: "类型", f: (r) => esc(r.kind || r.type || "—") },
        { h: "台词 / 动作", f: (r) => r.kind === "台词" && r.seg
            ? `<input class="line-edit" data-seg="${esc(r.seg)}" value="${esc(r.text || "")}" style="width:100%;min-width:200px">`
            : esc(r.text || r.content || "—") },
        { h: "秒", f: (r) => esc(r.sec ?? r.seconds ?? "—") },
        { h: "定向", f: (r) => (r.kind === "台词" && r.skey)
            ? `<button class="btn ghost sm" data-line-save="${esc(r.seg)}">保存台词</button>
               <button class="btn ghost sm" data-rerun="${esc(r.skey)}" title="只重配+重渲这一句">只重做这句</button>`
            : "—" },
      ], rows, "本幕暂无镜头")}</div>`;
  }).join("") : `<div class="empty">还没有镜头。先点「生成分镜」。</div>`;
  bindScriptLineOps();
  renderNeighbors(d.neighbors);
}
function renderNeighbors(nb) {
  const box = $("#epNeighbors"); if (!box) return;
  nb = nb || {};
  const item = (label, e) => e
    ? `<span>${label}</span><b>${esc(e.code + " · " + (e.title || ""))}</b>
       <span>剧情</span><b class="dim">${esc((e.synopsis || "—").slice(0, 160))}</b>`
    : `<span>${label}</span><b class="dim">无（本集是${label === "上一集" ? "开头" : "结尾"}）</b>`;
  if (!nb.prev && !nb.next) { box.innerHTML = `<div class="empty">本项目只有这一集</div>`; return; }
  box.innerHTML = `<div class="kv">${item("上一集", nb.prev)}${item("下一集", nb.next)}</div>`;
}
async function bindScriptLineOps() {
  $$("button[data-line-save]").forEach((b) => b.onclick = async () => {
    const seg = b.dataset.lineSave;
    const inp = document.querySelector(`input.line-edit[data-seg="${seg}"]`);
    const r = await post("/api/line/edit", { seg, text: inp.value });
    if (r.ok) {
      toast("台词已保存。这句的配音和画面已标记待重做 —— " +
            "点「只重做这句」，再跑配音和渲染。", "ok", 5000);
    } else toast("失败：" + (r.error || ""), "err");
  });
  $$("button[data-rerun]").forEach((b) => b.onclick = async () => {
    const key = b.dataset.rerun;
    const ok = await UI.confirmBox(
      `只重做镜 ${key}？`,
      { title: "重做这一句", okText: "重做",
        detail: "会清掉这句的配音与渲染完成状态，随后需要跑「配音」「渲染」补回来。" });
    if (!ok) return;
    const r = await post("/api/shot/rerun", { key, parts: ["voice", "render"] });
    if (r.ok) {
      toast(`已标记镜 ${key} 待重做：${(r.cleared || []).join("、")}`, "ok");
      loadScript();
    } else toast("失败：" + (r.error || ""), "err");
  });
}

/* ================= 分镜页 ================= */
async function loadEstimateStrip() {
  const host = $("#sbEstimate");
  if (!host) return;
  const e = await loadEstimate();
  if (!e) { host.innerHTML = ""; return; }
  if (!e.pending && !e.stills_pending) {
    host.innerHTML = `<span class="est-ok">✓ 这一集画面和配音都做完了（${e.dialogue} 条对白，${e.seconds} 秒）</span>`;
    return;
  }
  const parts = [];
  if (e.stills_pending)
    parts.push(`首帧 <b>${e.stills_pending}</b> 张 ≈ <b>${Math.round(e.stills_pending * e.per_shot_minutes / 60 * 10) / 10}h</b>`);
  if (e.pending)
    parts.push(`渲染 <b>${e.pending}</b> 条 ≈ <b>${e.render_hours}h</b>`);
  host.innerHTML = `<div class="est-warn">
    <i>⏱</i><span>还要做：${parts.join("　·　")}</span>
    <span class="dim">（按每条约 ${e.per_shot_minutes} 分钟估算，不影响其他操作）</span></div>`;
}

async function loadStoryboard() {
  renderForm("storyboard");
  // api() 会自动带 project/episode（ctxQS）——服务端靠它定位到具体一集，
  // 否则只能猜项目，EP01/EP02 会串到别集的镜。
  const d = await api("/api/storyboard");
  if (d.error) { $("#sbGrid").innerHTML = `<div class="empty">${esc(d.error)}</div>`; return; }
  const pr = d.progress || {};
  $("#sbProg").innerHTML = Object.entries(pr).map(([k, v]) =>
    `<span class="ps-item"><i class="ps-dot ${String(v).includes("/") && !String(v).startsWith("0/") ? "ok" : ""}"></i>${esc(k)} <b>${esc(v)}</b></span>`).join("");
  const cards = d.cards || [];
  $("#sbGrid").innerHTML = cards.length ? cards.map((c) => `
    <div class="scard" data-sid="${esc(c.id || "")}">
      <div class="scard-top"><span class="sidx">${esc(c.shot_key || c.id || "")}</span>
        <span class="badge ${c.state === "done" ? "ok" : ""}">${esc(c.state || "")}</span></div>
      <div class="stype">${esc(c.src || "")}</div>
      ${c.cover ? `<div class="scover"><img loading="lazy" src="${esc(c.cover)}" alt=""></div>` : ""}
      <div class="stext">${esc((c.content || c.text || "").slice(0, 90) || "（无台词）")}</div>
      <div class="smeta">${esc(c.frames ?? "—")}f · ${esc(c.sec ?? "—")}s
        ${c.character_id ? " · " + esc(c.character_id) : ""}
        ${c.shot_key ? " · 可编辑" : " · 无对应镜"}</div>
      <div class="shot-edit">
        <div class="sedit-tip">${c.shot_key
          ? "编辑「" + esc(c.shot_key) + "」号镜，保存写回 episode.json"
          : "本段来自镜头表，episode.json 里没有对应镜，暂不能编辑"}</div>
        <label class="fld wide"><span>台词</span>
          <textarea rows="2" data-se="text">${esc(c.content || "")}</textarea></label>
        <div class="pf-row">
          <label class="fld"><span>时长(秒)</span>
            <input type="number" step="0.1" data-se="duration_sec" value="${esc(c.sec ?? "")}"></label>
          <label class="fld"><span>角色</span>
            <input data-se="character_id" value="${esc(c.character_id || "")}"></label>
          <label class="fld"><span>情绪</span>
            <input data-se="emotion" value="${esc(c.emotion || "")}"></label>
        </div>
        <label class="fld wide"><span>画面提示词（渲染用）</span>
          <textarea rows="2" data-se="prompt">${esc(c.prompt || "")}</textarea></label>
        <div class="pf-row">
          <div class="spacer"></div>
          <button class="btn ghost" data-shot-save>保存本镜</button>
          <span class="stat" data-shot-msg></span>
        </div>
      </div>
    </div>`).join("") : `<div class="empty">还没有分镜。先点「生成分镜」。</div>`;

  $$("#sbGrid .scard").forEach((card) => {
    // 点卡片空白处展开/收起编辑区（点按钮不触发展开）
    card.addEventListener("click", (e) => {
      if (e.target.closest("button") || e.target.closest("input")
          || e.target.closest("textarea") || e.target.closest("select")) return;
      card.classList.toggle("open");
    });
    const btn = card.querySelector("[data-shot-save]");
    const msg = card.querySelector("[data-shot-msg]");
    const sid = card.dataset.sid;
    btn.onclick = async () => {
      const card0 = cards.find((c) => c.id === sid);
      const key = card0 && card0.shot_key;
      if (!key) { msg.textContent = "这一段没有对应的镜（可能来自镜头表而非 episode.json）"; return; }
      const body = { key };
      card.querySelectorAll("[data-se]").forEach((el) => {
        const f = el.dataset.se;
        body[f] = f === "duration_sec" ? parseFloat(el.value || 0) : el.value;
      });
      msg.textContent = "保存中…";
      const r = await post("/api/shot/edit", body);
      msg.textContent = r.ok ? "已保存 ✓" : ("失败：" + (r.error || ""));
      if (r.ok) {
        // 只更新这一卡的摘要，不整页重载（否则提示和编辑中的输入都会被冲掉）
        const c0 = card0 || {};
        const tEl = card.querySelector("[data-se=text]");
        const stEl = card.querySelector(".stext");
        if (tEl && stEl) stEl.textContent = (tEl.value || "").slice(0, 90) || "（无台词）";
        const secEl = card.querySelector("[data-se=duration_sec]");
        const metaEl = card.querySelector(".smeta");
        if (secEl && metaEl) {
          const f2 = (c0.frames || 0), sv = parseFloat(secEl.value || 0);
          metaEl.textContent = `${f2}f · ${sv}s` + (c0.character_id ? " · " + c0.character_id : "");
        }
      }
    };
  });
  await loadSegments();
}

/* ================= 出图页 ================= */
async function loadAssets() {
  renderForm("assets");
  const d = await api("/api/assets");
  const st = d.stills || [], wv = d.wavs || [];
  $("#stillStat").textContent = `${st.length} 张`;
  $("#wavStat").textContent = `${wv.length} 条`;
  $("#stillGrid").innerHTML = st.length ? st.map((s) => `
    <div class="icard"><img src="${s.url || ""}" loading="lazy" alt="${esc(s.file)}">
      <div class="iname">${esc(s.file)}</div>
      <div class="imeta">${kb(s.size || 0)} · ${esc((s.used_by || []).join(",") || "未挂段")}</div>
    </div>`).join("") : `<div class="empty">还没有静帧。点「生成定妆照」或「生成场景首帧」。</div>`;
  $("#wavTable").innerHTML = tbl([
    { h: "试听", f: (r) => audioPlayer(r.url, r.file) },
    { h: "文件", k: "file" }, { h: "大小", f: (r) => kb(r.size || 0) },
    { h: "md5", f: (r) => `<span class="mono">${esc((r.md5 || "").slice(0, 12))}</span>` },
    { h: "存在", f: (r) => r.exists ? "✓" : "✗" },
    { h: "归属", f: (r) => esc((r.used_by || []).join(",") || "—") },
  ], wv, "还没有音频资产");
  bindWaves();
}

/* ================= 段落页 ================= */
async function loadSegments() {
  const d = await api("/api/segments");
  const segs = d.segments || [], total = d.total_frames || 1;
  S._segs = segs;
  const done = segs.filter((s) => s._state === "done").length;
  const todo = segs.filter((s) => s._state === "todo").length;
  $("#segStat").textContent = `${segs.length} 段 / ${total} 帧 · 已渲 ${done} · 待渲 ${todo}`;
  $("#tl").innerHTML = `<div class="tl-bar">${segs.map((s) => {
    const w = Math.max(0.4, (s.frames || 0) / total * 100);
    const cls = s._state === "done" ? "done" : (s._state === "todo" ? "todo" : "static");
    return `<i class="tl-seg ${cls}" style="width:${w}%" title="${esc((s.id || "") + " " + (s.content || ""))}"></i>`;
  }).join("")}</div>`;
  $("#tlLegend").innerHTML = `<span><i class="tl-seg done"></i>已渲</span>
    <span><i class="tl-seg todo"></i>待渲</span><span><i class="tl-seg static"></i>静帧</span>`;
  $("#segBody").innerHTML = tbl([
    { h: "ID", k: "id" }, { h: "镜", k: "shot" }, { h: "类型", k: "src" },
    { h: "内容", f: (r) => esc((r.content || "").slice(0, 40)) },
    { h: "帧", f: (r) => `<input class="seg-frames" type="number" min="1" value="${r.frames}" data-id="${esc(r.id)}" style="width:64px">` },
    { h: "秒", f: (r) => esc(r._sec ?? "—") },
    { h: "区间", f: (r) => esc(`${r.start_frame}–${r.end_frame}`) },
    { h: "状态", f: (r) => `<span class="badge ${r._state === "done" ? "ok" : ""}">${esc(r._state || "")}</span>` },
    { h: "剪辑", f: (r) => `<div class="seg-ops">
        <button class="btn ghost sm" data-op="up" data-id="${esc(r.id)}" title="上移">↑</button>
        <button class="btn ghost sm" data-op="down" data-id="${esc(r.id)}" title="下移">↓</button>
        <button class="btn ghost sm" data-op="split" data-id="${esc(r.id)}" title="从中间切开">切</button>
        <button class="btn ghost sm" data-op="delete" data-id="${esc(r.id)}" title="删除">✕</button>
      </div>` },
  ], segs, "还没有执行段");
  bindSegOps();
}

async function segEdit(op, id, params, msg) {
  const r = await post("/api/timeline/edit", Object.assign({ op, id }, params || {}));
  if (!r.ok) { toast("剪辑失败：" + (r.error || ""), "err"); return; }
  $("#segStat").textContent = `已保存 · ${r.segments} 段 / ${r.total_frames} 帧`;
  await loadSegments();
}
function bindSegOps() {
  $$(".seg-frames").forEach((inp) => {
    inp.onchange = () => {
      const fr = parseInt(inp.value, 10);
      if (fr >= 1) segEdit("resize", inp.dataset.id, { frames: fr });
    };
  });
  $$(".seg-ops button").forEach((b) => {
    b.onclick = async () => {
      const id = b.dataset.id, op = b.dataset.op;
      if (op === "delete") {
        const ok = await UI.confirmBox(
          `确定删除段 ${id} 吗？`,
          { title: "删除段落", okText: "删除", danger: true,
            detail: "删除后这一段的画面和声音会从成片里消失。<br>旧版本会留在备份目录里，可以用「回退」找回。" });
        if (!ok) return;
      }
      const segs = S._segs || [];
      if (op === "up" || op === "down") {
        const i = segs.findIndex((s) => s.id === id);
        const j = op === "up" ? i - 1 : i + 1;
        if (j < 0 || j >= segs.length) return;
        segEdit("move", id, { to: segs[j].id });
      } else if (op === "split") {
        const seg = segs.find((s) => s.id === id);
        segEdit("split", id, { at_frame: Math.floor((seg.frames || 2) / 2) });
      } else if (op === "delete") {
        segEdit("delete", id, {});
      }
    };
  });
}

/* ================= 配音页 ================= */
async function loadVoice() {
  renderForm("voice");
  const [d, a] = await Promise.all([api("/api/voice"), api("/api/assets")]);
  const te = d.tts_engine || {}, am = d.audio_master || {}, c = d.counts || {};
  $("#ttsBox").innerHTML = `<span>引擎</span><b>${esc(te.name || "—")}</b>
    <span>在线</span><b class="${te.online ? "ok" : "bad"}">${te.online ? "是" : "否"}</b>
    <span>地址</span><b>${esc(te.api || "—")}</b>
    <span>能力</span><b>${esc((te.can_do || []).join("，") || "—")}</b>
    <span>限制</span><b>${esc((te.limits || []).join("，") || "—")}</b>`;
  $("#masterBox").innerHTML = am.file
    ? `<span>文件</span><b>${esc(am.file)}</b><span>时长</span><b>${esc(am.seconds ?? "—")}s</b>
       <span>帧数</span><b>${esc(am.frames ?? "—")}</b>
       <span>最大偏移</span><b>${esc(am.max_offset_ms ?? "—")}ms</b>`
    : `<span>状态</span><b>还没有音轨母版</b>`;
  const rows = (d.rows && d.rows.length) ? d.rows : (a.wavs || []);
  $("#voiceBox").innerHTML = tbl([
    { h: "试听", f: (r) => audioPlayer(r.url, r.file) },
    { h: "台词", f: (r) => esc((r.line || "").slice(0, 40)) },
    { h: "文件", k: "file" },
    { h: "时长", f: (r) => esc(r.sec ?? "—") },
    { h: "md5", f: (r) => `<span class="mono">${esc((r.md5 || "").slice(0, 12))}</span>${r.md5_ok === false ? ' <span class="badge">不符</span>' : ""}` },
    { h: "状态", f: (r) => (r.exists === false ? "缺文件" : "在") },
  ], rows, "还没有配音文件。点「生成配音」。");
  bindWaves();
}

/* ================= 成片页（渲染 + 拼接） ================= */
async function loadFilm() {
  renderForm("film");
  await loadEstimateStrip();
  const d = await api("/api/render");
  const c = d.counts || {}, q = d.queue || {}, g = d.engines || {};
  const ph = g.phosphene || {};
  $("#filmBox").innerHTML = `<div class="kv">
    <span>引擎</span><b class="${ph.online ? "ok" : "bad"}">${ph.online ? "Phosphene 就绪" : "Phosphene 离线"}</b>
    <span>进度</span><b>已渲 ${c.done || 0} 段 · 待渲 ${c.todo || 0} 段 · 静帧 ${c.static || 0} 段</b>
    <span>队列</span><b>运行 ${esc(q.running ?? "—")} · 排队 ${esc(q.queue_len ?? "—")}</b>
    <span>当前任务</span><b>${esc(q.current_job || "—")}</b>
  </div>`;
  $("#filmJobs").innerHTML = tbl([
    { h: "段", k: "id" }, { h: "镜", k: "shot" }, { h: "类型", k: "src" },
    { h: "内容", f: (r) => esc((r.content || "").slice(0, 60)) },
    { h: "秒", f: (r) => esc(((r.frames || 0) / 24).toFixed(2)) },
    { h: "首帧", f: (r) => esc(r.first_frame || "—") },
  ], (d.todo_segments || []).slice(0, 200), "没有待渲染的段，全部已完成");
}

/* ================= 角色美术页（可手动调整） ================= */
async function loadCast() {
  renderForm("characters");
  const d = await api("/api/assets");
  const chars = d.characters || [], scenes = d.scenes || [];
  $("#charBox").innerHTML = chars.length ? `<div class="panel"><h3>角色卡
      <span class="note">（AI 生成的内容都可以直接改，改完点「保存」）</span></h3><table>
    <thead><tr><th>参考图</th><th>ID</th><th>名称</th><th>外形 / 服装</th><th>性格</th><th>音色</th><th></th></tr></thead>
    <tbody>${chars.map((c) => {
      const id = c.id || c.name || "";
      return `<tr data-char="${esc(id)}">
      <td>${c.reference_image
        ? `<img class="char-thumb" src="/media/still/${encodeURIComponent(c.reference_image.split("/").pop())}" loading="lazy">`
        : "<span class=\"mono\">未出图</span>"}</td>
      <td class="mono">${esc(id)}</td>
      <td><input class="cell-in" data-k="name" data-ai="character" value="${esc(c.name || "")}"></td>
      <td><input class="cell-in" data-k="appearance" value="${esc(c.appearance || "")}"></td>
      <td><input class="cell-in" data-k="personality" value="${esc(c.personality || "")}"></td>
      <td><input class="cell-in" data-k="voice_id" data-ai="off" value="${esc(c.voice_id || "")}"></td>
      <td><button class="btn ghost sm" data-save-char>保存</button>
        <span class="stat" data-msg></span></td>
    </tr>`;
    }).join("")}</tbody></table></div>`
    : `<div class="empty">还没有角色卡。点上方「生成 / 刷新角色卡」。</div>`;
  $("#artBox").innerHTML = scenes.length ? `<div class="panel"><h3>场景卡
      <span class="note">（提示词可直接改，改完点「保存」）</span></h3><table>
    <thead><tr><th>ID</th><th>场景</th><th>提示词</th><th></th></tr></thead>
    <tbody>${scenes.map((s) => {
      const id = s.id || s.name || "";
      return `<tr data-scene="${esc(id)}">
      <td class="mono">${esc(id)}</td>
      <td><input class="cell-in" data-k="name" value="${esc(s.name || s.title || "")}"></td>
      <td><input class="cell-in" data-k="prompt" data-ai="prompt" value="${esc(s.prompt || s.description || "")}"></td>
      <td><button class="btn ghost sm" data-save-scene>保存</button>
        <span class="stat" data-msg></span></td>
    </tr>`;
    }).join("")}</tbody></table></div>`
    : `<div class="empty">还没有场景卡。跑「角色」阶段会一并生成。</div>`;

  $$("#charBox [data-save-char]").forEach((b) => b.onclick = async () => {
    const tr = b.closest("tr"), fields = {};
    tr.querySelectorAll("[data-k]").forEach((i) => { fields[i.dataset.k] = i.value; });
    const r = await post("/api/assets/edit",
      { kind: "character", id: tr.dataset.char, fields });
    tr.querySelector("[data-msg]").textContent = r.ok ? "已保存 ✓" : "失败：" + (r.error || "");
  });
  $$("#artBox [data-save-scene]").forEach((b) => b.onclick = async () => {
    const tr = b.closest("tr"), fields = {};
    tr.querySelectorAll("[data-k]").forEach((i) => { fields[i.dataset.k] = i.value; });
    const r = await post("/api/assets/edit",
      { kind: "scene", id: tr.dataset.scene, fields });
    tr.querySelector("[data-msg]").textContent = r.ok ? "已保存 ✓" : "失败：" + (r.error || "");
  });
  renderForm("art");
}

/* ================= 工作流页（ComfyUI） ================= */
async function loadComfy() {
  renderForm("comfy");
  const st = await api("/api/comfy/status");
  S.comfy = st;
  const bu = comfyIframeUrl();
  if (bu) $("#btnComfyOpen").href = bu;
  $("#comfyStat").textContent = st.online
    ? `在线 · ${st.version || ""}` : "离线";
  if (!st.online) {
    $("#comfyEng").innerHTML = `<span>状态</span><b class="bad">离线</b>
      <span>地址</span><b>${esc(st.api || "")}</b>
      <span>错误</span><b>${esc(st.error || "")}</b>`;
  } else {
    const dv = (st.devices || [])[0] || {};
    $("#comfyEng").innerHTML = `<span>状态</span><b class="ok">在线</b>
      <span>版本</span><b>${esc(st.version || "—")}</b>
      <span>设备</span><b>${esc(dv.name || "—")} ${esc(dv.type || "")}</b>
      <span>显存</span><b>${esc(dv.vram_free_mb ?? "—")} / ${esc(dv.vram_total_mb ?? "—")} MB</b>
      <span>队列</span><b>运行 ${st.queue.running} · 排队 ${st.queue.pending}</b>
      <span>地址</span><b>${esc(st.api || "")}</b>`;
  }
  const w = await api("/api/comfy/workflows");
  const list = w.workflows || [];
  $("#wfList").innerHTML = list.length ? list.map((x) => `
    <div class="wfitem${S.wfName === x.name ? " active" : ""}" data-wf="${esc(x.name)}">
      <div class="wfname">${esc(x.title)}${x.enabled ? "" : ` <span class="badge">未启用</span>`}</div>
      <div class="wfnote">${esc((x.note || "").slice(0, 90))}</div>
      <div class="wfmeta">${x.nodes} 节点 · ${esc(x.stage || "—")}</div>
    </div>`).join("") : `<div class="empty">${esc(w.dir || "")} 下没有工作流 JSON</div>`;
  $$("#wfList .wfitem").forEach((el) => el.onclick = () => openWorkflow(el.dataset.wf));
  renderComfyHist(st.history || []);
  if (S.wfName && list.some((x) => x.name === S.wfName)) openWorkflow(S.wfName);
}
/* ---------- ComfyUI 嵌入 ---------- */
function comfyIframeUrl() {
  // 浏览器要能直连的地址（不是容器里的 host.docker.internal）
  return (S.comfy && S.comfy.browser_url) || "";
}
async function toggleEmbed(force) {
  const box = $("#comfyEmbedBox");
  const show = force !== undefined ? force : box.hidden;
  if (show) {
    const u = comfyIframeUrl();
    if (!u) { $("#embedNote").textContent = "拿不到 ComfyUI 的浏览器地址（引擎离线？）"; return; }
    const fr = $("#comfyFrame");
    if (!fr.src) fr.src = u;
    box.hidden = false;
    $("#embedNote").textContent =
      "下面是 ComfyUI 原生界面：可直接拖节点、连线、改参数、点「运行」。" +
      "平台的工作流模板、参数表单与运行记录在下方 —— 两边跑同一个引擎。";
  } else {
    box.hidden = true;
  }
}
async function pushToComfy() {
  if (!S.wfName) { $("#wfRunStat").textContent = "先选一个工作流"; return; }
  $("#wfRunStat").textContent = "推送中…";
  const r = await post("/api/comfy/push", { name: S.wfName });
  if (!r.ok) { $("#wfRunStat").textContent = "推送失败：" + (r.error || ""); return; }
  // 推送 = 写进 ComfyUI 的 userdata/workflows/（图格式），
  // ComfyUI 侧栏「工作流（w）」里就能看到并点开编辑。
  // 跨域 iframe 不能直接调 ComfyUI 的 loadGraphData（实测它会开新标签页），
  // 所以这里把编辑器显示出来并指路，而不是假装能自动打开。
  const box = $("#comfyEmbedBox");
  if (box.hidden) await toggleEmbed(true);
  $("#wfRunStat").textContent =
    `已推送到 ComfyUI：${r.file}　→ 在上面 ComfyUI 左侧点「工作流（w）」，选中它即可编辑`;
  if (S.comfy) S.comfy.pushed = r.file;
}

async function openWorkflow(name) {
  S.wfName = name;
  $$("#wfList .wfitem").forEach((el) => el.classList.toggle("active", el.dataset.wf === name));
  const d = await api("/api/comfy/workflow?name=" + encodeURIComponent(name));
  if (d.error) { $("#wfTitle").textContent = "读取失败"; $("#wfMeta").textContent = d.error; return; }
  S.wf = d;
  const meta = d.meta || {};
  $("#wfTitle").textContent = meta.title || name;
  const bu = comfyIframeUrl();
  if (bu) $("#btnComfyOpen").href = bu;
  $("#wfMeta").textContent = (meta.note || "") + (meta.enabled === false ? "  【未启用：仅作备份通道】" : "");
  $("#wfGraph").innerHTML = graphHTML(d.workflow || {});
  $("#wfParams").innerHTML = paramsHTML(d.params || []);
  $("#wfRunStat").textContent = "";
}
function graphHTML(wf) {
  const ids = Object.keys(wf).filter((k) => !k.startsWith("_"));
  if (!ids.length) return "";
  const deps = {};
  ids.forEach((id) => {
    const ins = (wf[id] || {}).inputs || {};
    deps[id] = Object.values(ins)
      .filter((v) => Array.isArray(v) && v.length === 2 && ids.includes(String(v[0])))
      .map((v) => String(v[0]));
  });
  const depth = {};
  const calc = (id, seen) => {
    if (depth[id] != null) return depth[id];
    if (seen.has(id)) return 0;
    seen.add(id);
    const ds = (deps[id] || []).map((x) => calc(x, seen));
    depth[id] = ds.length ? Math.max(...ds) + 1 : 0;
    return depth[id];
  };
  ids.forEach((id) => calc(id, new Set()));
  const cols = {};
  ids.forEach((id) => { (cols[depth[id]] = cols[depth[id]] || []).push(id); });
  const W = 156, H = 66, GX = 46, GY = 26;
  const pos = {};
  Object.keys(cols).forEach((c) => cols[c].forEach((id, i) => {
    pos[id] = { x: Number(c) * (W + GX) + 10, y: i * (H + GY) + 10 };
  }));
  const maxD = Math.max(...Object.values(depth), 0);
  const maxRows = Math.max(...Object.values(cols).map((a) => a.length));
  const width = (maxD + 1) * (W + GX) + 10, height = maxRows * (H + GY) + 10;
  let svg = "";
  ids.forEach((id) => (deps[id] || []).forEach((p) => {
    const a = pos[p], b = pos[id];
    svg += `<path class="glink" d="M${a.x + W},${a.y + H / 2} C${a.x + W + 24},${a.y + H / 2} ${b.x - 24},${b.y + H / 2} ${b.x},${b.y + H / 2}"/>`;
  }));
  const boxes = ids.map((id) => {
    const n = wf[id] || {}, p = pos[id];
    return `<div class="gnode" style="left:${p.x}px;top:${p.y}px;width:${W}px;height:${H}px">
      <div class="gid">#${esc(id)}</div>
      <div class="gtitle">${esc((n._meta || {}).title || n.class_type || id)}</div>
      <div class="gcls">${esc(n.class_type || "")}</div></div>`;
  }).join("");
  return `<div class="gwrap" style="width:${width}px;height:${height}px">
    <svg class="gsvg" width="${width}" height="${height}">${svg}</svg>${boxes}</div>`;
}
function paramsHTML(rows) {
  if (!rows.length) return `<div class="note">该工作流没有可调参数。</div>`;
  return `<h3 class="sec">参数</h3><div class="pf-row wrap">${rows.map((r) => {
    const lab = `${r.node_title} · ${r.field}`;
    if (r.type === "bool") {
      return `<label class="fld"><span>${esc(lab)}</span><select data-wfp="${esc(r.key)}">
        <option value="true"${r.value ? " selected" : ""}>true</option>
        <option value="false"${r.value ? "" : " selected"}>false</option></select></label>`;
    }
    if (r.type === "int" || r.type === "float") {
      return `<label class="fld"><span>${esc(lab)}</span>
        <input data-wfp="${esc(r.key)}" type="number" step="${r.type === "int" ? 1 : 0.01}" value="${esc(r.value)}"></label>`;
    }
    return `<label class="fld wide"><span>${esc(lab)}</span>
      <input data-wfp="${esc(r.key)}" value="${esc(r.value)}"></label>`;
  }).join("")}</div>`;
}
async function submitWorkflow() {
  if (!S.wfName) { $("#wfRunStat").textContent = "先选一个工作流"; return; }
  const params = {};
  $$("#wfParams [data-wfp]").forEach((el) => {
    let v = el.value;
    const orig = (S.wf.params || []).find((x) => x.key === el.dataset.wfp);
    if (orig && (orig.type === "int" || orig.type === "float")) v = Number(v);
    if (orig && orig.type === "bool") v = (v === "true");
    params[el.dataset.wfp] = v;
  });
  $("#wfRunStat").textContent = "提交中…";
  const r = await post("/api/comfy/run", { name: S.wfName, params });
  $("#wfRunStat").textContent = r.ok
    ? `已提交 prompt_id=${r.prompt_id}` : `失败：${r.error || ""}`;
  if (r.ok) setTimeout(loadComfy, 2500);
}
function renderComfyHist(rows) {
  if (!rows || !rows.length) { $("#comfyHist").innerHTML = `<div class="empty">还没有运行记录</div>`; return; }
  const view = (o) => `/api/comfy/view?filename=${encodeURIComponent(o.filename)}&subfolder=${encodeURIComponent(o.subfolder || "")}&type=${encodeURIComponent(o.type || "output")}`;
  $("#comfyHist").innerHTML = rows.slice().reverse().map((r) => `
    <div class="histrow">
      <div class="histid mono">${esc(r.prompt_id)}</div>
      <div class="histst ${r.completed ? "ok" : "bad"}">${esc(r.status || "?")}${r.completed ? " ✓" : ""}</div>
      <div class="histimgs">${(r.outputs || []).filter((o) => o.filename).map((o) =>
        `<a target="_blank" href="${view(o)}"><img src="${view(o)}" loading="lazy" alt="${esc(o.filename)}"></a>`).join("")}</div>
    </div>`).join("");
}

/* ================= 数据校验 ================= */
async function loadValidation() {
  const d = await api("/api/validation");
  const c = d.counts || {};
  $("#validationStat").textContent = d.ok
    ? `通过 · ${c.segments || 0} 段 / ${c.total_frames || 0} 帧`
    : `${c.errors || 0} 个错误 · ${c.warnings || 0} 个警告`;
  $("#validationBody").innerHTML = d.error
    ? `<div class="empty">${esc(d.error)}</div>`
    : `<div class="kv"><span>镜数</span><b>${esc(c.shots ?? "—")}</b>
       <span>执行段</span><b>${esc(c.segments ?? "—")}</b>
       <span>总帧</span><b>${esc(c.total_frames ?? "—")}</b>
       <span>末帧</span><b>${esc(c.last_end ?? "—")}</b>
       <span>音频校验</span><b>${esc(c.audio_checked ?? "—")}</b>
       <span>首帧校验</span><b>${esc(c.stills_checked ?? "—")}</b>
       <span>校验时间</span><b>${esc(d.checked_at || "—")}</b></div>
       <div class="note">${esc(d.note || "")}</div>` +
      tbl([
        { h: "级别", f: (r) => `<span class="badge ${r.level === "error" ? "bad" : ""}">${esc(r.level)}</span>` },
        { h: "代码", k: "code" }, { h: "位置", k: "ref" }, { h: "问题", k: "message" },
      ], d.issues || [], "没有发现一致性问题");
}

/* ================= 全局视图：任务中心 ================= */
function loadJobsTab() {
  const tab = S.jobsTab || "jobs";
  $$("#jobsTabs .sn").forEach((b) => b.classList.toggle("active", b.dataset.j === tab));
  const jp = $("#jobsPanel"), cp = $("#callsPanel"), cn = $("#callsNote");
  if (jp) jp.hidden = tab !== "jobs";
  if (cp) cp.hidden = tab !== "calls";
  if (cn) cn.hidden = tab !== "calls";
  return tab === "calls" ? loadCalls() : loadJobs();
}

const CALL_KIND = { image: "图片", audio: "音频", video: "视频", comfy: "ComfyUI" };
const CALL_KIND_CLS = { image: "ok", audio: "ok", video: "", comfy: "" };

async function loadCalls() {
  const scope = ($("#jobsScope") && $("#jobsScope").value) || "all";
  const scTxt = scope === "episode" ? `当前剧集 ${S.cur.project || "?"}/${S.cur.episode || "?"}`
    : scope === "project" ? `当前项目 ${S.cur.project || "未选"}`
    : "全部项目";
  if (scope !== "all" && !S.cur.project) {
    $("#jobsStat").textContent = scTxt;
    $("#callsBody").innerHTML = `<div class="empty">还没选项目。先在左侧项目树里选一部剧，或把范围切回「全部项目」。</div>`;
    return;
  }
  const d = await api("/api/calls?limit=200&scope=" + encodeURIComponent(scope));
  const calls = d.calls || [];
  const running = calls.filter((c) => c.status === "running").length;
  $("#jobsStat").textContent = `${scTxt} · ${calls.length} 条生成调用 · ${running} 个进行中`;
  if (d.error) { $("#callsBody").innerHTML = `<div class="empty">${esc(d.error)}</div>`; return; }
  $("#callsBody").innerHTML = tbl([
    { h: "时间", f: (r) => esc(r.created_at || "—"), cls: "mono" },
    { h: "类型", f: (r) => `<span class="badge ${CALL_KIND_CLS[r.kind] || ""}">${esc(CALL_KIND[r.kind] || r.kind || "—")}</span>` },
    { h: "项目", f: (r) => esc(r.project_title || r.project_name || "—") },
    { h: "集", f: (r) => esc(r.episode_code || "—") },
    { h: "操作", f: (r) => esc(r.operation || "—") },
    { h: "镜头", f: (r) => esc(r.shot_ref || "—") },
    { h: "状态", f: (r) => `<span class="badge ${r.status === "succeeded" ? "ok" : (r.status === "failed" ? "bad" : "")}">${esc(r.status || "—")}</span>` },
    { h: "耗时", f: (r) => (r.duration_ms != null ? (r.duration_ms / 1000).toFixed(1) + "s" : "—") },
    { h: "外部任务号", f: (r) => esc(r.external_job_id || "—"), cls: "mono" },
    { h: "操作", f: (r) => `<button class="btn ghost sm" data-call-detail="${r.id}">详情</button>` },
  ], calls, "还没有生成调用记录（跑一次出图/配音/渲染就会出现）");
  $$("#callsBody [data-call-detail]").forEach((b) => b.onclick = () => showCallDetail(Number(b.dataset.callDetail)));
}

async function showCallDetail(id) {
  const d = await api(`/api/calls/${id}`);
  if (d.error) { toast(d.error, "err"); return; }
  const c = d.call || {};
  const pretty = (v) => {
    if (v == null || v === "") return "—";
    try { return JSON.stringify(typeof v === "string" ? JSON.parse(v) : v, null, 1); }
    catch (e) { return String(v); }
  };
  openDrawer(`调用 #${c.id} · ${c.operation || ""}`);
  $("#drawerLog").textContent = [
    `时间：${c.created_at || "—"} → ${c.finished_at || "—"}（${c.duration_ms != null ? c.duration_ms + "ms" : "—"}）`,
    `类型：${CALL_KIND[c.kind] || c.kind || "—"} · 引擎：${c.provider || "—"} · 操作：${c.operation || "—"}`,
    `项目/集：${c.project_id ?? "—"} / ${c.episode_id ?? "—"} · 任务：${c.job_id ?? "—"} · 镜头：${c.shot_ref || "—"}`,
    `状态：${c.status || "—"}${c.error ? " · 错误：" + c.error : ""}`,
    `外部任务号：${c.external_job_id || "—"}`,
    `产物路径：${c.output_path || "—"}`,
    "", "params:", pretty(c.params_json),
    "", "prompt:", c.prompt || "—",
    "", "request:", pretty(c.request_json),
    "", "response:", pretty(c.response_json),
  ].join("\n");
}

async function loadJobs() {
  // 任务页是全局的；范围可收窄到当前项目 / 当前剧集。
  const scope = ($("#jobsScope") && $("#jobsScope").value) || "all";
  const d = await api("/api/jobs?limit=100&scope=" + encodeURIComponent(scope));
  const jobs = d.jobs || [];
  const running = jobs.filter((j) => j.status === "running" || j.status === "queued").length;
  const scTxt = scope === "episode" ? `当前剧集 ${S.cur.project || "?"}/${S.cur.episode || "?"}`
    : scope === "project" ? `当前项目 ${S.cur.project || "未选"}`
    : "全部项目";
  $("#jobsStat").textContent = `${scTxt} · ${jobs.length} 条记录 · ${running} 个进行中`;
  if (scope !== "all" && !S.cur.project) {
    $("#jobsBody").innerHTML = `<div class="empty">还没选项目。先在左侧项目树里选一部剧，或把范围切回「全部项目」。</div>`;
    return;
  }
  $("#jobsBody").innerHTML = d.error
    ? `<div class="empty">${esc(d.error)}</div>`
    : tbl([
      { h: "ID", k: "id" },
      { h: "项目", f: (r) => esc(r.project_title || r.project_name || "—") },
      { h: "剧集", f: (r) => esc(r.episode_code || "—") },
      { h: "阶段", k: "kind" },
      { h: "状态", f: (r) => `<span class="badge ${r.status === "succeeded" ? "ok" : (r.status === "failed" ? "bad" : "")}">${esc(r.status || "—")}</span>` },
      { h: "开始", f: (r) => esc(r.started_at || "—") },
      { h: "结束", f: (r) => esc(r.finished_at || "—") },
      { h: "RC", f: (r) => esc(r.rc ?? "—") },
      { h: "操作", f: (r) => `<button class="btn ghost sm" data-job-detail="${r.id}">日志</button>
        ${["failed", "cancelled", "succeeded"].includes(r.status) ? `<button class="btn ghost sm" data-job-retry="${r.id}">重试</button>` : ""}` },
    ], jobs, "还没有任务记录");
  $$("#jobsBody [data-job-detail]").forEach((b) => b.onclick = () => showJobLog(Number(b.dataset.jobDetail)));
  $$("#jobsBody [data-job-retry]").forEach((b) => b.onclick = async () => {
    const ok = await UI.confirmBox(
      "用原来的参数重新跑一次这个任务？",
      { title: "重试任务", okText: "重试",
        detail: "如果上次是渲染，这次会再花一次 GPU 时间。" });
    if (!ok) return;
    const r = await post(`/api/jobs/${b.dataset.jobRetry}/retry`, {});
    if (r.ok) {
      toast(r.msg || "已重试", "ok");
      openDrawer("重试任务"); pollAction();
    } else toast("重试失败：" + (r.error || r.msg || ""), "err");
    loadJobs();
  });
}
async function showJobLog(id) {
  const d = await api(`/api/jobs/${id}`);
  if (d.error) { toast(d.error, "err"); return; }
  openDrawer(`任务 #${id} · ${d.job?.kind || ""}`);
  $("#drawerLog").textContent = (d.events || []).map((e) => `[${e.at || e.ts || ""}] ${e.level || ""} ${e.msg || ""}`).join("\n") || "暂无日志";
}

/* ================= 账本页（DB 四表） ================= */
const LEDGER_TABS = {
  assets: { url: "/api/assets_ledger", title: "资产 assets",
    cols: [{ h: "id", k: "id" }, { h: "kind", k: "kind" }, { h: "ref_id", k: "ref_id", cls: "mono" },
      { h: "display_name", k: "display_name" }, { h: "file_path", k: "file_path", cls: "mono" },
      { h: "md5", f: (r) => esc((r.md5 || "").slice(0, 12)), cls: "mono" },
      { h: "bytes", f: (r) => (r.bytes ? kb(r.bytes) : "—") },
      { h: "episode", k: "episode_id" }, { h: "入库时间", k: "created_at", cls: "mono" }] },
  render: { url: "/api/render_jobs", title: "渲染明细 render_jobs",
    cols: [{ h: "id", k: "id" }, { h: "engine", k: "engine" }, { h: "task_type", k: "task_type" },
      { h: "shot", k: "shot_ref" }, { h: "segment", k: "segment_ref" }, { h: "tier", k: "tier" },
      { h: "external_job_id", k: "external_job_id", cls: "mono" },
      { h: "duration", f: (r) => (r.duration_sec != null ? r.duration_sec + "s" : "—") },
      { h: "cost", f: (r) => (r.cost_credits != null ? r.cost_credits : "—") },
      { h: "status", k: "status" }, { h: "job_row", k: "job_row_id" }] },
  delivery: { url: "/api/deliveries", title: "交付 deliveries",
    cols: [{ h: "id", k: "id" }, { h: "file_path", k: "file_path", cls: "mono" },
      { h: "md5", f: (r) => esc((r.md5 || "").slice(0, 12)), cls: "mono" },
      { h: "bytes", f: (r) => (r.bytes ? kb(r.bytes) : "—") },
      { h: "规格", f: (r) => (r.width ? r.width + "×" + r.height : "—") },
      { h: "frames", k: "frames" },
      { h: "duration", f: (r) => (r.duration_sec != null ? r.duration_sec + "s" : "—") },
      { h: "final", f: (r) => (r.is_final ? "★ 最终版" : "—") },
      { h: "入库时间", k: "created_at", cls: "mono" }] },
  acceptance: { url: "/api/acceptance_ledger", title: "验收快照 acceptance_results",
    cols: [{ h: "id", k: "id" }, { h: "check_key", k: "check_key", cls: "mono" },
      { h: "label", k: "label" }, { h: "threshold", k: "threshold" },
      { h: "measured", k: "measured" }, { h: "status", k: "status" },
      { h: "method", k: "method" }, { h: "note", k: "note" },
      { h: "checked_at", k: "checked_at", cls: "mono" }] },
};

async function loadLedger(tab) {
  tab = tab || S.ledgerTab || "assets";
  S.ledgerTab = tab;
  $$(".sn").forEach((b) => b.classList.toggle("active", b.dataset.l === tab));
  const spec = LEDGER_TABS[tab];
  const d = await api(spec.url);
  const body = $("#ledgerBody");
  if (d.error) { body.innerHTML = `<div class="empty">${esc(d.error)}</div>`; return; }
  $("#ledgerNote").textContent = d.note || "";
  const rows = d.rows || [];
  const cnt = Object.entries(d.counts || {}).map(([k, v]) => k + " " + v).join(" · ");
  $("#ledgerStat").textContent =
    spec.title + " · " + rows.length + " 行" + (cnt ? " · " + cnt : "") +
    " · pid=" + (d.project_id ?? "—") + " eid=" + (d.episode_id ?? "—");
  if (!rows.length) {
    body.innerHTML = `<div class="empty">该集在库里没有记录（pid=${d.project_id ?? "—"} eid=${d.episode_id ?? "—"}）</div>`;
  } else {
    body.innerHTML = `<table><thead><tr>${spec.cols.map((c) => `<th>${esc(c.h)}</th>`).join("")}</tr></thead>
      <tbody>${rows.map((r) => `<tr>${spec.cols.map((c) =>
        `<td class="${c.cls || ""}">${c.f ? c.f(r) : esc(r[c.k] ?? "—")}</td>`).join("")}</tr>`).join("")}</tbody></table>`;
  }
  if (tab === "acceptance" && d.human_review) {
    const hr = d.human_review, ks = Object.keys(hr);
    body.innerHTML += `<div class="panel"><h3>人工结论（权威源 episode.json，不入本表）</h3>
      <table><thead><tr><th>镜</th><th>类型</th><th>状态</th><th>备注</th><th>时间</th></tr></thead>
      <tbody>${ks.map((k) => `<tr><td class="mono">${esc(k)}</td>
        <td>${esc(hr[k].kind)}</td><td>${esc(hr[k].status)}</td>
        <td>${esc(hr[k].comment)}</td><td class="mono">${esc(hr[k].at)}</td></tr>`).join("")}</tbody></table></div>`;
  }
}

/* ================= 验收 / 发布 ================= */
const CHECK_LABEL = {
  blk_max_min: "块最大运动下限（防死图）",
  scale_max: "运镜幅度上限",
  static_frame_ratio_max: "静止帧占比上限",
  lip: "口型同步 p 值",
  width: "画幅宽度", height: "画幅高度", fps: "帧率", codec: "视频编码",
  duration: "时长秒", av_offset: "音画偏移 ms",
};
function renderReview(review) {
  const labels = { pending: "待审核", approved: "已通过", rejected: "已驳回", changes_requested: "待修改" };
  const history = (review.history || []).slice().reverse();
  const currentStatus = review.stale ? "已失效（内容已变更）" : (labels[review.status] || review.status || "待审核");
  $("#reviewBox").innerHTML = `<div class="kv">
      <span>当前状态</span><b class="${review.status === "approved" && !review.stale ? "ok" : "bad"}">${esc(currentStatus)}</b>
      <span>审核人</span><b>${esc(review.reviewer || "—")}</b>
      <span>更新时间</span><b>${esc(review.updated_at || "—")}</b>
      <span>意见</span><b>${esc(review.comment || "—")}</b></div>
    <label class="fld wide"><span>审核意见（驳回 / 待修改必填）</span>
      <textarea id="reviewComment" rows="3" placeholder="填写放行结论或需要重做的问题">${esc(review.comment || "")}</textarea></label>
    <div class="pf-row" style="margin-top:10px">
      <button class="btn primary" data-review="approved">通过并放行</button>
      <button class="btn ghost" data-review="changes_requested">待修改</button>
      <button class="btn ghost" data-review="rejected">驳回</button>
      <span class="stat" id="reviewStat"></span></div>
    ${history.length ? `<div class="note">最近审核：${esc(history[0].at || "")} · ${esc(history[0].reviewer || "")} · ${esc(labels[history[0].status] || history[0].status)}</div>` : ""}`;
  $$("#reviewBox [data-review]").forEach((b) => b.onclick = async () => {
    const status = b.dataset.review;
    const comment = $("#reviewComment").value.trim();
    if ((status === "rejected" || status === "changes_requested") && !comment) {
      $("#reviewStat").textContent = "请先填写原因"; return;
    }
    $("#reviewStat").textContent = "保存中…";
    const r = await post("/api/review", { status, comment });
    $("#reviewStat").textContent = r.ok ? "已保存" : ("失败：" + (r.error || ""));
    if (r.ok) await loadAcceptance();
  });
}
function renderShotReview(rows) {
  if (!rows.length) { $("#shotReview").innerHTML = `<div class="empty">还没有镜头。</div>`; return; }
  const L = { pending: "待审", approved: "通过", rejected: "驳回", "—": "—" };
  const LIP = { pending: "待判", pass: "通过", fail: "不通过" };
  $("#shotReview").innerHTML = tbl([
    { h: "镜", f: (r) => esc(r.key) + (r.scene ? `<div class="note">场 ${esc(r.scene)}</div>` : "") },
    { h: "预览", f: (r) => {
      const p = r.preview || {};
      const bits = [];
      if (p.clip) bits.push(`<video src="${esc(p.clip)}" preload="metadata" controls muted playsinline style="width:150px;border-radius:6px"></video>`);
      else if (p.still) bits.push(`<img src="${esc(p.still)}" alt="首帧" style="width:150px;border-radius:6px" loading="lazy">`);
      else bits.push(`<span class="note">无素材</span>`);
      if (p.clip && p.still) bits.push(`<div class="note"><a href="${esc(p.still)}" target="_blank">首帧</a></div>`);
      if (p.audio) bits.push(`<audio src="${esc(p.audio)}" preload="none" controls style="width:150px;height:28px"></audio>`);
      return bits.join("");
    } },
    { h: "类型", f: (r) => esc(r.type || "—") },
    { h: "台词", f: (r) => (r.speaker ? `<div class="note">${esc(r.speaker)}</div>` : "")
      + (r.text ? esc(r.text) : `<span class="badge bad">缺台词</span>`) },
    { h: "状态", f: (r) => `<span class="badge ${r.review.status === "approved" ? "ok" : ""}">${esc(L[r.review.status] || r.review.status)}</span>` },
    { h: "意见", f: (r) => esc(r.review.comment || "—") },
    { h: "口型（人眼）", f: (r) => {
      if (!r.lipsync) return "—";
      const s = r.lipsync.status || "pending";
      const cls = s === "pass" ? "ok" : (s === "fail" ? "bad" : "");
      return `<span class="badge ${cls}">${esc(LIP[s] || s)}</span>` + (r.lipsync.by ? `<div class="note">${esc(r.lipsync.by)}</div>` : "");
    } },
    { h: "操作", f: (r) => `<button class="btn ghost sm" data-sr="${esc(r.key)}" data-sv="approved">通过</button>
       <button class="btn ghost sm" data-sr="${esc(r.key)}" data-sv="rejected">驳回</button>`
       + (r.lipsync ? `<div class="pf-row" style="margin-top:6px">
         <button class="btn ghost sm" data-lip="${esc(r.key)}" data-lv="pass">口型对得上</button>
         <button class="btn ghost sm" data-lip="${esc(r.key)}" data-lv="fail">口型不行</button></div>` : "") },
  ], rows, "无镜头");
  $$("#shotReview [data-sr]").forEach((b) => b.onclick = async () => {
    let comment = "";
    if (b.dataset.sv === "rejected") {
      comment = await UI.promptBox(
        `镜 ${b.dataset.sr} 哪里不对？写清楚一点，方便后面返工。`,
        { title: "驳回这一镜", placeholder: "例如：表情不对 / 台词念错了 / 画面太暗" });
      if (comment === null) return;
    }
    const r = await post("/api/review/shot", { key: b.dataset.sr, status: b.dataset.sv, comment });
    if (r.ok) { toast("已记录审核意见", "ok"); loadAcceptance(); }
    else toast("失败：" + (r.error || ""), "err");
  });
  $$("#shotReview [data-lip]").forEach((b) => b.onclick = async () => {
    const status = b.dataset.lv;
    let comment = "";
    if (status === "fail") {
      comment = await UI.promptBox(
        `镜 ${b.dataset.lip} 的口型对不上，怎么处理？`,
        { title: "口型判不通过",
          placeholder: "例如：重新渲染这句 / 换配音音频 / 删掉这句" });
      if (comment === null) return;
      if (!comment.trim()) { toast("判不通过必须写明处理方式", "warn"); return; }
    }
    const r = await post("/api/lipsync/review", { key: b.dataset.lip, status, comment });
    if (r.ok) { toast("已记录", "ok"); loadAcceptance(); }
    else toast("失败：" + (r.error || ""), "err");
  });
}
async function loadAcceptance() {
  renderForm("acceptance");
  loadValidation();
  const d = await api("/api/acceptance");
  const checks = (d.checks || []).map((c) => Object.assign({}, c, {
    label: c.label || CHECK_LABEL[c.key] || "",
  }));
  renderReview(d.review || {});
  renderShotReview(d.shots_review || []);
  const fix = d.fix_pages || {};
  $("#accChecks").innerHTML = tbl([
    { h: "项", k: "key" }, { h: "说明", f: (r) => esc(r.label || r.name || "—") },
    { h: "阈值", f: (r) => esc(r.expect ?? r.threshold ?? "—") },
    { h: "实测", f: (r) => esc(r.got ?? r.actual ?? r.measured ?? "待实测") },
    { h: "状态", f: (r) => `<span class="badge ${r.ok || r.state === "known" ? "ok" : ""}">${r.ok ? "通过" : (r.state === "manual" ? "需人工" : (r.state === "known" ? "已测" : "待定"))}</span>` },
    { h: "依据", f: (r) => esc((r.basis || r.method || "").slice(0, 60)) },
    { h: "去修复", f: (r) => fix[r.key] ? `<button class="btn ghost sm" data-goto="${esc(fix[r.key])}">${esc(fix[r.key])} →</button>` : "—" },
  ], checks, "还没有验收项");
  $$("#accChecks [data-goto]").forEach((b) => b.onclick = () => {
    // 页签合并后的旧页面名映射：校验→验收、段落→分镜、角色/美术→角色美术
    const MAP = { validation: "acceptance", segments: "storyboard",
                  characters: "cast", art: "cast" };
    const p = MAP[b.dataset.goto] || b.dataset.goto;
    if (typeof loadPage === "function") loadPage(p);
    $$(".n1").forEach((n) => n.classList.toggle("active", n.dataset.p === p));
  });
  $("#accFilms").innerHTML = tbl([
    { h: "文件", k: "file" }, { h: "大小", f: (r) => kb(r.size || 0) },
  ], d.films || [], "还没有成片");
}
async function loadDelivery() {
  renderForm("delivery");
  const d = await api("/api/delivery");
  const dv = d.delivery || {}, sp = d.spec || {};
  $("#filmList").innerHTML = tbl([
    { h: "文件", f: (r) => `<a href="${esc(r.url || "/media/film/" + encodeURIComponent(r.name || r.file))}" target="_blank" rel="noopener">${esc(r.name || r.file)}</a>` },
    { h: "预览", f: (r) => `<video controls preload="none" style="width:150px" src="${esc(r.url || "/media/film/" + encodeURIComponent(r.name || r.file))}"></video>` },
    { h: "大小", f: (r) => kb(r.size || 0) },
    { h: "时间", f: (r) => esc(r.mtime || r.time || "—") },
    { h: "下载", f: (r) => `<a class="btn ghost sm" href="${esc(r.url || "/media/film/" + encodeURIComponent(r.name || r.file))}?download=1">下载</a>` },
  ], d.films || [], "还没有成片");
  $("#delivBox").innerHTML = `<span>画幅</span><b>${sp.width || "?"}×${sp.height || "?"}</b>
    <span>帧率</span><b>${sp.fps || "?"} fps（渲染 ${sp.render_fps || "?"}）</b>
    <span>容器 / 编码</span><b>${esc(dv.container || "—")} / ${esc(dv.video_codec || "—")}</b>
    <span>音频</span><b>${esc(dv.audio_codec || "—")}</b>
    <span>BGM 上限</span><b>${esc(dv.bgm_lufs ?? "—")} LUFS</b>
    <span>字幕</span><b>${dv.subtitle_file ? `<a href="/media/film/${encodeURIComponent(dv.subtitle_file)}?download=1">${esc(dv.subtitle_file)} ↓</a>` : "未生成"}</b>
    <span>封面</span><b>${dv.cover_image ? `<a href="/media/film/${encodeURIComponent(dv.cover_image)}" target="_blank">${esc(dv.cover_image)} ↗</a>` : "未生成"}</b>`;
  const gaps = d.gaps || {};
  $("#delivGaps").innerHTML = Object.keys(gaps).length
    ? `<div class="kv">${Object.entries(gaps).map(([k, v]) =>
        `<span>${esc(k)}</span><b>${esc(typeof v === "object" ? JSON.stringify(v) : v)}</b>`).join("")}</div>`
    : `<div class="empty">没有缺口</div>`;
}

/* ================= 新建弹窗 ================= */
/* ================= 新建项目向导 =================
 *
 * 之前是一次性弹窗，要用户自己想好「代号、名称、梗概、集数、题材」五个字段，
 * 其中「代号」是机器概念（目录名），普通用户根本不知道要填什么。
 *
 * 现在分三步：
 *   1 讲个故事 —— 只要说清「谁、遇到什么事、结果怎样」，代号系统自动生成
 *   2 选题材   —— 挑一个类型，系统据此决定画面风格、场景和光线
 *   3 生成初稿 —— 一键生成大纲/分镜/角色卡（不烧显卡，几分钟）
 */
const WIZ = { step: 1, genre: null, genres: [], detail: null, data: {} };

/** 从故事梗概自动生成一个项目代号（用户不用自己想）。 */
function autoCode(title, story) {
  const base = (title || story || "").trim();
  let s = "";
  for (const ch of base) {
    if (/[A-Za-z0-9]/.test(ch)) s += ch.toUpperCase();
    else if (/[一-龥]/.test(ch)) { /* 中文标题走拼音太复杂，改用序号 */ }
    if (s.length >= 8) break;
  }
  if (s.length < 2) {
    // 没有英文字母：用「项目 + 时间戳」保证唯一
    const d = new Date();
    s = "PRJ" + String(d.getMonth() + 1).padStart(2, "0") +
        String(d.getDate()).padStart(2, "0") +
        String(d.getHours()).padStart(2, "0") +
        String(d.getMinutes()).padStart(2, "0");
  }
  return s;
}

async function openModal(mode) {
  S.modal = mode;
  $("#modalStat").textContent = "";
  if (mode === "project") {
    WIZ.step = 1;
    WIZ.genre = null;
    WIZ.detail = null;
    WIZ.data = {};
    $("#modalTitle").textContent = "新建短剧";
    $("#wizardSteps").hidden = false;
    $("#modalBack").hidden = true;
    $("#modalOk").textContent = "下一步";
    $("#modalBox").classList.add("modal-wide");
    renderWizardStep1();
  } else {
    WIZ.step = 1;
    $("#modalTitle").textContent = "新建剧集";
    $("#wizardSteps").hidden = true;
    $("#modalBack").hidden = true;
    $("#modalOk").textContent = "创建";
    $("#modalBox").classList.remove("modal-wide");
    S._nePreview = null;
    const eps = (S.proj && S.proj.episodes) || [];
    $("#modalBody").innerHTML = `
      <div class="note">在项目 <b>${esc(S.cur.project || "")}</b> 下新增一集（继承该项目的规格）</div>
      <div class="pf-row">
        <label class="fld"><span>新增方式</span>
          <select id="neMode" data-ai="off">
            <option value="append">追加到末尾（续写下一集）</option>
            <option value="insert">插入到某一集之后</option>
          </select></label>
        <label class="fld" id="neAfterWrap" hidden><span>插在哪一集之后</span>
          <select id="neAfter" data-ai="off">
            ${eps.map((e) => `<option value="${esc(e.code)}">${esc(e.code)} · ${esc(e.title || "")}</option>`).join("")}
          </select></label>
      </div>
      <label class="fld wide"><span>剧集代号</span>
        <input id="neCode" placeholder="留空自动编号（如 EP04 / EP02A）"></label>
      <label class="fld wide"><span>本集标题</span>
        <input id="neTitle" placeholder="可留空，让 AI 起"></label>
      <label class="fld wide"><span>本集梗概</span>
        <textarea id="neStory" rows="3"
          placeholder="可留空，让 AI 按前后剧情写（插入时会把前后两集作为上下文）"></textarea></label>
      <label class="fld wide" style="flex-direction:row;align-items:center;gap:8px">
        <input type="checkbox" id="neAi" data-ai="off" style="width:auto">
        <span>让 AI 按前后剧情生成本集标题和梗概（生成后仍可手动改）</span></label>`;
    const modeEl = $("#neMode"), wrap = $("#neAfterWrap");
    if (modeEl) modeEl.onchange = () => { wrap.hidden = modeEl.value !== "insert"; };
  }
  $("#modal").hidden = false;
}

function renderWizardStep1() {
  // 回填：用户从第二步返回时，之前写的故事不能丢。
  const d = WIZ.data || {};
  $("#modalBody").innerHTML = `
    <div class="wiz-intro">
      <h3>先讲个故事</h3>
      <p>不用写得很完整，说清「谁、遇到什么事、最后怎么样」就行。
         AI 会据此写出大纲、分镜和角色。</p>
    </div>
    <label class="fld wide"><span>这个故事叫什么？（可留空，让 AI 起名）</span>
      <input id="wzTitle" value="${esc(d.title || "")}" placeholder="如 死后三天的签名"></label>
    <label class="fld wide"><span>故事讲了什么？</span>
      <textarea id="wzStory" rows="6"
        placeholder="例：女主在整理父亲遗物时，发现一张三天前就已去世的陌生人照片，照片背后写着她的名字。她开始追查，发现整栋楼的人都在说谎。">${esc(d.story || "")}</textarea></label>
    <div class="pf-row">
      <label class="fld"><span>打算做几集</span><input id="wzEps" type="number" value="${esc(d.eps || 10)}" min="1" max="100"></label>
      <label class="fld"><span>每集多长（秒）</span><input id="wzSec" type="number" value="${esc(d.sec || 60)}" min="30" max="180"></label>
    </div>
    <div class="wiz-tips">
      <b>写故事的小提示</b>
      <ul>
        <li>有主角，最好有明确的困境</li>
        <li>有一两个反转或悬念</li>
        <li>说清楚结局方向（圆满 / 悲剧 / 开放式）</li>
      </ul>
    </div>`;
  setWizStep(1);
  const ta = $("#wzStory");
  ta.focus();
  // 光标放到末尾，接着写就行
  ta.setSelectionRange(ta.value.length, ta.value.length);
}

/** 把第一步填的内容暂存下来，切换步骤时不丢。 */
function stashStep1() {
  const t = $("#wzTitle"), s = $("#wzStory"), e = $("#wzEps"), c = $("#wzSec");
  if (!s) return;
  WIZ.data = Object.assign({}, WIZ.data, {
    title: t ? t.value : (WIZ.data.title || ""),
    story: s.value,
    eps: e ? e.value : (WIZ.data.eps || 10),
    sec: c ? c.value : (WIZ.data.sec || 60),
  });
}

async function renderWizardStep2() {
  const d = await api("/api/genres");
  WIZ.genres = d.genres || [];
  if (!WIZ.genre) WIZ.genre = d.default || "都市悬疑";
  const cur = WIZ.genres.find((g) => g.key === WIZ.genre);
  $("#modalBody").innerHTML = `
    <div class="wiz-intro">
      <h3>选一个题材</h3>
      <p>题材决定了整部剧的<b>画面风格、常用场景、光线和色调</b>。
         选好了，出图和渲染就会自动往这个方向走。</p>
    </div>
    <div class="genre-grid" id="genreGrid">
      ${WIZ.genres.map((g) => `
        <button class="gcard ${g.key === WIZ.genre ? "sel" : ""}" data-g="${esc(g.key)}">
          <b>${esc(g.label)}</b>
          <span>${esc(g.hint || "")}</span>
        </button>`).join("")}
    </div>
    <div class="genre-detail" id="genreDetail"></div>
    <label class="fld wide"><span>额外要求（可留空）</span>
      <input id="wzExtra" placeholder="如：女主是短发 / 多在雨天的城市 / 不要出现医院场景"></label>`;
  setWizStep(2);
  $$("#genreGrid .gcard").forEach((b) => b.onclick = async () => {
    WIZ.genre = b.dataset.g;
    $$("#genreGrid .gcard").forEach((x) => x.classList.toggle("sel", x === b));
    await showGenreDetail();
  });
  await showGenreDetail();
}

async function showGenreDetail() {
  const d = await api("/api/genres?genre=" + encodeURIComponent(WIZ.genre));
  const det = d.detail;
  if (!det) return;
  WIZ.detail = det;
  $("#genreDetail").innerHTML = `
    <b>你的片子会长这样：</b>
    <div class="kv">
      <span>色调</span><b>${esc(det.palette || "—")}</b>
      <span>光线</span><b>${esc(det.light || "—")}</b>
      <span>机位</span><b>${esc(det.camera || "—")}</b>
      <span>常见场景</span><b>${esc((det.places || []).slice(0, 3).join("；") || "—")}</b>
    </div>`;
}

function renderWizardStep3() {
  // 从暂存里取，不再从 DOM 取 —— 追到第三步时第一步的输入框已经不在页面上。
  const d = WIZ.data || {};
  const title = (d.title || "").trim();
  const story = (d.story || "").trim();
  const eps = parseInt(d.eps || 10, 10);
  const sec = parseInt(d.sec || 60, 10);
  // 第二步的「额外要求」在这里带走
  const extraEl = $("#wzExtra");
  if (extraEl) d.extra = extraEl.value.trim();
  WIZ.data = { title, story, eps, sec, extra: d.extra || "" };
  $("#modalBody").innerHTML = `
    <div class="wiz-intro">
      <h3>确认一下，然后开始</h3>
      <p>接下来会调用 AI 生成 <b>大纲、分镜、角色卡</b>。
         这几步<b>不占用显卡</b>，通常 1–3 分钟出结果。</p>
    </div>
    <div class="kv">
      <span>故事</span><b>${esc(title || "（让 AI 起名）")}</b>
      <span>题材</span><b>${esc(WIZ.genre || "—")}</b>
      <span>集数</span><b>${eps} 集 × ${sec} 秒</b>
    </div>
    <div class="wiz-next">
      <b>生成完之后你可以：</b>
      <ul>
        <li>改大纲、台词、镜头时长 —— 都能直接编辑</li>
        <li>满意了再点「渲染」，把画面做成视频（这一步很慢）</li>
        <li>不满意就改梗概，重新生成</li>
      </ul>
    </div>`;
  setWizStep(3);
}

function setWizStep(n) {
  WIZ.step = n;
  $$("#wizardSteps .ws").forEach((el, i) => {
    el.classList.toggle("active", i + 1 === n);
    el.classList.toggle("done", i + 1 < n);
  });
  $("#modalBack").hidden = n <= 1;
  $("#modalOk").textContent = n >= 3 ? "创建并生成" : "下一步";
  $("#modalStat").textContent = "";
}

function wizardValidate() {
  if (WIZ.step === 1) {
    const story = ($("#wzStory") && $("#wzStory").value.trim()) || "";
    if (story.length < 10) {
      toast("故事至少写 10 个字，让 AI 知道要写什么", "warn");
      return false;
    }
    return true;
  }
  // 第二步：校验用的是暂存的梗概（此时第一步的输入框已不在 DOM 里）
  if (WIZ.step === 2) {
    const story = ((WIZ.data || {}).story || "").trim();
    if (story.length < 10) {
      toast("故事太短了，返回上一步补几句再继续", "warn");
      return false;
    }
    return true;
  }
  return true;
}

async function submitModal() {
  if (S.modal === "project") {
    if (WIZ.step < 3) {
      if (!wizardValidate()) return;
      stashStep1();
      if (WIZ.step === 1) { renderWizardStep2(); return; }
      renderWizardStep3();
      return;
    }
    await createProjectFromWizard();
    return;
  }
  const mode = ($("#neMode") && $("#neMode").value) || "append";
  const ai = !!($("#neAi") && $("#neAi").checked);
  const after = mode === "insert" ? ($("#neAfter") && $("#neAfter").value) : null;
  if (mode === "insert" && !after) {
    $("#modalStat").textContent = "请选择插在哪一集之后";
    return;
  }
  const code = $("#neCode").value.trim();
  const pv = S._nePreview || {};
  $("#modalStat").textContent = ai ? "AI 正在按前后剧情写本集（约 10–30 秒）…" : "创建中…";
  const r = await post("/api/project/new", {
    kind: "episode",
    name: code, title: $("#neTitle").value.trim(),
    story: $("#neStory").value, project: S.cur.project,
    mode, after, ai,
    hook_3s: pv.hook_3s || "", cliffhanger: pv.cliffhanger || "",
  });
  if (r.ok) {
    $("#modal").hidden = true;
    S._nePreview = null;
    const got = (r.result && r.result.episode) || code || "新剧集";
    toast(ai && r.result && r.result.title
      ? `已创建 ${got}《${r.result.title}》，剧情可再手动改`
      : `剧集 ${got} 已创建`, "ok", 6000);
    await loadProjects(); openProject(S.cur.project);
  } else {
    $("#modalStat").textContent = "失败：" + (r.error || "");
    toast("创建失败：" + (r.error || ""), "err");
  }
}

async function createProjectFromWizard() {
  const { title, story, eps, sec } = WIZ.data;
  const code = autoCode(title, story);
  const btn = $("#modalOk");
  if (UI.isBusy(btn)) return;
  UI.busy(btn, true);
  $("#modalStat").textContent = "创建项目…";
  try {
    const r = await post("/api/project/new", {
      kind: "project",
      name: code,
      title: title || story.slice(0, 12),
      story: story,
      episodes: eps,
      genre: WIZ.genre,
      target_seconds: sec,
    });
    if (!r.ok) {
      $("#modalStat").textContent = "失败：" + (r.error || "");
      toast("创建失败：" + (r.error || ""), "err");
      return;
    }
    $("#modalStat").textContent = "项目已创建，正在生成大纲和分镜…";
    // 切到新建的项目并跑「快速开始」：大纲 → 分镜 → 角色卡
    await loadProjects();
    S.cur = { project: code, episode: "EP01" };
    await post("/api/select", { project: code, episode: "EP01" });
    openDrawer("生成初稿（大纲 → 分镜 → 角色卡）");
    const st = await post("/api/stage", {
      stage: "快速开始", project: code, episode: "EP01",
      params: { episodes: eps, target_seconds: sec },
    });
    if (!st.ok) {
      UI.busy(btn, false);
      $("#modalStat").textContent = "已创建项目，但生成初稿失败：" + (st.error || st.msg || "");
      toast("项目已创建，但自动生成初稿失败，可以在剧本页手动跑「生成大纲」", "warn", 6000);
      $("#modal").hidden = true;
      await openProject(code);
      return;
    }
    UI.busy(btn, false);
    $("#modal").hidden = true;
    toast("项目已创建，正在生成大纲和分镜…", "ok");
    pollAction();
  } finally {
    UI.busy(btn, false);
  }
}

async function wizardBack() {
  if (WIZ.step <= 1) return;
  if (WIZ.step === 3) return renderWizardStep2();
  return renderWizardStep1();
}
/* ================= 事件绑定 ================= */
$("#btnHome").onclick = () => {
  $("#crumb").textContent = "全部项目"; loadProjects(); showView("v-home");
  setGlobalNav("projects");
};
$("#btnHomeNew").onclick = () => openModal("project");
$("#btnHomeList").onclick = () => {
  $("#crumb").textContent = "全部项目"; loadProjects(); showView("v-projects");
  setGlobalNav("projects");
};
$("#sideNewProj").onclick = () => openModal("project");
$("#treeSearch").oninput = renderTree;

/* 侧栏收起/展开，状态记到 localStorage */
function setSidebar(collapsed) {
  $("#appShell").classList.toggle("side-collapsed", collapsed);
  const b = $("#btnSideToggle");
  b.textContent = collapsed ? "▶" : "◀";
  b.title = collapsed ? "显示项目树" : "隐藏项目树";
  try { localStorage.setItem("wb.sideCollapsed", collapsed ? "1" : "0"); } catch (e) {}
}
/* 左侧树只在「选中了项目 / 剧集」时出现：项目列表、任务、工作流、回收站都是全局页 */
function setSidebarVisible(on) {
  $("#appShell").classList.toggle("no-side", !on);
  const b = $("#btnSideToggle");
  if (b) b.style.display = on ? "" : "none";
}
$("#btnSideToggle").onclick = () => {
  setSidebar(!$("#appShell").classList.contains("side-collapsed"));
};
try { setSidebar(localStorage.getItem("wb.sideCollapsed") === "1"); } catch (e) {}
$("#btnBackProj").onclick = () => {
  $("#crumb").textContent = "全部项目"; loadProjects(); showView("v-projects");
  setGlobalNav("projects"); setSidebarVisible(false);
};
$("#btnBackEps").onclick = () => {
  if (S.cur.project) openProject(S.cur.project);
  else { showView("v-projects"); setSidebarVisible(false); }
};
$("#btnNewProject").onclick = () => openModal("project");
$("#btnNewEpisode").onclick = () => openModal("episode");
$("#btnProjGen").onclick = runProjectGenerate;
$("#btnProjGen2").onclick = runProjectGenerate;
$("#btnOpenLedger").onclick = () => loadPage("ledger");
$("#btnLedgerBack").onclick = () => loadPage("acceptance");
$("#modalClose").onclick = $("#modalCancel").onclick = () => { $("#modal").hidden = true; };
$("#modalOk").onclick = submitModal;
$("#modalBack").onclick = wizardBack;
$("#drawerClose").onclick = closeDrawer;
$("#projSearch").oninput = renderProjects;
$("#nav1").addEventListener("click", (e) => {
  const b = e.target.closest(".n1"); if (!b) return;
  const sn = e.target.closest(".sn"); if (sn) { loadLedger(sn.dataset.l); return; }
  loadPage(b.dataset.p);
});
$("#btnComfyReload").onclick = () => loadComfy();
$("#btnWfRun").onclick = submitWorkflow;
$("#btnComfyEmbed").onclick = () => toggleEmbed();
$("#btnComfyPush").onclick = pushToComfy;
// 复制项目：两次点击确认，不用原生 confirm()
// —— 原生 confirm() 在嵌入/自动化场景会阻塞整个页面事件循环
// （2026-12-02 实测点「复制」后页面 JS 卡死）。
let _cloneArm = null;
$("#btnClone").onclick = async () => {
  const src = $("#cloneSrc").value, code = $("#cloneCode").value.trim();
  if (!src || !code) { $("#cloneStat").textContent = "选源项目并填新代号"; return; }
  if (_cloneArm !== code) {
    _cloneArm = code;
    $("#cloneStat").textContent =
      `再点一次「复制」确认：${src} → ${code}（会复制全部剧集与资产结构）`;
    $("#btnClone").textContent = "确认复制";
    setTimeout(() => {
      if (_cloneArm === code) {
        _cloneArm = null;
        $("#btnClone").textContent = "复制";
        $("#cloneStat").textContent = "";
      }
    }, 8000);
    return;
  }
  _cloneArm = null;
  $("#btnClone").textContent = "复制";
  $("#cloneStat").textContent = "复制中…";
  const r = await post("/api/project/clone",
    { project: null, episode: null, source: src, new_code: code });
  $("#cloneStat").textContent = r.ok
    ? `已复制 ${r.files} 个文件、${r.episodes ?? "?"} 集；刷新左侧树可见`
    : "失败：" + (r.error || "");
  if (r.ok) { $("#cloneCode").value = ""; loadProjects(); }
};
$("#btnUpload").onclick = async (e) => {
  const btn = e.currentTarget;
  const f = $("#upFile").files[0];
  if (!f) { toast("先选一个文件", "warn"); return; }
  if (UI.isBusy(btn)) return;
  UI.busy(btn, true);
  $("#upStat").textContent = "上传中…";
  try {
    const buf = await f.arrayBuffer();
    const bytes = new Uint8Array(buf);
    let bin = "";
    for (let i = 0; i < bytes.length; i += 8192)
      bin += String.fromCharCode.apply(null, bytes.subarray(i, i + 8192));
    const r = await post("/api/asset/upload", {
      kind: $("#upKind").value, filename: f.name,
      data: btoa(bin), replace: true });
    if (r.ok) {
      $("#upStat").textContent = `已替换 ${f.name}${r.backup ? `（旧版备份 ${r.backup}）` : ""}`;
      toast("素材已替换" + (r.backup ? "，旧版已备份可回退" : ""), "ok");
      loadAssets();
    } else {
      $("#upStat").textContent = "失败：" + (r.error || "");
      toast("上传失败：" + (r.error || ""), "err");
    }
  } finally { UI.busy(btn, false); }
};
$("#btnFlowReload").onclick = loadFlow;
$("#btnFlowNext").onclick = runFlowNext;
$("#btnFlowAll").onclick = runFlowAll;
$("#btnExport").onclick = async (e) => {
  const btn = e.currentTarget;
  if (UI.isBusy(btn)) return;
  UI.busy(btn, true);
  $("#exportStat").textContent = "正在生成字幕和封面…";
  try {
    // 先补字幕/封面（没有也不阻断，只是包里少两样）
    await post("/api/delivery/extras", {});
    $("#exportStat").textContent = "正在打包…";
    const r = await post("/api/delivery/export", {});
    if (!r.ok) {
      $("#exportStat").textContent = "打包失败：" + (r.error || "");
      toast("打包失败：" + (r.error || ""), "err");
      return;
    }
    $("#exportStat").textContent = `已打包 ${kb(r.size)} · ${(r.items || []).length} 个文件`;
    toast("交付包已生成，开始下载", "ok");
    // 触发下载
    const a = document.createElement("a");
    a.href = r.url + "?download=1";
    a.download = r.file;
    document.body.appendChild(a); a.click(); a.remove();
    loadDelivery();
  } finally {
    UI.busy(btn, false);
  }
};
$("#btnValidationReload").onclick = loadValidation;
$("#btnJobsReload").onclick = loadJobsTab;
setInterval(() => {
  $("#clock").textContent = new Date().toLocaleTimeString("zh-CN", { hour12: false });
}, 1000);

// 每 5 秒检查一次是否有任务在跑（不需要用户先点开抽屉），
// 这样顶部胶囊能自动出现/消失。
setInterval(async () => {
  if (pollTimer) return;  // 已经在轮询，不重复请求
  try {
    const s = await api("/api/action");
    updateJobPill(s);
  } catch (e) { /* 轮询失败静默，不影响界面 */ }
}, 5000);

loadProjects();
loadOverview();
decorateAI(document);
// 首屏是「概览」，还没选项目 —— 左侧树不显示
setSidebarVisible(false);
