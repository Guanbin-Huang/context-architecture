(() => {
  "use strict";
  const J = (e, n = document) => n.querySelector(e),
    s = (e, n, t) => {
      const i = document.createElement(e);
      return (i.className = n), t && (i.textContent = t), i;
    },
    p = (e, n, t) => {
      const i = s("button", n, e);
      i.type = "button";
      for (const a of ["pointerdown", "touchstart", "mousedown", "contextmenu"])
        i.addEventListener(a, (o) => o.stopPropagation());
      return (
        (i.onclick = (a) => {
          a.stopPropagation(), t();
        }),
        i
      );
    },
    ae = s(
      "style",
      "",
      `
  .caps .row[data-start].j-anchor{position:relative}
  .caps .row.j-anchor .t{padding-right:72px}
  .caps .row.j-anchor .spk{max-width:29vw;overflow:hidden;text-overflow:ellipsis}
  .j-ask,.j-box,#jarvis button{font:inherit;cursor:pointer;touch-action:manipulation;border:0;color:var(--j-blue);background:var(--j-tint);border-radius:13px;padding:0 13px;min-height:42px;font-size:14px;font-weight:600}
  .j-ask,.j-box,#jarvis{--j-blue:#205cce;--j-tint:#eaf1ff;--j-dim:#657082;--j-paper:#fff;--j-ink:#14243c;--j-edge:#dee5ee}
  .caps .row .j-ask,.j-box{font-size:13px;line-height:26px;min-height:26px;padding:0 10px;white-space:nowrap;position:absolute;right:0;top:9px}
  .caps .row:not(.caption) .j-ask{position:relative;top:0;grid-column:3;justify-self:end}
  .j-ask:after,.j-box:after{content:"";position:absolute;inset:-7px 0}
  .j-ask.j-active,.j-box.j-active{color:white;background:#255ed5}
  .j-head .j-meta + .status:has(span) span{display:none}.j-head .j-meta + .status:has(span)::after{content:"查看同步进度 ›"}
  .head.j-head{position:relative;padding-bottom:5px}.j-head .status{margin-right:146px}
  .j-head .j-box{top:auto;bottom:0}.j-box.j-floating{position:fixed;z-index:5;top:8px;right:10px;box-shadow:0 2px 9px #00265418}
  #jarvis{padding:0;border:0;background:var(--j-paper);color:var(--j-ink);border-radius:22px 22px 0 0;width:min(100%,520px);max-width:none;max-height:83dvh;position:fixed;margin:auto auto 0;box-sizing:border-box;box-shadow:0 -8px 40px #13234418;overflow:auto;overscroll-behavior:contain;font:15px/1.55 -apple-system,BlinkMacSystemFont,sans-serif;text-align:left}
  #jarvis::backdrop{background:#10254035}
  #jarvis .j-bar{display:flex;align-items:center;justify-content:space-between;position:sticky;top:0;background:var(--j-paper);z-index:1;padding:10px 18px 7px;border-bottom:1px solid var(--j-edge)}
  #jarvis .j-title{font-size:18px;font-weight:700;letter-spacing:-.3px}
  #jarvis .j-body{display:flex;flex-direction:column;gap:13px;padding:15px 18px calc(19px + env(safe-area-inset-bottom))}
  #jarvis .j-quote{border-left:3px solid var(--j-blue);padding-left:12px;max-height:110px;overflow:auto;white-space:pre-wrap}
  #jarvis .j-meta{font-size:12px;color:var(--j-dim);font-weight:450}
  #jarvis .j-line{display:flex;align-items:center;justify-content:space-between;gap:8px;flex-wrap:wrap}
  #jarvis .j-list{display:flex;flex-direction:column;gap:9px}
  #jarvis .j-entry{padding:10px 12px;text-align:left;line-height:1.5;overflow-wrap:anywhere;white-space:normal}
  #jarvis button.j-quiet{padding:0 6px;background:none;color:var(--j-dim)}
  #jarvis button.j-main{background:#255ed5;color:white;flex:1}
  #jarvis button:disabled{opacity:.48}
  #jarvis button:active,.j-ask:active,.j-box:active{opacity:.65}
  #jarvis .j-msg{white-space:pre-wrap;overflow-wrap:anywhere;user-select:text;-webkit-user-select:text;line-height:1.62;font-size:16px}
  #jarvis .j-q{background:var(--j-tint);padding:9px 13px;border-radius:15px 15px 3px 15px;align-self:flex-end;max-width:90%}
  #jarvis .j-listen{color:var(--j-blue);font-variant-numeric:tabular-nums;font-weight:550}
  #jarvis .j-bad{color:#cb593a;font-size:14px}
  #jarvis textarea{background:var(--j-paper);color:inherit;font-size:16px;font-family:inherit;line-height:1.5;resize:vertical;border:1px solid var(--j-edge);border-radius:13px;min-height:74px;box-sizing:border-box;width:100%;padding:10px 12px}
  #jarvis textarea:focus{outline:2px solid var(--j-blue)}
  @media(prefers-color-scheme:dark){.j-ask,.j-box,#jarvis{--j-blue:#a4c7ff;--j-tint:#223753;--j-dim:#acb6c4;--j-paper:#191e27;--j-ink:#f4f7fc;--j-edge:#354151}}
  `,
    );
  document.head.append(ae);
  const d = s("dialog", "");
  (d.id = "jarvis"),
    d.setAttribute("aria-label", "贾维斯 Jarvis"),
    document.body.append(d);
  let r = 0,
    w,
    q = null,
    l = { items: [] },
    H = !1,
    V = 0;
  const B = () => location.pathname.replace(/\/$/, "") === "/live",
    Z = (e) => e.start.slice(11, 19),
    ee = { busy: "回答中", pending: "待确认", done: "看回答", failed: "重试" },
    E = async (e, n) => {
      const t = new AbortController(),
        i = setTimeout(() => t.abort(), e === "voice" ? 25e3 : 12e3);
      try {
        const a = await fetch("/api/quick-ask/" + e, {
          method: n ? "POST" : "GET",
          cache: "no-store",
          signal: t.signal,
          headers: { "Content-Type": "application/json", "X-Jarvis": "1" },
          body: n ? JSON.stringify(n) : void 0,
        });
        if (!a.ok) {
          const o = (await a.json().catch(() => ({}))).detail;
          throw Error(typeof o == "string" ? o : "连接失败，请稍后重试");
        }
        return await a.json();
      } catch (a) {
        throw Error(a.name === "AbortError" ? "网络超时，请重试" : a.message);
      } finally {
        clearTimeout(i);
      }
    },
    P = (...e) => {
      const n = s("div", "j-line");
      return n.append(...e), n;
    },
    h = (e) => s("div", "j-meta", e);
  function te() {
    clearInterval(w), (w = null), r++, (q = null);
  }
  function A() {
    te(), d.close(), S();
  }
  (d.oncancel = (e) => {
    e.preventDefault(), A();
  }),
    (d.onclick = (e) => {
      e.target === d && e.clientY < d.getBoundingClientRect().top && A();
    });
  function O(e) {
    te();
    const n = s("div", "j-body"),
      t = P(s("strong", "j-title", e), p("收起", "j-quiet", A));
    return (
      (t.className = "j-bar"),
      d.replaceChildren(t, n),
      d.open || d.showModal(),
      (d.scrollTop = 0),
      n
    );
  }
  function N() {
    const e = O("贾维斯 Jarvis  ·  分支"),
      n = r;
    e.append(h("正在读取…")),
      E("info")
        .then((t) => {
          if (r !== n) return;
          (l = t),
            e.replaceChildren(),
            e.append(
              p(
                l.actions
                  ? "任务 · " + l.actions + " 条待确认"
                  : "任务 · 微信、飞书、日历、电脑",
                "ja-open",
                () => window.jarvisActions(),
              ),
            );
          const i = p("", "", async () => {
            i.disabled = !0;
            try {
              (l.enabled = (
                await E("switch", { enabled: !l.enabled })
              ).enabled),
                a();
            } catch (o) {
              e.append(s("div", "j-bad", o.message));
            } finally {
              i.disabled = !1;
            }
          });
          function a() {
            (i.textContent = l.enabled ? "已开启" : "已关闭"),
              i.setAttribute("role", "switch"),
              i.setAttribute("aria-checked", String(l.enabled));
          }
          a(),
            e.append(
              P(s("b", "", "语音唤醒"), i),
              h(
                "说「贾维斯，整理一下刚才讲的」或「Jarvis，查一下这个」。识别为本人且指令明确时，自动发送问题和前后各 2 分钟内已有的文字给 GPT。查资料时会用关键词联网。",
              ),
            ),
            e.append(h("最近 6 小时 · 最多 32 条 · 服务重启后清空")),
            l.items.length ||
              e.append(
                s("div", "", "长按字幕，选择「问 AI」，也可以直接开口唤醒。"),
              );
          for (const o of l.items) {
            const v = p("", "j-entry", () => ne(o.id));
            v.append(
              h(Z(o) + "   ·   " + ee[o.state]),
              document.createTextNode(o.question),
            ),
              e.append(v);
          }
          z();
        })
        .catch((t) => {
          r === n &&
            e.replaceChildren(s("div", "j-bad", t.message), p("重试", "", N));
        });
  }
  async function ne(e) {
    const n = O("问 AI"),
      t = r;
    n.append(h("正在读取…"));
    try {
      const i = await E("read", { id: e });
      t === r && M(i);
    } catch (i) {
      t === r && n.replaceChildren(h(i.message), p("返回分支", "", N));
    }
  }
  function M(e, n = 0) {
    const t = O("问 AI"),
      i = r;
    q = e;
    const a = s("div", "j-quote");
    a.append(
      h(
        Z(e) +
          "  ·  前后各 " +
          ((e.seconds || 120) % 60 === 0
            ? (e.seconds || 120) / 60 + " 分钟"
            : e.seconds + " 秒") +
          "内已转写内容",
      ),
      document.createTextNode(e.quote),
    ),
      t.append(a),
      f && t.append(h(f + "。文字提问可以立即发送。"));
    for (const [j, u] of e.turns) {
      const m = s("div", "j-msg"),
        I = u
          .replace(/\[([^\]]+)\]\((https:\/\/[^)\s]+)\)/g, (x, g, C) =>
            g === C ? C : g + " " + C,
          )
          .replace(/\*\*/g, "");
      for (const x of I.split(/(https:\/\/[^\s<>，。；）)]+)/g)) {
        if (!x.startsWith("https://")) {
          m.append(document.createTextNode(x));
          continue;
        }
        const g = s("a", "", x);
        (g.href = x),
          (g.rel = "noreferrer noopener"),
          (g.target = "_blank"),
          m.append(g);
      }
      t.append(s("div", "j-msg j-q", j), m);
    }
    const o = s("div", "j-bad"),
      v = () =>
        requestAnimationFrame(() => {
          r === i && (d.scrollTop = d.scrollHeight);
        });
    if (e.state === "busy") {
      t.append(
        s("div", "j-msg j-q", e.question),
        s("div", "j-listen", "正在回答，可以收起继续聊…"),
        p("看其他分支", "", N),
      ),
        v();
      return;
    }
    if (e.state === "done" && !n) {
      t.append(
        P(
          p("全部分支", "j-quiet", N),
          p("继续问", "j-main", () => M(e, Date.now())),
        ),
      ),
        v();
      return;
    }
    e.state === "pending" && t.append(h("待确认 · 还没发给 GPT")),
      e.state === "failed" &&
        t.append(s("div", "j-bad", "上次没能拿到回答，可以重新发送。"));
    const c = s("textarea", "");
    (c.maxLength = 1e3),
      (c.placeholder = "输入问题，可指定“前后 5 分钟”"),
      c.setAttribute("aria-label", "你的问题"),
      n || (c.value = e.question);
    const k = s("div", "j-list"),
      G = p("发送给 GPT", "j-main", () => R(c.value.trim())),
      Q = p("重新说", "", () => M(e, Date.now()));
    let _ = 0;
    const b = () => {
        clearInterval(w),
          (w = null),
          _++,
          (G.disabled = !c.value.trim()),
          k.replaceChildren(P(Q, G));
      },
      R = async (j) => {
        if (!j) return;
        b();
        const u = t.querySelectorAll("button");
        u.forEach((m) => (m.disabled = !0)),
          (c.disabled = !0),
          (o.textContent = "正在发送…");
        try {
          const m = await E("ask", { id: e.id, question: j });
          i === r && M(m), S();
        } catch (m) {
          if (i !== r) return;
          u.forEach((I) => (I.disabled = !1)),
            (c.disabled = !1),
            (c.value = j),
            b(),
            (o.textContent = m.message);
        }
      };
    if (
      ((c.oninput = b),
      e.state === "ready" &&
        t.append(
          P(
            ...[
              ["怎么接", "给我一句可以自然接下去的话。"],
              ["下一句问什么", "给我一句最值得追问的话。"],
              ["抓重点", "用两句概括刚才的重点。"],
            ].map(([j, u]) => p(j, "", () => R(u))),
          ),
        ),
      t.append(
        c,
        k,
        o,
        h("快捷问题点按即发。GPT 只收文字，追问会带上本分支最近 3 轮。"),
      ),
      n)
    ) {
      let I = function () {
        const x = Date.now() - n;
        (j.textContent = "对贾维斯说  ·  " + Math.floor(x / 1e3) + " / 60 秒"),
          (m.disabled = x < 450),
          x >= 6e4 && u(n + 6e4);
      };
      const j = s("div", "j-listen"),
        u = async (x) => {
          clearInterval(w), (w = null);
          const g = ++_;
          k.replaceChildren(h("等贾维斯同步，正在转成文字…"));
          try {
            const C = await E("voice", { id: e.id, begin: n, end: x });
            if (i !== r || g !== _) return;
            (c.value = C.text),
              (o.textContent = C.text ? "" : "没有听清，请重新说或打字"),
              b();
          } catch (C) {
            if (i !== r || g !== _) return;
            (o.textContent = C.message),
              b(),
              k.append(p("重试刚才这段", "", () => u(x)));
          }
        },
        m = p("说完了", "j-main", () => u(Math.min(Date.now(), n + 6e4)));
      k.append(P(j, m)), (w = setInterval(I, 250)), I();
    } else b();
    e.turns.length && v();
  }
  window.jarvisAskRow = async function ({ start: e, text: n }) {
    const t = Date.now(),
      i = n.trim(),
      a = O("问 AI"),
      o = r;
    a.append(
      s("div", "j-quote", i),
      s("div", "j-listen", "现在就可以对贾维斯说…"),
    );
    try {
      const v = await E("start", { start: e, quote: i });
      r === o && M(v, t);
    } catch (v) {
      r === o && a.replaceChildren(h(v.message));
    }
  };
  const L = p("贾维斯 Jarvis", "j-box", N);
  let f = "",
    y = "",
    U = !1;
  const X = () => location.pathname === "/",
    T = s("a", "card j-recorder");
  (T.href = "/live"),
    (T.style.cssText =
      "display:flex;flex-wrap:wrap;gap:4px 12px;align-items:center;justify-content:space-between;text-decoration:none;color:inherit;margin:8px 0 12px;padding:12px 14px;font-size:13px;line-height:1.45");
  const Y = s("strong", ""),
    W = s("span", "muted");
  T.append(Y, s("span", "muted", "实时字幕 ›"), W), (W.style.width = "100%");
  const D = s("div", "j-meta");
  D.style.cssText =
    "font-size:12px;color:var(--muted);line-height:1.4;margin:3px 0 0";
  function ie(e) {
    const n = e?.devices || [],
      a = n.find((u) => u.device === "D3200-XXXX"),
      o = a?.hw,
      v = Date.now(),
      c = window.jvFresh(o),
      k = v - a?.arrival?.at < 16e3,
      G = Math.max(0, Math.round(a?.behind_s || 0)),
      Q = c && o.link_units_s > 0 && o.link_units_s < 45 && o.xfer_live,
      b = !!a && window.jvStopped(a);
    y = b ? "已停录" : c && o.recording === !0 ? "录制中" : "状态待确认";
    const R = a?.received_to?.slice(11, 19),
      j = b && !!(a.conversation || a.queued > 0 || a.left_s > 2);
    (f =
      (R ? "收到音频至 " + R : "尚未收到音频") +
      " · " +
      (j
        ? "正在整理最后的字幕"
        : b
          ? k
            ? "正在补传"
            : "已停录"
          : k
            ? G < 15
              ? "同步中"
              : (Q ? "蓝牙慢，" : "") + "落后 " + G + " 秒"
            : "等待新音频")),
      z();
  }
  let F = 0;
  window.addEventListener("jv-status", (e) => {
    window.jvPaused ||
      document.hidden ||
      (!B() && !X()) ||
      ((F = Date.now()), ie(e.detail));
  });
  async function $() {
    if (
      window.jvPaused ||
      U ||
      (!B() && !X()) ||
      document.hidden ||
      Date.now() - F < 3500
    )
      return;
    U = !0;
    const e = F;
    try {
      const n = await fetch("/api/status", {
        cache: "no-store",
        signal: AbortSignal.timeout(7e3),
      });
      if (!n.ok) throw Error();
      const t = await n.json();
      e === F && !window.jvPaused && !document.hidden && ie(t);
    } catch {
      e === F && ((y = "状态待确认"), (f = "暂时连不上 Mini，正在重试"), z());
    } finally {
      U = !1;
    }
  }
  window.addEventListener("jv-mode", () => requestAnimationFrame(z)),
    setInterval($, 5e3),
    document.addEventListener("visibilitychange", $),
    window.addEventListener("app-visible", $),
    $();
  function z() {
    const e = X() && J("main");
    if (e && y) {
      const o = "贾维斯 Jarvis · " + y;
      Y.textContent !== o && (Y.textContent = o),
        W.textContent !== f && (W.textContent = f),
        e.firstElementChild !== T && e.prepend(T);
    } else T.isConnected && T.remove();
    if (!B()) {
      d.open && !location.pathname.startsWith("/c/") && A(), L.remove();
      return;
    }
    const n = J(".caps");
    if (!n) return;
    const t = J(".status")?.closest(".head");
    if (t)
      if (
        (t.classList.add("j-head"),
        f && !new URLSearchParams(location.search).get("day"))
      ) {
        const o = n.querySelector(".row[data-start]:not(:has(~.row))")?.dataset
            .start,
          c =
            document.documentElement.classList.contains("jarvis-simple") &&
            o &&
            Date.now() - Date.parse(o) > 9e4 &&
            y === "录制中" &&
            f.includes("同步中")
              ? "录制中 · 上次出字 " + o.slice(11, 19)
              : y === "已停录"
                ? f.includes("正在整理")
                  ? "已停录 · 正在整理最后的字幕"
                  : f.includes("正在补传")
                    ? "已停录 · 正在补传"
                    : "已停录"
                : y +
                  " · " +
                  (document.documentElement.classList.contains("jarvis-simple")
                    ? f.split(" · ").at(-1)
                    : f);
        document.documentElement.classList.toggle(
          "js-listening",
          y === "录制中" && f.includes("同步中"),
        ),
          D.textContent !== c && (D.textContent = c),
          D.parentNode !== t && t.insertBefore(D, J(".status", t));
      } else D.parentNode && D.remove();
    L.classList.toggle("j-floating", !t),
      L.parentNode !== (t || document.body) && (t || document.body).append(L);
    const i = l.items[0],
      a = document.documentElement.classList.contains("jarvis-simple")
        ? l.actions
          ? l.actions + " 条待确认"
          : i?.state === "busy"
            ? "思考中"
            : "Jarvis"
        : l.actions
          ? "贾维斯 · " + l.actions + " 条待确认"
          : i
            ? "贾维斯 Jarvis · " + ee[i.state]
            : "贾维斯 Jarvis";
    L.textContent !== a && (L.textContent = a),
      L.classList.toggle("j-active", !!i || !!l.actions);
  }
  async function S() {
    if (window.jvPaused || H || (!B() && !d.open) || document.hidden) return;
    H = !0;
    const e = r;
    try {
      (l = await E("info")),
        z(),
        q?.state === "busy" &&
          e === r &&
          l.items.find((t) => t.id === q.id)?.state !== "busy" &&
          (await ne(q.id));
    } catch {
    } finally {
      (H = !1), (V = Date.now() + (q?.state === "busy" ? 1400 : 5e3));
    }
  }
  let K = 0;
  new MutationObserver(() => {
    K ||
      window.jvPaused ||
      (K = requestAnimationFrame(() => {
        (K = 0), z();
      }));
  }).observe(J("#app") || document.body, { childList: !0, subtree: !0 }),
    document.addEventListener("visibilitychange", () => {
      document.hidden && w && A(), document.hidden || S();
    }),
    window.addEventListener("app-hidden", () => {
      d.open && q?.state !== "busy" && A();
    }),
    window.addEventListener("app-visible", S),
    setInterval(() => {
      !window.jvPaused && Date.now() > V && S();
    }, 1e3),
    z(),
    S();
})();
