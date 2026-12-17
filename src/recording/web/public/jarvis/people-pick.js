(() => {
  const root = document.getElementById("app");
  const people = () => location.pathname.replace(/\/$/, "") === "/speakers";
  const avatar = "section.card > .head > .avatar";
  const make = (tag, text = "", cls = "") => {
    const node = document.createElement(tag);
    node.textContent = text;
    node.className = cls;
    return node;
  };
  const button = (text, fn, cls) => {
    const b = make("button", text, cls);
    b.type = "button";
    b.onclick = fn;
    return b;
  };
  document.head.append(
    make(
      "style",
      `
    [data-person-pick]{cursor:pointer;touch-action:manipulation;position:relative}
    [data-person-pick]:after{content:"";position:absolute;inset:-6px}
    [data-person-pick]:focus-visible{outline:2px solid var(--accent);outline-offset:3px}
    #people-pick{position:fixed;inset:auto 0 0;margin:auto;width:min(100%,510px);max-width:none;max-height:80dvh;overflow:auto;overscroll-behavior:contain;padding:16px 18px calc(22px + env(safe-area-inset-bottom));border:0;border-radius:21px 21px 0 0;background:var(--surface);color:var(--fg);box-sizing:border-box;font:15px/1.55 -apple-system,sans-serif}
    #people-pick::backdrop{background:#15273a44}
    #people-pick .bar{display:flex;gap:8px;align-items:center;justify-content:space-between}
    #people-pick strong{font-size:19px}
    #people-pick .meta{color:var(--muted);font-size:13px;margin:6px 0 12px;overflow-wrap:anywhere}
    #people-pick .choices{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:8px;margin:12px 0;max-height:34dvh;overflow:auto}
    #people-pick button{color:var(--accent);background:transparent;border:none;min-height:44px;border-radius:12px;padding:0 8px;font:inherit;overflow-wrap:anywhere}
    #people-pick .choices button{background:color-mix(in srgb,var(--accent) 9%,transparent);font-weight:550}
    #people-pick button.primary{background:var(--accent);color:var(--surface);min-width:72px}
    #people-pick input{flex:1;min-width:0;height:44px;padding:0 12px;font-size:16px;border-radius:12px}
    #people-pick [role=alert]{color:var(--err);overflow-wrap:anywhere}
    #people-pick p{overflow-wrap:anywhere}
  `,
    ),
  );
  const sheet = make("dialog");
  sheet.id = "people-pick";
  sheet.setAttribute("aria-label", "选择说话人");
  document.body.append(sheet);
  const close = () => sheet.close();
  sheet.onclick = (e) => {
    if (e.target === sheet && e.clientY < sheet.getBoundingClientRect().top)
      close();
  };
  const bar = (...nodes) => {
    const el = make("div", "", "bar");
    el.append(...nodes);
    return el;
  };
  function open(card) {
    if (sheet.open) return;
    const label = card.querySelector(".who .name");
    const current = label.textContent.trim();
    const named = !label.classList.contains("anon");
    const meta = card.querySelector(".who .meta").textContent.trim();
    const actions = card.querySelector(":scope > .actions");
    const title = bar(make("strong", "选择说话人"), button("取消", close));
    const scope = make("div", current + " · " + meta, "meta");
    const issue = make("div");
    issue.setAttribute("role", "alert");
    const choices = make("div", "读取中…", "choices");
    const input = make("input");
    input.placeholder = "输入新名字";
    input.maxLength = 20;
    const form = bar(
      input,
      button("确定", () => select(input.value), "primary"),
    );
    input.onkeydown = (e) => {
      if (e.key === "Enter" && !e.isComposing) select(input.value);
    };
    function pick() {
      sheet.replaceChildren(title, scope, choices, form, issue);
    }
    function select(value) {
      const name = value.trim();
      if (!name) return;
      if (!named) return save(name);
      if (name === current) return close();
      const message = make(
        "p",
        "将这张人物卡关联的所有对话从「" + current + "」改为「" + name + "」？",
      );
      sheet.replaceChildren(
        title,
        scope,
        message,
        bar(
          button("返回", pick),
          button("确认改名", () => save(name), "primary"),
        ),
        issue,
      );
    }
    async function save(name) {
      if (
        !people() ||
        !card.isConnected ||
        label.textContent.trim() !== current ||
        card.querySelector(".who .meta").textContent.trim() !== meta
      ) {
        issue.textContent = "人物信息已更新，请重新点头像。";
        return;
      }
      const editing = root.querySelector("section.card > .actions > input");
      if (editing?.value.trim() && editing.value.trim() !== name) {
        issue.textContent = "还有没保存的名字，请先保存或取消编辑。";
        return;
      }
      if (actions.querySelector(".meta")) {
        issue.textContent = "正在保存，请稍后再试。";
        return;
      }
      // Vue owns the card ID, mixed-voice checks, learning, refresh and undo.
      if (!actions.querySelector("input")) {
        actions.querySelector("button").click();
        await Promise.resolve();
      }
      const field = actions.querySelector("input");
      const saveButton = field?.nextElementSibling;
      if (!field || !saveButton?.matches("button:enabled")) {
        issue.textContent = "请回到人物卡片，使用原来的改名按钮。";
        return;
      }
      field.value = name;
      field.dispatchEvent(new Event("input", { bubbles: true }));
      close();
      saveButton.click();
    }
    pick();
    sheet.showModal();
    fetch("/api/speaker-pick", {
      cache: "no-store",
      headers: { "X-Jarvis": "1" },
    })
      .then(async (res) => {
        const data = await res.json();
        if (!res.ok)
          throw Error(
            typeof data.detail === "string"
              ? data.detail
              : "名字读取失败，请手动输入。",
          );
        choices.replaceChildren();
        for (const name of new Set(data.names)) {
          const b = button(name, () => select(name));
          if (named && current === name) {
            b.disabled = true;
            b.className = "primary";
          }
          choices.append(b);
        }
      })
      .catch((e) => {
        choices.remove();
        issue.textContent = e.message;
      });
  }
  function decorate() {
    if (!people()) {
      if (sheet.open) close();
      return;
    }
    for (const node of root.querySelectorAll(avatar)) {
      node.dataset.personPick = "";
      node.removeAttribute("aria-hidden");
      node.setAttribute("role", "button");
      node.tabIndex = 0;
      node.setAttribute("aria-haspopup", "dialog");
      node.setAttribute(
        "aria-label",
        "选择人物，当前" +
          node.parentElement.querySelector(".who .name").textContent.trim(),
      );
    }
  }
  for (const type of ["click", "keydown"])
    root.addEventListener(
      type,
      (e) => {
        if (
          !people() ||
          (type === "keydown" && !["Enter", " "].includes(e.key))
        )
          return;
        const node = e.target.closest(avatar);
        if (!node) return;
        e.preventDefault();
        e.stopPropagation();
        open(node.closest("section.card"));
      },
      true,
    );
  new MutationObserver(decorate).observe(root, {
    childList: true,
    subtree: true,
    characterData: true,
  });
  decorate();
})();
