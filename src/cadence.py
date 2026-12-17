from settings import AI

"""Local wake-ups and bounded priority changes. No model calls, writes or messages."""
from common import dt, iso, now, S, ROOT, Path, os, time, load, digest, re
import math, select, sqlite3
from contextlib import closing, contextmanager
from context import LIVE, DEVICE, connect
from ownership import owned

D = dt.timedelta
KINDS = ("calendar", "live", "social", "topic", "review")
LABELS = {
    "calendar": "会前准备",
    "live": "现场承诺",
    "social": "作品互动",
    "topic": "反复卡点",
    "review": "遗漏线索",
}
LENSES = {
    "preparation": "会前要准备什么，提前找证据和缺口",
    "followup": "对照承诺、结果和取消记录，确认哪一步仍未落实",
    "alternative": "找被忽略的另一条路径，检查它是否确实可用",
    "change": "对比新旧变化，确认是否足以影响本人现在的决定",
    "attribution": "先查当事人，避免把旁人的经历当作本人的任务",
    "none": "没有足够依据改变重点",
}


def parse(x):
    return dt.datetime.fromisoformat(x) if x else dt.datetime.min


def similar(a, b):
    def grams(t):
        t = re.sub(r"[^\w]", "", t.lower())
        return {t[j : j + 2] for j in range(len(t) - 1)}

    x, y = grams(a), grams(b)
    return a == b or (len(x & y) >= 2 and len(x & y) / max(1, min(len(x), len(y))) >= 0.6)


def disown(history, f):
    for prev in history:
        if similar(f["topic"], prev["topic"]):
            prev["disowned"] = True


def source_type(card):
    role = card.get("proof", {}).get("role")
    key = card.get("trigger")
    if key in KINDS:
        return key
    return {"post": "social", "owner": "live", "calendar": "calendar"}.get(role)


def learn(feedback, at):
    """One explicit assessment per reminder per dimension. 14-day half-life.
    A pause, delivery receipt, completion or lack of a reply is not an assessment."""
    latest = {}
    for f in feedback:
        k, ref = f.get("group"), f.get("card")
        if k not in KINDS or not ref or not f.get("at") or parse(f["at"]) > at:
            continue
        op = f["op"]
        if op in ("有用", "没用", "不准", "不对", "非本人"):
            latest[ref, "quality"] = f
        elif op in ("太晚了", "晚点提醒"):
            latest[ref, "timing"] = f
    sums = {k: [0.0, 0.0, 0.0, 0.0] for k in KINDS}
    for (_, kind), f in latest.items():
        weight = 2 ** (-((at - parse(f["at"])).total_seconds() / 86400) / 14)
        direction = 1 if f["op"] in ("有用", "太晚了") else -1
        row = sums[f["group"]]
        i = 0 if kind == "quality" else 2
        row[i] += weight * direction
        row[i + 1] += weight
    return dict(
        weights={k: round(1 + 0.30 * x / (2 + n), 4) for k, (x, n, y, m) in sums.items()},
        timing={k: round(0.30 * y / (2 + m), 4) for k, (x, n, y, m) in sums.items()},
        ratings=len(latest),
    )


def profile(at):
    r = load(S / "daily.json")
    if not r or not 0 <= (at - parse(r.get("completed"))).total_seconds() < 48 * 3600:
        return {}
    return r


def choose(s, at, signals, plan):
    """Resolve competing events by urgency and feedback, never by a model-written threshold."""
    elapsed = (at - parse(s.get("last_thought"))).total_seconds()
    candidates = []
    deferred = []
    for key, base, cool in signals:
        w = plan.get("weights", {}).get(key, 1)
        timing = plan.get("timing", {}).get(key, 0)
        streak = s.get("skips", {}).get(key, 0)
        # A near appointment and a fresh time-bound commitment bypass backoff.
        urgent = base >= 100
        period = (
            120
            if urgent
            else max(120, min(3600, round(cool * (1 + 0.4 * min(streak, 3)) * (1 - timing) / w)))
        )
        if elapsed >= period:
            candidates.append((base if urgent else min(99, base * w), key))
        else:
            deferred.append(math.ceil(period - elapsed))
    return (max(candidates)[1] if candidates else "", min(deferred, default=0))


def next_check(s, at, calendar, waiting=0):
    """Compute deadlines separately from wakeups for new text."""
    if (ROOT / "PAUSE").exists():
        return (900, "暂停")
    if s.get("paused"):
        return (180, "等恢复指令")
    if at.hour >= AI["quiet_start"] or at.hour < AI["quiet_end"]:
        morning = (at + D(days=int(at.hour >= AI["quiet_start"]))).replace(
            hour=AI["quiet_end"], minute=0, second=0, microsecond=0
        )
        return (max(1, math.ceil((morning - at).total_seconds())), "夜间静默")
    choices = [(600, "空闲")]
    # Only a recent, valid reminder needs quick polling for a reply.
    if (
        s.get("sent")
        and owned(s["sent"][-1])
        and (at - parse(s["sent"][-1]["sent"])).total_seconds() < 10800
    ):
        delay = math.ceil((parse(s.get("feedback_check")) + D(seconds=180) - at).total_seconds())
        choices.append((delay if delay > 0 else 180, "检查反馈"))

    def due(t, why):
        sec = math.ceil((t - at).total_seconds())
        if sec > 0:
            choices.append((sec, why))

    if calendar.get("ok"):
        due(parse(calendar.get("read") or iso(at)) + D(seconds=480), "更新日历")
    else:
        choices.append((180, "日历重试"))
    for event in calendar.get("events", []):
        start = parse(event["start"])
        due(start - D(minutes=90), "会前准备")
        due(start, "日程开始")
        due(parse(event["end"]), "日程结束")
    due(at.replace(hour=AI["quiet_start"], minute=0, second=0, microsecond=0), "夜间静默")
    if s.get("retry_at") and parse(s["retry_at"]) > at:
        due(parse(s["retry_at"]), "推理重试")
    elif waiting and s.get("thoughts", 0) < AI["daily_rounds"]:
        choices.append((waiting, "线索待复核"))
    for x in s.get("pending", []):
        if not owned(x) or parse(x["until"]) <= at:
            continue
        deadline = max(parse(x["due"]), parse(x.get("attempted")) + D(seconds=100))
        if deadline > at:
            due(deadline, "提醒到期")
        elif x.get("tries", 0) < 2:
            choices.append((20 if s.get("talking") or x["mode"] == "now" else 60, "等合适时机"))
        due(parse(x["until"]), "清除过期项")
    return min(choices)


def marker(at):
    """Track finalization and recent speaker changes without loading conversation text."""
    try:
        with closing(connect(LIVE)) as db:
            cut = db.execute("select value from kv where key=?", ("finalized_to:" + DEVICE,)).fetchone()
            heads = [
                db.execute(
                    "select rowid,start,end,speaker,speaker_confidence,length(text) from "
                    + table
                    + " where start>=? and source=? order by start desc limit 12",
                    (iso(at - D(minutes=65)), DEVICE),
                ).fetchall()
                for table in ("sentences", "drafts")
            ]
            return digest(repr((cut, heads)))
    except sqlite3.Error:
        return None


def stamp(file):
    try:
        p = file.stat()
        return p.st_ino, p.st_mtime_ns
    except OSError:
        return None


def markers(at, active=True):
    return (
        stamp(ROOT / "PAUSE"),
        stamp(S / "daily.json"),
        stamp(S / "activity.json") if active else None,
        marker(at) if active else None,
    )


@contextmanager
def watch(active):
    """Watch open files only between checks. Reopen after WAL checkpoint or DB rotation."""
    files = [ROOT, S]
    if active:
        files += [LIVE, LIVE.parent, Path(str(LIVE) + "-wal")]
    fds = []
    try:
        with closing(select.kqueue()) as q:
            for f in files:
                try:
                    fds.append(os.open(f, getattr(os, "O_EVTONLY", os.O_RDONLY)))
                except OSError:
                    pass
            signals = [
                select.kevent(
                    fd,
                    filter=select.KQ_FILTER_VNODE,
                    flags=select.KQ_EV_ADD | select.KQ_EV_CLEAR,
                    fflags=select.KQ_NOTE_WRITE | select.KQ_NOTE_DELETE | select.KQ_NOTE_RENAME,
                )
                for fd in fds
            ]
            q.control(signals, 0, 0)
            yield q
    finally:
        for fd in fds:
            os.close(fd)


def wait_for_change(before, deadline, active):
    """Register before sampling so an event during inference cannot be lost."""
    while now() < deadline:
        try:
            with watch(active) as q:
                if markers(now(), active) != before:
                    return
                # Use wall clock for a sleep/wake or a clock correction.
                left = (deadline - now()).total_seconds()
                if left <= 0:
                    return
                signalled = q.control([], 1, min(left, 600))
        except (OSError, AttributeError):
            if markers(now(), active) != before:
                return
            time.sleep(max(0, min(30, (deadline - now()).total_seconds())))
            continue
        if signalled:
            # Burst of WAL writes, not a separate judgement for every syllable.
            time.sleep(max(0, min(12, (deadline - now()).total_seconds())))
