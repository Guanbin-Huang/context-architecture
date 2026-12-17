(() => {
  const root = document.getElementById("app");
  const make = (tag, text = "", cls = "") => {
    const el = document.createElement(tag);
    el.className = cls;
    el.textContent = text;
    return el;
  };
  // Reserve the line before Vue follows incoming captions to the bottom.
  document.head.append(
    make(
      "style",
      `
    #app .caps .row.caption[data-start]{grid-template-areas:"spk t" "place place" "text text";grid-template-rows:auto 25px auto}
    #app .row[data-start]>.rp-place,#app .item>.rp-place{display:flex;align-items:center;gap:6px;min-width:0;max-width:100%;width:fit-content;min-height:25px;height:25px;padding:0 4px 0 1px;justify-self:start;color:var(--muted);background:none;border:0;font:12px/1.3 -apple-system,sans-serif;font-variant-numeric:tabular-nums;cursor:pointer;touch-action:manipulation;white-space:nowrap}
    #app .row.caption>.rp-place{grid-area:place}
    #app .row:not(.caption)>.rp-place{grid-column:1/-1;grid-row:2}
    #app .row:not(.caption).j-anchor>.rp-place{max-width:calc(100% - 88px)}
    #app .row:not(.caption).j-anchor>.j-ask{grid-row:2}
    #app .rp-place:before{content:"";width:8px;height:8px;border-radius:50% 50% 50% 0;transform:translateY(-1px) rotate(-45deg);border:1.5px solid currentColor;flex:none}
    #app .rp-place>span{overflow:hidden;text-overflow:ellipsis}
    #app .rp-place[data-kind=measured]{color:var(--accent)}
    #app .rp-place[data-kind=pending]{font-size:11px}
    #app .item>.rp-place{margin:2px 0 0 4px}
    #rp-detail{position:fixed;inset:auto 0 0;width:min(100%,490px);max-width:none;margin:auto;padding:16px 20px calc(20px + env(safe-area-inset-bottom));border-radius:20px 20px 0 0;background:var(--surface);color:var(--fg);border:none;box-sizing:border-box;font:15px/1.5 -apple-system,sans-serif}
    #rp-detail::backdrop{background:#14203244}
    #rp-detail .rp-line{display:flex;align-items:center;justify-content:space-between;gap:16px;margin-bottom:9px;font-variant-numeric:tabular-nums}
    #rp-detail strong{font-size:18px;line-height:1.35;overflow-wrap:anywhere}
    #rp-detail span{font-size:13px;color:var(--muted)}
    #rp-detail button{min-height:44px;flex:none;border:0;border-radius:12px;color:var(--accent);background:none;font:inherit}
    #rp-detail input{min-width:0;flex:1;padding:10px;border:1px solid var(--muted);border-radius:10px;color:inherit;background:transparent;font:16px -apple-system,sans-serif}
    #rp-detail{max-height:90dvh;overflow-y:auto}
    #rp-detail h4{font-size:13px;color:var(--muted);font-weight:500;margin:15px 0 3px}
    #rp-detail .rp-list{overflow:auto;max-height:25dvh;overscroll-behavior:contain}
    #rp-detail button.rp-pick{display:flex;align-items:flex-start;text-align:left;flex-direction:column;border-bottom:1px solid #8992a428;border-radius:0;width:100%;padding:10px 0;gap:3px;color:var(--fg)}
    #rp-detail button.rp-pick:active{opacity:.6}
    #rp-detail button.rp-map{background:var(--accent);color:var(--surface);width:100%;margin-top:8px}
  `,
    ),
  );
  const dialog = make("dialog");
  dialog.id = "rp-detail";
  dialog.setAttribute("aria-label", "录音地点详情");
  document.body.append(dialog);
  const labels = {
    measured: "实测",
    interpolated: "插值推算",
    nearest: "邻近推算",
    confirmed: "本人确认",
    before: "当时还没有定位记录",
    pending: "暂无附近的定位记录",
  };
  const line = (left, right) => {
    const el = make("div", "", "rp-line");
    el.append(left, right);
    return el;
  };
  const stamp = (t) => t.slice(0, 19).replace("T", " ");
  function show(key, loc) {
    const close = make("button", "关闭");
    close.onclick = () => dialog.close();
    dialog.replaceChildren(
      line(make("strong", loc.place || "录音地点"), close),
    );
    const add = (label, value) =>
      dialog.append(line(make("span", label), make("div", value)));
    const start = loc.start || (!key.startsWith("c") && key);
    if (start) add("录音开始", stamp(start));
    add("定位方式", labels[loc.kind]);
    if (loc.at)
      add(loc.kind === "confirmed" ? "参照实测" : "最近实测", stamp(loc.at));
    if (Number.isFinite(loc.accuracy_m))
      add("采样精度", "约 " + Math.ceil(loc.accuracy_m) + " 米");
    if (Number.isFinite(loc.lat) && Number.isFinite(loc.lon)) {
      add("纬度、经度", loc.lat.toFixed(6) + "，" + loc.lon.toFixed(6));
      if (loc.area && loc.area !== loc.place) add("所在区域", loc.area);
      if (loc.named_by)
        add("地名来源", loc.named_by === "local" ? "常用地点" : "苹果地图");
      if (loc.named_by === "apple" && loc.kind !== "measured")
        add("地址说明", "参考实测点附近的地址");
      if (loc.anchor_ms) {
        const input = make("input");
        input.placeholder = "常用地点，例如公司";
        input.setAttribute("aria-label", "常用地点");
        input.maxLength = 60;
        if (loc.named_by === "local") input.value = loc.place;
        const save = make("button", "保存");
        const hint = make(
          "span",
          "保存或点选后，Mini 会为约 18 米内的录音优先显示这个名字。",
        );
        save.onclick = async () => {
          const place = input.value.trim();
          if (!place) {
            input.focus();
            return;
          }
          save.disabled = true;
          try {
            const res = await fetch("/api/recording-place/name", {
              method: "POST",
              cache: "no-store",
              headers: { "X-Jarvis": "1", "Content-Type": "application/json" },
              body: JSON.stringify({ at_ms: loc.anchor_ms, place }),
            });
            if (!res.ok || !(await res.json()).ok) throw Error();
            if (save.isConnected) dialog.close();
            wake();
          } catch {
            hint.textContent = "保存失败，请稍后重试";
            save.disabled = false;
          }
        };
        dialog.append(line(input, save), hint);
        if (loc.nearby?.length) {
          dialog.append(make("h4", "实测点附近 100 米内 · 苹果地图"));
          const list = make("div", "", "rp-list");
          for (const item of loc.nearby) {
            const pick = make("button", "", "rp-pick");
            pick.type = "button";
            pick.append(
              make("b", item.title),
              make(
                "span",
                ["约 " + item.meters + " 米", item.road]
                  .filter(Boolean)
                  .join(" · "),
              ),
            );
            pick.onclick = () => {
              if (!save.disabled) {
                input.value = item.title;
                save.click();
              }
            };
            list.append(pick);
          }
          dialog.append(list);
        }
      }
      const map = make("button", "在苹果地图中打开", "rp-map");
      map.onclick = () =>
        window.open(
          "https://maps.apple.com/?ll=" + loc.lat + "," + loc.lon,
          "_blank",
          "noopener,noreferrer",
        );
      dialog.append(map);
    }
    dialog.showModal();
  }
  const visible = new Set(),
    cache = new Map(),
    loading = new Set();
  const pending = { kind: "pending" },
    waiting = { kind: "waiting" };
  labels.waiting = "正在匹配地点…";
  labels.offline = "地点连接中断，稍后重试";
  function paint(btn) {
    const key = btn.dataset.placeKey;
    const loc = cache.get(key)?.loc || waiting;
    btn.style.display = loc.kind === "skip" ? "none" : "";
    if (loc.kind === "skip") return;
    let text = labels[loc.kind];
    if (loc.at && loc.kind !== "confirmed") {
      const date = loc.start || key;
      const time = loc.at
        .slice(
          !date.startsWith("c") && date.slice(0, 10) !== loc.at.slice(0, 10)
            ? 5
            : 11,
          16,
        )
        .replace("T", " ");
      text += " · " + (loc.kind === "measured" ? "" : "采样 ") + time;
    }
    if (loc.place) {
      const area =
        loc.area && !loc.place.includes(loc.area) && loc.named_by === "local"
          ? " · " + loc.area
          : "";
      text =
        loc.place.replace(/^.{2,8}?省(?=.{2,8}?市)/, "") + " · " + text + area;
    }
    btn.dataset.kind = loc.kind;
    btn.firstElementChild.textContent = text;
    btn.setAttribute("aria-label", "录音地点，" + text);
    btn.onclick = (e) => {
      e.stopPropagation();
      show(key, loc);
    };
  }
  let timer;
  let revision = 0;
  function schedule() {
    if (!timer) timer = setTimeout(lookup, 140);
  }
  async function lookup() {
    timer = null;
    if (document.hidden || window.jvPaused) return;
    const rev = revision;
    const keys = new Set();
    for (const btn of visible) {
      const key = btn.dataset.placeKey;
      if (
        btn.isConnected &&
        !loading.has(key) &&
        !(cache.get(key)?.until > Date.now())
      )
        keys.add(key);
    }
    const starts = [...keys].slice(0, 150);
    if (!starts.length) return;
    starts.forEach((k) => loading.add(k));
    const controller = new AbortController();
    const timeout = setTimeout(() => controller.abort(), 12000);
    try {
      const res = await fetch("/api/recording-place/lookup", {
        method: "POST",
        cache: "no-store",
        signal: controller.signal,
        headers: { "X-Jarvis": "1", "Content-Type": "application/json" },
        body: JSON.stringify({ starts }),
      });
      if (res.status === 401) window.AllDayRec?.postMessage("session-expired");
      if (!res.ok) throw Error("地点查询失败");
      const { locations } = await res.json();
      if (rev !== revision) return;
      for (const key of starts)
        cache.set(key, {
          loc: locations[key] || { kind: "skip" },
          until:
            Date.now() +
            (locations[key] &&
            (locations[key].place || locations[key].kind === "before")
              ? 120000
              : 30000),
        });
      for (const btn of visible) if (keys.has(btn.dataset.placeKey)) paint(btn);
    } catch {
      // Keep the last matching reading during a temporary connection loss.
      for (const key of starts)
        cache.set(key, {
          loc: cache.get(key)?.loc || { kind: "offline" },
          until: Date.now() + 30000,
        });
    } finally {
      clearTimeout(timeout);
      starts.forEach((k) => loading.delete(k));
      if (rev !== revision || keys.size > starts.length) schedule();
    }
  }
  const observer = new IntersectionObserver(
    (entries) => {
      for (const entry of entries) {
        const btn = entry.target;
        if (entry.isIntersecting && btn.isConnected) {
          visible.add(btn);
          paint(btn);
        } else visible.delete(btn);
      }
      schedule();
    },
    { rootMargin: "180px 0px" },
  );
  function attach(host, key) {
    let btn = host.querySelector(":scope > .rp-place");
    if (btn?.dataset.placeKey === key) return;
    if (!btn) {
      btn = make("button", "", "rp-place");
      btn.type = "button";
      btn.setAttribute("aria-haspopup", "dialog");
      btn.append(make("span"));
      for (const ev of [
        "touchstart",
        "pointerdown",
        "mousedown",
        "contextmenu",
        "keydown",
      ]) {
        btn.addEventListener(ev, (e) => e.stopPropagation());
      }
      host.append(btn);
      observer.observe(btn);
    }
    btn.dataset.placeKey = key;
    paint(btn);
    if (visible.has(btn)) schedule();
  }
  const targets = '.row[data-start],.item > a.card[href^="/c/c"]';
  function bind(node) {
    if (node.matches(".row[data-start]")) attach(node, node.dataset.start);
    else attach(node.parentElement, node.getAttribute("href").slice(3));
  }
  function scan(node) {
    if (node.matches(targets)) bind(node);
    node.querySelectorAll(targets).forEach(bind);
  }
  function detach(btn) {
    if (!btn.isConnected) {
      observer.unobserve(btn);
      visible.delete(btn);
    }
  }
  new MutationObserver((records) => {
    for (const m of records) {
      if (m.type === "attributes" && m.target.matches(targets)) bind(m.target);
      for (const node of m.addedNodes)
        if (node.nodeType === 1 && !node.matches(".rp-place")) scan(node);
      for (const node of m.removedNodes)
        if (node.nodeType === 1) {
          if (node.matches(".rp-place")) detach(node);
          node.querySelectorAll(".rp-place").forEach(detach);
        }
    }
    if (dialog.open && !root.querySelector(".rp-place")) dialog.close();
  }).observe(root, {
    subtree: true,
    childList: true,
    attributes: true,
    attributeFilter: ["data-start", "href"],
  });
  function wake() {
    if (document.hidden || window.jvPaused) return;
    revision++;
    cache.clear();
    schedule();
  }
  document.addEventListener("visibilitychange", wake);
  window.addEventListener("pageshow", (e) => {
    if (e.persisted) wake();
  });
  window.addEventListener("app-visible", wake);
  setInterval(schedule, 60000);
  scan(root);
})();
