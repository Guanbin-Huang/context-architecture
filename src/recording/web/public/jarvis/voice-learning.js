// AllDayRec • local speaker review. Only explicit confirmation writes a single conversation label.
(() => {
  if (window !== top || !["/", "/speakers"].includes(location.pathname)) return;
  const quick = ["我"];
  const api = async (path, body) => {
    const r = await fetch(path, {
      signal: AbortSignal.timeout(body ? 30000 : 10000),
      cache: "no-store",
      redirect: "error",
      ...(body
        ? {
            method: "POST",
            headers: { "Content-Type": "application/json", "X-Jarvis": "1" },
            body: JSON.stringify(body),
          }
        : {}),
    });
    if (!r.ok) throw Error(String(r.status));
    return r.json();
  };
  const style = document.createElement("style");
  style.textContent = `
  #voice-review,#voice-open{font:16px/1.46 -apple-system,BlinkMacSystemFont,"PingFang SC",sans-serif;color:var(--fg,#1f2330)}
  #voice-tools{display:flex;align-items:center;gap:10px;flex-wrap:wrap;margin:6px 0 16px;padding:0 0 6px;border-bottom:1px solid var(--line)}
  #voice-tools button{background:transparent;color:var(--muted);min-height:44px;padding:0 6px;border:0;font:500 14px/1.3 -apple-system,sans-serif;cursor:pointer}
  #voice-tools #voice-open{font-size:16px;color:var(--fg);font-weight:600;padding-left:0;margin-right:auto}
  #voice-tools small{flex:0 0 100%;font-size:13px;color:var(--muted);padding-bottom:6px}
  #voice-tools small:empty{display:none}
  #voice-review button.ignore{background:none;border:none;font-size:14px;font-weight:500;width:100%;margin-top:4px;color:var(--fg-2)}
  #voice-review button.ignore:active,#voice-tools button:active{opacity:.62}
  #voice-review .review-pages{margin-top:4px;padding-top:4px}
  #voice-tools #my-voices{flex:0 0 100%;font:14px/1.45 -apple-system,BlinkMacSystemFont,"PingFang SC",sans-serif}
  #my-voices summary{display:flex;align-items:center;min-height:44px;cursor:pointer;list-style:none;color:var(--fg);gap:8px;font-weight:550}
  #my-voices summary::-webkit-details-marker{display:none}
  #my-voices summary svg{color:var(--accent);width:21px;height:21px}
  #my-voices summary b{color:var(--muted);margin-left:auto;font-size:13px;font-weight:400}
  #my-voices summary:after{content:'';display:block;width:7px;height:7px;margin:0 7px 0 4px;border:solid var(--muted);border-width:0 1.5px 1.5px 0;transform:rotate(-45deg)}
  #my-voices[open] summary:after{transform:rotate(45deg)}
  #my-voices .jv-device{display:flex;min-height:46px;align-items:center;gap:9px;border-top:1px solid var(--line)}
  #my-voices .jv-device span{color:var(--muted);font-size:13px}
  #voice-tools #my-voices .jv-device button{margin-left:auto;color:var(--accent);font-weight:550;padding:0 5px}
  #voice-tools #my-voices .jv-device button[disabled]{color:var(--muted)}
  #my-voices p{color:var(--muted);margin:2px 0 12px;line-height:1.5;font-size:13px}

  #jv-learning{flex:0 0 100%;min-width:0;color:var(--fg);font:14px/1.45 -apple-system,BlinkMacSystemFont,"PingFang SC",sans-serif}
  #jv-learning summary{list-style:none;cursor:pointer;display:flex;align-items:center;gap:8px;min-height:44px}
  #jv-learning summary::-webkit-details-marker{display:none}
  #jv-learning>summary{font-weight:550}
  #jv-learning>summary svg{width:21px;height:21px;color:var(--accent)}
  #jv-learning summary:after{content:'';height:7px;width:7px;border:solid var(--muted);border-width:0 1.5px 1.5px 0;margin:0 7px 0 4px;transform:rotate(-45deg)}
  #jv-learning[open]>summary:after,#jv-learning details[open]>summary:after{transform:rotate(45deg)}
  #jv-learning summary span{color:var(--muted);font-size:13px;margin-left:auto;font-weight:400}
  #jv-learning .learn-row{padding:12px 0;border-top:1px solid var(--line)}
  #jv-learning .learn-row>div{display:flex;align-items:baseline;justify-content:space-between;gap:10px}
  #jv-learning .learn-row b{font-size:15px;overflow-wrap:anywhere;min-width:0}
  #jv-learning .learn-row span{color:var(--accent);font-size:13px;flex-shrink:0}
  #jv-learning p{margin:3px 0 0;color:var(--muted);font-size:13px;line-height:1.5}
  #jv-learning nav:not([hidden]){display:flex;align-items:center;justify-content:space-between;font-variant-numeric:tabular-nums}
  #voice-tools #jv-learning button{color:var(--accent)}
  #voice-tools #jv-learning button:disabled{color:var(--muted);opacity:.5}
  #jv-learning .learn-tip{border-top:1px solid var(--line);color:var(--muted);font-size:13px}
  #jv-learning .learn-tip summary{justify-content:space-between}
  #jv-learning .learn-tip p{margin:0 0 10px}
  #voice-review{background:var(--surface,white);border:none;border-radius:23px;box-sizing:border-box;padding:22px;width:min(386px,93vw);max-height:90dvh;overflow:auto;margin:auto;box-shadow:0 16px 64px #00121835;text-align:left}
  #voice-review::backdrop{background:#06172178;backdrop-filter:blur(5px)}
  #voice-review [hidden]{display:none!important}
  #voice-review .eyebrow{font-size:13px;color:var(--accent,#0f6569);font-weight:600}
  #voice-review h2{font-size:23px;line-height:1.35;margin:8px 0 6px;letter-spacing:.01em;overflow-wrap:anywhere}
  #voice-review p{font-size:14px;margin:4px 0 12px;color:var(--fg-2,#4a4f63)}
  #voice-review audio{width:100%;display:block;margin:14px 0 18px;height:46px}
  #voice-review .choices{display:grid;grid-template-columns:repeat(3,1fr);gap:8px}
  #voice-review :is(input,button){box-sizing:border-box;min-height:44px;font:inherit;border:1px solid var(--line,#dfe2ea);border-radius:12px;background:var(--surface,white);color:inherit;padding:8px;cursor:pointer}
  #voice-review button[aria-pressed=true]{background:var(--accent-soft,#e3f4f3);border-color:var(--accent,#0f6569);color:var(--accent,#0f6569);font-weight:600}
  #voice-review input{width:100%;margin:10px 0 12px;padding:10px 12px;cursor:text}
  #voice-review .actions{display:flex;gap:8px;margin-top:14px}
  #voice-review .actions button{flex:1;overflow-wrap:anywhere}
  #voice-review button.primary{background:var(--accent,#0f6569);border-color:transparent;color:var(--surface,white);font-weight:600;flex:1.5}
  #voice-review button:disabled{opacity:.42;cursor:default}
  #voice-review [role=status]{font-size:13px;color:var(--fg-2,#4a4f63);line-height:1.6}
  `;
  document.head.append(style);
  const open = document.createElement("button");
  open.id = "voice-open";
  open.hidden = true;
  const box = document.createElement("dialog");
  box.id = "voice-review";
  box.setAttribute("aria-labelledby", "voice-title");
  box.innerHTML = `<div class="eyebrow"></div><h2 id="voice-title">这是谁的声音？</h2>
  <p class="info"></p><section><audio controls preload="none" playsinline></audio>
  <div class="choices"></div><input maxlength="20" placeholder="或输入其他名字" aria-label="其他名字" autocomplete="off"></section>
  <div role="status" aria-live="polite"></div>
  <div class="actions"><button class="later" autofocus>下次再说</button><button class="skip">换一个</button><button class="primary" disabled>确认</button></div>`;
  const tools = document.createElement("div");
  tools.id = "voice-tools";
  const archive = document.createElement("button");
  archive.textContent = "已忽略";
  open.textContent = "待确认声音";
  open.hidden = false;
  const feedback = document.createElement("small");
  feedback.setAttribute("role", "status");
  let filterDevice = "";
  const profile = document.createElement("details");
  profile.id = "my-voices";
  profile.hidden = true;
  profile.innerHTML =
    '<summary><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M3 10v4m4-8v12m5-15v18m5-14v10m4-7v4" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round"/></svg>我的声纹<b></b></summary><p>选一段只有你在说话的录音，试听后确认「我」。安克录音豆至少需要 3 段不同的清晰样本。</p>';
  const rowsByDevice = new Map();
  for (const [device, title] of [["D3200-XXXX", "安克"]]) {
    const row = document.createElement("div"),
      state = document.createElement("span"),
      action = document.createElement("button");
    row.className = "jv-device";
    row.append(title, state, action);
    action.type = "button";
    action.onclick = () => {
      if (!loading && !busy) {
        hiddenView = false;
        filterDevice = device;
        check(true);
      }
    };
    profile.append(row);
    rowsByDevice.set(device, { state, action });
  }
  function refreshProfile(data) {
    if (!data.enhanced_by_device) return;
    const total = data.enhanced_by_device["D3200-XXXX"] || 0;
    profile.querySelector("b").textContent = data.enhanced_pending
      ? "正在更新"
      : total + " 段增强样本";
    for (const [device, { state, action }] of rowsByDevice) {
      const n = data.enhanced_by_device[device] || 0;
      state.textContent = n >= 3 ? n + " 段 · 已启用" : n + " 段 · 待补充";
      if (!hiddenView) {
        const count = data.counts?.[device] || 0;
        action.textContent = count ? "试听确认" : "暂无待确认";
        action.disabled = !count;
        action.setAttribute("aria-label", "安克" + action.textContent);
      }
    }
    profile.hidden = false;
  }
  // A small on-demand panel on the People tab. Never poll while collapsed or offscreen.
  const learn = document.createElement("details");
  learn.id = "jv-learning";
  learn.innerHTML = `<summary><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M3 18V6m0 12h18M7 13l4-4 3 3 6-7m-5 0h5v5" fill="none" stroke="currentColor" stroke-linecap="round" stroke-linejoin="round" stroke-width="1.8"/></svg>声纹学习<span>按人查看</span></summary>
  <div class="learn-rows" aria-live="polite"></div>
  <nav hidden><button type="button">上一页</button><span></span><button type="button">下一页</button></nav>
  <details class="learn-tip"><summary>哪些句子会计入学习？</summary>
  <p>只统计你在安克录音里亲手确认的长句。每句超过 10 个字，标点和空格不算。录音要清晰、至少 1.5 秒，字幕定稿后才计入。整组改名只计你确认的那句，重复标记不累加。</p>
  <p>每人每满 5 句，Mini 会更新声纹和常用词，并留出整场对话复测。样本都来自同一场时，要等另一场才能检验。用词只辅助区分相似声音。</p>
  <p>目标是长句认出率至少 95%。漏认也计入总数。至少 20 句、4 场对话和 2 位他人的 20 段对照，连续两轮达标且无误认，才算稳定。达标后每 5 句继续复测。</p></details>`;
  let offsetLearn = 0,
    latest = 0,
    retryTimer;
  const list = learn.querySelector(".learn-rows"),
    nav = learn.querySelector("nav");
  const drawText = (node, tag, value) => {
    const el = document.createElement(tag);
    el.textContent = value;
    node.append(el);
    return el;
  };
  function stopLearn() {
    ++latest;
    clearTimeout(retryTimer);
  }
  async function readLearn(start = 0, attempt = 0) {
    if (
      !learn.open ||
      !learn.isConnected ||
      document.hidden ||
      window.jvPaused ||
      location.pathname != "/speakers"
    )
      return;
    stopLearn();
    const seq = latest;
    if (!list.childElementCount) list.textContent = "正在读取…";
    try {
      const data = await api(
        "/api/speaker-pick/learning?offset=" + Math.max(0, start),
      );
      if (latest !== seq || !learn.open) return;
      if (data.failed) throw Error("unavailable");
      if (data.busy) {
        list.textContent = "正在核对新标记…";
        nav.hidden = true;
        if (attempt < 6)
          retryTimer = setTimeout(
            () => readLearn(start, attempt + 1),
            [450, 800, 1200, 2000, 3000, 5000][attempt],
          );
        else showRetry();
        return;
      }
      offsetLearn = data.offset;
      list.replaceChildren();
      if (!data.items.length)
        drawText(list, "p", "试听并确认一段清晰的声音后，这里会显示学习进度。");
      for (const r of data.items) {
        if (r.device !== "D3200-XXXX") continue;
        const row = document.createElement("div");
        row.className = "learn-row";
        const headline = document.createElement("div");
        row.append(headline);
        drawText(headline, "b", r.name);
        drawText(headline, "span", "再 " + r.remaining + " 句学习");
        drawText(
          row,
          "p",
          "已确认长句 " + r.long_valid + " 句 · " + r.long_sessions + " 场对话",
        );
        const test = r.long_test;
        if (test && test.n) {
          drawText(
            row,
            "p",
            "跨场认出 " +
              test.hits +
              "/" +
              test.n +
              " · 误认 " +
              test.wrong +
              "/" +
              test.neg,
          );
          if (
            test.n < 20 ||
            test.sessions < 4 ||
            test.neg < 20 ||
            test.others < 2
          )
            drawText(row, "p", "样本少，暂不能判断是否稳定达标");
          else if (r.stable) drawText(row, "p", "连续两轮达到 95%");
        } else if (
          r.state === "sessions" ||
          (r.long_valid >= 5 && r.long_sessions < 2)
        ) {
          drawText(row, "p", "已学习，等另一场对话复测");
        } else if (r.state === "controls") {
          drawText(row, "p", "已学习，等其他人的声音作对照");
        } else if (r.active) {
          drawText(row, "p", "原有声纹仍在使用");
        }
        list.append(row);
      }
      nav.hidden = data.total <= 20;
      nav.firstElementChild.disabled = offsetLearn === 0;
      nav.lastElementChild.disabled = offsetLearn + 20 >= data.total;
      nav.querySelector("span").textContent =
        1 + Math.floor(offsetLearn / 20) + " / " + Math.ceil(data.total / 20);
    } catch {
      if (latest === seq) showRetry();
    }
  }
  function showRetry() {
    list.textContent = "暂时读不到进度。";
    nav.hidden = true;
    drawText(list, "button", "重试").onclick = () => readLearn(offsetLearn);
  }
  nav.firstElementChild.onclick = () => readLearn(offsetLearn - 20);
  nav.lastElementChild.onclick = () => readLearn(offsetLearn + 20);
  learn.ontoggle = () => (learn.open ? readLearn() : stopLearn());
  window.addEventListener("app-hidden", stopLearn);
  tools.append(open, archive, feedback, profile, learn);

  document.body.append(box);
  const ignore = document.createElement("button");
  ignore.className = "ignore";
  ignore.textContent = "忽略这段";
  box.querySelector(".actions").after(ignore);
  let hiddenView = false,
    muted = 0,
    pending = 0;
  function mount() {
    if (location.pathname != "/speakers") {
      if (tools.isConnected) {
        stopLearn();
        learn.open = false;
        tools.remove();
      }
      if (box.open && !busy) box.close();
      return;
    }
    const main = document.querySelector("#app main");
    if (!main || main.contains(tools)) return;
    const title = main.querySelector("h1");
    if (title) title.after(tools);
    else main.prepend(tools);
    check(false);
  }

  const $ = (s) => box.querySelector(s);
  const audio = $("audio"),
    input = $("input"),
    main = $(".primary"),
    later = $(".later"),
    skip = $(".skip"),
    note = $("[role=status]");
  let queue = [],
    busy = false,
    played = false,
    undo = null,
    snoozed = "",
    loading = false,
    refresh = false;
  const selected = () => input.value.trim();
  function choose() {
    const name = selected();
    for (const b of $(".choices").children)
      b.setAttribute("aria-pressed", String(b.textContent === name));
    const invalid = /^S(?:\d+|\?)$/.test(name);
    main.disabled = busy || !played || !name || invalid;
    main.textContent = name
      ? "确认为" + (name.length > 5 ? "此人" : " " + name)
      : "确认";
    note.textContent = invalid
      ? "请输入姓名，不能使用说话人编号。"
      : !played
        ? "请先试听，再选择名字。"
        : "只标记这组发言。听到多人时，请换一个。";
  }
  for (const name of quick) {
    const b = document.createElement("button");
    b.textContent = name;
    b.onclick = () => {
      input.value = name;
      choose();
    };
    $(".choices").append(b);
  }
  input.oninput = choose;
  audio.onplaying = () => {
    if (!hiddenView && !busy && !undo && box.open) {
      played = true;
      choose();
    }
  };
  audio.onerror = () => {
    if (box.open && !undo && audio.hasAttribute("src"))
      note.textContent = "试听加载失败，请检查网络后重试。";
  };
  let sound, request;
  function stop() {
    request?.abort();
    audio.pause();
    audio.removeAttribute("src");
    audio.load();
    if (sound) URL.revokeObjectURL(sound);
    sound = null;
  }
  async function sample(v) {
    const controller = (request = new AbortController());
    try {
      const params = new URLSearchParams({
        start: v.clip_start,
        end: v.clip_end,
        device: v.device,
      });
      const r = await fetch("/api/audio?" + params, {
        cache: "no-store",
        redirect: "error",
        signal: controller.signal,
      });
      if (!r.ok) throw Error();
      const blob = await r.blob();
      if (!controller.signal.aborted)
        audio.src = sound = URL.createObjectURL(blob);
    } catch {
      if (!controller.signal.aborted)
        note.textContent = "试听加载失败，请联网后重试。";
    }
  }
  const pageBar = document.createElement("div");
  pageBar.className = "review-pages";
  const previous = document.createElement("button"),
    next = document.createElement("button"),
    pageInfo = document.createElement("span");
  previous.textContent = "上一页";
  next.textContent = "下一页";
  pageBar.append(previous, pageInfo, next);
  box.append(pageBar);
  let offset = 0,
    total = 0;
  function paging() {
    pageBar.hidden = !!undo || total <= 20;
    previous.disabled = loading || busy || !offset;
    next.disabled = loading || busy || offset + 20 >= total;
    pageInfo.textContent =
      1 + Math.floor(offset / 20) + " / " + Math.ceil(total / 20);
  }
  function countLabel() {
    return "待确认声音 · " + total;
  }
  previous.onclick = () => check(true, offset - 20);
  next.onclick = () => check(true, offset + 20);
  function badge() {
    open.textContent = "待确认声音 · " + pending;
    archive.textContent = "已忽略 · " + muted;
  }
  function show() {
    const v = queue[0];
    if (!v) return box.close();
    undo = null;
    played = false;
    input.value = "";
    $(".eyebrow").textContent = countLabel();
    $("h2").textContent = "这是谁的声音？";
    const duration = (ms) => (Math.round(ms) / 1000).toString();
    $(".info").textContent =
      "安克" +
      " · " +
      v.clip_start.slice(5, 16).replace("T", " ") +
      "  ·  " +
      v.count +
      " 句共 " +
      duration(v.seconds * 1000) +
      " 秒";
    $("section").hidden = false;
    later.textContent = "下次再说";
    skip.hidden = queue.length < 2;
    stop();
    sample(v);
    ignore.hidden = false;
    $(".choices").hidden = input.hidden = main.hidden = hiddenView;
    later.textContent = "关闭";
    ignore.textContent = hiddenView ? "恢复到待确认" : "忽略这段";
    if (hiddenView) {
      $(".eyebrow").textContent = "已忽略 · " + total;
      $("h2").textContent = v.reason === "auto" ? "自动忽略" : "手动忽略";
      note.textContent =
        v.reason === "auto"
          ? "与多次手动忽略的声音相似。恢复后会保护相似声音。"
          : "不会再提醒你确认这段声音。";
    } else choose();
    if (!box.open) box.showModal();
    badge();
    paging();
  }
  function pause() {
    audio.pause();
  }
  window.addEventListener("app-hidden", pause);
  box.oncancel = (e) => {
    if (busy || loading) e.preventDefault();
  };
  box.onclose = () => {
    stop();
    snoozed = queue[0]?.key || "";
    badge();
    undo = null;
    hiddenView = false;
    filterDevice = "";
    if (refresh) location.reload();
    else update();
  };
  skip.onclick = () => {
    queue.push(queue.shift());
    show();
  };
  function lock(value) {
    busy = value;
    for (const el of box.querySelectorAll("button,input")) el.disabled = value;
    paging();
  }
  later.onclick = async () => {
    if (!undo) return box.close();
    lock(true);
    try {
      await api("/api/speaker-pick/undo", { key: undo });
      lock(false);
      show();
      note.textContent = "已撤销，可重新试听。";
    } catch {
      lock(false);
      note.textContent = "未能撤销，请到完整记录中核对。";
    }
  };
  main.onclick = async () => {
    if (busy || loading || hiddenView) return;
    if (undo) {
      const continueWith = queue[1]?.key;
      undo = null;
      total = Math.max(0, total - 1);
      if (!total) return box.close();
      return check(true, offset, continueWith);
    }
    const v = queue[0],
      name = selected();
    if (!played || !name || main.disabled) return;
    lock(true);
    pause();
    try {
      const r = await api("/api/speaker-pick/review", { key: v.key, name });
      undo = r.undo;
      refresh = true;
      stop();
      $("section").hidden = skip.hidden = ignore.hidden = true;
      $(".eyebrow").textContent = "已确认";
      $("h2").textContent = "已标记为「" + name + "」";
      $(".info").textContent =
        "已标记 " +
        r.count +
        " 句" +
        (r.learned ? "，Mini 已记住这段声音。" : "，本次只更新姓名。");
      note.textContent = "只计算亲手确认的长句。两分钟内可以撤销。";
      later.textContent = "撤销";
      main.textContent = total > 1 ? "下一个" : "完成";
      lock(false);
    } catch {
      lock(false);
      main.disabled = true;
      note.textContent = "保存未确认，请关闭后重新核对这段声音。";
    }
  };
  async function check(auto, at = 0, preferred = null) {
    if (
      loading ||
      busy ||
      (undo && box.open) ||
      document.hidden ||
      window.jvPaused ||
      location.pathname != "/speakers"
    )
      return;
    const changing = box.open;
    if (changing && !auto) return;
    loading = true;
    if (changing) {
      pause();
      lock(true);
    }
    try {
      const data = await api(
        "/api/speaker-pick/review?offset=" +
          Math.max(0, at) +
          "&ignored=" +
          hiddenView +
          "&ui=voice3" +
          "&device=D3200-XXXX",
      );
      muted = data.ignored;
      pending = data.pending ?? data.total;
      refreshProfile(data);
      if (!auto && learn.open) readLearn(offsetLearn);
      if (filterDevice && !data.total && !changing) filterDevice = "";
      if (auto && !data.total)
        feedback.textContent = hiddenView
          ? "还没有忽略的声音。"
          : "目前没有待确认的声音。";
      else if (auto && !changing) feedback.textContent = "";
      if (!changing && box.open) return;
      total = data.total;
      offset = data.offset;
      queue = data.items
        .filter((r) => r.device === "D3200-XXXX")
        .sort((a, b) => Number(a.key === snoozed) - Number(b.key === snoozed));
      const pos = queue.findIndex((v) => v.key === preferred);
      if (pos > 0) queue.push(...queue.splice(0, pos));
      badge();
      if (changing) lock(false);
      if (
        changing ||
        (queue.length &&
          auto &&
          !document.hidden &&
          !window.jvPaused &&
          !document.querySelector("dialog[open]"))
      )
        show();
    } catch {
      if (changing && refresh) {
        box.close();
        return;
      }
      if (changing) {
        lock(false);
        if (!hiddenView) choose();
        note.textContent = "暂时无法翻页，请重试。";
      } else feedback.textContent = "暂时无法加载，请点上方重试。";
    } finally {
      loading = false;
      paging();
    }
  }
  async function decide() {
    if (loading || busy || !queue.length) return;
    const target = queue[0],
      action = hiddenView ? "restore" : "ignore";
    lock(true);
    pause();
    try {
      await api("/api/speaker-pick/review-choice", { key: target.key, action });
      const nextKey = queue[1]?.key;
      const message = hiddenView
        ? "已恢复，可在待确认中标记。"
        : "已忽略，可在「已忽略」中恢复。";
      feedback.textContent = message;
      lock(false);
      if (total === 1) {
        queue = [];
        box.close();
        return;
      }
      await check(true, offset, nextKey);
    } catch {
      lock(false);
      if (!hiddenView) choose();
      note.textContent = "状态未确认，请关闭后重新查看。";
    }
  }
  ignore.onclick = decide;
  open.onclick = () => {
    if (!loading) {
      hiddenView = false;
      filterDevice = "";
      check(true);
    }
  };
  archive.onclick = () => {
    if (!loading) {
      hiddenView = true;
      filterDevice = "";
      check(true);
    }
  };
  function update() {
    if (
      !box.open &&
      tools.isConnected &&
      !loading &&
      !document.hidden &&
      !window.jvPaused
    ) {
      filterDevice = "";
      check(false);
    }
  }
  const mountWatcher = new MutationObserver(mount);
  mountWatcher.observe(document.getElementById("app"), {
    subtree: true,
    childList: true,
  });
  mount();
  setInterval(update, 300000);
  window.addEventListener("app-visible", update);
  document.addEventListener("visibilitychange", () =>
    document.hidden ? pause() : update(),
  );
  window.addEventListener("pageshow", (e) => {
    if (e.persisted) update();
  });
})();
