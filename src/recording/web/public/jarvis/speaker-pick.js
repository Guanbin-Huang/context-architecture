(() => {
  const b = document.getElementById("app"),
    d = (t, e = document) => e.querySelector(t),
    r = (t, e, n) => {
      const o = document.createElement(t);
      return (o.className = e), n && (o.textContent = n), o;
    },
    m = (t, e, n = "") => {
      const o = r("button", n, t);
      return (o.type = "button"), (o.onclick = e), o;
    },
    T = r(
      "style",
      "",
      `
    .row[data-start] .spk.jp-hit{cursor:pointer;touch-action:manipulation;min-height:30px;position:relative}
    .jp-hit:after{content:"";position:absolute;inset:-5px -3px}
    .row[data-start] .spk.jp-hit[data-jp-name]{font-size:0!important}
    .row[data-start] .spk.jp-hit[data-jp-name]>*{display:none}
    .row[data-start] .spk.jp-hit[data-jp-name]:before{content:attr(data-jp-name);font-size:14px;color:var(--fg);white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
    .row[data-start] .spk.jp-hit[data-jp-name] .jp-icon{display:inline-grid;place-items:center;order:-1;border-radius:50%;background:#126e74;color:white;min-width:24px;height:24px;font-size:12px;font-weight:600}
    #jp-modal,#jp-toast{background:var(--surface,#fff);color:var(--fg,#172437);box-shadow:0 -3px 38px #0f203424;box-sizing:border-box;font:15px/1.55 -apple-system,sans-serif}
    #jp-modal{position:fixed;inset:auto 0 0;padding:16px 18px calc(22px + env(safe-area-inset-bottom));margin:auto;width:min(100%,510px);max-width:none;border:0;border-radius:21px 21px 0 0;max-height:80dvh;overflow:auto;overscroll-behavior:contain}
    #jp-modal::backdrop{background:#15273a44}
    #jp-modal .jp-bar{display:flex;align-items:center;justify-content:space-between;gap:10px}
    #jp-modal strong{font-weight:650;font-size:19px}
    #jp-modal .jp-meta{color:var(--muted);font-size:13px;margin:7px 0}
    #jp-modal .jp-scope{color:var(--accent);font-weight:550;margin:12px 0}
    #jp-modal .jp-q{border-left:3px solid var(--accent);padding:0 10px;overflow-wrap:anywhere;max-height:88px;overflow:auto}
    #jp-modal .jp-grid{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:8px;margin:14px 0}
    #jp-modal button,#jp-toast button{color:var(--accent,#126e74);background:transparent;font:inherit;min-height:44px;cursor:pointer;border:none;border-radius:12px;padding:0 8px}
    #jp-modal .jp-grid button{background:color-mix(in srgb,var(--accent) 9%,transparent);overflow-wrap:anywhere;font-weight:550}
    #jp-modal button.jp-primary{color:white;background:#126e74;min-width:72px}
    #jp-modal button:disabled{opacity:.55}
    #jp-modal input{flex:1;min-width:0;height:44px;padding:0 12px;font-size:16px;border:1px solid var(--line,#bbb);border-radius:12px;background:transparent;color:inherit}
    #jp-modal .jp-error{color:#c74a30}
    #jp-toast{display:flex;align-items:center;justify-content:space-between;gap:8px;border-radius:14px;position:fixed;bottom:calc(16px + env(safe-area-inset-bottom));left:50%;transform:translateX(-50%);z-index:10000;width:min(92%,470px);padding:7px 13px}
    #jp-toast button{flex:none}
  `,
    );
  document.head.append(T);
  const a = r("dialog", "");
  (a.id = "jp-modal"),
    a.setAttribute("aria-label", "选择说话人"),
    document.body.append(a);
  const g = new WeakMap(),
    v = async (t, e) => {
      const n = await fetch("/api/speaker-pick/" + t, {
          method: "POST",
          cache: "no-store",
          headers: { "Content-Type": "application/json", "X-Jarvis": "1" },
          body: JSON.stringify(e),
          signal: AbortSignal.timeout(t === "inspect" ? 9e3 : 3e4),
        }).catch((p) => {
          throw Error(
            t === "inspect"
              ? "暂时无法读取，请稍后重试"
              : "还没收到保存回执，请先刷新核对",
          );
        }),
        o = await n.json();
      if (!n.ok)
        throw Error(
          typeof o.detail == "string" ? o.detail : "设置失败，请重试",
        );
      return o;
    },
    y = (t) =>
      !t || t === "S?"
        ? "未识别"
        : /^S\d+$/.test(t)
          ? "说话人 " + t.slice(1)
          : t;
  function E(t, e) {
    const n = e.changes || { [t]: e.name };
    for (const o of b.querySelectorAll(".row[data-start] .spk")) {
      const p = o.closest("[data-start]"),
        s = n[p.dataset.start];
      s &&
        g.set(o, {
          name: s,
          start: p.dataset.start,
          text: d(".text", p)?.textContent,
        });
    }
    k();
  }
  function k() {
    for (const t of b.querySelectorAll(".row[data-start] .spk")) {
      const e = t.closest("[data-start]");
      if (!d(".text:not(.err)", e)) continue;
      const n = g.get(t);
      n &&
        (n.start !== e.dataset.start || n.text !== d(".text", e).textContent) &&
        g.delete(t);
      const o = g.get(t)?.name;
      if (
        (t.classList.contains("jp-hit") ||
          (t.classList.add("jp-hit"),
          t.setAttribute("role", "button"),
          (t.tabIndex = 0)),
        o)
      ) {
        const s = y(o);
        t.dataset.jpName = s;
        let c = d(".jp-icon", t);
        c || ((c = r("span", "jp-icon")), t.append(c));
        const i = /^S(\d+|\?)$/.test(o),
          w = i ? o.slice(1) : [...s][0].toUpperCase();
        c.textContent !== w &&
          ((c.textContent = w),
          (c.style.background = i
            ? "var(--muted)"
            : o === "我"
              ? "var(--accent)"
              : ""));
      } else
        t.dataset.jpName &&
          (delete t.dataset.jpName, d(".jp-icon", t)?.remove());
      const p = t.dataset.jpName || t.lastChild?.textContent || "未识别";
      t.setAttribute("aria-label", "选择说话人，当前" + p);
    }
  }
  let h = 0,
    f = !1;
  function j() {
    h++, a.close();
  }
  function z(t) {
    d("#jp-toast")?.remove();
    const e = r("div", "", t);
    (e.id = "jp-toast"),
      e.setAttribute("role", "status"),
      document.body.append(e),
      setTimeout(() => e.remove(), 4400);
  }
  (a.oncancel = (t) => {
    t.preventDefault(), j();
  }),
    (a.onclick = (t) => {
      t.target === a && t.clientY < a.getBoundingClientRect().top && j();
    });
  function C(...t) {
    const e = r("div", "jp-bar");
    return e.append(...t), e;
  }
  function M(t, e) {
    d("#jp-toast")?.remove();
    const n =
        (e.count || 1) +
        " 句已" +
        (e.name === "S?" ? "重置为未识别" : "改为「" + e.name + "」") +
        (e.learned
          ? " · 已记住声音"
          : e.name === "S?"
            ? ""
            : " · 仅改姓名，声音样本不足"),
      o = r("div", "", n);
    (o.id = "jp-toast"), o.setAttribute("role", "status");
    const p = m("撤销", async () => {
      (p.disabled = !0), (f = !0);
      try {
        const s = await v("undo", { key: e.undo });
        E(t, s), (o.textContent = "已撤销 " + (s.count || 1) + " 句的修改");
      } catch (s) {
        o.textContent = s.message;
      } finally {
        f = !1;
      }
      setTimeout(() => o.remove(), 2400);
    });
    o.append(p), document.body.append(o), setTimeout(() => o.remove(), 9e3);
  }
  async function O(t) {
    if (a.open) return;
    if (f) {
      z("正在保存，请稍候");
      return;
    }
    const e = t.closest("[data-start]"),
      n = { start: e.dataset.start, text: d(".text", e).textContent.trim() },
      o = ++h;
    d("#jp-toast")?.remove();
    const p = C(r("strong", "", "选择说话人"), m("取消", j)),
      s = r("div", "jp-meta", "读取中…"),
      c = r("div", "jp-error");
    a.replaceChildren(p, s, r("div", "jp-q", n.text), c), a.showModal();
    try {
      const i = await v("inspect", n);
      if (o !== h) return;
      if (i.source !== "D3200-XXXX") throw Error("仅支持安克录音豆");
      (n.source = i.source),
        (s.textContent =
          "安克" + " · " + n.start.slice(11, 19) + "　当前 · " + y(i.speaker));
      const w = i.group
          ? "本次对话中「" + y(i.group) + "」的 " + i.count + " 句将一起修改。"
          : "只修改这一句。",
        N = r("div", "jp-grid"),
        x = r("input", "");
      (x.placeholder = "输入新名字"), (x.maxLength = 20);
      const A = async (u) => {
          if (f) return;
          (f = !0),
            (c.textContent = ""),
            a
              .querySelectorAll("button,input")
              .forEach((l) => (l.disabled = !0));
          const q = p.querySelector("button");
          (q.disabled = !1),
            (q.textContent = "收起"),
            c.setAttribute("role", "status"),
            (c.textContent = "正在保存…");
          try {
            const l = await v("set", { ...n, name: u, revision: i.revision });
            E(n.start, l), a.close(), M(n.start, l);
          } catch (l) {
            a.open
              ? ((c.textContent = l.message), (q.textContent = "取消"))
              : z(l.message);
          } finally {
            (f = !1),
              a
                .querySelectorAll("button,input")
                .forEach((l) => (l.disabled = !1));
          }
        },
        L = () => {
          x.value.trim() && A(x.value.trim());
        };
      x.onkeydown = (u) => {
        u.key === "Enter" && !u.isComposing && L();
      };
      for (const u of new Set(i.names))
        N.append(m(u, () => A(u), i.speaker === u ? "jp-primary" : ""));
      a.append(
        r("div", "jp-scope", w),
        N,
        C(x, m("确定", L, "jp-primary")),
        C(
          m("重置为未识别", () => A("")),
          m("试听这句", () => {
            j(), d(".play", e)?.click();
          }),
        ),
        r(
          "div",
          "jp-meta",
          "选人后立即生效，可撤销。合适的声音样本会保存在 Mini，供贾维斯以后辨认。",
        ),
      );
    } catch (i) {
      o === h && (s.textContent = i.message);
    }
  }
  for (const t of [
    "pointerdown",
    "touchstart",
    "mousedown",
    "contextmenu",
    "click",
    "keydown",
  ])
    b.addEventListener(
      t,
      (e) => {
        const n = e.target.closest?.(".row[data-start] .spk.jp-hit");
        n &&
          ((t === "keydown" && !["Enter", " "].includes(e.key)) ||
            (e.stopPropagation(),
            (t === "click" || t === "keydown") && (e.preventDefault(), O(n))));
      },
      !0,
    );
  let S = 0;
  new MutationObserver(() => {
    S ||
      (S = requestAnimationFrame(() => {
        (S = 0), k();
      }));
  }).observe(b, { childList: !0, subtree: !0 }),
    k();
})();
