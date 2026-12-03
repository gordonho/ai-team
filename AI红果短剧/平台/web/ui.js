/* 短剧制作平台 —— 交互基建
 *
 * 为什么单独一个文件：
 * 原来的界面用了 12 个原生 alert() + 7 个 confirm() + 2 个 prompt()。
 * 原生弹窗会**阻塞整个页面事件循环**，界面卡住、无法滚动、
 * 用户只能点「好」才能继续 —— 而且「已保存」这种好消息也用弹窗，
 * 打断感极强。
 *
 * 这里提供三件套：
 *   toast(msg, kind)     非阻塞提示，右上角自动消失
 *   confirmBox(msg)      返回 Promise 的确认框，替代 confirm()
 *   promptBox(msg)       返回 Promise 的输入框，替代 prompt()
 *
 * 还有一个 busy(btn) 用于按钮防重：请求进行中禁用按钮并显示转圈，
 * 避免用户连点触发多次渲染（那会真的烧卡时）。
 */
(function () {
  "use strict";

  /* ---------------- toast ---------------- */
  let box = null;
  function toastBox() {
    if (box) return box;
    box = document.createElement("div");
    box.className = "toast-wrap";
    box.setAttribute("role", "status");
    box.setAttribute("aria-live", "polite");
    document.body.appendChild(box);
    return box;
  }

  const ICONS = { ok: "✓", err: "✕", warn: "!", info: "i" };

  function toast(msg, kind, ms) {
    kind = kind || "ok";
    const b = toastBox();
    const el = document.createElement("div");
    el.className = "toast toast-" + kind;
    el.innerHTML = `<i class="toast-i">${ICONS[kind] || "i"}</i><span>${
      String(msg ?? "").replace(/[&<>"]/g,
        (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]))
      }</span>`;
    b.appendChild(el);
    // 触发动画（下一帧加 active，避免刚插入就播放）
    requestAnimationFrame(() => el.classList.add("on"));
    const life = ms || (kind === "err" ? 7000 : 3200);
    const timer = setTimeout(() => {
      el.classList.remove("on");
      setTimeout(() => el.remove(), 260);
    }, life);
    el.addEventListener("click", () => {
      clearTimeout(timer);
      el.classList.remove("on");
      setTimeout(() => el.remove(), 260);
    });
    return el;
  }

  /* ---------------- confirm ---------------- */
  function confirmBox(msg, opts) {
    opts = opts || {};
    return new Promise((resolve) => {
      const ov = document.createElement("div");
      ov.className = "confirm-ov";
      ov.innerHTML = `
        <div class="confirm-box" role="dialog" aria-modal="true">
          <div class="confirm-title">${opts.title || "确认"}</div>
          <div class="confirm-msg">${String(msg ?? "").replace(/[&<>"]/g,
            (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]))
            .replace(/\n/g, "<br>")}</div>
          ${opts.detail ? `<div class="confirm-detail">${opts.detail}</div>` : ""}
          <div class="confirm-foot">
            <button class="btn ghost" data-x="0">${opts.cancelText || "取消"}</button>
            <button class="btn ${opts.danger ? "danger" : "primary"}" data-x="1">${
              opts.okText || "确定"}</button>
          </div>
        </div>`;
      document.body.appendChild(ov);
      const done = (v) => {
        ov.classList.remove("on");
        setTimeout(() => ov.remove(), 200);
        document.removeEventListener("keydown", onKey);
        resolve(v);
      };
      const onKey = (e) => {
        if (e.key === "Escape") done(false);
        if (e.key === "Enter") done(true);
      };
      document.addEventListener("keydown", onKey);
      ov.addEventListener("click", (e) => {
        const b = e.target.closest("[data-x]");
        if (b) return done(b.dataset.x === "1");
        if (e.target === ov) done(false);
      });
      requestAnimationFrame(() => ov.classList.add("on"));
      const ok = ov.querySelector('[data-x="1"]');
      if (ok) ok.focus();
    });
  }

  /* ---------------- prompt ---------------- */
  function promptBox(msg, opts) {
    opts = opts || {};
    // 有 contextLabel 时多给一个可编辑的「背景」输入框：
    // AI 会把它作为上下文，用户可以删改，清空则完全不用背景。
    const hasCtx = opts.contextLabel !== undefined || opts.contextValue !== undefined;
    return new Promise((resolve) => {
      const ov = document.createElement("div");
      ov.className = "confirm-ov";
      ov.innerHTML = `
        <div class="confirm-box" role="dialog" aria-modal="true">
          <div class="confirm-title">${opts.title || "请填写"}</div>
          <div class="confirm-msg">${String(msg ?? "").replace(/[&<>"]/g,
            (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]))
            .replace(/\n/g, "<br>")}</div>
          <textarea class="confirm-input" rows="3" placeholder="${
            escAttr(opts.placeholder || "")}">${escAttr(opts.value || "")}</textarea>
          ${hasCtx ? `<div class="confirm-msg confirm-ctx-label">${
            escAttr(opts.contextLabel || "AI 会参考的背景（可直接修改，清空则不用）")}</div>
          <textarea class="confirm-input confirm-context" rows="6" placeholder="${
            escAttr(opts.contextPlaceholder || "")}">${
            escAttr(opts.contextValue || "")}</textarea>` : ""}
          <div class="confirm-foot">
            <button class="btn ghost" data-x="0">取消</button>
            <button class="btn primary" data-x="1">${opts.okText || "确定"}</button>
          </div>
        </div>`;
      document.body.appendChild(ov);
      const ta = ov.querySelector(".confirm-input");
      const ctxTa = ov.querySelector(".confirm-context");
      const val = () => hasCtx
        ? { value: ta.value, context: ctxTa ? ctxTa.value : "" }
        : ta.value;
      const done = (v) => {
        ov.classList.remove("on");
        setTimeout(() => ov.remove(), 200);
        document.removeEventListener("keydown", onKey);
        resolve(v);
      };
      const onKey = (e) => {
        if (e.key === "Escape") done(null);
        if (e.key === "Enter" && (e.metaKey || e.ctrlKey)) done(val());
      };
      document.addEventListener("keydown", onKey);
      ov.addEventListener("click", (e) => {
        const b = e.target.closest("[data-x]");
        if (b) return done(b.dataset.x === "1" ? val() : null);
        if (e.target === ov) done(null);
      });
      requestAnimationFrame(() => {
        ov.classList.add("on");
        ta.focus();
        ta.select();
      });
    });
  }
  function escAttr(s) {
    return String(s ?? "").replace(/[&<>"]/g,
      (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
  }

  /* ---------------- 按钮防重 ---------------- */
  const busySet = new WeakSet();
  function busy(btn, on) {
    if (!btn) return;
    if (on) {
      if (busySet.has(btn)) return true;   // 已经在跑
      busySet.add(btn);
      btn.classList.add("btn-busy");
      btn.disabled = true;
      return false;
    }
    busySet.delete(btn);
    btn.classList.remove("btn-busy");
    btn.disabled = false;
    return true;
  }
  function isBusy(btn) { return busySet.has(btn); }

  /* ---------------- 骨架屏 ---------------- */
  function skeleton(host, rows) {
    if (!host) return;
    host.innerHTML = `<div class="skel">${
      Array.from({ length: rows || 4 }, () => "<div class='skel-row'></div>").join("")
    }</div>`;
  }

  window.UI = { toast, confirmBox, promptBox, busy, isBusy, skeleton };
})();
