"""Personal deadlines. Local wall times are always Asia/Shanghai. No LLM dependency."""

import contextlib, datetime as dt, hashlib, json, os, re, sqlite3, time, unicodedata
from pathlib import Path
from zoneinfo import ZoneInfo

TZ = ZoneInfo("Asia/Shanghai")
from settings import ROOT as CONTEXT_ROOT

ROOT = CONTEXT_ROOT / "travel"
STATE = ROOT / "state"
STATE.mkdir(mode=0o700, parents=True, exist_ok=True)
if STATE.is_symlink() or ROOT.is_symlink() or STATE.stat().st_mode & 0o077:
    raise ValueError("unsafe travel directory")


def now():
    return int(time.time())


def local(t):
    return dt.datetime.fromtimestamp(t, TZ)


def stamp(t):
    return local(t).strftime("%Y-%m-%d %H:%M")


def H(x):
    return hashlib.sha256(str(x).encode()).hexdigest()


def write(path, x):
    import tempfile

    with tempfile.NamedTemporaryFile(mode="w", dir=path.parent, delete=False) as f:
        json.dump(x, f, ensure_ascii=False)
        f.flush()
        os.fsync(f.fileno())
    os.replace(f.name, path)


def load(path, default=None):
    if not path.exists():
        return {} if default is None else default
    return json.loads(path.read_text())


def connect(file=None):
    if file is None:
        STATE.mkdir(mode=0o700, exist_ok=True)
        file = STATE / "travel.sqlite"
    c = sqlite3.connect(str(file), timeout=8, isolation_level=None)
    c.row_factory = sqlite3.Row
    c.executescript("""
    PRAGMA foreign_keys=ON;
    PRAGMA journal_mode=WAL;
    PRAGMA secure_delete=ON;
    CREATE TABLE IF NOT EXISTS events(id TEXT PRIMARY KEY, kind TEXT, code TEXT, origin TEXT,
      dest TEXT, depart INTEGER, gate TEXT, revision INTEGER, state TEXT, source TEXT,
      channel TEXT, evidence TEXT, observed INTEGER, updated INTEGER);
    CREATE TABLE IF NOT EXISTS reminders(k TEXT PRIMARY KEY,event TEXT REFERENCES events(id),rev INTEGER,
      stage TEXT, due INTEGER, until INTEGER, state TEXT, changed INTEGER, receipt TEXT DEFAULT '',err TEXT DEFAULT '');
    CREATE INDEX IF NOT EXISTS due_idx ON reminders(state,due);
    CREATE TABLE IF NOT EXISTS seen(msg TEXT PRIMARY KEY,event TEXT,ts INTEGER);
    CREATE TABLE IF NOT EXISTS meta(k TEXT PRIMARY KEY, v TEXT);
    CREATE TABLE IF NOT EXISTS feedback(msg TEXT PRIMARY KEY,event TEXT,at INTEGER,kind TEXT);
    """)
    return c


@contextlib.contextmanager
def tx(c):
    c.execute("BEGIN IMMEDIATE")
    try:
        yield
    except BaseException:
        c.rollback()
        raise
    else:
        c.commit()


def get(c, key, default=None):
    row = c.execute("SELECT v FROM meta WHERE k=?", (key,)).fetchone()
    return json.loads(row[0]) if row else default


def put(c, k, v):
    c.execute("INSERT OR REPLACE INTO meta VALUES(?,?)", (k, json.dumps(v, ensure_ascii=False)))


def card(kind, code, origin, dest, depart, gate=""):
    if kind not in ("rail", "flight", "interview", "appointment", "check"):
        raise ValueError("kind")
    if kind in ("rail", "flight"):
        pattern = r"[GDCZTKYS]\d{1,5}" if kind == "rail" else r"[A-Z0-9]{2}\d{3,4}"
        if (
            not re.fullmatch(pattern, code)
            or not all(re.fullmatch(r"[\u3400-\u9fffA-Za-z0-9·]{1,18}", a) for a in (origin, dest))
            or origin == dest
        ):
            raise ValueError("route")
    if not re.fullmatch(r"[A-Za-z0-9、/\-]{0,14}", gate):
        raise ValueError("gate")
    return dict(kind=kind, code=code, origin=origin, dest=dest, depart=int(depart), gate=gate)


def clock(day, hm):
    return int(
        dt.datetime.strptime(day + " " + hm, "%Y-%m-%d %H:%M").replace(tzinfo=TZ).timestamp()
    )


def parse_ticket(ocr, at):
    """Match one active 12306 journey, never use search history, ticket codes or passenger data."""
    lines = []
    for line in ocr.splitlines():
        q = line.split(maxsplit=2)
        if len(q) != 3:
            continue
        try:
            y, x = float(q[0]), float(q[1])
        except ValueError:
            continue
        if 0 <= x <= 1 and 0 <= y <= 1:
            lines.append((y, x, re.sub(r"\s+", "", unicodedata.normalize("NFKC", q[2]))))
    heads = []
    for y, x, s in lines:
        m = re.search(r"(?<![A-Z0-9])([GDCZTKYS]\d{1,5})(?!\d)", s)
        if m and re.search("出发|计划|检票|行程|开车|即将|还有|等待", s):
            heads.append((y, m[1]))
    if len(heads) != 1:
        return None
    top, code = heads[0]
    block = [(y, x, s) for y, x, s in lines if top - 0.009 <= y <= top + 0.23]
    text = " ".join(s for _, _, s in block)
    if re.search("已退票|行程取消|已取消|已改签|候补中|购票失败|待支付|已过期|代购", text):
        return None
    if not re.search("检票口|乘车码|座位号", text):
        return None
    times = [
        (y, x, s.zfill(5)) for y, x, s in block if re.fullmatch(r"(?:[01]?\d|2[0-3]):[0-5]\d", s)
    ]
    if len(times) != 2:
        return None
    (y, x, a), (yy, xx, b) = sorted(times, key=lambda p: p[1])
    if abs(yy - y) > 0.025 or xx - x < 0.22:
        return None

    def station(y, x):
        ss = [
            (abs(g - x) + h - y, s)
            for h, g, s in block
            if 0.003 < h - y < 0.056
            and abs(g - x) < 0.105
            and re.fullmatch("[\u3400-\u9fff·]{1,12}", s)
            and not re.search(
                "乘车码|候车|检票|购票|发车|座位|历时|进站|开车|换乘|提醒|今日|明天|今天", s
            )
        ]
        return min(ss)[1] if ss else ""

    origin, dest = station(y, x), station(yy, xx)
    date = re.search(r"(?:(20\d\d)年)?(\d{1,2})月(\d{1,2})日", text)
    span = re.search(r"历时(?:(\d+)小时)?(\d{1,2})分", text)
    gate = re.search(r"检票口:?([\dA-Za-z、/\-]{1,14})", text)
    if not date or not span:
        return None
    base = local(at)
    try:
        t = base.replace(
            year=int(date[1] or base.year),
            month=int(date[2]),
            day=int(date[3]),
            hour=int(a[:2]),
            minute=int(a[3:]),
            second=0,
            microsecond=0,
        )
        if not date[1] and t < base - dt.timedelta(days=180):
            t = t.replace(year=t.year + 1)
        if not 0 < t.timestamp() - at <= 60 * 86400:
            return None
        if (t + dt.timedelta(hours=int(span[1] or 0), minutes=int(span[2]))).strftime("%H:%M") != b:
            return None
        return card("rail", code, origin, dest, t.timestamp(), gate[1] if gate else "")
    except ValueError:
        return None


def slots(obj, at):
    dep = obj["depart"]
    kind = obj["kind"]
    if kind == "check":
        when = local(at)
        opening = when.replace(hour=8, minute=0, second=0, microsecond=0)
        if when.hour >= 23:
            opening += dt.timedelta(days=1)
        ready = max(at, int(opening.timestamp()))
        if ready < dep - 1800:
            yield "check", ready, min(ready + 6 * 3600, dep - 1800)
        return
    if kind in ("rail", "flight"):
        lead = 123 if kind == "rail" else 210
        leave = dep - lead * 60
        morning = int(local(dep).replace(hour=8, minute=0, second=0, microsecond=0).timestamp())
        if morning <= leave - 65 * 60:
            yield "morning", morning, morning + 20 * 60
        prep = leave - 30 * 60
        yield "prepare", prep, prep + 5 * 60
        yield "leave", leave, min(leave + 15 * 60, dep - 30 * 60)
        if at >= leave + 15 * 60 and at < dep - 30 * 60:
            yield "late", at, min(at + 900, dep - 30 * 60)
    else:
        if at <= dep - 45 * 60:
            yield "prepare", dep - 45 * 60, dep - 35 * 60
        yield "join", max(at, dep - 10 * 60), dep


def stop(c, e, state, at):
    c.execute("UPDATE events SET state=?,updated=? WHERE id=?", (state, at, e))
    c.execute(
        "UPDATE reminders SET state='suppressed',changed=? WHERE event=? AND state IN ('scheduled','retry')",
        (at, e),
    )


def register(
    c, obj, source, channel, msg, observed, at, *, confirmed=False, replace=None, identifier=None
):
    if not confirmed and obj["kind"] != "check":
        raise ValueError("unconfirmed")
    if not msg or not channel:
        raise ValueError("missing_scope")
    e = identifier or H((obj["kind"], obj["code"], obj["origin"], obj["dest"], obj["depart"]))[:28]
    with tx(c):
        found = c.execute("SELECT event FROM seen WHERE msg=?", (msg,)).fetchone()
        if found:
            return found[0]
        old = c.execute("SELECT * FROM events WHERE id=?", (e,)).fetchone()
        restore = bool(
            old and old["state"] == "superseded" and replace and replace != e and confirmed
        )
        if old and (observed <= old["observed"] or (old["state"] != "active" and not restore)):
            c.execute("INSERT INTO seen VALUES(?,?,?)", (msg, e, observed))
            return e
        if replace and replace != e:
            prev = c.execute("SELECT * FROM events WHERE id=?", (replace,)).fetchone()
            if (
                prev
                and prev["state"] == "active"
                and prev["observed"] < observed
                and prev["channel"] == channel
            ):
                stop(c, replace, "superseded", at)
            else:
                raise ValueError("ambiguous_revision")
        c.execute("INSERT INTO seen VALUES(?,?,?)", (msg, e, observed))
        if (
            old
            and not restore
            and all(old[k] == obj[k] for k in ("depart", "origin", "dest", "kind", "code"))
        ):
            if obj["gate"]:
                c.execute(
                    "UPDATE events SET gate=?,observed=?,updated=? WHERE id=?",
                    (obj["gate"], observed, at, e),
                )
            return e
        rev = (old["revision"] + 1) if old else 1
        if old:
            stop(c, e, "superseded", at)
        vals = (
            obj["kind"],
            obj["code"],
            obj["origin"],
            obj["dest"],
            obj["depart"],
            obj["gate"],
            rev,
            "active",
            source,
            channel,
            msg,
            observed,
            at,
        )
        if old:
            c.execute(
                "UPDATE events SET kind=?,code=?,origin=?,dest=?,depart=?,gate=?,revision=?,state=?,source=?,channel=?,evidence=?,observed=?,updated=? WHERE id=?",
                vals + (e,),
            )
        else:
            c.execute("INSERT INTO events VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)", (e,) + vals)
        for stage, due, end in slots(obj, at):
            if at >= end:
                continue
            key = H((e, rev, stage))[:30]
            c.execute(
                "INSERT INTO reminders(k,event,rev,stage,due,until,state,changed) VALUES(?,?,?,?,?,?,'scheduled',?)",
                (key, e, rev, stage, due, end, at),
            )
    return e


def feedback(c, e, kind, msg, at):
    if kind not in ["departed", "cancelled", "rescheduled", "done", "wrong", "arrived"]:
        raise ValueError("control")
    with tx(c):
        if c.execute("SELECT 1 FROM feedback WHERE msg=?", (msg,)).fetchone():
            return
        c.execute("INSERT INTO feedback VALUES(?,?,?,?)", (msg, e, at, kind))
        stop(c, e, kind, at)


def due(c, at):
    return c.execute(
        """SELECT e.*,r.k,r.stage,r.due,r.until FROM events e JOIN reminders r
        ON r.event=e.id AND r.rev=e.revision WHERE r.state IN ('scheduled','retry') AND e.state='active'
        AND r.due<=? AND r.until>? AND e.depart>? ORDER BY r.due""",
        (at, at, at),
    ).fetchall()


def claim(c, key, at):
    with tx(c):
        if get(c, "pause", False):
            return
        r = next((x for x in due(c, at) if x["k"] == key), None)
        if not r:
            return
        c.execute("UPDATE reminders SET state='claimed',changed=? WHERE k=?", (at, key))
        return dict(r)


def expire(c, at):
    with tx(c):
        c.execute(
            "UPDATE reminders SET state='expired',changed=? WHERE state IN ('scheduled','retry') AND until<=?",
            (at, at),
        )
        c.execute(
            "UPDATE reminders SET state='unknown',changed=? WHERE state='claimed' AND changed<?",
            (at, at - 100),
        )
        c.execute(
            "UPDATE events SET state='expired',updated=? WHERE state='active' AND depart<=?",
            (at, at),
        )


def render(r, at):
    day = (
        "今天"
        if local(r["depart"]).date() == local(at).date()
        else local(r["depart"]).strftime("%m月%d日")
    )
    hm = local(r["depart"]).strftime("%H:%M")
    if r["kind"] == "check":
        return "Jarvis · 发现一张可能的行程卡，是你本人要乘坐的吗？请引用这条回复「是我的」或「不是我的」。未确认前不发出发提醒。"
    if r["kind"] in ("appointment", "interview"):
        item = "面试" if r["kind"] == "interview" else "重要预约"
        return f"Jarvis · {day} {hm} 有{item}，请确认地点或会议链接。"
    travel = "高铁" if r["kind"] == "rail" else "航班"
    action = {
        "morning": "今天有行程，先核对时间和证件。",
        "prepare": "可以准备证件、行李，查一下实时路况了。",
        "leave": "如果还没出发，现在就看一下路况，准备动身。",
        "late": "请立即核对余下路程和进站时间。",
    }[r["stage"]]
    if r["kind"] == "rail" and r["stage"] == "leave":
        target = local(r["depart"] - 53 * 60).strftime("%H:%M")
        action = f"如果还没出发，建议现在叫车，争取 {target} 前到站。"
    gate = "，票面检票口 " + r["gate"] if r["gate"] else ""
    return f"Jarvis · {travel}提醒\n{day} {hm}　{r['code']}　{r['origin']} → {r['dest']}{gate}。\n{action}以最新票面和现场显示为准。"
