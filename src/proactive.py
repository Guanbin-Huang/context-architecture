"""Single writer, event driven. Launchd supplies a cheap clock, not a reminder schedule."""

from common import *
import cadence as C
from context import D, window, agenda, time_context, clips, activity, NEED, HINT, CLOSE, connections
from brain import decide
from notify import deliver, feedback, confirm, render, send_digest
from ownership import owned, commitment

STATE = S / "status.json"


def parsed(value):
    return dt.datetime.fromisoformat(value) if value else dt.datetime(2000, 1, 1)


def age(stamp, at):
    return (at - parsed(stamp)).total_seconds()


from cadence import similar


def accepted(x):
    return (
        x["mode"] in ("after", "now", "later")
        and owned(x)
        and 85 <= x["value"] <= 100
        and 80 <= x["confidence"] <= 100
        and x["expires"] > x["minutes"] >= 0
        and x["topic"]
        and len(x["action"]) >= 5
        and len(x["why"]) >= 7
        and len(x["ready"]) >= 9
    )


def duplicate(x, all_cards, at):
    return any(
        owned(r)
        and age(r["created"], at) < 129600
        and (
            similar(r["topic"], x["topic"])
            or similar(r["action"], x["action"])
            or (x["sources"] and sorted(x["sources"]) == sorted(r["sources"]))
        )
        for r in all_cards
    )


def reserved(x, at):
    if x.get("delivery_owner") == "air":
        return True
    data = load(S / "travel.json")
    if data.get("owner") != "air":
        return False
    words = " ".join(str(x.get(k, "") or "") for k in ("topic", "subject", "action", "ready"))
    for e in data.get("events", []):
        if not -3600 <= e["depart"] - at.timestamp() <= 48 * 3600:
            continue
        code = e.get("code", "")
        if code and re.search(r"(?<![A-Za-z0-9])" + re.escape(code) + r"(?!\d)", words, re.I):
            return True
        when = dt.datetime.fromtimestamp(e["depart"]).strftime("%H:%M")
        if when not in words:
            continue
        if e["kind"] in ("rail", "flight") and e["origin"] and e["origin"] in words:
            return True
        if e["kind"] == "interview" and "面试" in words:
            return True
        if e["kind"] == "appointment" and re.search(
            "求职会议|求职咨询|重要预约|重要会议|预约体检", words
        ):
            return True
    return False


def queue(s, x, at):
    if reserved(x, at):
        return False
    if not owned(x):
        return False
    if any(
        f["op"] in ("别再提", "已处理", "不准", "不对", "没用", "非本人")
        and similar(x["topic"], f["topic"])
        for f in s["feedback"]
    ):
        return False
    if (
        x["mode"] in ("save", "now", "after", "later")
        and x["confidence"] >= 80
        and x["value"] >= 60
        and (x["mode"] == "save" or x["value"] < 85)
        and x["ready"]
        and x["action"]
    ):
        if not duplicate(x, s["notes"] + s["sent"] + s["pending"], at):
            s["notes"] = (
                s["notes"]
                + [
                    dict(
                        x,
                        created=iso(at),
                        until=iso(at + D(minutes=max(15, min(x["expires"] or 720, 1440)))),
                    )
                ]
            )[-16:]
        return False
    if not accepted(x):
        return False
    if duplicate(x, s["sent"] + s["pending"], at):
        return False
    x = dict(x)
    x.update(
        created=iso(at),
        key=digest(iso(at) + x["topic"])[:24],
        due=iso(at + D(minutes=x["minutes"])),
        until=iso(at + D(minutes=min(1440, x["expires"]))),
    )
    if x["due"] >= x["until"]:
        return False
    s["pending"].append(x)
    s["pending"] = sorted(s["pending"], key=lambda k: -k["value"])[:5]
    return True


def quiet(at):
    return at.hour < AI["quiet_end"] or at.hour >= AI["quiet_start"]


def cancelled(card, rows):
    for t, _, text, mode, who in rows:
        if mode != "定稿" or who != "owner" or t <= card["created"]:
            continue
        if CLOSE.search(text) and card["proof"]["subject"] in text:
            return True
        if (
            card["mode"] == "now"
            and not card.get("events")
            and re.search("先走了|先走啦|拜拜|回头见|下次见|散会了|挂了啊", text)
        ):
            return True
    return False


def eligible(s, r, at, busy, talking):
    if reserved(r, at):
        return False
    if not owned(r) or s.get("paused") or not r["due"] <= iso(at) < r["until"] or quiet(at):
        return False
    immediate = r["mode"] == "now" and r["value"] >= 90 and r["confidence"] >= 85
    if r["mode"] == "now" and age(r["created"], at) > 300:
        return False
    if busy and not (immediate and r["value"] >= 96):
        return False
    if talking and not immediate:
        return False
    sent = [x for x in s["sent"] if owned(x) and x["sent"][:10] == iso(at)[:10]]
    if len(sent) >= s.get("max_push", AI["max_push"]):
        return False
    if sent and age(sent[-1]["sent"], at) < (4 if immediate else 35) * 60:
        return False
    return True


def collect_feedback(s, at, force=False):
    if not s["sent"] or (not force and age(s.get("feedback_check"), at) < 175):
        return
    if not s["sent"][-1]["verified"]:
        x = s["sent"][-1]
        try:
            file = S / ("sent-" + x["key"] + ".json")
            rec = load(file)
            if confirm(rec["mid"], render(x)):
                x["verified"] = rec["verified"] = True
                put(file, rec)
                s["delivery_error"] = ""
        except Exception:
            pass
    try:
        for f in feedback(s["sent"], at, s.get("feedback_check")):
            if not f["id"] or any(x["id"] == f["id"] for x in s["feedback"]):
                continue
            if f["op"] in ("看备忘", "看发现", "看建议"):
                send_digest(s, f)
            s["feedback"].append(f)
            if len(s["feedback"]) > 256:
                # Explicit refusals and ownership corrections outlive soft preferences.
                s["feedback"] = [
                    r for r in s["feedback"][:-256] if r["op"] in ("非本人", "别再提")
                ] + s["feedback"][-256:]
            if f["op"] == "暂停提醒":
                s["paused"] = True
                s["pending"] = []
            if f["op"] == "恢复提醒":
                s["paused"] = False
            if f["op"] == "少一点":
                s["max_push"] = 3
            if f["op"] == "多来点":
                s["max_push"] = 9
            if f["op"] in ("已处理", "别再提", "没用", "不准", "不对", "非本人"):
                for key in ("pending", "notes"):
                    s[key] = [c for c in s[key] if not similar(f["topic"], c["topic"])]
                if f["op"] == "非本人":
                    C.disown(s["sent"], f)
            if f["op"] == "晚点提醒":
                old = next(
                    (
                        x
                        for x in reversed(s["sent"])
                        if (
                            x.get("key") == f["card"] if f.get("card") else x["topic"] == f["topic"]
                        )
                    ),
                    None,
                )
                if not old or not owned(old):
                    continue
                when = at + D(minutes=30)
                if iso(when) < old["until"] and not any(
                    x["topic"] == old["topic"] for x in s["pending"]
                ):
                    s["pending"].append(
                        dict(
                            old,
                            due=iso(when),
                            key=digest(f["id"])[:24],
                            mode="later",
                            tries=0,
                            attempted="",
                        )
                    )
        s["feedback_status"] = "ok"
        s["feedback_check"] = iso(at)
    except Exception as e:
        s["feedback_status"] = type(e).__name__


def flush(s, at, busy, talking, plan=None):
    weights = (plan or {}).get("weights", {})
    s["pending"].sort(
        key=lambda x: (x["mode"] != "now", -x["value"] * weights.get(C.source_type(x), 1))
    )
    s["pending"] = [x for x in s["pending"] if owned(x) and x["until"] > iso(at)]
    for x in list(s["pending"]):
        if not eligible(s, x, at, busy, talking):
            continue
        if x.get("attempted") and age(x["attempted"], at) < 100:
            continue
        if x.get("tries", 0) >= 2:
            continue
        if s["sent"] and age(s.get("feedback_check"), at) > 10:
            collect_feedback(s, at, True)
        if (
            (ROOT / "PAUSE").exists()
            or s.get("paused")
            or x not in s["pending"]
            or s.get("feedback_status", "ok") != "ok"
        ):
            return
        live = agenda(at, force=True)
        active, _, events = time_context(live, at)
        if not live.get("ok"):
            return
        if not all(
            f in {digest(e["source"] + e["text"]) for e in events} for f in x.get("events", [])
        ):
            s["pending"].remove(x)
            continue
        check = now()
        lastrows = window(check - D(seconds=55), check)
        talking = len(lastrows) >= 4 and age(lastrows[-1][1], check) < 28
        if not eligible(s, x, check, active, talking):
            return
        x["attempted"] = iso(at)
        x["tries"] = x.get("tries", 0) + 1
        put(STATE, s)
        try:
            rec = deliver(x)
        except Exception as e:
            s["delivery_error"] = type(e).__name__
            put(STATE, s)
            return
        s["sent"] = (s["sent"] + [dict(x, sent=rec["at"], verified=rec["verified"])])[-40:]
        s["pending"].remove(x)
        s["delivery_error"] = "" if rec["verified"] else "pending_readback"
        put(STATE, s)
        return


def init():
    s = load(STATE)
    for k in ["pending", "sent", "feedback", "notes"]:
        s.setdefault(k, [])
    for key in ("pending", "notes"):
        s[key] = [x for x in s[key] if owned(x)]
    return s


def finish(s, calendar, waiting=0):
    at = now()
    seconds, why = C.next_check(s, at, calendar, waiting)
    s["adaptive"] = dict(seconds=seconds, reason=why, next=iso(at + D(seconds=seconds)))
    put(STATE, s)


def tick(preview=False, observed=None):
    with lock("tick"):
        evaluate(preview, observed)


def evaluate(preview, observed):
    s = init()
    at = now()
    day = iso(at)[:10]
    if s.get("day") != day:
        s.update(day=day, thoughts=0, skips={})
    stats = s.setdefault("stats", {}).setdefault(
        day, dict(checks=0, read_windows=0, rounds=0, triggers={}, outcomes={})
    )
    s["stats"] = {k: v for k, v in s["stats"].items() if k >= iso(at - D(days=7))[:10]}
    stats["checks"] += 1
    s.update(last_check=iso(at))
    if (ROOT / "PAUSE").exists():
        s["status"] = "paused"
        return finish(s, {})
    if not preview and (not quiet(at) or s.get("paused")):
        collect_feedback(s, at)
    if s.get("paused") or (quiet(at) and not preview):
        s["status"] = "paused" if s.get("paused") else "quiet"
        return finish(s, {})
    plan = C.profile(at)
    s["strategy"] = plan.get("strategy", "none")
    calendar = agenda(at)
    busy, soon, upcoming = time_context(calendar, at)
    s.update(calendar_ok=calendar["ok"], busy=busy)
    s["notes"] = [x for x in s["notes"] if x["until"] > iso(at)]
    soon_key = digest(str(soon))
    social = activity(at, s.get("activity_to", iso(at - D(hours=6))))
    cold = bool(soon and s.get("soon_key") != soon_key)
    dayplan = digest(str(upcoming))
    prep = bool(
        upcoming
        and s.get("dayplan") != dayplan
        and any(
            re.search(
                r"出差|约谈|面试|见面|飞往|航班|高铁|客户|咨询|拜访|合作|咖啡|出发|线下|对谈",
                e["text"],
            )
            for e in upcoming
        )
    )
    fingerprint = digest(str(observed)) if observed is not None else None
    # Keep only a fingerprint. A clock tick or daily plan change alone needs no transcripts.
    if (
        fingerprint
        and fingerprint == s.get("voice_stamp")
        and not (
            preview
            or s["pending"]
            or s.get("deferred")
            or s.get("retry_at")
            or cold
            or prep
            or social
        )
    ):
        s["status"] = "waiting"
        if s.get("jarvis_latest"):
            s["lag_s"] = round(age(s["jarvis_latest"], at))
        return finish(s, calendar)
    rows = window(at - D(minutes=65), at)
    stats["read_windows"] += 1
    s["voice_stamp"] = fingerprint
    latest = rows[-1][1] if rows else s.get("jarvis_latest")
    talking = sum(r[0] > iso(at - D(seconds=55)) for r in rows) >= 4 and age(latest, at) < 28
    s.update(
        jarvis_latest=latest, lag_s=round(age(latest, at)) if latest else None, talking=talking
    )
    cutoff = iso(at - D(minutes=16))
    s.setdefault("watermark", cutoff)
    s.setdefault("owner_watermark", cutoff)
    new = [r for r in rows if r[0] > s["watermark"]]
    burst = "".join(v[2] for v in new)
    # Final speaker assignments can arrive after the draft watermark.
    owner_keys = {
        r[0]: digest(r[0] + r[2])[:20]
        for r in rows
        if r[3] == "定稿" and r[4] == "owner" and r[0] > cutoff
    }
    seen = set(s.get("seen_owner", owner_keys.values()))
    finalized = [
        r
        for r in rows
        if r[3] == "定稿"
        and (
            r[0] > s["owner_watermark"]
            or (r[4] == "owner" and r[0] in owner_keys and owner_keys[r[0]] not in seen)
        )
    ]
    personal_turns = [
        x for x in clips([r for r in finalized if r[0] > cutoff], 10) if commitment(x)
    ]
    fresh = "".join(v[2] for v in new if v[0] > cutoff)
    urgent = any(HINT.search(x["text"]) for x in personal_turns)
    fast = bool(personal_turns) or (len(fresh) >= 32 and HINT.search(fresh) and NEED.search(fresh))
    intent = bool(len(burst) >= 140 and (NEED.search(burst) or HINT.search(burst)))
    for key in ("pending", "notes"):
        s[key] = [x for x in s[key] if not cancelled(x, rows)]
    if not preview and AI["notify_self"]:
        flush(s, at, busy, talking, plan)
    if s.get("paused") or (ROOT / "PAUSE").exists():
        s["status"] = "paused"
        return finish(s, {})
    signals = []
    if cold or prep:
        signals.append(("calendar", 120 if cold else 85, 300))
    if fast:
        signals.append(("live", 110 if urgent else 85, 300))
    if intent:
        signals.append(("topic", 65, 720))
    if social:
        signals.append(("social", 65, 900))
    if len(burst) > 70:
        signals.append(("review", 50, 3000))
    reason, waiting = C.choose(s, at, signals, plan)
    blocked = s["thoughts"] >= AI["daily_rounds"] or (s.get("retry_at") or "") > iso(at)
    s["deferred"] = bool(signals and (not reason or blocked))
    if not preview and (not reason or blocked):
        s["status"] = "waiting"
        return finish(s, calendar, waiting)
    # Topic backoff can exceed 16 minutes. Include the rows still waiting for review.
    scope = (
        rows
        if reason == "review"
        else new
        if reason == "topic" and new and new[0][0] <= cutoff
        else [r for r in rows if r[0] > cutoff]
    )
    recent = clips(scope, 8)
    if personal_turns:
        recent = (personal_turns[:2] + [x for x in recent if x not in personal_turns[:2]])[:8]
    if not recent and not social and not upcoming:
        s["status"] = "no_material"
        return finish(s, calendar)
    if reason not in ("calendar", "preview") and not preview:
        # An unrelated appointment must not turn a conversation into a personal task.
        nearby = " ".join(x["text"] for x in recent if x.get("role") == "owner")
        upcoming = [e for e in upcoming if e.get("object") and e["object"] in nearby]
    items = recent + upcoming + social
    if age(s.get("last_review"), at) >= 3600 and rows:
        items += (
            clips([r for r in rows if r[0] <= iso(at - D(minutes=16))], 3)
            if reason != "review"
            else []
        )
        s["last_review"] = iso(at)
    s.update(
        status="reasoning",
        trigger=reason or "preview",
        last_thought=iso(at),
        thoughts=s["thoughts"] + 1,
    )
    put(STATE, s)
    try:
        links = connections(recent, upcoming, social)
        items += links
        s["local_matches"] = len(links)
        result = decide(
            at,
            items,
            [r["topic"] + " " + r["action"] for r in s["sent"] + s["pending"] if owned(r)],
            [
                r["topic"] + " " + r["op"]
                for r in s["feedback"]
                if r.get("card")
                and r.get("topic")
                and r["op"] != "非本人"
                and not any(x.get("disowned") and x.get("key") == r["card"] for x in s["sent"])
            ],
            busy,
            plan,
        )
        s.update(
            error="",
            retry_at="",
            elapsed=round((now() - at).total_seconds()),
            mode=result["mode"],
            lookup_hits=result["searched"],
            decision=result.get("reason", "verified"),
        )
        if s["decision"] == "no_personal_evidence":
            s["thoughts"] -= 1
        else:
            stats["rounds"] += 1
            s["last_success"] = iso()
        if reason:
            for bucket, key in [("triggers", reason), ("outcomes", s["decision"])]:
                stats[bucket][key] = stats[bucket].get(key, 0) + 1
            skips = s.setdefault("skips", {})
            skips[reason] = min(3, skips.get(reason, 0) + 1) if result["mode"] == "skip" else 0
            result["trigger"] = reason
    except Exception as err:
        s.update(status="model_error", error=type(err).__name__, retry_at=iso(now() + D(minutes=5)))
        finish(s, calendar)
        # A temporarily unavailable CLI must not tear down the long-running watcher.
        # Keep the previous watermark and the scheduled retry. Preview still fails visibly.
        if not preview and (
            isinstance(err, TimeoutError)
            or isinstance(err, RuntimeError)
            and re.fullmatch(r"codex exit -?\d+", str(err))
        ):
            return
        raise
    if preview:
        put(S / "preview.json", result)
        s["status"] = "preview"
        put(STATE, s)
        print(json.dumps(result, ensure_ascii=False))
        return
    # A calendar-only decision is not evidence that a deferred conversation was checked.
    voice_pending = reason in ("calendar", "social") and (fast or intent or len(burst) > 70)
    if not voice_pending:
        if new:
            s["watermark"] = new[-1][0]
        if finalized:
            s["owner_watermark"] = max(s["owner_watermark"], finalized[-1][0])
        s["seen_owner"] = list(owner_keys.values())
    else:
        s["deferred"] = True
    if reason == "calendar":
        s.update(soon_key=soon_key, dayplan=dayplan)
    if social:
        s["activity_to"] = iso(at)
    # A new live signal must not mark a filtered-out appointment as already reviewed.
    recheck = 120 if voice_pending or ((cold or prep) and reason != "calendar") else 0
    s["candidate"] = queue(s, result, at)
    s["status"] = "ready"
    put(STATE, s)
    if AI["notify_self"] and s["candidate"] and result["mode"] == "now":
        check = now()
        later = window(at, check)
        s["pending"] = [x for x in s["pending"] if not cancelled(x, later)]
        flush(s, check, busy, False, plan)
    finish(s, calendar, recheck)


def serve():
    with lock("service"):
        while True:
            at = now()
            active = not (quiet(at) or (ROOT / "PAUSE").exists() or load(STATE).get("paused"))
            before = C.markers(at, active)
            tick(observed=before[-1])
            s = load(STATE)
            deadline = parsed(s["adaptive"]["next"])
            awake = not (quiet(now()) or (ROOT / "PAUSE").exists() or s.get("paused"))
            if awake != active:
                continue
            C.wait_for_change(before, deadline, active)


if __name__ == "__main__":
    if not AI["enabled"]:
        raise SystemExit("assistant disabled")
    if sys.argv[1:] == ["preview"]:
        tick(True)
    elif sys.argv[1:] == ["tick"]:
        tick()
    elif sys.argv[1:] == ["serve"]:
        serve()
    elif sys.argv[1:] == ["status"]:
        s = init()
        print(
            json.dumps(
                {k: (len(v) if isinstance(v, list) else v) for k, v in s.items()},
                ensure_ascii=False,
                indent=1,
            )
        )
    else:
        raise SystemExit("serve | tick | preview | status")
