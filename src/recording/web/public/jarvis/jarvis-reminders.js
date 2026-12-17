(() => {
  const jarvis = document.querySelector("#jarvis");
  if (!jarvis) return;
  function el(tag, text = "", cls = "") {
    const e = document.createElement(tag);
    e.textContent = text;
    e.className = cls;
    return e;
  }
  function btn(t, f) {
    const e = el("button", t);
    e.type = "button";
    e.onclick = async (event) => {
      event.stopPropagation();
      try {
        await f(e);
      } catch (err) {
        msg.textContent = err.message;
      }
    };
    return e;
  }
  const dialog = el("dialog", "", "jr-dialog"),
    msg = el("div", "", "jr-msg");
  const heading = el("header"),
    content = el("div", "", "jr-content");
  heading.append(
    el("strong", "提醒和截图"),
    btn("关闭", () => dialog.close()),
  );
  dialog.append(heading, content, msg);
  document.body.append(dialog);
  document.head.append(
    el(
      "style",
      `
.jr-dialog{background:var(--surface,#fff);color:var(--fg,#232429);font:15px/1.5 -apple-system,sans-serif;position:fixed;inset:auto 0 0;width:min(100%,500px);max-width:none;max-height:84dvh;margin:auto;border:0;border-radius:20px 20px 0 0;padding:0 18px calc(12px + env(safe-area-inset-bottom));box-sizing:border-box;overscroll-behavior:contain}
.jr-dialog::backdrop{background:#22303b55}
.jr-dialog header,.jr-line{display:flex;justify-content:space-between;align-items:center;gap:8px}
.jr-dialog header{background:inherit;position:sticky;top:0;z-index:1;padding:10px 0;font-size:17px}
.jr-dialog button{color:var(--accent,#05726e);background:transparent;border:0;font:inherit;font-weight:550;min-height:40px;flex:none;padding:4px}
.jr-dialog section{border-top:1px solid #8795a340;padding:12px 0;overflow-wrap:anywhere}
.jr-dialog h3{margin:14px 0 8px;font-size:16px}
.jr-dialog small,.jr-msg{color:var(--muted,#707981);font-size:13px}
.jr-dialog input{display:block;min-height:42px;width:100%;box-sizing:border-box;max-width:100%;min-width:0;background:transparent;border:1px solid #8795a368;border-radius:10px;color:inherit;margin:10px 0;padding:6px 10px;font-size:16px}
.jr-dialog details div{white-space:pre-wrap;user-select:text;-webkit-user-select:text}
.jr-msg{position:sticky;bottom:0;background:inherit}
`,
    ),
  );
  const line = (...x) => {
    let b = el("div", "", "jr-line");
    b.append(...x);
    return b;
  };
  async function api(path, body) {
    const r = await fetch("/api/jarvis-reminders/" + path, {
      method: body ? "POST" : "GET",
      headers: { "Content-Type": "application/json", "X-Jarvis": "1" },
      cache: "no-store",
      body: body && JSON.stringify(body),
    });
    if (!r.ok) throw new Error("请核对时间和网络后重试");
    return r.json();
  }
  const stamp = (t) =>
    new Date(t * 1000).toLocaleString("zh-CN", {
      month: "numeric",
      day: "numeric",
      hour: "2-digit",
      minute: "2-digit",
      timeZone: "Asia/Shanghai",
    });
  function form(todo, initial = "") {
    content.replaceChildren(
      el("strong", todo ? "为这条待办设置提醒" : "新建提醒"),
    );
    const title = el("input");
    title.placeholder = "需要提醒的事";
    title.maxLength = 180;
    title.value = todo?.title || initial;
    title.readOnly = !!todo;
    const at = el("input");
    at.type = "datetime-local";
    at.setAttribute("aria-label", "北京时间");
    if (todo?.due) at.value = todo.due + "T09:00";
    const submit = btn("确认提醒", async (b) => {
      let t = Date.parse(at.value + ":00+08:00");
      if (!title.value.trim() || !Number.isFinite(t) || t <= Date.now() + 30000)
        throw new Error("请填写内容，时间至少在 30 秒后");
      b.disabled = true;
      try {
        await api("schedule", {
          at: Math.floor(t / 1000),
          title: todo ? "" : title.value,
          todo: todo?.id,
        });
        await panel();
        msg.textContent = "Mini 已收到，等待苹果同步";
      } finally {
        b.disabled = false;
      }
    });
    content.append(
      title,
      el("small", "北京时间" + (todo?.when ? " · 原话时间 " + todo.when : "")),
      at,
      line(btn("返回", panel), submit),
    );
    dialog.scrollTop = 0;
    msg.textContent = "";
  }
  async function panel() {
    if (!dialog.open) dialog.showModal();
    content.replaceChildren(el("small", "正在连接 Mini…"));
    msg.textContent = "";
    const d = await api("panel");
    content.replaceChildren(
      line(
        el(
          "small",
          d.status.ready
            ? "上次同步 " + stamp(d.status.last_sync)
            : "等待苹果「提醒事项」授权",
        ),
        btn("新建提醒", () => form(null)),
      ),
    );
    content.append(el("h3", "我的待办 · 待确认"));
    if (!d.pending.length) content.append(el("small", "暂时没有待确认的待办"));
    for (const t of d.pending) {
      const box = el("section");
      box.append(
        line(
          el("span", t.title),
          btn("设提醒", () => form(t)),
        ),
      );
      content.append(box);
    }
    content.append(el("h3", "提醒记录"));
    for (const t of d.tasks) {
      const box = el("section");
      box.append(
        el("div", t.title),
        el(
          "small",
          stamp(t.time) +
            " · " +
            (t.done
              ? "已结束"
              : t.sent
                ? "已同步"
                : t.time * 1000 < Date.now()
                  ? "已过期"
                  : "等待同步"),
        ),
      );
      content.append(box);
    }
    if (!d.tasks.length)
      content.append(el("small", "试试说「贾维斯，十分钟后提醒我回电话」"));
    content.append(el("h3", "最近截图"));
    if (!d.captures.length)
      content.append(el("small", "截图后轻点分享，选「发给贾维斯」"));
    for (const shot of d.captures) {
      const box = el("section"),
        det = el("details");
      det.append(
        el(
          "summary",
          stamp(shot.at) +
            " · " +
            (shot.text.split("\n")[0].slice(0, 26) || "未识别到文字"),
        ),
        el("div", shot.text),
        btn("从截图建提醒", () =>
          form(null, shot.text.split("\n")[0].slice(0, 120)),
        ),
      );
      box.append(det);
      content.append(box);
    }
    dialog.scrollTop = 0;
  }
  function bind() {
    const bar = jarvis.querySelector(".j-bar");
    if (!bar || bar.querySelector(".jr-open")) return;
    const open = btn("提醒和截图", panel);
    open.className = "jr-open";
    bar.insertBefore(open, bar.lastChild);
  }
  new MutationObserver(bind).observe(jarvis, { childList: true });
  bind();
})();
