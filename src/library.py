"""Private Mini archive. Only its owner can query it via SSH. No HTTP listener."""

import contextlib, datetime as dt, gzip, hashlib, json, math, os, re, sqlite3, subprocess, sys, time, fcntl, shutil
from pathlib import Path

os.umask(0o077)
from settings import ROOT, ARCH, PROJECT

TZ = dt.timezone(dt.timedelta(hours=8))
NODE = "node"


def sha(b):
    return hashlib.sha256(b).hexdigest()


def compact(x):
    return json.dumps(x, ensure_ascii=False, separators=(",", ":"))


def timestamp(x):
    return dt.datetime.fromtimestamp(x, TZ).isoformat()


def check(ok, label):
    if not ok:
        raise ValueError(label)


def connect(write=False, path=None):
    file = path or ROOT / "library.sqlite"
    c = sqlite3.connect(file if write else file.as_uri() + "?mode=ro", timeout=30, uri=not write)
    c.row_factory = sqlite3.Row
    if write:
        c.executescript("""
        pragma journal_mode=WAL;pragma synchronous=FULL;
        create table if not exists pin(owner text primary key);
        create table if not exists chats(id text primary key,username text,title text,kind text);
        create table if not exists messages(chat text,k text,ts integer,day text,seq integer,mine int,kind int,raw text,priority int,
            primary key(chat,k)) without rowid;
        create index if not exists calendar on messages(chat,day,ts,seq);
        create table if not exists versions(chat text,k text,token text,raw text,primary key(chat,k,token)) without rowid;
        create table if not exists receipts(token text primary key,chat text,lo int,hi int,stage int,n int,added int,shards int,at int);
        create table if not exists docs(id integer primary key autoincrement,chat text,title text,day text,part int,
            priority int,body text,refs text,fingerprint text,unique(chat,day,part));
        create index if not exists vec_queue on docs(priority desc,id asc,fingerprint);
        create virtual table if not exists terms using fts5(body,content='docs',content_rowid='id',tokenize='trigram');
        create trigger if not exists add_terms after insert on docs begin
          insert into terms(rowid,body) values(new.id,new.body);end;
        create trigger if not exists remove_terms after delete on docs begin
          insert into terms(terms,rowid,body) values('delete',old.id,old.body);end;
        create trigger if not exists change_terms after update of body on docs when old.body!=new.body begin
          insert into terms(terms,rowid,body) values('delete',old.id,old.body);
          insert into terms(rowid,body) values(new.id,new.body);end;
        """)
    return c


def lines(row):
    app = row.get("app") or {}
    orig = str(row.get("display_text") or app.get("title") or "").strip()
    if orig:
        yield orig
    for key in ("title", "filename", "description", "desc"):
        s = app.get(key)
        if isinstance(s, str) and s and s not in orig:
            yield s

    def children(a):
        for child in a.get("items", []):
            txt = child.get("text") or child.get("title")
            if txt:
                yield "转发内文 " + str(child.get("sender") or "") + " " + str(txt)
            yield from children(child)

    yield from children(app)


def pieces(rows, title, day):
    # Preserve verbatim source rows separately. Inline quotes and forwards have their own authors.
    buf = []
    keys = []
    length = 0
    rank = 0
    last = 0
    prefix = title[:50] + " " + day + "\n"
    for x in rows:
        row = json.loads(x["raw"])
        name = "我" if x["mine"] else str(row.get("sender_display_name") or "未知")[:32]
        tag = timestamp(x["ts"])[11:16] + " " + name + " "
        text = "\n".join(lines(row))
        if not text or (x["kind"] not in (1, 49, 10000) and re.fullmatch(r"\[.{1,16}\]", text)):
            continue
        for i in range(0, len(text), 475):
            piece = tag + text[i : i + 475]
            if buf and (length + len(piece) > 580 or x["ts"] - last > 7200):
                yield prefix + "\n".join(buf), keys, rank
                buf = []
                keys = []
                length = 0
                rank = 0
            buf.append(piece)
            keys.append(x["k"])
            length += len(piece) + 1
            rank = max(rank, x["priority"])
            last = x["ts"]
    if buf:
        yield prefix + "\n".join(buf), keys, rank


def rebuild(c, uid, title, day):
    rows = c.execute(
        "select k,ts,mine,kind,raw,priority from messages where chat=? and day=? order by ts,seq,k",
        (uid, day),
    )
    count = 0
    for i, (body, keys, priority) in enumerate(pieces(rows, title, day)):
        refs = compact(keys)
        c.execute(
            """insert into docs(chat,title,day,part,priority,body,refs,fingerprint) values(?,?,?,?,?,?,?,?)
             on conflict(chat,day,part) do update set title=excluded.title,priority=excluded.priority,
             body=excluded.body,refs=excluded.refs,fingerprint=excluded.fingerprint
             where docs.fingerprint!=excluded.fingerprint or docs.refs!=excluded.refs or docs.priority!=excluded.priority""",
            (uid, title, day, i, priority, body, refs, sha(body.encode())),
        )
        count += 1
    c.execute("delete from docs where chat=? and day=? and part>=?", (uid, day, count))


def receive(c, blob, token, expected_owner=None):
    raw = gzip.decompress(blob)
    check(sha(raw) == token, "transfer_digest")
    p = json.loads(raw)
    uid = p["chat"]
    owner = p["owner"]
    if expected_owner:
        check(owner == expected_owner, "recipient mismatch")
    check(p["version"] == 1 and p["shards"] > 0 and p["pages"] > 0 and p["hi"] > p["lo"], "packet")
    check(sha(p["username"].encode()) == uid and len(p["rows"]) == p["n"] > 0, "batch_identity")
    if c.execute("select 1 from receipts where token=?", (token,)).fetchone():
        return token, p["n"]
    days = set()
    keys = set()
    added = 0
    with c:
        c.execute("begin immediate")
        old = c.execute("select owner from pin").fetchone()
        if not old:
            c.execute("insert into pin values(?)", (owner,))
        else:
            check(old[0] == owner, "account_changed")
        c.execute(
            "insert into chats values(?,?,?,?) on conflict(id) do update set title=excluded.title",
            (uid, p["username"], p["title"], p["kind"]),
        )
        for k, ts, mine, r in p["rows"]:
            sid = str(r.get("server_id") or "0")
            expected = (
                "server/" + sid if sid != "0" else "local/" + r["shard"] + "/" + str(r["local_id"])
            )
            check(
                expected == k
                and k not in keys
                and ts == int(r["create_time"])
                and p["lo"] <= ts < p["hi"],
                "message_identity",
            )
            keys.add(k)
            day = timestamp(ts)[:10]
            text = compact(r)
            prior = c.execute(
                "select day,raw,mine from messages where chat=? and k=?", (uid, k)
            ).fetchone()
            if prior:
                if text == prior["raw"] and mine == prior["mine"]:
                    continue
                c.execute("insert into versions values(?,?,?,?)", (uid, k, token, prior["raw"]))
                days.add(prior["day"])
            else:
                added += 1
            c.execute(
                "insert or replace into messages values(?,?,?,?,?,?,?,?,?)",
                (
                    uid,
                    k,
                    ts,
                    day,
                    int(r.get("sort_seq") or 0),
                    int(mine),
                    int(r["local_type"]) & 0xFFFFFFFF,
                    text,
                    p["priority"],
                ),
            )
            days.add(day)
        for day in sorted(days, reverse=True):
            rebuild(c, uid, p["title"], day)
        # Read back the actual keys in this window, including overlaps with earlier uploads.
        for off in range(0, p["n"], 400):
            group = p["rows"][off : off + 400]
            match = {
                v["k"]: v["raw"]
                for v in c.execute(
                    "select k,raw from messages where chat=? and k in ("
                    + ",".join("?" * len(group))
                    + ")",
                    [uid] + [r[0] for r in group],
                )
            }
            check(all(match.get(k) == compact(row) for k, _, _, row in group), "readback")
        c.execute(
            "insert into receipts values(?,?,?,?,?,?,?,?,?)",
            (token, uid, p["lo"], p["hi"], p["stage"], p["n"], added, p["shards"], int(time.time())),
        )
    return token, p["n"]


def vector(cmd, n=None, q=None, filters=None):
    args = [NODE, str(PROJECT / "src/vector.mjs"), cmd] + ([str(n)] if n else [])
    env = dict(
        os.environ,
        JARVIS_DB=str(ROOT / "library.sqlite"),
        JARVIS_EMBED=str(Path(ARCH["embedding_model"]).expanduser()),
        JARVIS_WECHAT_FILTER=compact(filters or {}),
    )
    out = subprocess.run(
        args,
        env=env,
        input=(q or "").encode(),
        stdout=subprocess.PIPE,
        check=True,
        timeout=1800 if cmd == "embed" else 100,
    )
    return json.loads(out.stdout)


def search(c, q, n, lexical=False, chat=None, since=None, until=None):
    check(isinstance(q, str) and 0 < len(q.strip()) <= 500 and type(n) is int and 1 <= n <= 30, "query")
    q = q.strip()
    filters = {}
    conds = []
    args = []
    if chat:
        uids = c.execute(
            "select id from chats where title=? or username=? or id=? limit 2", (chat, chat, chat)
        ).fetchall()
        check(len(uids) == 1, "use_unique_contact_name_or_id")
        filters["chat"] = uids[0][0]
        conds.append("d.chat=?")
        args.append(filters["chat"])
    for s, k, op in ((since, "since", ">="), (until, "until", "<")):
        if not s:
            continue
        filters[k] = dt.date.fromisoformat(s).isoformat()
        conds.append("d.day" + op + "?")
        args.append(filters[k])
    if since and until:
        check(since < until, "empty_window")
    sql = "".join(" and " + v for v in conds)
    ranked = {}
    if len(q) >= 3:
        exact = c.execute(
            "select d.id from terms join docs d on d.id=terms.rowid where terms match ?"
            + sql
            + " order by rank limit ?",
            ('"' + q.replace('"', '""') + '"', *args, n * 3),
        )
    else:
        exact = c.execute(
            "select d.id from docs d where instr(d.body,?)" + sql + " order by d.priority desc limit ?",
            (q, *args, n * 3),
        )
    for i, x in enumerate(exact):
        ranked[x[0]] = 1.2 / (10 + i)
    if not lexical and ARCH["embedding_model"]:
        for i, x in enumerate(vector("search", n * 3, q, filters)):
            ranked[x["id"]] = ranked.get(x["id"], 0) + 1 / (10 + i)
    result = []
    for key in sorted(ranked, key=ranked.get, reverse=True)[:n]:
        row = c.execute(
            "select id,chat,title,day,body,refs from docs d where d.id=?" + sql, (key, *args)
        ).fetchone()
        if row:
            family = c.execute("select kind from chats where id=?", (row["chat"],)).fetchone()[0]
            result.append(
                dict(
                    dict(row),
                    source=family if family not in ("person", "group", "service") else "wechat",
                    refs=json.loads(row["refs"]),
                )
            )
    return result


def verify(c):
    first = c.execute(
        "select * from docs where id=(select id from qmd_vectors order by id limit 1)"
    ).fetchone()
    check(first is not None, "no_vectors")
    # Query never leaves the Mini. Check actual nearest neighbour and source references.
    hits = vector("search", 8, first["body"][:250])
    check(hits and all(math.isfinite(h["distance"]) for h in hits), "no_recall")
    hit = c.execute("select * from docs where id=?", (hits[0]["id"],)).fetchone()

    def refs_ok(row):
        refs = json.loads(row["refs"])
        return bool(refs) and all(
            c.execute(
                "select 1 from messages where chat=? and k=? and day=?", (row["chat"], k, row["day"])
            ).fetchone()
            for k in refs
        )

    check(refs_ok(hit) and refs_ok(first), "reference")
    plan = c.execute("select stage from receipts order by rowid limit 1").fetchone()
    check(
        plan
        and plan[0] == 1
        and c.execute("select max(priority) from docs").fetchone()[0] >= 9990000000,
        "first_month",
    )
    out = dict(
        vector_hits=len(hits),
        message_verified=True,
        order_verified=True,
        at=timestamp(int(time.time())),
        self_match=any(h["id"] == first["id"] for h in hits),
    )
    (ROOT / "verified.json").write_text(compact(out))
    return out


def status(c):
    n = c.execute("select count(*) from docs").fetchone()[0]
    k = (
        c.execute(
            "select count(*) from qmd_vectors v join docs d on d.id=v.id and d.fingerprint=v.fingerprint"
        ).fetchone()[0]
        if c.execute("select 1 from sqlite_master where name='qmd_vectors'").fetchone()
        else 0
    )
    return dict(
        messages=c.execute("select count(*) from messages").fetchone()[0],
        chats=c.execute("select count(*) from chats").fetchone()[0],
        latest=c.execute("select max(at) from receipts").fetchone()[0],
        vectors=dict(total=n, indexed=k, pending=n - k),
    )


def main():
    cmd = sys.argv[1]
    if cmd == "status" and not (ROOT / "library.sqlite").exists():
        print(
            compact(dict(messages=0, chats=0, latest=None, vectors=dict(indexed=0, pending=0, total=0)))
        )
        return
    if cmd == "import":
        from settings import WX, unchanged, store_identity

        unchanged()
        store_identity()
        c = connect(True)
        for header in iter(sys.stdin.buffer.readline, b""):
            size, token = header.decode("ascii").split()
            check(0 < int(size) < 512 * 1024**2 and re.fullmatch("[a-f0-9]{64}", token), "frame")
            check(shutil.disk_usage(ROOT).free > ARCH["reserve_gib"] * 1024**3, "reserve_space")
            blob = sys.stdin.buffer.read(int(size))
            check(len(blob) == int(size), "short_read")
            unchanged()
            print(compact(receive(c, blob, token, sha(WX["account"].encode()))), flush=True)
        return
    if cmd == "embed":
        if not ARCH["embedding_model"]:
            raise ValueError("Configure embedding_model")
        if (ROOT / "PAUSE").exists() or not (ROOT / "library.sqlite").exists():
            return
        with (ROOT / "vector.lock").open("a") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                return
            if shutil.disk_usage(ROOT).free < ARCH["reserve_gib"] * 1024**3:
                raise RuntimeError("reserve_space")
            print(compact(vector("embed", int(sys.argv[2]))))
        return
    c = connect()
    if cmd == "status":
        result = status(c)
    elif cmd == "verify":
        result = verify(c)
    elif cmd == "lookup":
        d = json.load(sys.stdin)
        result = search(
            c, d["question"], d["n"], d["exact"], d.get("chat"), d.get("since"), d.get("until")
        )
        if d.get("timeline"):
            evidence = {}
            for h in result:
                for key in dict.fromkeys(h["refs"]):
                    row = c.execute(
                        "select ts,raw,mine from messages where chat=? and k=?", (h["chat"], key)
                    ).fetchone()
                    raw = json.loads(row["raw"])
                    text = " ".join(lines(raw))
                    if d["exact"] and d["question"].casefold() not in text.casefold():
                        continue
                    evidence[(h["chat"], key)] = dict(
                        at=timestamp(row["ts"]),
                        source=h["source"],
                        title=h["title"],
                        author=raw.get("sender_display_name"),
                        mine=bool(row["mine"]),
                        quote=text[:500],
                        document=h["id"],
                        key=key,
                    )
            result = sorted(evidence.values(), key=lambda x: x["at"])[-100:]
    elif cmd == "search":
        import argparse

        parser = argparse.ArgumentParser()
        parser.add_argument("question")
        parser.add_argument("-n", type=int, default=5)
        parser.add_argument("--exact", action="store_true")
        parser.add_argument("--chat")
        parser.add_argument("--since")
        parser.add_argument("--until")
        args = parser.parse_args(sys.argv[2:])
        result = search(c, args.question, args.n, args.exact, args.chat, args.since, args.until)
    elif cmd == "open":
        key = sys.argv[2] if len(sys.argv) > 2 else sys.stdin.read().strip()
        r = c.execute("select chat,refs from docs where id=?", (int(key),)).fetchone()
        check(r, "missing_document")
        result = [
            json.loads(
                c.execute("select raw from messages where chat=? and k=?", (r["chat"], k)).fetchone()[0]
            )
            for k in dict.fromkeys(json.loads(r["refs"]))
        ]
    else:
        raise ValueError("command")
    print(compact(result))


if __name__ == "__main__":
    main()
