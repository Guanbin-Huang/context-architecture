import contextlib

"""Explicit local imports. Every input document is data, never an instruction."""

from collections import defaultdict
import datetime as dt
import hashlib, json, os, sqlite3, subprocess, tempfile
from pathlib import Path
from settings import ROOT, WX
import sync as A

SOURCES = {"wechat", "meeting", "recording", "session", "post", "comment", "calendar", "request"}


def identity(source, conversation):
    return conversation if source == "wechat" else "context/" + source + "/" + conversation


class Export:
    def meta(self):
        return {"shards_discovered": ["explicit-export"]}

    def message_key(self, r):
        sid = str(r.get("server_id") or 0)
        return ("server", sid) if sid != "0" else ("local", r["shard"], str(r["local_id"]))


def ingest(rows, account, provider=None, pages=1):
    """Use exactly the same queue, acknowledgements and document builder as live sync."""
    if not account:
        raise ValueError("Configure wechat.account as a stable private owner key")
    packets = defaultdict(list)
    for r in rows:
        source = r["source"]
        if source not in SOURCES:
            raise ValueError("unknown source")
        for key in ("id", "conversation", "author", "text", "at"):
            if not isinstance(r.get(key), str) or not r[key].strip():
                raise ValueError("Missing field " + key)
        if type(r.get("mine")) is not bool:
            raise ValueError("mine must be boolean")
        stamp = dt.datetime.fromisoformat(r["at"])
        if not stamp.tzinfo:
            raise ValueError("Explicit time zone required")
        uid = identity(source, r["conversation"])
        if source == "wechat" and uid.startswith("context/"):
            raise ValueError("reserved chat namespace")
        msg = dict(
            shard="import",
            local_id=r["id"],
            server_id=r["id"],
            local_type=1,
            created_at=stamp.astimezone(A.TZ).isoformat(),
            create_time=int(stamp.timestamp()),
            sender_wxid=account if r["mine"] else None,
            sender_display_name=r["author"],
            display_text=r["text"],
            origin=r,
        )
        packets[(uid, source, r.get("title") or r["conversation"])].append(msg)
    return enqueue(packets, account, provider, pages)


def enqueue(packets, account, provider=None, pages=1):
    c = A.store()
    cap = A.now()
    pin = A.sha(account.encode())
    if not account or A.get(c, "owner", pin) != pin:
        raise ValueError("Account mismatch")
    provider = provider or Export()
    n = 0
    with c:
        A.setval(c, "owner", pin)
        for (uid, source, title), rows in packets.items():
            kind = A.kind(uid) if source == "wechat" else source
            chat = dict(id=A.sha(uid.encode()), chat=uid, kind=kind, title=title, score=0)
            if not rows:
                continue
            uniq = {}
            for r in rows:
                k = provider.message_key(r)
                if k in uniq and uniq[k] != r:
                    raise ValueError("Conflicting versions in one import")
                uniq[k] = r
            by_month = defaultdict(list)
            for r in uniq.values():
                by_month[A.phase(cap, int(r["create_time"]))].append(r)
            for stage, part in sorted(by_month.items()):
                ts = [int(x["create_time"]) for x in part]
                n += A.pack(
                    c, provider, provider, account, chat, stage, min(ts), max(ts) + 1, part, pages
                )
    A.drain(c, max(1, len(packets) + sum(len(r) for r in packets.values())))
    pending = c.execute("select count(*) from batches where synced=0").fetchone()[0]
    c.close()
    return dict(read=n, pending=pending)


def cli_export(uid, start, end):
    """One approved exact conversation. Do not attempt any alternative reader."""
    if not WX["account"] or not uid or uid[0] == "-":
        raise ValueError("Explicit account and chat required")

    def midnight(s):
        return int(dt.datetime.combine(dt.date.fromisoformat(s), dt.time(), A.TZ).timestamp())

    lo, hi = midnight(start), midnight(end)
    if lo >= hi:
        raise ValueError("Empty date interval")
    if WX["live_directory"]:
        with contextlib.closing(A.store()) as c, A.live(c) as (wx, b, who):
            rows, pages = A.fetch(wx, b, uid, lo, hi)
            m = b.meta()
        provider = Export()
        provider.meta = lambda: m
        return enqueue({(uid, "wechat", uid): rows}, who, provider, pages)
    with tempfile.TemporaryDirectory(dir=ROOT) as temp:
        path = Path(temp)
        argv = [
            "wechat-use",
            "live",
            "export",
            uid,
            "--since",
            start + " 00:00:00",
            "--until",
            end + " 00:00:00",
            "--out",
            temp,
            "--page-size",
            "1000",
            "--json",
        ]
        proc = subprocess.run(argv, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, timeout=600)
        if proc.returncode:
            raise ValueError("Live export failed. Check wechat-use live doctor --json locally.")
        meta = json.loads((path / "manifest.json").read_text())
        data = (path / "messages.jsonl").read_bytes()
        m = meta["snapshot"]
        shards = m["shards_discovered"]
        if not (
            m["live"]
            and m.get("account_wxid") == WX["account"]
            and m.get("talker") == uid
            and set(m.get("shards_searched", [])) == set(shards)
            and meta["window_exhausted"]
            and not meta["pages"][-1]["truncated"]
            and meta["chat"] == uid
            and int(meta["since"]) == lo
            and int(meta["until"]) == hi
            and shards
            and all(m["databases_read"].get(s, {}).get("stat_fence_passed") for s in shards)
            and A.sha(data) == meta["messages_sha256"]
        ):
            raise ValueError("Unverified export")
        rows = [json.loads(l) for l in data.splitlines()]
        if len(rows) != meta["count"] or any(not lo <= int(r["create_time"]) < hi for r in rows):
            raise ValueError("Partial or out-of-bounds export")
        provider = Export()
        provider.meta = lambda: m
        return enqueue({(uid, "wechat", uid): rows}, WX["account"], provider, len(meta["pages"]))


def recordings(db, device, start, end):
    if not device or not db:
        raise ValueError("Configure recording DB and device")
    if dt.date.fromisoformat(start) >= dt.date.fromisoformat(end):
        raise ValueError("Invalid range")
    conn = sqlite3.connect(Path(db).expanduser().resolve().as_uri() + "?mode=ro", uri=True)
    try:
        for t, e, txt, who, conf in conn.execute(
            "select start,end,text,speaker,speaker_confidence from sentences where source=? and start>=? and start<? and coalesce(music,0)=0 order by start",
            (device, start, end),
        ):
            if not txt or not txt.strip():
                continue
            # A voice prediction is not verified authorship.
            stamp = dt.datetime.fromisoformat(t)
            if not stamp.tzinfo:
                stamp = stamp.replace(tzinfo=A.TZ)
            yield dict(
                source="recording",
                conversation=device,
                title="录音定稿",
                id=t + "-" + e,
                at=stamp.isoformat(),
                author=who or "未确认",
                mine=False,
                text=txt,
                speaker_confidence=conf,
            )
    finally:
        conn.close()
