"""Personal evidence comes from collectors, never from labels in a transcript."""

from common import digest, re

# Only the calendar and own account's new activity are independent current facts.
# An inferred voice needs an explicit commitment and a second personal source.
PRIMARY = {"calendar", "post"}
SUPPORT = PRIMARY | {"request", "own_post", "own_reply"}
COMMIT = re.compile(
    r"(?:^|[。！？；，,\s])(?:那|然后|所以|对|明天|今天|今晚|这次|我这边)*我(?:自己|这周|明天|今天|今晚|马上|下周|下午|等下|等会儿)?(?:决定|计划|答应|约了|负责|确定|准备|打算|需要|得|会|想做|要|来负责|来做|必须|去|出发|飞往|约见|拜访|带学员|给学员|安排).{3,}"
)
REPORT = re.compile(
    r"(?:他|她|人家|别人|对方|朋友|客户|老师|学员|同事|哥|姐).{0,4}(?:说|讲|觉得|认为|打算|希望)|转述|举例|比如|比方|假如|假设|如果|要是|我认同|我同意|我赞同|我觉得.{0,10}(不错|有道理)|[“「」”]|不是我的|跟我没|与我无关|算了|取消|我不要|我不想|我不用|我不会|我不需要"
)
GENERIC = {
    "创业",
    "工作",
    "项目",
    "客户",
    "公司",
    "老板",
    "提醒",
    "行动",
    "主意",
    "你的",
    "明天",
    "今天",
    "日程",
    "开会",
    "自己",
    "内容",
    "需要",
    "问题",
    "视频",
    "数据",
    "评论",
    "发布",
    "互动",
    "播放",
    "我的",
    "下次",
    "现场",
    "这个",
    "用户",
    "最近",
    "建议",
    "朋友",
    "AI",
    "我们",
    "现在",
    "时间",
    "计划",
    "贾维斯",
    "沟通",
    "想法",
}


def compact(s):
    return re.sub(r"\s+", "", s).lower()


def commitment(item):
    return (
        item.get("role") == "owner" and COMMIT.search(item["text"]) and not REPORT.search(item["text"])
    )


def anchors(items):
    support = [i for i in items if i.get("role") in SUPPORT]
    choices = []
    for n, item in enumerate(items, 1):
        role = item.get("role")
        if role in PRIMARY or (support and commitment(item)):
            choices.append(n)
    return choices


def match(result, items):
    """Reject even a confident model if the specific subject isn't in 用户's own evidence."""
    i = result.get("owner_ref")
    ids = result.get("refs", [])
    if result.get("basis") != "personal" or type(i) != int or i not in anchors(items) or i not in ids:
        return
    if any(type(j) != int or j < 1 or j > len(items) for j in ids):
        return
    row = items[i - 1]
    sub = result.get("subject", "").strip()
    word = compact(sub)
    if (
        not 2 <= len(word) <= 30
        or word in {compact(x) for x in GENERIC}
        or not re.search(r"[a-z\u4e00-\u9fff]", word)
    ):
        return
    if word not in compact(row.get("object", row["text"])) or word not in compact(result["action"]):
        return
    evidence = [row]
    if row["role"] == "owner":
        linked = next(
            (
                items[j - 1]
                for j in ids
                if items[j - 1].get("role") in SUPPORT
                and word in compact(items[j - 1].get("object", items[j - 1]["text"]))
            ),
            None,
        )
        if not linked:
            return
        evidence.append(linked)
    else:
        linked = next(
            (
                items[j - 1]
                for j in ids
                if commitment(items[j - 1]) and word in compact(items[j - 1]["text"])
            ),
            None,
        )
        if linked:
            evidence.append(linked)
    return evidence


def proof_for(result, evidence):
    # Bind the reviewed wording to the actual records. Old queue entries have no proof.
    return dict(
        subject=result["subject"],
        sources=[v["source"] for v in evidence],
        role=evidence[0]["role"],
        wording=digest("\n".join(result[k] for k in ("topic", "action", "why", "ready"))),
    )


def owned(card):
    p = card.get("proof") or {}
    return bool(
        not card.get("disowned")
        and card.get("basis") == "personal"
        and card.get("refs_valid")
        and p.get("role") in PRIMARY | {"owner"}
        and p.get("sources")
        and p["sources"] == card.get("sources", [])[: len(p["sources"])]
        and p.get("subject")
        and compact(p["subject"]) in compact(card.get("action", ""))
        and p.get("wording")
        == digest("\n".join(card.get(k, "") for k in ("topic", "action", "why", "ready")))
    )
