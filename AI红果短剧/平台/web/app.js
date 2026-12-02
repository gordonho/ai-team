/* 短剧制作平台 —— 前端逻辑（无框架） */
const $ = (s) => document.querySelector(s);
const $$ = (s) => Array.from(document.querySelectorAll(s));
const esc = (s) => String(s ?? "").replace(/[&<>"]/g, (c) =>
  ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
const kb = (n) => n < 1024 ? n + " B" : n < 1048576 ? (n / 1024).toFixed(1) + " KB" : (n / 1048576).toFixed(1) + " MB";

const S = {};   // 各页数据缓存
let pollTimer = null;

/* ---------- API ---------- */
async function api(p) {
  try { const r = await fetch(p); return await r.json(); }
  catch (e) { return { error: String(e) }; }
}

/* ---------- 导航 ---------- */
$("#nav1").addEventListener("click", (e) => {
  const b = e.target.closest(".n1"); if (!b) return;
  $$(".n1").forEach(x => x.classList.remove("active"));
  b.classList.add("active");
  $$(".page").forEach(p => p.classList.remove("active"));
  $("#p-" + b.dataset.p).classList.add("active");
  loadPage(b.dataset.p);
});
$("#nav2").addEventListener("click", (e) => {
  const b = e.target.closest(".n2"); if (!b) return;
  $$(".n2").forEach(x => x.classList.remove("active"));
  b.classList.add("active");
  renderScript();
});

/* ---------- 顶栏 / 引擎状态 ---------- */
function renderEngines(ov) {
  const e = ov.engines || {};
  const p = e.phosphene || {}, c = e.comfyui || {};
  $("#epBadge").textContent = (ov.episode && ov.episode.id) || "EP01";
  $("#epTitle").textContent = (ov.episode && ov.episode.title) || "";
  const sp = ov.spec || {};
  $("#epSub").textContent = `${sp.width || "?"}×${sp.height || "?"} · ${ov.stats.seconds || 0}s · ${ov.stats.segments || 0} 段`;
  $("#engPhos").className = "eng " + (p.online ? "on" : "off");
  $("#engPhos").innerHTML = `<i></i>Phosphene ${p.online ? (p.running ? "渲染中" : "就绪") : "离线"}`;
  $("#engComfy").className = "eng " + (c.online ? "on" : "off");
  $("#engComfy").innerHTML = `<i></i>ComfyUI ${c.online ? "在线" : "未启动"}`;
}
setInterval(() => {
  $("#clock").textContent = new Date().toLocaleTimeString("zh-CN", { hour12: false });
}, 1000);

/* ---------- 进度条组件（照 ref2） ---------- */
function progressHTML(items) {
  return Object.entries(items).map(([k, v]) => {
    const ok = String(v).startsWith("V1") || /^\d+\/\d+$/.test(String(v));
    const cls = ok ? "ok" : (String(v).includes("0.00") ? "warn" : "");
    return `<span class="ps-item"><i class="ps-dot ${cls}"></i>${esc(k)} <b>${esc(v)}</b></span>`;
  }).join("");
}

/* ================= 剧本页 ================= */
async function renderScript() {
  const d = S.script;
  if (!d) return;
  const sub = $(".n2.active")?.dataset.s || "outline";

  // 工具条
  const ms = $("#modelSel");
  if (!ms.options.length) {
    ms.innerHTML = (d.models || []).map(m => `<option value="${esc(m.id)}">${esc(m.id)} · ${esc(m.provider)}</option>`).join("");
  }
  const ds = $("#durSel");
  if (!ds.options.length) {
    ds.innerHTML = (d.duration_versions || []).map(v => `<option value="${esc(v.id)}">${esc(v.label)}</option>`).join("");
  }
  $("#scriptWarn").textContent = d.warnings ? `${d.warnings} 警告` : "";
  $("#scriptStat").textContent = "完成";

  // 进度
  const segs = (await api("/api/segments")).segments || [];
  const done = segs.filter(s => s._state === "done").length;
  const need = segs.filter(s => s._state !== "static").length;
  const am = d.episode ? (S.assets ? "" : "") : "";
  $("#scriptProgress").innerHTML = progressHTML({
    "画面": `${done}/${need}`, "音频": "V1.00", "配音": "V1.00", "镜头": `T${segs.length}`,
  });

  // 内容
  const body = $("#scriptBody");
  if (sub === "outline") {
    body.innerHTML = (d.acts || []).map(a => `
      <div class="act">
        <div class="act-head">
          <span class="act-no">镜 ${esc(a.id)}</span>
          <span class="act-title">${esc(a.title)}</span>
          <span class="act-meta">${a.segments} 段 · ${a.duration_sec}s</span>
        </div>
        <div class="act-lines">${(a.lines || []).map(l => `
          <div class="line">
            <span class="k">${esc(l.kind)}</span>
            <span class="t ${l.kind === "画面" ? "dim" : ""}">${esc(l.text)}</span>
            <span class="seg">${esc(l.seg)}</span>
            <span class="sec">${l.sec}s</span>
          </div>`).join("")}</div>
      </div>`).join("");
  } else if (sub === "episodes") {
    body.innerHTML = `<div class="panel"><h3>分集</h3>
      <div class="kv">
        <div class="k">集号</div><div class="v">${esc(d.episode.id)}</div>
        <div class="k">标题</div><div class="v">${esc(d.episode.title)}</div>
        <div class="k">总集数</div><div class="v">${d.episode.total_episodes ?? "—"}</div>
        <div class="k">付费锁集</div><div class="v">${d.episode.paywall_episode ?? "—"}</div>
        <div class="k">平台</div><div class="v">${esc(d.episode.platform || "—")}</div>
        <div class="k">AI 标注</div><div class="v">${d.episode.ai_disclosure ? "已标注" : "未标注"}</div>
      </div></div>`;
  } else if (sub === "roles") {
    body.innerHTML = `<div class="panel"><h3>角色（剧本层）</h3>
      ${(d.acts || []).map(a => `<div style="margin-bottom:8px">
        <b>镜 ${esc(a.id)}</b> <span style="color:var(--dim)">${esc(a.title)}</span></div>`).join("")}
      <div class="empty" style="margin-top:10px">角色卡待录入（assets.characters 为空）</div></div>`;
  } else {
    body.innerHTML = `<div class="panel"><h3>美术</h3>
      <div class="kv">
        <div class="k">画幅</div><div class="v">${d.spec.width}×${d.spec.height}</div>
        <div class="k">渲染帧率</div><div class="v">${d.spec.render_fps} fps</div>
        <div class="k">交付帧率</div><div class="v">${d.spec.fps} fps</div>
      </div>
      <div class="empty" style="margin-top:10px">场景美术卡待录入（assets.scenes 为空）</div></div>`;
  }
}

/* ================= 分镜页 ================= */
async function renderStoryboard() {
  const d = S.storyboard;
  if (!d) return;
  $("#sbProgress").innerHTML = progressHTML(d.progress);
  $("#sbParams").innerHTML = (d.params || []).map(p =>
    `<span class="pill"><b>${esc(p.k)}</b>${esc(p.label)} <span>${esc(p.value)}</span></span>`).join("");

  $("#sbGrid").innerHTML = (d.cards || []).map(c => `
    <div class="shot-card" title="${esc(c.content)}">
      <div class="sc-img">
        ${c.cover ? `<img loading="lazy" src="${esc(c.cover)}" alt="">`
          : `<div class="ph">${esc(c.src)}</div>`}
        <span class="sc-badge">${esc(c.id)}</span>
        <span class="sc-state ${c.state}">${c.state === "done" ? "已渲" : c.state === "todo" ? "待渲" : "静态"}</span>
      </div>
      <div class="sc-body">
        <div class="sc-title">${esc(c.content || c.id)}</div>
        <div class="sc-sub">${c.frames}f · ${c.sec}s · ${esc(c.shot)}</div>
        <span class="sc-tag ${esc(c.src)}">${esc(c.src)}</span>
      </div>
    </div>`).join("");
}

/* ================= 出图页 ================= */
function renderAssets() {
  const d = S.assets;
  if (!d) return;
  $("#assetStat").textContent = `静帧 ${d.counts.stills} 张 · 音频 ${d.counts.wavs} 条`;
  $("#stillGrid").innerHTML = (d.stills || []).map(s => `
    <div class="shot-card">
      <div class="sc-img">${s.url ? `<img loading="lazy" src="${esc(s.url)}" alt="">` : `<div class="ph">缺失</div>`}</div>
      <div class="sc-body">
        <div class="sc-title">${esc(s.file)}</div>
        <div class="sc-sub">${kb(s.size)}</div>
        ${s.used_by.length ? `<span class="sc-tag">${s.used_by.join(" ")}</span>` : ""}
      </div>
    </div>`).join("");
  $("#wavTable").innerHTML = `<div class="tbl-wrap"><table>
    <thead><tr><th>文件</th><th>大小</th><th>md5</th><th>状态</th></tr></thead><tbody>
    ${(d.wavs || []).map(w => `<tr>
      <td class="mono">${esc(w.file)}</td><td class="num">${kb(w.size)}</td>
      <td class="mono">${esc((w.md5 || "").slice(0, 12))}</td>
      <td>${w.exists ? '<span class="stat-ok">在</span>' : '<span class="stat-warn">缺</span>'}</td>
    </tr>`).join("")}</tbody></table></div>`;
}

/* ================= 段落页 ================= */
function renderSegments() {
  const d = S.segments;
  if (!d) return;
  const segs = d.segments || [];
  const done = segs.filter(s => s._state === "done").length;
  const todo = segs.filter(s => s._state === "todo").length;
  const stat = segs.filter(s => s._state === "static").length;
  $("#segStat").textContent = `${segs.length} 段 / ${d.total_frames} 帧 · 已渲 ${done} · 待渲 ${todo} · 静态 ${stat}`;

  $("#tl").innerHTML = segs.map(s => {
    const w = (s.frames / d.total_frames * 100).toFixed(4);
    const cls = s._state === "todo" ? "todo" : "s-" + s.src;
    return `<div class="tseg ${cls}" style="width:${w}%"
      title="${esc(s.id)} · ${esc(s.src)} · ${s.frames}f · ${s._sec}s · ${esc(s.content || "")}"></div>`;
  }).join("");

  const cnt = {};
  segs.forEach(s => cnt[s.src] = (cnt[s.src] || 0) + 1);
  const LAB = { a2v: "对口型 a2v", vo: "画外音 vo", i2v: "i2v 已有段", still: "静帧待决策", black: "黑场" };
  $("#tlLegend").innerHTML = Object.keys(cnt).map(k =>
    `<span><i class="tseg s-${k}" style="width:10px;height:10px;border-radius:2px"></i>${LAB[k] || k} ${cnt[k]}</span>`
  ).join("") + `<span><i class="tseg todo" style="width:10px;height:10px;border-radius:2px"></i>待渲</span>`;

  $("#segTable").innerHTML = `<div class="tbl-wrap"><table>
    <thead><tr><th>ID</th><th>镜</th><th>类型</th><th>内容</th><th>帧</th><th>秒</th>
    <th>帧区间</th><th>状态</th><th>备注</th></tr></thead><tbody>
    ${segs.map(s => `<tr>
      <td class="mono">${esc(s.id)}</td><td>${esc(s.shot)}</td>
      <td><span class="sc-tag ${esc(s.src)}">${esc(s.src)}</span></td>
      <td>${esc(s.content || "")}</td><td class="num">${s.frames}</td>
      <td class="num">${s._sec}s</td><td class="num">${s.start_frame}–${s.end_frame}</td>
      <td>${s._state === "done" ? '<span class="stat-ok">已渲</span>'
          : s._state === "todo" ? '<span class="stat-warn">待渲</span>'
          : '<span class="stat">静态</span>'}</td>
      <td style="color:var(--dim)">${esc(s.notes || "")}</td>
    </tr>`).join("")}</tbody></table></div>`;
}

/* ================= 角色 / 美术页 ================= */
function renderCharacters() {
  const d = S.assets;
  const chars = (d && d.characters) || [];
  $("#charBox").innerHTML = chars.length ? `<div class="panel"><h3>角色卡</h3>
    <table><thead><tr><th>ID</th><th>名称</th><th>参考图</th><th>音色</th><th>情绪</th></tr></thead><tbody>
    ${chars.map(c => `<tr><td>${esc(c.id)}</td><td>${esc(c.name)}</td>
      <td class="mono">${c.reference_image
        ? `<img class="char-thumb" src="/media/still/${encodeURIComponent((c.reference_image||"").split("/").pop())}" alt="${esc(c.name)}" loading="lazy">`
        : "—"}</td>
      <td>${esc(c.voice_id || "—")}</td><td>${esc((c.voice_emotions || []).join(", "))}</td></tr>`).join("")}
    </tbody></table></div>` :
    `<div class="empty">角色卡待录入。schema 已预留 assets.characters：id / name / reference_image / voice_id / voice_emotions</div>`;
}
function renderArt() {
  const d = S.assets;
  const scenes = (d && d.scenes) || [];
  const stills = (d && d.stills) || [];
  $("#artBox").innerHTML = `
    <div class="panel"><h3>场景卡</h3>
      ${scenes.length ? `<table><thead><tr><th>ID</th><th>参考图</th><th>Prompt</th></tr></thead><tbody>
        ${scenes.map(s => `<tr><td>${esc(s.id)}</td>
          <td class="mono">${esc((s.reference_image || "").split("/").pop())}</td>
          <td style="color:var(--dim)">${esc((s.prompt || "").slice(0, 160))}…</td></tr>`).join("")}
        </tbody></table>` : `<div class="empty">场景卡待录入</div>`}
    </div>
    <div class="panel"><h3>静帧台账（md5 校验）</h3>
      <div class="tbl-wrap"><table><thead><tr><th>文件</th><th>md5</th><th>大小</th><th>被引用</th></tr></thead><tbody>
      ${stills.map(s => `<tr><td class="mono">${esc(s.file)}</td>
        <td class="mono">${esc((s.md5 || "").slice(0, 12))}</td><td class="num">${kb(s.size)}</td>
        <td class="mono">${esc((s.used_by || []).join(" "))}</td></tr>`).join("")}
      </tbody></table></div>
    </div>`;
}

/* ================= 配音页 ================= */
function renderVoice() {
  const d = S.voice;
  if (!d) return;
  const c = d.counts || {};
  $("#voiceStat").textContent =
    `${c.segments_with_audio} 段台词 · md5 通过 ${c.md5_verified} · 失败 ${c.md5_failed} · 缺文件 ${c.missing}`;

  const t = d.tts_engine || {};
  $("#ttsBox").innerHTML = Object.entries({
    "引擎": t.name || "—",
    "在线": t.online ? "是" : "否",
    "地址": t.api || "—",
    "可做": (t.can_do || []).join("、") || "—",
    "限制": (t.limits || []).join("、") || "—",
    "说明": t.note || "—",
  }).map(([k, v]) => `<div class="k">${esc(k)}</div><div class="v">${esc(v)}</div>`).join("")
    + (d.warnings || []).map(w => `<div class="k">提示</div><div class="v">${esc(w)}</div>`).join("");

  $("#voiceTable").innerHTML = `<div class="tbl-wrap"><table>
    <thead><tr><th>段</th><th>镜</th><th>类型</th><th>台词</th><th>文件</th><th>md5</th>
    <th>帧/槽位</th><th>补静音</th><th>状态</th></tr></thead><tbody>
    ${(d.rows || []).map(r => `<tr>
      <td class="mono">${esc(r.seg)}</td><td>${esc(r.shot)}</td>
      <td><span class="sc-tag ${esc(r.src)}">${esc(r.src)}</span></td>
      <td>${esc(r.line)}</td>
      <td class="mono">${esc(r.file)}</td>
      <td class="mono">${esc((r.md5 || "").slice(0, 10))}</td>
      <td class="num">${r.wav_frames ?? "—"}/${r.slot_frames ?? "—"}</td>
      <td class="num">${r.tail_pad_frames ?? 0}</td>
      <td>${!r.exists ? '<span class="stat-warn">缺</span>'
        : r.md5_ok === false ? '<span class="stat-warn">md5不符</span>'
        : '<span class="stat-ok">在</span>'}</td>
    </tr>`).join("")}</tbody></table></div>`;
}

/* ================= 验收页 ================= */
function renderAcceptance() {
  const d = S.acceptance;
  if (!d) return;
  const st = { known: "已实测", pending: "待实测", partial: "部分", manual: "需目视" };
  $("#accStat").textContent = `${(d.checks || []).length} 项 · ${d.segments_total} 段 / ${d.total_frames} 帧`;
  $("#accChecks").innerHTML = `<div class="tbl-wrap"><table>
    <thead><tr><th>项目</th><th>阈值</th><th>实测</th><th>状态</th><th>计算方式</th><th>依据</th></tr></thead><tbody>
    ${(d.checks || []).map(c => `<tr>
      <td><b>${esc(c.label)}</b></td>
      <td class="mono">${esc(c.threshold ?? "—")}</td>
      <td class="mono">${esc(c.measured ?? "—")}</td>
      <td>${st[c.state] || esc(c.state)}</td>
      <td style="color:var(--dim)">${esc(c.method || "—")}</td>
      <td style="color:var(--dim)">${esc(c.basis || "—")}${c.note ? "<br><b style='color:var(--warn)'>" + esc(c.note) + "</b>" : ""}</td>
    </tr>`).join("")}</tbody></table></div>
    <div class="empty" style="margin-top:8px">${esc(d.note || "")}</div>`;

  $("#accFilms").innerHTML = (d.films || []).length ? (d.films || []).map(f => `
    <div class="film"><a href="${esc(f.url)}" target="_blank">${esc(f.name)}</a>
      <span class="m">${kb(f.size)} · ${esc(f.mtime)}</span></div>`).join("")
    : `<div class="empty">还没有成片</div>`;
}

/* ================= 发布页 ================= */
function renderDelivery() {
  const d = S.delivery;
  if (!d) return;
  $("#filmList").innerHTML = (d.films || []).length ? (d.films || []).map(f => `
    <div class="film"><a href="${esc(f.url)}" target="_blank">${esc(f.name)}</a>
      <span class="m">${kb(f.size)} · ${esc(f.mtime)}</span></div>`).join("")
    : `<div class="empty">还没有成片</div>`;

  const dl = d.delivery || {}, sp = d.spec || {}, am = d.audio_master || {};
  $("#delivBox").innerHTML = Object.entries({
    "画幅": `${sp.width}×${sp.height} (9:16)`,
    "帧率": `${sp.fps} fps（渲染 ${sp.render_fps}）`,
    "容器": dl.container, "编码": `${dl.video_codec} + ${dl.audio_codec}`,
    "BGM 上限": `${dl.bgm_lufs} LUFS`,
    "字幕": dl.subtitle_file || "未生成",
    "封面": dl.cover_image || "未生成",
    "音轨母版": am.file ? am.file.split("/").pop() : "缺",
    "音画偏移": am.max_offset_ms ?? "—",
  }).map(([k, v]) => `<div class="k">${esc(k)}</div><div class="v">${esc(v)}</div>`).join("");

  const g = d.gaps || {};
  const dec = g.needs_decision_static || [], need = g.needs_new_asset || [];
  const gapHtml = (dec.length + need.length)
    ? (dec.map(x => `<div class="gap"><div class="h"><b>${esc(x.id)}</b>
        <span class="n">镜${esc(x.shot)} · ${x.frames}帧 · ${(x.frames / 24).toFixed(2)}s</span></div>
        <div class="need">${esc(x.needs || x.notes || "")}</div></div>`).join("") +
      (need.map(x => `<div class="gap"><div class="h"><b>${esc(x.id)}</b>
        <span class="n">镜${esc(x.shot)} · ${x.frames}帧</span></div>
        <div class="need">${esc(x.needs || x.notes || "")}</div></div>`).join("")))
    : `<div class="empty">没有缺口</div>`;
  $("#delivGaps").innerHTML = gapHtml;
}

/* ================= 动作 ================= */
function openDrawer(title) { $("#drawerTitle").textContent = title; $("#drawer").classList.add("open"); }
function closeDrawer() { $("#drawer").classList.remove("open"); }

async function act(name, payload) {
  openDrawer(`执行 ${name}`);
  $("#drawerLog").textContent = "启动中…";
  const r = await fetch("/api/action", {
    method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ name, ...(payload || {}) }),
  });
  const j = await r.json();
  if (!j.ok) { $("#drawerLog").textContent = j.msg || "启动失败"; return; }
  if (pollTimer) clearInterval(pollTimer);
  pollTimer = setInterval(async () => {
    const s = await api("/api/action");
    $("#drawerTitle").textContent = s.running ? `执行中 ${s.action}（${s.started}）` : `执行结束 ${s.action} rc=${s.rc}`;
    $("#drawerLog").textContent = (s.log || []).join("\n");
    $("#drawerLog").scrollTop = $("#drawerLog").scrollHeight;
    if (!s.running) {
      clearInterval(pollTimer); pollTimer = null;
      loadPage(currentPage());
      loadOverview();
    }
  }, 1500);
}

let _page = "script";
const currentPage = () => _page;

$("#btnSync").onclick = () => act("sync");
$("#btnRender").onclick = () => act("render");
$("#btnConcat").onclick = () => act("concat");
$("#btnPipeline").onclick = () => act("render");
$("#btnVerify").onclick = () => act("verify");
$("#btnGenScript").onclick = () => {
  openDrawer("生成这集台词");
  $("#drawerLog").textContent =
    "台词生成走写作模型（DeepSeek）。\n" +
    "当前 episode.json 的 shots[].text 为空，需由模型按镜头表回填。\n" +
    "下一步：接写作模型 API，按 shots 顺序生成 text 并写回 episode.json。";
};


/* ---------- 多项目切换 ---------- */
async function loadProjects() {
  const d = await api("/api/projects");
  const sel = $("#epSwitch");
  if (!sel || d.error) return;
  const cur = d.current || "";
  sel.innerHTML = (d.projects || [])
    .map(p => `<option value="${esc(p.code)}"${p.code === cur ? " selected" : ""}>${esc(p.code)}${p.title && p.title !== p.code ? " · " + esc(p.title) : ""}</option>`)
    .join("");
  if (!(d.projects || []).some(p => p.code === cur) && cur) {
    sel.insertAdjacentHTML("afterbegin", `<option value="${esc(cur)}" selected>${esc(cur)}</option>`);
  }
}

async function switchProject(code) {
  const r = await api("/api/switch?code=" + encodeURIComponent(code));
  if (r.error) { alert("切换失败：" + r.error); return; }
  // 清缓存：所有页的数据都是上一个项目的
  for (const k of Object.keys(S)) delete S[k];
  await loadOverview();
  await loadPage(currentPage());
  await loadProjects();
}

$("#epSwitch").addEventListener("change", (e) => switchProject(e.target.value));

/* ================= 载入 ================= */
async function loadOverview() {
  const ov = await api("/api/overview");
  if (!ov.error) { S.overview = ov; renderEngines(ov); }
}

async function loadPage(p) {
  _page = p;
  if (p === "script") { S.script = await api("/api/script"); renderScript(); }
  else if (p === "storyboard") { S.storyboard = await api("/api/storyboard"); renderStoryboard(); }
  else if (p === "assets") { S.assets = await api("/api/assets"); renderAssets(); }
  else if (p === "segments") { S.segments = await api("/api/segments"); renderSegments(); }
  else if (p === "voice") { S.voice = await api("/api/voice"); renderVoice(); }
  else if (p === "characters") { S.assets = S.assets || await api("/api/assets"); renderCharacters(); }
  else if (p === "art") { S.assets = S.assets || await api("/api/assets"); renderArt(); }
  else if (p === "acceptance") { S.acceptance = await api("/api/acceptance"); renderAcceptance(); }
  else if (p === "delivery") { S.delivery = await api("/api/delivery"); renderDelivery(); }
}

(async function boot() {
  await loadProjects();
  await loadOverview();
  await loadPage("script");
  setInterval(loadOverview, 10000);
})();
