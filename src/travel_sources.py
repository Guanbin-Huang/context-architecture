"""Narrow, read-only Air ingestion. Persist event fields, never chat, QR or raw images."""

from travel import *
import subprocess, tempfile, fcntl, sys
from travel_delivery import lock, config, identity, lark, items, body, paused

WX = Path.home() / ".local/bin/wechat-cli"


def wx(*args):
    p = subprocess.run(
        [str(WX), "live", *args, "--json"],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        timeout=50,
    )
    if not p.stdout:
        raise RuntimeError("live_no_response")
    z = json.loads(p.stdout)
    if p.returncode or not z.get("meta", {}).get("live"):
        raise RuntimeError("live_failed")
    return z


def msgid(r):
    return H((r["shard"], str(r["local_id"]), str(r["server_id"]), str(r["create_time"])))


def mine(r, cfg):
    return r.get("is_sender") is True and H(r.get("sender_wxid") or "") == cfg["wx_self"]


def validate(z, cfg, chat):
    m = z["meta"]
    shards = set(m.get("shards_discovered", []))
    if not (
        m.get("live")
        and m["source_id"] == cfg["wx_source"]
        and m["talker"] == chat
        and shards
        and shards == set(m["shards_searched"])
        and shards <= set(m["databases_read"])
        and "truncated" in m
    ):
        raise ValueError("incomplete_or_account_changed")
    return not m["truncated"]


def history(chat, cfg, lo, hi):
    if lo >= hi:
        return []
    fmt = lambda s: local(s).strftime("%Y-%m-%d %H:%M:%S")
    z = wx("history", chat, "--since", fmt(lo), "--until", fmt(hi), "-n", "1000", "--order", "asc")
    if not validate(z, cfg, chat):
        if hi - lo <= 1:
            raise ValueError("dense_second")
        mid = (lo + hi) // 2
        return history(chat, cfg, lo, mid) + history(chat, cfg, mid, hi)
    if any(not lo <= int(r["create_time"]) < hi for r in z["rows"]):
        raise ValueError("range")
    return [r for r in z["rows"] if mine(r, cfg) and int(r["local_type"]) in (1, 3)]


def ocr(chat, r, cfg):
    if not mine(r, cfg) or int(r["local_type"]) != 3:
        raise ValueError("not_own_photo")
    with tempfile.TemporaryDirectory(prefix="travel-", dir=STATE) as path:
        folder = Path(path) / "pic"
        z = wx(
            "image",
            "get",
            chat,
            "--from",
            "local",
            "--shard",
            r["shard"],
            "--local-id",
            str(r["local_id"]),
            "--server-id",
            str(r["server_id"]),
            "--out",
            str(folder),
        )
        if (
            z["meta"]["source_id"] != cfg["wx_source"]
            or z["resource"]["source"] not in ("local", "account_attachment")
            or z["resource"]["status"] != "ok"
            or msgid(z["message"]) != msgid(r)
            or z["message"].get("talker") != chat
            or not mine(z["message"], cfg)
        ):
            raise ValueError("image_mismatch")
        files = [
            p
            for p in folder.rglob("*")
            if p.suffix.lower() in (".png", ".jpg", ".jpeg", ".heic")
            and p.is_file()
            and p.resolve().is_relative_to(folder)
        ]
        if len(files) != 1:
            raise ValueError("not_single_image")
        return subprocess.run(
            [str(ROOT / "travel_vision"), str(files[0])],
            capture_output=True,
            text=True,
            timeout=22,
            check=True,
        ).stdout


def text(r):
    return (r.get("display_text") or "").split(":\n")[-1].strip()


HINT = re.compile(
    r"高铁|动车票|火车票|车次|车票|登机牌|机票|航班|检票口|改签|改时间了|车站|机场|12306|[GDC]\d{2,5}次|乘车码|飞机票|起飞|进站"
)
OTHER = re.compile(
    r"转发|帮.{0,3}买|代买|帮.{0,3}订|他[的坐乘]|她[的坐乘]|你[的坐乘]|家人|客户的|朋友的|别人|同事的|示例|样图|不是我的|不是我坐|不坐|假如"
)
SELF = re.compile(
    r"我(?:自己|本人)?(?:的(?:票|高铁|车次|航班|行程|机票)|坐|乘|将乘|要乘|搭|订了|买了|从|改签|乘坐的是|要坐)"
)
CHANGE = re.compile(
    r"^(?:我|这趟)?(?:的票)?(?:已经|已)?(?:改签了|改签成功了?|换票了|改时间了|改了时间|换了一班|换了车次)[。！! ]*$"
)


def changed_lines(lines):
    return [x for x in lines if CHANGE.fullmatch(text(x))]


CANCEL = re.compile(
    r"^(?:我(?:的票)?|这趟|这次)?(?:已|已经)?(?:退票了?|取消了?行程|行程取消了?|把票退了|车票退了|不去[了啦]|取消这趟|不坐这趟了)[。！! ]*$"
)
DEPARTED = re.compile(
    r"^(?:我|本人)?(?:已经|已)?(?:出发了?|在路上了|上车了|到站了|到车站了|到机场了|进站了)[。！! ]*$"
)


def relevant(t, obj):
    if not SELF.search(t) or OTHER.search(t):
        return False
    hm = local(obj["depart"]).strftime("%H:%M")
    return bool(
        re.search(r"(?<![a-zA-Z0-9])" + re.escape(obj["code"]) + r"(?!\d)", t, re.I)
        or ((hm in t or hm.lstrip("0") in t) and (obj["origin"] in t or obj["dest"] in t))
    )


def source_rows(c, cfg, ch, rs, at, read=ocr):
    chat = cfg["channels"][ch]
    own = [r for r in rs if mine(r, cfg)]
    found = []
    failed = []
    for i, r in enumerate(own):
        if int(r["local_type"]) != 3:
            continue
        key = msgid(r)
        t = int(r["create_time"])
        if c.execute("SELECT 1 FROM seen WHERE msg=?", (key,)).fetchone():
            continue
        adj = [
            x
            for x in own[max(0, i - 3) : i + 4]
            if int(x["local_type"]) == 1 and abs(int(x["create_time"]) - t) <= 600
        ]
        context = " ".join(text(x) for x in adj)
        if not HINT.search(context) or OTHER.search(context):
            continue
        try:
            raw = read(chat, r, cfg)
        except Exception as exc:
            failed.append((t, key, type(exc).__name__))
            continue
        obj = parse_ticket(raw, t) or parse_flight(raw, t)
        if obj and obj["depart"] > at:
            named = passenger_match(raw, cfg)
            if named is not False:
                found.append((r, obj, context, named is True, changed_lines(adj)))
    for r, obj, word, named, changes in found:
        t = int(r["create_time"])
        key = msgid(r)
        confirmed = (
            named
            and relevant(word, obj)
            and sum(abs(int(x[0]["create_time"]) - t) < 600 for x in found) == 1
        )
        prior = list(
            c.execute(
                "SELECT id,origin,dest,depart FROM events WHERE channel=? AND state='active' AND kind=? AND observed<?",
                (ch, obj["kind"], t),
            )
        )
        related = [
            p
            for p in prior
            if p["origin"] == obj["origin"]
            and p["dest"] == obj["dest"]
            and p["depart"] != obj["depart"]
        ]
        repl = related[0]["id"] if len(related) == 1 and changes else None
        if len(related) > 1 or (related and not repl):
            confirmed = False
        if not confirmed:
            candidate(c, ch, key, t, obj, at, repl)
        else:
            register(c, obj, "wx_verified", ch, key, t, at, confirmed=True, replace=repl)
            if repl:
                for change in changes:
                    put(c, "applied_change:" + msgid(change), True)
    for r in own:
        if int(r["local_type"]) != 1:
            continue
        t = int(r["create_time"])
        key = msgid(r)
        s = text(r)
        if OTHER.search(s) and not CANCEL.fullmatch(s):
            continue
        active = list(
            c.execute(
                "SELECT * FROM events WHERE channel=? AND state='active' AND kind IN ('rail','flight') AND observed<? AND depart>?",
                (ch, t, at),
            )
        )
        if len(active) != 1:
            continue
        e = active[0]
        if not ("我" in s or e["code"] in s or "这趟" in s):
            continue
        if CANCEL.fullmatch(s):
            feedback(c, e["id"], "cancelled", key, t)
        elif DEPARTED.fullmatch(s) and 0 < e["depart"] - t < 14400:
            feedback(c, e["id"], "departed", key, t)
        elif CHANGE.fullmatch(s):
            if get(c, "applied_change:" + key):
                continue
            feedback(c, e["id"], "rescheduled", key, t)
    if failed:
        put(c, "media_error:" + ch, dict(at=at, count=len(failed), type=failed[0][2]))
        raise RuntimeError("unread_media")
    return len(found)


def scan_channel(c, cfg, ch, guard=False):
    with lock("scan-" + ch):
        at = now()
        if not guard and get(c, "guard:" + ch, 0) > at - 15:
            return
        first = c.execute(
            "SELECT min(observed) FROM events WHERE state='active' AND channel=?", (ch,)
        ).fetchone()[0]
        cursor = get(c, "cursor:" + ch, first or at - 900)
        lo = max(cursor - 610, at - 72 * 3600)
        rs = history(cfg["channels"][ch], cfg, lo, at)
        with lock("emit"):
            source_rows(c, cfg, ch, rs, at)
        with tx(c):
            put(c, "cursor:" + ch, at)
            put(c, "guard:" + ch, at)


def passenger_match(raw, cfg):
    found = re.findall(r"(?:乘机人|乘客|乘车人|旅客姓名|姓名)\s*[:：]\s*([^\n]+)", raw)
    if not found:
        return None
    return len(found) == 1 and H(found[0].strip()) in cfg.get("passenger_hashes", [])


def parse_flight(raw, at):
    s = unicodedata.normalize("NFKC", raw)

    def val(k, pat):
        m = re.search(r"(?:" + k + r")\s*:?\s*(" + pat + r")(?=\s|$)", s)
        return m[1] if m else ""

    if "登机牌" not in s or re.search("取消|作废|已退|已改签|待支付|模拟", s):
        return None
    code = val("航班号|航班", r"[A-Z0-9]{2}\d{3,4}")
    date = val("日期|出发日期", r"20\d\d-\d\d-\d\d")
    hm = val("起飞时间|计划起飞", r"\d\d:\d\d")
    origin = val("出发机场|始发机场", r"[\u4e00-\u9fffA-Z0-9]{2,15}")
    dest = val("到达机场|目的机场", r"[\u4e00-\u9fffA-Z0-9]{2,15}")
    if not all((code, date, hm, origin, dest)) or len(re.findall(r"航班号\s*:?", s)) > 1:
        return None
    try:
        t = clock(date, hm)
        if 0 < t - at <= 60 * 86400:
            return card("flight", code, origin, dest, t)
    except ValueError:
        pass


def candidate(c, ch, key, t, obj, at, repl):
    if obj["depart"] < at + 1800:
        return
    signature = (obj["kind"], obj["code"], obj["origin"], obj["dest"], obj["depart"])
    known = H(signature)[:28]
    previous = get(c, "asked:" + known)
    if c.execute("SELECT 1 FROM events WHERE id=? AND state='active'", (known,)).fetchone() or (
        previous
        and c.execute(
            "SELECT 1 FROM events WHERE id=? AND state IN ('active','wrong','done')", (previous,)
        ).fetchone()
    ):
        c.execute("INSERT OR IGNORE INTO seen VALUES(?,?,?)", (key, previous or known, t))
        return
    e = H(("ask", key))[:28]
    put(c, "asked:" + known, e)
    # An unconfirmed image alone must never cancel the owner's active trip.
    put(c, "candidate:" + e, dict(obj=obj, msg=key, channel=ch, at=t, previous=repl))
    ask = card("check", "", "", "", obj["depart"])
    register(c, ask, "wx_candidate", ch, key, t, at, identifier=e)


def event_for_calendar(r, at):
    status = r.get("self_rsvp_status", "")
    if (
        status not in ("accept", "accepted")
        or r.get("status") in ("cancelled", "canceled")
        or not r.get("event_id")
    ):
        return None
    if (
        r.get("free_busy_status") == "free"
        or r.get("is_all_day")
        or r.get("attendee_ability") == "none-declined"
    ):
        return None
    summary = r.get("summary") or ""
    if re.search(r"取消|占位|待定|复盘|纪要|提醒|资料|待确认|回放|培训|备课", summary):
        return None
    kind = (
        "interview"
        if re.search("面试|面谈|技术一面|技术二面|终面|interview", summary, re.I)
        else "appointment"
        if re.search(
            "重要预约|重要约见|预约咨询|求职咨询|求职会议|体检预约|预约体检|重要会议", summary
        )
        else None
    )
    if not kind:
        return None
    start = (r.get("start_time") or {}).get("datetime")
    if not start:
        return None
    t = dt.datetime.fromisoformat(start)
    if not t.tzinfo:
        return None
    if 0 < t.timestamp() - at <= 48 * 3600:
        return card(kind, "", "", "", t.timestamp())


def calendar(c, at, pin):
    identity(pin)
    lo, hi = at - 3600, at + 48 * 3600
    value = lark(
        "calendar",
        "+agenda",
        "--as",
        "user",
        "--start",
        local(lo).isoformat(),
        "--end",
        local(hi).isoformat(),
    )
    if not isinstance(value, list):
        if (
            value.get("has_more")
            or value.get("page_token")
            or not isinstance(value.get("events"), list)
        ):
            raise ValueError("partial_calendar")
        value = value["events"]
    seen = set()
    for entry in value:
        x = event_for_calendar(entry, at)
        if not x:
            continue
        e = H(("calendar", entry["event_id"]))[:28]
        if e in seen:
            raise ValueError("ambiguous_calendar")
        seen.add(e)
        old = c.execute("SELECT depart,revision,state FROM events WHERE id=?", (e,)).fetchone()
        if old and (old["state"] != "active" or old["depart"] == x["depart"]):
            continue
        msg = H((e, x["depart"], old["revision"] if old else 0))
        register(c, x, "calendar", "calendar", msg, at, at, confirmed=True, identifier=e)
    for q in c.execute(
        "SELECT id FROM events WHERE channel='calendar' AND state='active' AND depart BETWEEN ? AND ?",
        (at, hi),
    ).fetchall():
        if q["id"] not in seen:
            feedback(c, q["id"], "cancelled", H(("calendar-removed", q["id"], at)), at)
    put(c, "calendar_at", at)


def feedback_message(c, u, ch, x, at):
    sender = x.get("sender") or {}
    if (
        x.get("chat_id") != ch
        or u not in (sender.get("id"), sender.get("open_id"), sender.get("sender_id"))
        or x.get("deleted")
    ):
        return
    mid = x.get("message_id") or ""
    if not re.fullmatch("om_[a-zA-Z0-9_-]+", mid):
        return
    if get(c, "handled:" + mid):
        return
    command = body(x).strip("。！ .!")
    if command in ("暂停出行提醒", "暂停提醒", "恢复出行提醒", "恢复提醒"):
        with tx(c):
            put(c, "pause", command.startswith("暂停"))
            put(c, "handled:" + mid, True)
        return
    parent = x.get("parent_id") or x.get("root_id") or x.get("reply_to_message_id")
    link = get(c, "linked:" + str(parent))
    if not link or not 0 <= at - link["when"] <= 48 * 3600:
        return
    e = link["event"]
    row = c.execute(
        "SELECT * FROM events WHERE id=? AND revision=? AND state='active'", (e, link["rev"])
    ).fetchone()
    if not row:
        return
    responses = {
        "不是我的": "wrong",
        "非本人": "wrong",
        "已取消": "cancelled",
        "不再提醒": "done",
        "已出发": "departed",
        "已处理": "done",
        "已改签": "rescheduled",
        "到站了": "arrived",
    }
    if command in responses:
        feedback(c, e, responses[command], H(mid), at)
    elif command == "是我的" and row["kind"] == "check":
        p = get(c, "candidate:" + e)
        if not p or p["obj"]["depart"] <= at:
            return
        prev = p.get("previous")
        if (
            prev
            and not c.execute(
                "SELECT 1 FROM events WHERE id=? AND state='active'", (prev,)
            ).fetchone()
        ):
            prev = None
        register(
            c,
            p["obj"],
            "wx_confirmed",
            p["channel"],
            H(mid),
            p["at"],
            at,
            confirmed=True,
            replace=prev,
        )
        feedback(c, e, "done", H(("ack", mid)), at)
    else:
        return
    put(c, "handled:" + mid, True)


def read_feedback(c, cfg, at):
    ch = get(c, "bot_chat")
    if not ch:
        return
    u, _ = identity(cfg["air_fp"])
    data = lark(
        "im",
        "+chat-messages-list",
        "--as",
        "bot",
        "--chat-id",
        ch,
        "--order",
        "desc",
        "--page-size",
        "50",
        "--no-reactions",
        "--start",
        local(max(get(c, "last_feedback", at - 43200) - 8, at - 86400)).isoformat(),
    )
    if isinstance(data, dict) and data.get("has_more"):
        raise ValueError("partial_feedback")
    with lock("emit"):
        for x in reversed(items(data)):
            # This list was fetched by exact, pinned private chat id.
            feedback_message(c, u, ch, dict({"chat_id": ch}, **x), at)
        put(c, "last_feedback", max(at, get(c, "last_feedback", 0)))


def refresh(c, cfg):
    at = now()
    failures = []

    def attempt(name, fn):
        try:
            fn()
        except Exception as exc:
            failures.append([name, type(exc).__name__])

    if get(c, "bot_chat") and (
        at - get(c, "last_feedback", 0) >= 480
        or c.execute(
            "SELECT 1 FROM events WHERE state='active' AND depart<? LIMIT 1", (at + 86400,)
        ).fetchone()
    ):
        attempt("feedback", lambda: read_feedback(c, cfg, at))
    if not paused(c):
        channels = cfg["channels"]
        deadlines = {
            t[0]
            for t in c.execute(
                "SELECT DISTINCT channel FROM events WHERE state='active' AND depart<?",
                (at + 6 * 3600,),
            )
        }
        # Query only pinned conversations. Never fetch account-wide previews.
        for ch in sorted(channels, key=lambda x: x not in deadlines):
            attempt("channel", lambda: scan_channel(c, cfg, ch))
        if cfg.get("calendar") is True and at - get(c, "calendar_at", 0) > 240:
            attempt("calendar", lambda: calendar(c, at, cfg["air_fp"]))
    from travel_mirror import sync
    from travel_delivery import locally_paused

    if not locally_paused(c):
        if cfg.get("mirror"):
            attempt(
                "sync", lambda: sync(c, cfg["mirror"], probe=bool(get(c, "mini_paused", False)))
            )
        elif get(c, "mini_paused", False):
            put(c, "mini_paused", False)
    put(c, "scan", dict(at=at, finished=now(), errors=failures))


if __name__ == "__main__":
    os.umask(0o077)
    if sys.argv[1:] != ["--scan"]:
        raise SystemExit("Specify --scan to read authorized sources")
    with lock("ingestion"):
        refresh(connect(), config())
