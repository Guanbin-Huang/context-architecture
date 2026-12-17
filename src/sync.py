from settings import store_identity, unchanged

"""Air only. Use the installed wechat-use live implementation, never a second reader."""

import calendar, contextlib, datetime as dt, fcntl, gzip, hashlib, importlib.util, json, os, sqlite3, subprocess, sys, time
from pathlib import Path

os.umask(0o077)
HOME = Path.home()
from settings import ROOT, WX, ARCH, PROJECT

TZ = dt.timezone(dt.timedelta(hours=8))


def now():
    return int(time.time())


def sha(b):
    return hashlib.sha256(b).hexdigest()


def encode(x):
    return json.dumps(x, ensure_ascii=False, separators=(",", ":")).encode()


def boundary(base, n):
    at = dt.datetime.fromtimestamp(base, TZ)
    y, m = divmod(at.year * 12 + at.month - 1 - n, 12)
    return int(
        at.replace(year=y, month=m + 1, day=min(at.day, calendar.monthrange(y, m + 1)[1])).timestamp()
    )


def phase(base, stamp):
    a, b = [dt.datetime.fromtimestamp(t, TZ) for t in (base, stamp)]
    k = max(1, (a.year - b.year) * 12 + a.month - b.month)
    return k + 1 if stamp < boundary(base, k) else k


def store():
    ROOT.mkdir(exist_ok=True, mode=0o700)
    c = sqlite3.connect(ROOT / "state.sqlite", timeout=30)
    c.row_factory = sqlite3.Row
    c.executescript("""
    pragma journal_mode=WAL;
    pragma secure_delete=ON;
    create table if not exists meta(k text primary key,v);
    create table if not exists inventory(
      id text primary key,chat text unique,title text,kind text,last int,
      phase int default 0,hi int default 0,score int default 0,observed int default 0,
      sent int default 0,active_days int default 0,refresh int default 0,
      err text default '',retry int default 0);
    create index if not exists todo on inventory(phase,last desc);
    create table if not exists batches(
      seq integer primary key,token text unique,id text,stage int,lo int,hi int,n int,
      priority int,payload blob,synced int default 0,ack_at int, pages int,shards int);
    create index if not exists sending on batches(synced,stage,priority desc);
    create table if not exists coverage(id text,stage int,lo int,hi int,n int,primary key(id,stage));
    """)
    c.executescript("""
    create table if not exists withheld(id text primary key,retry int,reason text);
    create table if not exists catalog(id text primary key,sources int);
    create table if not exists sweep(id text primary key,at int);
    """)
    return c


def get(c, key, default=0):
    row = c.execute("select v from meta where k=?", (key,)).fetchone()
    return row[0] if row else default


def setval(c, key, v):
    c.execute("insert or replace into meta values(?,?)", (key, v))


@contextlib.contextmanager
def live(c):
    if not WX["live_directory"] or not WX["account"]:
        raise ValueError("Configure your trusted wechat-use live adapter and account first")
    LIVE = Path(WX["live_directory"]).expanduser().resolve(strict=True)
    path = LIVE / "wx_use_live.py"
    spec = importlib.util.spec_from_file_location("wx_use_live", path)
    wx = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(wx)
    with wx.Live(LIVE / "live-config.json") as b:
        who = b.report_account()
        if not who or who != WX["account"]:
            raise RuntimeError("missing_owner")
        pin = sha(who.encode())
        if get(c, "owner", pin) != pin:
            raise RuntimeError("account_changed")
        with c:
            setval(c, "owner", pin)
        b.share_cards = True
        yield wx, b, who


def list_all(fn):
    for n in (65536, 131072, 262144, 524288):
        result = fn(n)
        if not result["meta"]["live"]:
            raise RuntimeError("not_live")
        if not result["truncated"]:
            return result["rows"]
    raise RuntimeError("inventory_truncated")


def kind(name):
    if name.endswith("@chatroom"):
        return "group"
    if name.startswith(("gh_", "weixin", "filehelper", "newsapp")):
        return "service"
    return "person"


def tables(b, items):
    # Metadata only, through the very same stat-fenced wechat-use live handle.
    # No chat content SQL. Message rows go exclusively through history/collect_export.
    by_table = {}
    for shard in b.meta()["shards_discovered"]:
        desc = b.db(shard).query(
            "select name from sqlite_master where type='table' and name glob 'Msg_*'",
            (),
            max_rows=150000,
        )
        for (name,) in desc:
            if len(name) == 36:
                by_table[name.lower()] = by_table.get(name.lower(), 0) + 1
    if not by_table:
        raise RuntimeError("empty_message_catalog")
    resolved = {}

    def add(uid):
        table = "msg_" + hashlib.md5(uid.encode()).hexdigest()
        if table in by_table:
            resolved[table] = uid

    for uid in items:
        add(uid)
    if len(resolved) < len(by_table):
        for shard in b.meta()["shards_discovered"]:
            for (uid,) in b.db(shard).query("select user_name from Name2Id", (), max_rows=500000):
                if uid:
                    add(uid)
    for uid in resolved.values():
        items.setdefault(uid, (uid, 0))
    return [(sha(uid.encode()), by_table[t]) for t, uid in resolved.items()], len(by_table) - len(
        resolved
    )


def enumerate_chats(c, b, cap, full):
    sessions = list_all(b.sessions)
    contacts = list_all(lambda n: b.contacts("", n)) if full else []
    items = {
        x["username"]: (x.get("remark") or x.get("nickname") or x["username"], 0)
        for x in contacts
        if x.get("username")
    }
    for x in sessions:
        key = x.get("username")
        if key:
            items[key] = (
                x.get("display_name") or items.get(key, (key, 0))[0],
                int(x.get("last_timestamp") or 0),
            )
    if not items:
        raise RuntimeError("no_inventory")
    if full:
        catalog, unresolved = tables(b, items)
    with c:
        if not get(c, "base"):
            setval(c, "base", cap)
        c.executemany(
            """insert into inventory(id,chat,title,kind,last) values(?,?,?,?,?)
            on conflict(id) do update set title=excluded.title,last=max(inventory.last,excluded.last),
              phase=case when inventory.phase=-2 and excluded.last>inventory.last then 0 else inventory.phase end""",
            [(sha(uid.encode()), uid, title, kind(uid), last) for uid, (title, last) in items.items()],
        )
        setval(c, "sessions", len(sessions))
        setval(c, "listed", cap)
        if full:
            c.execute("delete from catalog")
            c.executemany("insert into catalog values(?,?)", catalog)
            c.execute("""update inventory set phase=-2,observed=0,err='',retry=0
                      where id not in (select id from catalog) and phase!=-2""")
            c.execute("""update inventory set phase=0,observed=0,refresh=0
                      where id in (select id from catalog) and phase=-2""")
            setval(c, "catalog_count", len(catalog))
            setval(c, "unresolved_tables", unresolved)
            setval(c, "contacts", len(contacts))
            setval(c, "full", cap)
    return len(items)


def checked(b, uid, limit, start, end, order):
    result = b.history(uid, limit, start, end, order)
    m = result["meta"]
    found = set(m["shards_discovered"])
    if not (
        m["live"]
        and m["talker"] == uid
        and found
        and found == set(m["shards_searched"])
        and all(m["databases_read"].get(s, {}).get("stat_fence_passed") for s in found)
    ):
        raise RuntimeError("incomplete_shards")
    return result


def fetch(wx, b, uid, lo, hi):
    rows, pages = wx.collect_export(lambda *a: checked(b, *a), uid, lo, hi, 1000)
    if not pages or pages[-1]["truncated"]:
        raise RuntimeError("incomplete_window")
    if any(not lo <= int(x["create_time"]) < hi for x in rows):
        raise RuntimeError("bad_timestamp")
    if len({wx.message_key(r) for r in rows}) != len(rows):
        raise RuntimeError("nonunique")
    return rows, len(pages)


def score(rows, who, typ):
    mine = [x for x in rows if x["sender_wxid"] == who]
    days = len({x["created_at"][:10] for x in mine})
    sent = len(mine)
    received = len(rows) - sent
    # Actual interaction days win over group message volume.
    rank = (
        int(sent > 0) * 2000000
        + int(sent > 0 and received > 0) * 500000
        + days * 10000
        + min(sent, 500) * 10
        + min(received, 500)
        + (50000 if typ == "person" else 0)
    )
    return rank, sent, days


def binding():
    return sha(encode([store_identity(), ARCH["remote"], ARCH["fallback"], ARCH["remote_command"]]))


def pack(c, wx, b, who, chat, stage, lo, hi, rows, pages):
    if rows:
        target = binding()
        if get(c, "destination", target) != target:
            raise ValueError("Use new state for another destination")
        setval(c, "destination", target)
    rank, sent, days = score(rows, who, chat["kind"])
    if stage == 0:
        rank = max(rank, chat["score"])
    priority = (1000 - max(1, stage)) * 10000000 + rank
    shards = len(b.meta()["shards_discovered"])
    if rows:
        items = []
        for r in rows:
            k = "/".join(wx.message_key(r))
            items.append([k, int(r["create_time"]), r.get("sender_wxid") == who, r])
        packet = dict(
            version=1,
            owner=get(c, "owner"),
            chat=chat["id"],
            username=chat["chat"],
            title=chat["title"],
            kind=chat["kind"],
            lo=lo,
            hi=hi,
            stage=stage,
            priority=priority,
            n=len(rows),
            pages=pages,
            shards=shards,
            rows=items,
        )
        raw = encode(packet)
        c.execute(
            """insert or ignore into batches(token,id,stage,lo,hi,n,priority,payload,pages,shards)
             values(?,?,?,?,?,?,?,?,?,?)""",
            (
                sha(raw),
                chat["id"],
                stage,
                lo,
                hi,
                len(rows),
                priority,
                gzip.compress(raw, compresslevel=2, mtime=0),
                pages,
                shards,
            ),
        )
    if stage == 1:
        c.execute(
            "update inventory set score=?,sent=?,active_days=? where id=?",
            (rank, sent, days, chat["id"]),
        )
    if stage > 0:
        c.execute(
            "insert or replace into coverage values(?,?,?,?,?)", (chat["id"], stage, lo, hi, len(rows))
        )
    return len(rows)


def acquire(c, wx, b, who, chat, cap):
    base = get(c, "base")
    uid = chat["chat"]
    stage = chat["phase"]
    if stage == 0:
        _, present, _ = b.message_sources(uid)
        if not present:
            with c:
                c.execute(
                    "update inventory set phase=-2,observed=0,err='',retry=0 where id=?", (chat["id"])
                )
            return 0
        stage = 1
    hi = cap if stage == 1 else chat["hi"]
    lo = boundary(base, stage)
    rows, pages = fetch(wx, b, uid, lo, hi)
    older = checked(b, uid, 1, None, lo, "desc")["rows"]
    nxt = phase(base, int(older[0]["create_time"])) if older else -1
    if nxt > 0 and nxt <= stage:
        raise RuntimeError("nonadvancing")
    with c:
        n = pack(c, wx, b, who, chat, stage, lo, hi, rows, pages)
        c.execute(
            """update inventory set phase=?,hi=?,observed=max(observed,?),err='',retry=0 where id=?""",
            (nxt, lo, hi if stage == 1 else base, chat["id"]),
        )
        if stage == 1:
            c.execute("insert or replace into sweep values(?,?)", (chat["id"], cap))
    return n


def failed(c, chat, exc):
    label = str(getattr(exc, "code", type(exc).__name__))[:56]
    if isinstance(exc, RuntimeError) and str(exc) in (
        "incomplete_shards",
        "bad_timestamp",
        "nonadvancing",
        "nonunique",
        "incomplete_window",
    ):
        label = str(exc)
    with c:
        c.execute("update inventory set err=?,retry=? where id=?", (label, now() + 900, chat["id"]))
    return label


def collect(c, seconds, amount, only_recent=False):
    cap = now()
    end = time.monotonic() + seconds
    with live(c) as (wx, b, who):
        if not get(c, "full"):
            enumerate_chats(c, b, cap, True)
        base = get(c, "base")
        print(
            "inventory",
            get(c, "sessions"),
            get(c, "contacts"),
            c.execute("select count(*) from inventory").fetchone()[0],
            flush=True,
        )
        recent = boundary(base, 1)
        selected = c.execute(
            """select * from inventory where retry<=? and phase>=0 and (?=0 or last>=? and phase=0)
                order by phase,case when phase=0 and last>=? then 0 else 1 end,case kind when 'person' then 0 when 'group' then 1 else 2 end,
                score desc,last desc,id limit ?""",
            (cap, int(only_recent), recent, recent, amount),
        ).fetchall()
        n = 0
        errors = 0
        for i, chat in enumerate(selected, 1):
            if time.monotonic() > end or (ROOT / "PAUSE").exists():
                break
            try:
                n += acquire(c, wx, b, who, chat, cap)
            except Exception as exc:
                label = failed(c, chat, exc)
                errors += 1
                if errors < 3:
                    print("problem", label, flush=True)
                if errors >= 6:
                    raise RuntimeError("repeated_live_errors")
            if i % 100 == 0:
                print(i, n, errors, flush=True)
        print("staged", n, "errors", errors, flush=True)
    with c:
        setval(c, "collected", now())


def exclusive(name):
    handle = (ROOT / (name + ".lock")).open("a")
    try:
        fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        raise SystemExit(0)
    return handle


def remote(cmd, body, timeout=150, partial=False):
    if cmd not in ("status", "import", "lookup", "open"):
        raise ValueError("Unsupported operation")
    targets = [ARCH["remote"], ARCH["fallback"]] if ARCH["remote"] else [None]
    for host in dict.fromkeys(targets):
        if host == "":
            continue
        argv = (
            [
                "ssh",
                "-T",
                "-oBatchMode=yes",
                "-oStrictHostKeyChecking=yes",
                "-oConnectTimeout=6",
                "-oServerAliveInterval=15",
                "-oServerAliveCountMax=3",
                host,
                ARCH["remote_command"],
                "receiver",
                cmd,
            ]
            if host
            else [sys.executable, "-B", str(PROJECT / "contextctl.py"), "receiver", cmd]
        )
        if host and cmd != "status":
            unchanged()
            proof = subprocess.run(argv[:-1] + ["identity"], input=b"", capture_output=True, timeout=30)
            if proof.returncode == 255:
                p = proof
                continue
            if proof.returncode or proof.stdout.decode().strip() != store_identity():
                raise RuntimeError("Wrong receiving archive")
        p = subprocess.run(
            argv, input=body, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=timeout
        )
        if p.returncode != 255:
            break
    if p.returncode:
        # Report class and machine-safe reason only. Never copy chat fragments into logs.
        last = p.stderr.decode(errors="replace").strip().splitlines()[-1:] or [""]
        reason = last[0].split(":")[0]
        if partial and p.returncode == 1:
            return p.stdout
        raise RuntimeError(
            "mini_" + str(p.returncode) + "_" + (reason if reason.isidentifier() else "unavailable")
        )
    return p.stdout


def transmit(c, count=50):
    sent = 0
    batch = []
    ids = {}
    # Preserve delivery order for edits from different snapshots of the same chat.
    records = c.execute(
        """select seq,token,n,payload,id from batches b where synced=0
          and not exists (select 1 from withheld w where w.id=b.id and w.retry>unixepoch()) and not exists
          (select 1 from batches a where a.id=b.id and a.synced=0 and a.seq<b.seq)
          order by stage,priority desc,seq limit ?""",
        (count,),
    )
    for r in records:
        blob = r["payload"]
        batch.append((str(len(blob)) + " " + r["token"] + "\n").encode("ascii") + blob)
        ids[r["token"]] = (r["n"], r["id"])
        if sum(map(len, batch)) >= 12 * 1024**2:
            break
    if not batch:
        return 0
    unchanged()
    if get(c, "owner") != sha(WX["account"].encode()) or get(c, "destination") != binding():
        raise RuntimeError("Account or destination changed. Queued data retained.")
    answer = remote("import", b"".join(batch), 300, partial=True)
    ack = [json.loads(x) for x in answer.splitlines()]
    if ack != [[k, v[0]] for k, v in list(ids.items())[: len(ack)]]:
        raise RuntimeError("bad_receipt")
    short = len(ack) < len(ids)
    with c:
        for token, n in ack:
            c.execute(
                "update batches set payload=NULL,synced=1,ack_at=? where token=? and n=?",
                (now(), token, n),
            )
            c.execute("delete from withheld where id=?", (ids[token][1],))
            sent += n
        if short:
            uid = list(ids.values())[len(ack)][1]
            c.execute(
                "insert or replace into withheld values(?,?,?)", (uid, now() + 900, "missing_receipt")
            )
        if ack:
            setval(c, "delivered", now())
        setval(c, "delivery_error", "missing_receipt" if short else "")
    print("confirmed", len(ack), sent, flush=True)
    return sent if sent else -1


def fresh(c, seconds=50):
    cap = now()
    base = get(c, "base", cap)
    with live(c) as (wx, b, who):
        full = cap - get(c, "full") >= 86400
        enumerate_chats(c, b, cap, full)
        pending = c.execute(
            """select * from inventory where phase!=-2 and retry<=? and
          (last>=max(observed,?) or (phase<>0 and last>=? and refresh<?))
          order by (last>=max(observed,?)) desc,score desc,last desc""",
            (cap, base, cap - 48 * 3600, cap - 86400, base),
        ).fetchall()
        seen = {r["id"] for r in pending}
        # A hidden conversation may not have a session timestamp. Rotate even
        # apparently inactive histories with a late-message overlap.
        audit = c.execute(
            """select i.* from inventory i left join sweep v on i.id=v.id
            where i.phase not in (-2,0) and i.retry<=? and coalesce(v.at,?)<?
            order by coalesce(v.at,0) limit 32""",
            (cap, base, cap - 86400),
        ).fetchall()
        pending.extend(ch for ch in audit if ch["id"] not in seen)
        count = 0
        errors = 0
        start = time.monotonic()
        for ch in pending:
            if time.monotonic() - start >= seconds or (ROOT / "PAUSE").exists():
                break
            try:
                if ch["phase"] == 0:
                    acquire(c, wx, b, who, ch, cap)
                    ch = c.execute("select * from inventory where id=?", (ch["id"],)).fetchone()
                    if ch["phase"] == -2 or ch["observed"] >= cap:
                        continue
                sweep = cap - ch["refresh"] >= 86400
                lo = max(
                    boundary(base, 1),
                    ch["observed"] - (WX["audit_hours"] * 3600 if sweep else WX["overlap_seconds"]),
                )
                if lo >= cap:
                    continue
                rows, pages = fetch(wx, b, ch["chat"], lo, cap)
                with c:
                    count += pack(c, wx, b, who, ch, 0, lo, cap, rows, pages)
                    c.execute("insert or replace into sweep values(?,?)", (ch["id"], cap))
                    c.execute(
                        """update inventory set observed=?,refresh=?,err='',retry=0 where id=?""",
                        (cap, cap if sweep else ch["refresh"], ch["id"]),
                    )
            except Exception as e:
                failed(c, ch, e)
                errors += 1
                if errors >= 6:
                    raise RuntimeError("increment_repeated_errors")
        with c:
            setval(c, "increment_checked", cap)
            setval(c, "active", cap if count else get(c, "active"))
        print("increment", count, errors, flush=True)


def drain(c, turns):
    with exclusive("sender"):
        try:
            for _ in range(turns):
                if (ROOT / "PAUSE").exists() or not transmit(c, 48):
                    return
        except (RuntimeError, subprocess.TimeoutExpired, OSError, ValueError) as e:
            with c:
                setval(
                    c, "delivery_error", str(e)[:60] if isinstance(e, RuntimeError) else type(e).__name__
                )
            raise


def cycle():
    import shutil

    c = store()
    with exclusive("cycle"):
        if (ROOT / "PAUSE").exists():
            return
        base = now()
        queued = c.execute("select count(*) from batches where synced=0").fetchone()[0]
        if queued:
            try:
                drain(c, 4)
            except (RuntimeError, subprocess.TimeoutExpired, OSError, ValueError):
                pass
        # Pending batches are the only message bodies kept on the Air.
        if shutil.disk_usage(ROOT).free < ARCH["reserve_gib"] * 1024**3:
            raise RuntimeError("reserve_space")
        with exclusive("reader"):
            delay = WX["active_seconds"] if base - get(c, "active") < 3600 else WX["idle_seconds"]
            try:
                if not get(c, "full") or base - get(c, "increment_checked") >= delay:
                    fresh(c)
                    try:
                        drain(c, 4)
                    except (RuntimeError, subprocess.TimeoutExpired, OSError, ValueError):
                        pass
                if (
                    c.execute(
                        "select 1 from inventory where phase>=0 and retry<=? limit 1", (base,)
                    ).fetchone()
                ) and c.execute(
                    "select coalesce(sum(length(payload)),0) from batches where synced=0"
                ).fetchone()[0] < 512 * 1024**2:
                    collect(c, WX["backfill_seconds"], 4000)
                with c:
                    setval(c, "reader_error", "")
                    setval(c, "cycle", now())
            except Exception as e:
                with c:
                    setval(c, "reader_error", getattr(e, "code", type(e).__name__))
                raise
        drain(c, 8)


def summary():
    c = sqlite3.connect((ROOT / "state.sqlite").as_uri() + "?mode=ro", uri=True, timeout=10)
    counters = dict(c.execute('select k,v from meta where k!="owner"'))
    counters.update(
        candidates=c.execute("select count(*) from inventory").fetchone()[0],
        unexamined=c.execute("select count(*) from inventory where phase=0").fetchone()[0],
        no_table=c.execute("select count(*) from inventory where phase=-2").fetchone()[0],
        checked_back=c.execute("select count(*) from inventory where phase=-1").fetchone()[0],
        delivery_issues=c.execute("select count(*) from withheld").fetchone()[0],
        errors=c.execute("select count(*) from inventory where err!=''").fetchone()[0],
        pending=c.execute("select count(*) from batches where synced=0").fetchone()[0],
        stages=[
            list(row)
            for row in c.execute(
                "select stage,count(*),sum(n),sum(synced) from batches group by stage order by stage"
            )
        ],
    )
    try:
        counters["mini"] = json.loads(remote("status", b"", 30))
    except (RuntimeError, OSError, subprocess.TimeoutExpired):
        counters["mini"] = "unreachable"
    return counters


def report():
    s = summary()
    print("微信档案 · Air → Mini")
    print(
        "清单",
        s["candidates"],
        "· 首月待查",
        s["unexamined"],
        "· 无本地消息表",
        s["no_table"],
        "· 已读至最早",
        s["checked_back"],
    )
    print(
        "首轮起点",
        dt.datetime.fromtimestamp(boundary(s["base"], 1), TZ).strftime("%Y-%m-%d %H:%M:%S"),
        "· 之前按月回填",
    )
    print(
        "有消息表",
        s.get("catalog_count", "待核"),
        "· 未匹配",
        s.get("unresolved_tables", "待核"),
        "· 暂缓回执",
        s["delivery_issues"],
    )
    print("读取异常", s["errors"], "· 待确认批次", s["pending"])
    if s.get("increment_checked"):
        print(
            "最近增量检查",
            dt.datetime.fromtimestamp(s["increment_checked"], TZ).strftime("%Y-%m-%d %H:%M:%S"),
        )
    for stage, batches, n, acked in s["stages"]:
        if stage > 5 and stage != s["stages"][-1][0] and acked == batches:
            continue
        print(
            "增量（含重叠）" if stage == 0 else "第 " + str(stage) + " 个月",
            n,
            "条 · Mini 已确认",
            acked,
            "/",
            batches,
            "批",
        )
    m = s["mini"]
    if isinstance(m, dict):
        print("Mini 去重后", m["chats"], "个会话", m["messages"], "条消息")
        print("向量片段", m["vectors"]["indexed"], "/", m["vectors"]["total"])
    else:
        print("Mini 暂时不可达，重连后自动继续")
    for field in ("reader_error", "delivery_error"):
        if s.get(field):
            print(field, s[field])
