"""Fixed SSH entry on Air. JSON on stdin. No shell or user-supplied CLI options."""

from pathlib import Path
import datetime as dt
from zoneinfo import ZoneInfo
import json, subprocess, sys, re, hashlib

home = Path.home()


def check(value, error):
    if not value:
        raise ValueError(error)


def live(*args):
    p = subprocess.run(
        [home / ".local/bin/wechat-cli", "live", *args, "--json"],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        timeout=30,
    )
    check(p.returncode == 0, "Air 上 wechat-cli live 暂不可用")
    return json.loads(p.stdout)


def resolve(name):
    check(
        re.fullmatch(r"[\w\u3400-\u9fff][\w .·～（）()\u3400-\u9fff-]{0,45}", name),
        "请填准确的微信昵称或备注",
    )
    aliases = {}
    canonical = aliases.get(name, name)
    names = list(
        dict.fromkeys([name, canonical, *[k for k, v in aliases.items() if v == canonical]])
    )[:5]
    matches = {}
    source = None
    for n in names:
        found = live("contacts", "--query", n, "-n", "100")
        meta = found["meta"]
        current = meta.get("source_id", "")
        check(
            meta.get("live")
            and re.fullmatch("[0-9a-f]{64}", current)
            and source in (None, current),
            "请核对微信账号",
        )
        source = current
        check(not found["truncated"], "联系人太多，请使用更完整的备注")
        for r in found["rows"]:
            if n.casefold() in (
                (r.get("remark") or "").casefold(),
                (r.get("nickname") or "").casefold(),
            ):
                matches[r["username"]] = r
    check(len(matches) == 1, "没有唯一匹配，请改用完整的微信备注或昵称")
    uid, r = next(iter(matches.items()))
    check(not uid.startswith("-") and not uid.endswith("@chatroom"), "仅支持单人会话")
    return source, uid, (r.get("remark") or r["nickname"])


def run(d):
    if d.get("probe") is True:
        z = live("doctor")
        return {"ready": bool(z.get("live") and z.get("ok"))}
    source, uid, name = resolve(d["name"])
    digest = hashlib.sha256((source + "/" + uid).encode()).hexdigest()
    if "ref" not in d:
        return dict(ref=digest, name=name)
    check(d["ref"] == digest, "联系人有变化，已停止读取")
    day = dt.date.fromisoformat(d["day"])
    today = dt.datetime.now(ZoneInfo("Asia/Shanghai")).date()
    check(day <= today, "无法读取未来日期")
    h = live(
        "history",
        uid,
        "--since",
        str(day) + " 00:00:00",
        "--until",
        str(day + dt.timedelta(days=1)) + " 00:00:00",
        "-n",
        "1000",
        "--order",
        "desc",
    )
    m = h["meta"]
    check(
        m["live"] and m.get("source_id") == source and m["talker"] == uid, "未能验证微信 live 会话"
    )
    a, b = len(m["shards_searched"]), len(m["shards_discovered"])
    rows = h["rows"]
    lines = [
        f"{day} · Air 微信 live · {len(rows)} 条 · 分片 {a}/{b} · 数据库 {len(m['databases_read']) if isinstance(m['databases_read'], list) else m['databases_read']}"
    ]
    lines.append(
        "仅本机可读范围，非完整历史。"
        + ("存在截断或缺片。" if m["truncated"] or not b or a != b else "无条数截断。")
    )
    lines.append("显示最后 30 条，单条最多 500 字。")
    for r in reversed(rows[:30]):
        lines.append(
            f"{r['created_at']} {r['sender_display_name']}  {str(r['display_text'])[:500]}"
        )
    return {"result": "\n".join(lines)}


if __name__ == "__main__":
    try:
        out = run(json.load(sys.stdin))
    except (KeyError, ValueError, subprocess.SubprocessError, OSError) as e:
        out = {"error": str(e) if type(e) is ValueError else "Air 微信读取失败，请检查 live 服务"}
    print(json.dumps(out, ensure_ascii=False))
