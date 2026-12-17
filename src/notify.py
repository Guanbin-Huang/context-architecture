"""An outbound action is always plain text addressed to the pinned owner only."""

from common import *
from context import clean
from ownership import owned
from cadence import source_type


def lark(args):
    r = json.loads(call(["lark-cli", *args, "--as", "bot", "--format", "json"], 22))
    if not r.get("ok"):
        raise RuntimeError("lark_unconfirmed")
    return r["data"]


def render(r):
    src = (
        "、".join(r["sources"][:2]).replace("Jarvis ", "").replace(" 定稿", "").replace(" 临时", " 速记")
    )
    return "贾维斯 · " + r["action"] + "\n\n" + r["why"] + "\n\n" + r["ready"] + "\n\n依据　" + src


def confirm(mid, text):
    if not re.fullmatch(r"om_[a-zA-Z0-9_-]+", mid):
        return False
    data = lark(["im", "+messages-mget", "--message-ids", mid])

    def find(x):
        if isinstance(x, list):
            return any(find(v) for v in x)
        if isinstance(x, dict):
            return any(find(v) for v in x.values())
        if not isinstance(x, str):
            return False
        if x.strip() == text.strip():
            return True
        if x.startswith("{"):
            try:
                return find(json.loads(x))
            except ValueError:
                pass
        return False

    return mid in json.dumps(data) and find(data)


def send_digest(s, f):
    cards = [x for x in s.get("notes", []) if owned(x) and not x.get("expired") and x["until"] > iso()]
    lines = [x["action"] + " " + x["ready"] + "（" + x["sources"][0] + "）" for x in cards[-3:]]
    text = "贾维斯 · 最近的备忘\n\n" + ("\n\n".join(lines) if lines else "暂时没有仍有效的备忘。")
    if not (ROOT / "PAUSE").exists():
        return _send(digest("digest" + f["id"])[:24], text)


def deliver(r):
    if not owned(r) or (ROOT / "PAUSE").exists():
        raise ValueError("unverified reminder")
    return _send(r["key"], render(r))


def _send(key, text):
    guard_output()
    if not AI["notify_self"] or (ROOT / "PAUSE").exists():
        raise RuntimeError("notifications_disabled")
    target = owner()
    receipt = S / ("sent-" + key + ".json")
    data = load(receipt)
    if not data:
        info = lark(
            [
                "im",
                "+messages-send",
                "--user-id",
                target,
                "--text",
                text,
                "--idempotency-key",
                "jarvis-" + key,
            ]
        )
        mid = info.get("message_id", "")
        if not mid:
            raise RuntimeError("missing_message_id")
        data = {"mid": mid, "at": iso(), "chat": info.get("chat_id", ""), "verified": False}
        put(receipt, data)
    if not data["verified"]:
        try:
            data["verified"] = confirm(data["mid"], text)
        except Exception:
            pass
        put(receipt, data)
    return data


def feedback(history, at, after=None):
    if not history:
        return []
    uid = owner()
    last = history[-1]
    rec = load(S / ("sent-" + last["key"] + ".json"))
    chat = rec.get("chat", "")
    if not re.fullmatch(r"oc_[a-zA-Z0-9_-]+", chat):
        raise RuntimeError("未找到原单聊")
    start = max(after or history[0]["sent"], history[0]["sent"])
    start = dt.datetime.fromisoformat(start) - dt.timedelta(seconds=7)
    data = lark(
        [
            "im",
            "+chat-messages-list",
            "--chat-id",
            chat,
            "--order",
            "desc",
            "--page-size",
            "50",
            "--start",
            iso(start) + "+08:00",
        ]
    )
    messages = data if isinstance(data, list) else data.get("messages", data.get("items", []))
    responses = []
    topics = {load(S / ("sent-" + h["key"] + ".json")).get("mid"): h for h in history}
    topics.pop(None, None)
    current = next((h for h in reversed(history) if h["sent"] <= iso(start)), history[0])
    for m in reversed(messages):
        if m.get("message_id") in topics:
            current = topics[m["message_id"]]
            continue
        snd = m.get("sender") or {}
        if not isinstance(snd, dict) or uid not in (
            snd.get("id"),
            snd.get("open_id"),
            snd.get("sender_id"),
        ):
            continue
        body = m.get("content") or ""
        if isinstance(body, str) and body.startswith("{"):
            try:
                body = json.loads(body)
            except ValueError:
                pass
        if isinstance(body, dict):
            body = body.get("text")
        if not isinstance(body, str):
            continue
        text = clean(body, 180).strip("。！! ")
        if re.search(r"不是我(的|负责)|跟我没|与我无关|是别人的|认错人|归错人", text, re.I):
            text = "非本人"
        # Only a short reason attached to an explicit rating may enter the review.
        pair = re.fullmatch(
            r"(?:试了[，, ]*)?(有用|有效|没用|没效果|不准|不对|太晚了|漏了)(?:[，,。:： ]+(.+))?", text
        )
        note = ""
        if pair:
            text = {"有效": "有用", "没效果": "没用"}.get(pair[1], pair[1])
            note = clean(pair[2], 72)
        if text in (
            "非本人",
            "有用",
            "没用",
            "已处理",
            "别再提",
            "暂停提醒",
            "恢复提醒",
            "晚点提醒",
            "不准",
            "不对",
            "太晚了",
            "多来点",
            "少一点",
            "看备忘",
            "看发现",
            "看建议",
            "漏了",
        ):
            ref = m.get("parent_id") or m.get("root_id") or m.get("reply_to_message_id")
            rating = text in (
                "非本人",
                "晚点提醒",
                "有用",
                "没用",
                "已处理",
                "别再提",
                "不准",
                "不对",
                "太晚了",
            )
            if ref and ref not in topics and rating:
                continue
            item = topics.get(ref, current)
            f = dict(id=m.get("message_id"), topic=item["topic"] if rating else "", op=text, at=iso(at))
            # Use reply time across the midnight boundary when the service supplies it.
            stamp = m.get("create_time")
            if stamp:
                try:
                    if str(stamp).isdigit():
                        v = int(stamp)
                        posted = dt.datetime.fromtimestamp(v / 1000 if v > 10**11 else v)
                    else:
                        posted = (
                            dt.datetime.fromisoformat(str(stamp).replace("Z", "+00:00"))
                            .astimezone()
                            .replace(tzinfo=None)
                        )
                    if start <= posted <= at:
                        f["at"] = iso(posted)
                except (ValueError, OSError, OverflowError):
                    pass
            if rating and owned(item):
                f.update(card=item["key"], group=source_type(item))
            if note and (text == "漏了" or f.get("card")):
                f["note"] = note
            responses.append(f)
    return responses
