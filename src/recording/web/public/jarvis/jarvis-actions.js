(() => {
  const names = {
    wechat_read: "读微信",
    feishu: "发飞书",
    calendar: "建日程",
    computer: "电脑任务",
  };
  const states = {
    draft: "待确认",
    blocked: "已拦截",
    busy: "处理中",
    done: "已完成",
    check: "需核对",
  };
  const el = (tag, t = "", cls = "") => {
    const n = document.createElement(tag);
    n.className = cls;
    n.textContent = t;
    return n;
  };
  const style = el(
    "style",
    `
#ja{--accent:#195abb;--muted:#596682;--bg:#fff;--fg:#16243b;--tint:#edf4ff;background:var(--bg);color:var(--fg);padding:0 16px calc(22px + env(safe-area-inset-bottom));width:min(100%,510px);max-width:none;max-height:86dvh;margin:auto auto 0;box-sizing:border-box;border-radius:20px 20px 0 0;border:none;font:16px/1.5 -apple-system,sans-serif;overflow-wrap:anywhere;overscroll-behavior:contain}
#ja::backdrop{background:#11233b66}
#ja header,#ja .row{display:flex;align-items:center;justify-content:space-between;gap:8px}
#ja header{background:var(--bg);position:sticky;top:0;padding:10px 0;z-index:2}
#ja .grid{display:grid;grid-template-columns:1fr 1fr;gap:9px;margin-bottom:10px}
#ja button,#ja input,#ja select,#ja textarea{font:inherit;border-radius:11px;box-sizing:border-box;padding:9px 11px;min-height:44px;min-width:0;max-width:100%;border:0;touch-action:manipulation}
#ja input,#ja textarea,#ja select{width:100%;display:block;background:var(--bg);color:inherit;border:1px solid #8896a866;margin:6px 0 14px;user-select:text}
#ja input[type=checkbox]{display:inline-block;width:19px;min-height:19px;margin:0 6px 0 0;vertical-align:middle}
#ja button{background:var(--tint);color:var(--accent);font-weight:600}
#ja button.do{background:#195abb;color:white}
#ja button:disabled{opacity:.5}
#ja section{border-top:1px solid #8896a844;padding:14px 0}
#ja small,#ja label{font-size:14px;color:var(--muted)}
#ja .text{white-space:pre-wrap;user-select:text;-webkit-user-select:text;margin:10px 0 15px}
#ja .notice{position:sticky;bottom:0;background:var(--bg);color:var(--accent)}
#ja .row{margin-top:12px}
#jarvis button.ja-open{width:100%;min-height:44px;margin-bottom:10px}
@media(prefers-color-scheme:dark){#ja{--accent:#adcbff;--muted:#abbad3;--bg:#191e27;--fg:#fff;--tint:#273449;color-scheme:dark}}
`,
  );
  document.head.append(style);
  const dlg = el("dialog"),
    head = el("header"),
    body = el("div"),
    title = el("strong"),
    msg = el("div", "", "notice");
  dlg.id = "ja";
  let gen = 0,
    timer;
  const stop = () => {
    gen++;
    clearTimeout(timer);
    msg.textContent = "";
  };
  function button(t, fn, cls = "") {
    const b = el("button", t, cls);
    b.type = "button";
    b.onclick = async (e) => {
      e.stopPropagation();
      if (b.disabled) return;
      b.disabled = true;
      const id = gen;
      msg.textContent = "处理中…";
      try {
        await fn();
        if (gen === id) msg.textContent = "";
      } catch (err) {
        if (gen === id) msg.textContent = err.message;
      } finally {
        b.disabled = false;
      }
    };
    return b;
  }
  const row = (...nodes) => {
    let n = el("div", "", "row");
    n.append(...nodes);
    return n;
  };
  head.append(
    title,
    button("关闭", () => dlg.close()),
  );
  dlg.append(head, body, msg);
  dlg.onclose = () => {
    stop();
    body.replaceChildren();
  };
  document.body.append(dlg);
  function show(t) {
    stop();
    title.textContent = t;
    body.replaceChildren();
    if (!dlg.open) dlg.showModal();
    dlg.scrollTop = 0;
    return gen;
  }
  async function api(path, data) {
    const r = await fetch("/api/jarvis-actions/" + path, {
      method: data ? "POST" : "GET",
      headers: { "Content-Type": "application/json", "X-Jarvis": "1" },
      cache: "no-store",
      body: data && JSON.stringify(data),
    });
    const o = await r.json();
    if (!r.ok)
      throw new Error(
        typeof o.detail === "string" ? o.detail : "请核对填写内容",
      );
    return o;
  }
  const date = () =>
    new Intl.DateTimeFormat("sv-SE", { timeZone: "Asia/Shanghai" }).format(
      new Date(),
    );
  function form(k, j = {}) {
    const id = show(names[k]),
      d = j.fields || {},
      fields = {};
    if (j.voice) body.append(el("div", j.voice, "text"));
    const field = (label, key, type = "text", def = "") => {
      const l = el("label", label),
        i = el(
          type === "area" ? "textarea" : type === "select" ? "select" : "input",
        );
      if (i.tagName === "INPUT") i.type = type;
      if (type === "area") i.rows = 4;
      if (type !== "select") i.value = d[key] || def;
      fields[key] = i;
      l.append(i);
      body.append(l);
      return i;
    };
    if (k === "wechat_read" || k === "feishu")
      field(
        k === "feishu" ? "飞书姓名，或填「自己」" : "微信备注或昵称",
        "name",
      );
    if (k === "wechat_read") {
      field("日期（北京时间）", "day", "date", date()).max = date();
      body.append(el("small", "只读 Air 本机微信，不发送消息。"));
    }
    if (k === "feishu") field("飞书消息正文", "text", "area");
    if (k === "calendar") {
      field("个人日程标题", "text");
      field("开始时间（北京时间）", "start", "datetime-local");
      const m = field("时长（分钟）", "minutes", "number", "60");
      m.min = 5;
      m.max = 720;
      body.append(el("small", "使用飞书个人日历，不邀请其他人。"));
    }
    if (k === "computer") {
      const op = field("在 Mac mini 上执行", "op", "select");
      for (const [v, t] of Object.entries({
        status: "查看电脑状态",
        folder: "新建文件夹",
        note: "保存笔记",
        codex: "让 Codex 生成文稿并存档",
      }))
        op.add(new Option(t, v));
      op.value = d.op || "status";
      const text = field("任务内容或文件夹名", "text", "area");
      const ctx = field("附上指令前 60 秒的字幕给 GPT", "context", "checkbox");
      ctx.checked = !!d.context;
      op.onchange = () => {
        text.parentNode.hidden = op.value === "status";
        ctx.parentNode.hidden = op.value !== "codex" || !j.voice;
      };
      op.onchange();
      body.append(
        el("small", "文稿和笔记保存到 Mini 用户目录下的 Jarvis 文件夹。"),
      );
    }
    body.append(
      row(
        button("返回", list),
        button(
          "核对内容",
          async () => {
            const data = { kind: k, id: j.id || "" };
            for (const [key, n] of Object.entries(fields))
              data[key] =
                n.type === "checkbox"
                  ? !n.parentNode.hidden && n.checked
                  : n.type === "number"
                    ? Number(n.value)
                    : n.value;
            const p = await api("preview", data);
            if (gen !== id) return;
            const token = show("确认" + names[k]);
            body.append(
              el("div", p.summary, "text"),
              el("small", "请核对以上内容。两分钟内有效。"),
            );
            body.append(
              row(
                button("修改", () => form(k, { ...j, id: p.id, fields: data })),
                button(
                  "确认" + names[k],
                  async () => {
                    try {
                      await api("confirm", { id: p.id, nonce: p.nonce });
                    } catch (e) {
                      if (gen === token) {
                        await list();
                        msg.textContent = e.message + "，请先查看任务状态";
                      }
                      return;
                    }
                    if (gen === token) await list();
                  },
                  "do",
                ),
              ),
            );
          },
          "do",
        ),
      ),
    );
  }
  async function list() {
    const id = show("任务");
    const grid = el("div", "", "grid");
    for (const [k, v] of Object.entries(names))
      grid.append(button(v, () => form(k)));
    body.append(
      grid,
      el(
        "small",
        "说「贾维斯，给自己发飞书，说……」后在这里核对。语音不会直接发送。",
      ),
    );
    const content = el("div");
    body.append(content);
    async function refresh() {
      if (id !== gen) return;
      try {
        const rows = await api("list");
        if (id !== gen) return;
        content.replaceChildren();
        for (const j of rows) {
          const sec = el("section"),
            k = j.fields.kind;
          sec.append(
            el("strong", (names[k] || "微信只读") + " · " + states[j.state]),
            el(
              "small",
              "  " +
                new Date(j.at * 1000).toLocaleTimeString("zh-CN", {
                  hour: "2-digit",
                  minute: "2-digit",
                }),
            ),
          );
          if (j.voice && !j.verified)
            sec.append(el("div", "请先核实说话人和原话"));
          sec.append(
            el("div", j.voice || j.fields.name || j.fields.text || "", "text"),
          );
          if (j.result) sec.append(el("div", j.result, "text"));
          const r = row();
          if (j.state !== "busy")
            r.append(
              button(j.state === "draft" ? "取消" : "收起记录", async () => {
                await api("dismiss", { id: j.id });
                if (gen === id) await list();
              }),
            );
          if (j.state === "draft")
            r.append(button("查看并修改", () => form(k, j), "do"));
          sec.append(r);
          content.append(sec);
        }
        if (rows.some((j) => j.state === "busy"))
          timer = setTimeout(refresh, 1800);
        else if (!rows.length) timer = setTimeout(refresh, 4000);
      } catch (e) {
        if (id === gen) msg.textContent = "暂时无法读取，请关闭后再打开";
      }
    }
    await refresh();
  }
  window.jarvisActions = list;
})();
