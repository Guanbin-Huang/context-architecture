from common import *
import sqlite3, collections, concurrent.futures

DEVICE = AI["device"]
LIVE = Path(AI["transcript_db"]).expanduser() if AI["transcript_db"] else ROOT / "unconfigured.sqlite"
D = dt.timedelta
HINT = re.compile(
    r"明[天早晚]|下周|今晚|待会|马上|周[一二三四五六日天]|之前|点钟|到时候|半小时|截止|赶不上|尽快|来不及|下午.{0,5}点|一会儿"
)
NEED = re.compile(
    r"要去|出发|飞往|登机|到达|见谁|约了|见面|找谁|介绍|引荐|认识谁|帮我|替我|还没|没空|怎么[做办能]|没办法|解决不了|卡在|卡住|瓶颈|缺(少|个)|最大的?问题|着急|担心|纠结|需要|我想|我得|要不要|能不能|落[地下]|忘了|搞不定|我希望|其实可以|你认为|有没有|目标|下次|说好了|约定|没时间|反复|我决定|机会|试点|对照实验|想做|应该|提醒我|反思|承诺"
)
CLOSE = re.compile(
    r"不用了|已经解决|搞定了|算了|不去了|取消了|已经发了|不需要了|已经聊了|不用提醒|改成|改到|刚才说错"
)
PRIVATE = re.compile(
    r"密码|验证码|口令|银行卡|身份证|私钥|密钥|支付码|授权码|不要记录|别记录|不要上传|不要外传|不要往外发|不要发出去|别发出去|别录|不要录|令牌|cookie|sessionid|bearer |api[_ -]?key|access[_ -]?token|refresh[_ -]?token|passw(or)?d|secret|sk-[A-Za-z0-9]|[A-Za-z0-9_/+=-]{30,}",
    re.I,
)


def clean(text, n=160):
    s = " ".join(str(text or "").split())
    if PRIVATE.search(s):
        return ""
    s = re.sub(
        r"https?://[^\s，。]+|[\w.+-]+@[\w.-]+|\d(?:[ \-]?\d){5,}|[A-Za-z0-9_.+/=-]{22,}", "[省略]", s
    )
    return s[:n]


def connect(file):
    return sqlite3.connect(file.as_uri() + "?mode=ro", uri=True, timeout=2)


def window(start, end):
    if not AI["transcript_db"]:
        return []
    db = connect(LIVE)
    try:
        row = db.execute("select value from kv where key=?", ("finalized_to:" + DEVICE,)).fetchone()
        cut = json.loads(row[0]) if row else ""

        def query(table, lo):
            sql = (
                "select start,end,text,speaker,speaker_confidence from "
                + table
                + " where source=? and start>=? and start<? "
            )
            if table == "sentences":
                sql += "and coalesce(music,0)=0 "
            return db.execute(sql + "order by start", (DEVICE, lo, end.isoformat())).fetchall()

        a = query("sentences", start.isoformat())
        b = query("drafts", max(start.isoformat(), cut or (a[-1][1] if a else "")))
        return sorted(
            [
                (t, e, v, "定稿" if final else "临时", speaker_key(final, who, conf))
                for final, seq in [(True, a), (False, b)]
                for t, e, v, who, conf in seq
                if v and (not final or not cut or t < cut or not b)
            ]
        )
    finally:
        db.close()


def speaker_key(final, who, conf):
    if not final:
        return "draft:" + str(who or "?")
    if who == "我" and (conf or 0) >= 0.75:
        return "owner"
    if who and who not in ("我", "S?") and not who.startswith("S"):
        return "other:" + who
    return "unknown:" + str(who or "?")


def clips(rows, limit=9, include=None):
    # Keep short bursts together. A nearby correction carries as much weight as the proposal.
    groups = []
    for t, e, v, mode, owner in rows:
        if (
            not groups
            or groups[-1][3] != owner
            or groups[-1][2] != mode
            or (dt.datetime.fromisoformat(t) - dt.datetime.fromisoformat(groups[-1][0])).total_seconds()
            > 27
            or len(groups[-1][1]) > 130
        ):
            groups.append([t, "", mode, owner])
        g = groups[-1]
        g[1] += v
        if mode == "临时":
            g[2] = mode
    ranked = []
    for i, (t, v, mode, owner) in enumerate(groups):
        s = clean(v, 202)
        if owner == "owner":
            # Keep an explicit transition to a personal commitment separate from endorsement.
            pivots = re.split(
                r"[。！？；，,](?:但我|但我自己|但是我|不过我|而我|至于我|回到我自己的|换成我)(?=.{5,})",
                s,
            )
            if len(pivots) > 1:
                s = "我" + pivots[-1]
        if len(s) < (6 if owner == "owner" else 9):
            continue
        if i > 0 and any(x in groups[i - 1][1] for x in ("不要往外发", "别记录", "不要上传", "不要录")):
            continue
        w = (
            min(4, len(NEED.findall(s))) * 2
            + 3 * bool(HINT.search(s))
            + 4 * bool(CLOSE.search(s))
            + int(owner == "owner") * 3
            + i / max(len(groups), 1) * 2
        )
        role = (
            "draft"
            if mode == "临时"
            else (
                "owner"
                if owner == "owner"
                else "unknown"
                if str(owner).startswith("unknown:")
                else "other"
            )
        )
        if include and not include(dict(role=role, text=s)):
            continue
        ranked.append((w, i, t, s, mode, role))
    picked = []
    for w, i, t, s, mode, role in sorted(ranked, reverse=True):
        if len(picked) >= limit:
            break
        if w < 2 and len(picked) >= 3:
            break
        if (
            any(abs(i - j) < 2 for j, *_ in picked)
            and len(groups) > limit * 2
            and role != "owner"
            and not CLOSE.search(s)
        ):
            continue
        picked.append((i, t, s, mode, role))
    if ranked and ranked[-1][1] not in [p[0] for p in picked]:
        picked = picked[: limit - 1] + [ranked[-1][1:]]
    return [
        {"source": "Jarvis " + t[5:16].replace("T", " ") + " " + m, "text": s, "role": role}
        for _, t, s, m, role in sorted(picked)
    ]


def agenda(at, force=False):
    if not AI["calendar"]:
        return {"events": [], "ok": False}
    cache = load(S / "calendar.json")
    if cache.get("owner") != OWNER:
        cache = {}
    if (
        not force
        and cache
        and 0 <= (at - dt.datetime.fromisoformat(cache["read"])).total_seconds() < 480
    ):
        return cache
    try:
        owner()
        reply = json.loads(
            call(
                [
                    "lark-cli",
                    "calendar",
                    "+agenda",
                    "--as",
                    "user",
                    "--start",
                    iso(at - D(hours=6)) + "+08:00",
                    "--end",
                    iso(at + D(hours=38)) + "+08:00",
                    "--format",
                    "json",
                ],
                16,
            )
        )
        if not reply.get("ok"):
            raise RuntimeError()
        data = reply["data"]
        ev = []
        for r in data if isinstance(data, list) else data.get("events", []):
            if r.get("status") in ("cancelled", "canceled") or r.get("self_rsvp_status") == "decline":
                continue
            tag = clean(r.get("summary"), 60) or "未显示主题"
            times = [r.get(key, {}).get("datetime") for key in ("start_time", "end_time")]
            if all(times):
                st, et = [dt.datetime.fromisoformat(x).astimezone().replace(tzinfo=None) for x in times]
                ev.append(
                    dict(title=tag, start=iso(st), end=iso(et), busy=r.get("free_busy_status") != "free")
                )
        cache = dict(events=ev, read=iso(at), ok=True, owner=OWNER)
        put(S / "calendar.json", cache)
    except Exception as exc:
        if str(exc) == "recipient_changed":
            return {"events": [], "ok": False}
        cache["ok"] = False
        if (
            not cache.get("read")
            or (at - dt.datetime.fromisoformat(cache["read"])).total_seconds() > 7200
        ):
            cache["events"] = []
    return cache


def time_context(cal, at):
    events = cal.get("events", [])
    busy = any(r["busy"] and r["start"] <= iso(at) < r["end"] for r in events)
    imminent = [r for r in events if iso(at) < r["start"] <= iso(at + D(minutes=90))]
    upcoming = [
        dict(
            role="calendar" if cal.get("ok", True) and r["title"] != "未显示主题" else "unknown",
            object=r["title"],
            source="飞书日历 " + r["start"][5:16].replace("T", " "),
            text=r["title"] + "，至" + r["end"][11:16],
        )
        for r in events
        if r["end"] > iso(at)
    ][:5]
    return busy, imminent, upcoming


def activity(at, since):
    items = load(S / "activity.json", [])
    valid = [
        r
        for r in items
        if r["at"] > since and r["at"] <= iso(at) and r["published"] >= iso(at - D(days=8))[:10]
    ]

    def growth(r):
        return (r["comments"] or 0) - (r["previous"] or 0)

    return [
        dict(
            role="post",
            object=clean(r["text"], 66),
            source="作品动态 " + r["published"][:16],
            text=clean(r["text"], 66)
            + "（发布文案） 播放"
            + str(r["play"])
            + " 评论数"
            + str(r["comments"])
            + ("，增量" + str(growth(r)) if r["previous"] is not None else "，首次观测"),
        )
        for r in sorted(valid, key=growth, reverse=True)[:3]
        if clean(r["text"]) and (r["new"] or growth(r) > 0)
    ]


def archives(word, source):
    # Only explicitly published, local assistant inputs. No implicit access to the chat library.
    items = load(S / "references.json", [])
    out = []
    for row in items:
        if row["source"] != source or word not in row["text"]:
            continue
        txt = clean(row["text"], 126)
        if not txt:
            continue
        role = row.get("role", "reference")
        if role not in ("request", "own_reply", "own_post"):
            role = "reference"
        out.append(dict(source=source + " " + row["day"], observed=row["day"], text=txt, role=role))
    return out[-2:]


def historical(item, at):
    # Unknown or old evidence can suggest a question, never corroborate today's intent.
    stamp = item.get("observed") or next(iter(re.findall(r"\b\d{4}-\d\d-\d\d\b", item["source"])), "")
    try:
        days = (at.date() - dt.date.fromisoformat(stamp)).days
    except ValueError:
        days = -1
    if not 0 <= days <= 30:
        item = dict(item, role="reference")
    return dict(item, freshness=round(2 ** (-days / 30), 3) if days >= 0 else 0)


def gather(specs):
    valid = []
    for r in specs[:4]:
        w = r["word"].strip()
        source = r["source"]
        if (
            2 <= len(w) <= 16
            and re.fullmatch(r"[\w一-龥 ]+", w)
            and clean(w) == w
            and (w, source) not in valid
        ):
            valid.append((w, source))
    out = []
    with concurrent.futures.ThreadPoolExecutor(2) as pool:
        jobs = [pool.submit(archives, *x) for x in valid]
        for j in jobs:
            try:
                out += j.result()
            except Exception:
                pass
    at = now()
    return sorted((historical(x, at) for x in out), key=lambda x: -x["freshness"])[:6]


def connections(scene, events, social):
    """Small prefetch for time-sensitive named people, trips, and content decisions."""
    text = " ".join(
        x["text"] for x in [r for r in scene if r.get("role") == "owner"] + events[:2] + social[:1]
    )
    specs = []

    def add(w, src):
        if (
            w
            and w in text
            and len(w) > 1
            and not any(
                t in w
                for t in (
                    "这个",
                    "什么",
                    "一下",
                    "个人",
                    "没有",
                    "那个",
                    "刚才",
                    "我们",
                    "怎么",
                    "你们",
                    "就是",
                    "今天",
                    "明天",
                    "公司里",
                    "自己",
                    "数据",
                    "他们",
                    "所有",
                    "的人",
                    "老板",
                    "客户",
                )
            )
        ):
            specs.append(dict(word=w, source=src))

    person = re.search(
        r"([\u4e00-\u9fa5]{2,3})老师|(?:联系|引荐|约见|去找|拜访|对接|见一下)([\u4e00-\u9fa5]{2,3})(?=[的了，。、？\s])",
        text,
    )
    if person:
        w = person.group(1) or person.group(2)
        add(w, "会话")
        add(w, "过往录音")
    for word in AI["topics"]:
        if word in text:
            add(word, "抖音")
            add(word, "本人指令")
    hits = gather(specs[:3])
    seen = set()
    selected = []
    for h in hits:
        kind = h["source"].split(" ")[0]
        if kind not in seen:
            seen.add(kind)
            selected.append(h)
    return selected[:3]
